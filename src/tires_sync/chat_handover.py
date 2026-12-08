"""Clients a point hands over to the office (the owner 2026-11-02; one record for every way since 2026-12-05): «Передать клиента» in a chat
of the point's account, in «Звонки», on «Рабочее место» (the form) and the VK command «клиент <телефон> <что нужно>». A handover is a
request, never an order (the owner 2026-12-05): the point, the source (chat, call, page, vk), the chat or the call or the phone, what the
client wants, when and who. Every active person of the office (OFFICE) gets a task «Взять клиента»; the first who takes it answers for it
(the others' tasks are closed; two at once: one wins, the other is told who). Then the office ends it: «Создать заказ» (an order of the
handed client: «Передано точкой «X»», the point's bonus of the handoff and its KPI by the rules as they are — point_payouts.set_source_point),
«Нет предложений» («Проверили, нечего предложить»: no order, no money), or an order made the usual way for this chat or phone after the
handover is bound to it (link_orders). The point may cancel its own request while nobody took it. Nothing goes to the client, to Avito nor
to WebMIM. The table is chat_handover (chat_row 0 for a request without a chat); the orders made on «Передано с точки» before 2026-12-05
(order_handoff) stay as they are."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional

from . import chats, order_points as points, store, tasks, users

TITLE = "Взять клиента"
KINDS = {"chat": "чат Авито", "call": "звонок", "page": "«Рабочее место»", "vk": "команда ВК"}
OUTCOMES = {"": "", "order": "Создан заказ", "nothing": "Проверили, нечего предложить", "cancelled": "Отменена точкой"}
FIELDS = "id, kind, chat_row, call_id, phone, need, point_id, point_name, at, handed_by, tasks, taken_at, taken_by, outcome, outcome_at, outcome_by, order_id"


class HandoverError(ValueError):
    """A refused handover or action; the text is for the person."""


OFFICE = ("owner", "partner", "chats")      # who takes a handed client (the owner 2026-12-05: the administrators and the operators)


def recipients(conn) -> List[str]:
    """Whom the client goes to: the owner's login of the alerts and every active user of the office (OFFICE, by the role, never a written
    login; the owner 2026-12-05: «всем им»). The first «Взять клиента» wins, the others' tasks are closed with it."""
    from .order_notify import get_owner_login
    owner = get_owner_login(conn)
    office = sorted(u["login"] for u in users.list_users(conn) if u["role"] in OFFICE and u["active"] and u["login"] != owner)
    return [owner] + office


def _row(r) -> dict:
    out = dict(zip([f.strip() for f in FIELDS.split(",")], r))
    out["kind"] = out["kind"] or "chat"
    out["source"] = KINDS.get(out["kind"], out["kind"])
    out["ref"] = "Ч-%d" % out["chat_row"] if out["chat_row"] else ("звонок" if out["kind"] == "call" else "")
    return out


def get(conn, handover_id) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM chat_handover WHERE id = ?" % FIELDS, (int(handover_id),)).fetchone()
    return _row(row) if row else None


def taken_by(conn, chat_row: int) -> str:
    """Who took the client of the last handover of this chat (its login), '' when nobody yet."""
    row = conn.execute("SELECT taken_by FROM chat_handover WHERE chat_row = ? AND kind = 'chat' AND taken_at IS NOT NULL ORDER BY id DESC LIMIT 1",
                       (chat_row,)).fetchone()
    return str(row[0] or "") if row else ""


def open_of(conn, chat_rows: Optional[Iterable[int]] = None) -> Dict[int, dict]:
    """The chats handed over and not taken nor ended yet: {chat_row: {"id", "point", "at", "by"}}; all of them without `chat_rows`."""
    sql, args = "SELECT id, chat_row, point_name, at, handed_by FROM chat_handover WHERE kind = 'chat' AND taken_at IS NULL AND outcome = ''", []
    if chat_rows is not None:
        rows = [int(r) for r in chat_rows]
        if not rows:
            return {}
        sql, args = sql + " AND chat_row IN (%s)" % ",".join("?" * len(rows)), rows
    return {r[1]: {"id": r[0], "point": r[2], "at": r[3], "by": r[4]} for r in conn.execute(sql + " ORDER BY id", args)}


def of_chat(conn, chat_row: int) -> Optional[dict]:
    """The request of this chat still without an outcome (taken or not), or None: «Создать заказ» / «Нет предложений» in the chat."""
    row = conn.execute("SELECT %s FROM chat_handover WHERE kind = 'chat' AND chat_row = ? AND outcome = '' ORDER BY id DESC LIMIT 1" % FIELDS,
                       (int(chat_row),)).fetchone()
    return _row(row) if row else None


def _need(fields: Optional[dict]) -> str:
    from .order_manager import need_text
    return need_text(fields or {}) if fields else ""


def _make(conn, point: dict, kind: str, who: str, now: str, chat_row: int = 0, call_id: str = "", phone: str = "", fields=None,
          message_id: str = "", dedupe_sql: str = "", dedupe_args: tuple = ()) -> dict:
    """The request and its tasks. `dedupe_sql`: the open request that makes this one a repeat (asked inside the insert: two presses, one)."""
    to = recipients(conn)
    need = _need(fields)
    cur = conn.execute("INSERT INTO chat_handover (chat_row, point_id, point_name, at, handed_by, kind, call_id, phone, need, want, message_id) "
                       "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ? WHERE NOT EXISTS (%s)" % (dedupe_sql or "SELECT 1 WHERE 0"),
                       (int(chat_row or 0), point["id"], point["name"], now, who, kind, str(call_id or ""), phone, need,
                        json.dumps(fields or {}, ensure_ascii=False), message_id or None) + tuple(dedupe_args))
    if cur.rowcount != 1:
        conn.rollback()
        return {}
    handover_id = cur.lastrowid
    what = "чат Ч-%d" % chat_row if chat_row else KINDS.get(kind, kind)
    title = "%s: %s, точка «%s»" % (TITLE, what, point["name"])
    note = " · ".join(p for p in (_phone_text(phone), need) if p)
    if chat_row:
        chat = chats.get_chat(conn, chat_row) or {}
        note = " · ".join(p for p in (chat.get("peer_name") or "", chat.get("item_title") or "", note) if p)
    made = []
    try:
        for login in to:
            made.append(tasks.add(conn, kind="other", title=title, due_at=now[:16], note=note[:500], now=now, author=who, assignee=login,
                                  owner_login=to[0], chat_row=chat_row or None))
            conn.execute("UPDATE chat_handover SET tasks = ? WHERE id = ?", (json.dumps(made), handover_id))   # with each task: a stop
            conn.commit()                                                  # between them leaves every task closable
        store.write_audit(conn, now, who, "chat_handover", {"handover": handover_id, "chat": chat_row or None, "kind": kind, "point": point["id"],
                                                            "to": to, "tasks": made})
    except BaseException:
        conn.rollback()
        conn.execute("DELETE FROM chat_handover WHERE id = ?", (handover_id,))           # tasks.add commits on its way: nothing half-made stays
        if made:
            conn.execute("DELETE FROM callback_task WHERE id IN (%s)" % ",".join("?" * len(made)), made)
        conn.commit()
        raise
    return {"id": handover_id, "point": point["name"], "tasks": made, "to": to}


def _phone_text(phone: str) -> str:
    from .connections import format_phone
    return format_phone(phone) if phone else ""


def hand(conn, point_id: int, chat_row: int, who: str, now: str) -> dict:
    """«Передать клиента» in a chat of the point's account. Returns {"id", "point", "tasks", "to"}; raises HandoverError with what is wrong
    (another account's chat, a chat handed over already and not ended). Two presses at once make one handover."""
    point = points.get_point(conn, point_id)
    chat = chats.get_chat(conn, chat_row)
    if chat is None:
        raise HandoverError("Такого чата нет.")
    if chat["account_id"] != point.get("avito_account_id"):
        raise HandoverError("Это чат не аккаунта вашей точки: передать из него клиента нельзя.")
    made = _make(conn, point, "chat", who, now, chat_row=chat_row,
                 dedupe_sql="SELECT 1 FROM chat_handover WHERE kind = 'chat' AND chat_row = ? AND taken_at IS NULL AND outcome = ''",
                 dedupe_args=(chat_row,))
    if not made:
        raise HandoverError("Клиент из этого чата уже передан, его ещё не взяли.")
    return made


def request(conn, point: dict, kind: str, phone: str, fields: dict, who: str, now: str, message_id: str = "", call_id=None) -> dict:
    """A request without a chat: a call («Звонки»), the form of «Рабочее место» («page») or the VK command («vk»). One open request per phone
    and point, one per call (a repeat: HandoverError with its number); `message_id` claims the press (twice: the same request)."""
    if message_id:
        done = conn.execute("SELECT id FROM chat_handover WHERE message_id = ?", (message_id,)).fetchone()
        if done is not None:
            raise HandoverError("Этот клиент уже передан, передача №%d." % done[0])
    if call_id is not None:
        busy = conn.execute("SELECT id FROM chat_handover WHERE kind = 'call' AND call_id = ? AND outcome = '' ORDER BY id DESC LIMIT 1",
                            (str(call_id),)).fetchone()
        if busy is not None:
            raise HandoverError("Клиент по этому звонку уже передан, передача №%d." % busy[0])
    if phone:
        busy = open_by_phone(conn, phone, point["id"])
        if busy is not None:
            raise HandoverError("Этот клиент уже передан, передача №%d — офис его ещё не закрыл." % busy)
    made = _make(conn, point, kind, who, now, call_id=str(call_id or ""), phone=phone, fields=fields, message_id=message_id,
                 dedupe_sql="SELECT 1 FROM chat_handover WHERE outcome = '' AND point_id = ? AND ((phone != '' AND phone = ?) OR "
                            "(? != '' AND kind = 'call' AND call_id = ?))",
                 dedupe_args=(point["id"], phone, str(call_id or ""), str(call_id or "")))
    if not made:
        raise HandoverError("Этот клиент уже передан: офис его ещё не закрыл.")
    return made


def open_by_phone(conn, phone: str, point_id) -> Optional[int]:
    """The request of this phone and point still without an outcome, or None."""
    row = conn.execute("SELECT id FROM chat_handover WHERE outcome = '' AND phone = ? AND point_id = ? ORDER BY id DESC LIMIT 1",
                       (phone, point_id)).fetchone()
    return row[0] if row else None


def message(point_name: str, chat_row: int, link: str = "", handover_id: int = 0) -> str:
    """The Telegram text to the office; the number of the handover keeps a new handover of the same chat from being a repeat
    (order_notify.tell_people sends one text to one chat once an hour)."""
    return "Точка «%s» передала клиента из чата Ч-%d%s: возьмите его в работу.%s" % (
        point_name, chat_row, " (передача №%d)" % handover_id if handover_id else "", (" " + link) if link else "")


def _task_ids(raw) -> List[int]:
    try:
        return [int(t) for t in json.loads(raw or "[]")]
    except (TypeError, ValueError):
        return []


def take_id(conn, handover_id: int, who: str, now: str, how: str = "take") -> Optional[str]:
    """«Взять клиента» of one request: it is this person's from now on (the first press wins). Returns None when it is theirs now, else the
    login of who took it before (two presses at once: the second is told who). The open tasks of the request are closed."""
    row = conn.execute("SELECT tasks, taken_by, chat_row, outcome FROM chat_handover WHERE id = ?", (int(handover_id),)).fetchone()
    if row is None:
        raise HandoverError("Такой передачи нет.")
    if conn.execute("UPDATE chat_handover SET taken_at = ?, taken_by = ?, taken_how = ? WHERE id = ? AND taken_at IS NULL",
                    (now, who, how, int(handover_id))).rowcount != 1:
        conn.rollback()
        current = conn.execute("SELECT taken_by FROM chat_handover WHERE id = ?", (int(handover_id),)).fetchone()
        return str(current[0] or "") if current else ""
    conn.commit()                                                          # taken before the tasks: a task closed already rolls back only itself
    _close_tasks(conn, _task_ids(row[0]), "done", who, now)
    store.write_audit(conn, now, who, "chat_handover_taken", {"handover": int(handover_id), "chat": row[2] or None, "how": how})
    return None


def take(conn, chat_row: int, who: str, now: str) -> bool:
    """«Взять клиента» in the chat (the office), or an answer in it: the light goes out, the request is this person's. False when there is
    nothing to take."""
    found = open_of(conn, [chat_row]).get(int(chat_row))
    return found is not None and take_id(conn, found["id"], who, now) is None


def task_closed(conn, task: dict, who: str, now: str) -> None:
    """A task «Взять клиента» closed in «Задачи» (tasks.close): its request is taken by who closed it, the others' tasks are cancelled."""
    for handover_id, raw in conn.execute("SELECT id, tasks FROM chat_handover WHERE taken_at IS NULL AND outcome = '' AND tasks LIKE ?",
                                         ("%" + str(int(task["id"])) + "%",)).fetchall():
        ids = _task_ids(raw)
        if int(task["id"]) not in ids:
            continue
        if conn.execute("UPDATE chat_handover SET taken_at = ?, taken_by = ?, taken_how = 'task' WHERE id = ? AND taken_at IS NULL",
                        (now, who, handover_id)).rowcount == 1:
            conn.commit()
            _close_tasks(conn, [t for t in ids if t != int(task["id"])], "cancel", who, now)
            store.write_audit(conn, now, who, "chat_handover_taken", {"handover": handover_id, "chat": task.get("chat_row"), "how": "task",
                                                                       "task": int(task["id"])})


def _close_tasks(conn, ids: List[int], how: str, who: str, now: str) -> None:
    for task_id in ids:
        try:
            tasks.close(conn, task_id, how, now, who)
        except tasks.TaskError:                                            # closed already by hand
            pass


def _end(conn, handover_id: int, outcome: str, who: str, now: str, order_id: Optional[int] = None) -> dict:
    """Write the outcome once (taken by who ends it, if nobody took it). HandoverError when it has an outcome already."""
    found = get(conn, handover_id)
    if found is None:
        raise HandoverError("Такой передачи нет.")
    if found["outcome"]:
        raise HandoverError("Передача уже закрыта: %s." % OUTCOMES.get(found["outcome"], found["outcome"]).lower())
    if conn.execute("UPDATE chat_handover SET outcome = ?, outcome_at = ?, outcome_by = ?, order_id = COALESCE(?, order_id), "
                    "taken_at = COALESCE(taken_at, ?), taken_by = CASE WHEN taken_at IS NULL THEN ? ELSE taken_by END, "
                    "taken_how = CASE WHEN taken_at IS NULL THEN ? ELSE taken_how END WHERE id = ? AND outcome = ''",
                    (outcome, now, who, order_id, now, who, outcome, int(handover_id))).rowcount != 1:
        conn.rollback()
        raise HandoverError("Передачу только что закрыли: обновите страницу.")
    return found


def nothing(conn, handover_id: int, who: str, now: str) -> None:
    """«Нет предложений»: the request ends «Проверили, нечего предложить»; its tasks are done; no order, no money (the owner 2026-12-05)."""
    found = _end(conn, handover_id, "nothing", who, now)
    store.write_audit(conn, now, who, "chat_handover_nothing", {"handover": int(handover_id), "chat": found["chat_row"] or None})
    conn.commit()
    _close_tasks(conn, _task_ids(found["tasks"]), "done", who, now)


def cancel(conn, handover_id: int, point_id: int, who: str, now: str) -> None:
    """The point cancels its own request while nobody of the office took it."""
    found = get(conn, handover_id)
    if found is None or found["point_id"] != point_id:
        raise HandoverError("Такой передачи нет.")
    if found["taken_at"] or found["outcome"]:
        raise HandoverError("Офис уже взял клиента: отменить передачу нельзя.")
    if conn.execute("UPDATE chat_handover SET outcome = 'cancelled', outcome_at = ?, outcome_by = ? WHERE id = ? AND outcome = '' "
                    "AND taken_at IS NULL", (now, who, int(handover_id))).rowcount != 1:
        conn.rollback()
        raise HandoverError("Офис уже взял клиента: отменить передачу нельзя.")
    store.write_audit(conn, now, who, "chat_handover_cancel", {"handover": int(handover_id)})
    conn.commit()
    _close_tasks(conn, _task_ids(found["tasks"]), "cancel", who, now)


def make_order(conn, handover_id: int, who: str, now: str) -> int:
    """«Создать заказ» of a request (the office): an order of the handed client — the phone of the request (or of the chat), the client's
    name from the chat, what they want in the comment and in «Что нужно клиенту», the point, the person who made it answers for it,
    «Откуда клиент» = «Передал ПВЗ» with the point (its bonus of the handoff and its KPI: point_payouts.set_source_point); the chat goes with
    it when free. The request ends «Создан заказ». Returns the order; HandoverError with what is wrong."""
    from . import chat_deals, orders, order_manager, point_payouts
    found = get(conn, handover_id)
    if found is None:
        raise HandoverError("Такой передачи нет.")
    if found["outcome"]:
        raise HandoverError("Передача уже закрыта: %s." % OUTCOMES.get(found["outcome"], found["outcome"]).lower())
    chat = chats.get_chat(conn, found["chat_row"]) if found["chat_row"] else None
    phone = found["phone"] or (order_manager.chat_phone(conn, found["chat_row"]) if chat else "")
    try:
        fields = json.loads(_want_of(conn, handover_id) or "{}")
    except ValueError:
        fields = {}
    point = {"id": found["point_id"], "name": found["point_name"]}
    author = who
    try:
        card_id = orders.create_card(conn, {"client_phone": phone, "client_name": chat_deals.client_name_for(conn, chat) if chat else "",
                                            "comment": found["need"], "source": "pvz", "point_id": str(found["point_id"] or ""),
                                            "responsible": orders.inherit_responsible(conn, found["taken_by"], who) or who,      # the first «Взять клиента» answers for it
                                            "tags": order_manager.HANDOFF_TAG},
                                     now, author, require_contact=False, commit=False)
    except orders.OpenOrderExists as busy:
        conn.rollback()
        raise HandoverError("У клиента уже есть открытый заказ №%s этой точки: откройте его." % order_manager.label(orders.get_card(conn, busy.order_id)))
    orders.add_event(conn, card_id, now, author, "handoff", "Передано точкой «%s» (%s%s), передача №%d%s." % (
        point["name"], found["source"], " " + found["ref"] if found["chat_row"] else "", int(handover_id),
        ": " + found["need"] if found["need"] else ""))
    _end(conn, handover_id, "order", who, now, order_id=card_id)
    conn.commit()
    if found["point_id"] is not None:
        try:
            point_payouts.set_source_point(conn, card_id, str(found["point_id"]), None, now, author)
            conn.commit()
        except point_payouts.PayoutError as err:                  # a closed period: the order stays, without the bonus (said in its journal)
            conn.rollback()
            orders.add_event(conn, card_id, now, author, "field", "Точка не указана как передавшая клиента: %s" % err)
            conn.commit()
    if chat is not None and not (chat["order_id"] and chat["order_id"] > 0):
        try:
            chat_deals.bind_chat(conn, card_id, found["chat_row"], "handoff", now, author)
        except Exception:
            conn.rollback()
            logging.getLogger("tires_sync.orders").exception("the chat %s could not be bound to order %s", found["chat_row"], card_id)
    if fields:
        order_manager._add_want(conn, card_id, fields, now, author)
    store.write_audit(conn, now, who, "chat_handover_order", {"handover": int(handover_id), "chat": found["chat_row"] or None, "order": card_id,
                                                              "point": found["point_id"]})
    conn.commit()
    _close_tasks(conn, _task_ids(found["tasks"]), "done", who, now)
    return card_id


def _want_of(conn, handover_id: int) -> str:
    row = conn.execute("SELECT want FROM chat_handover WHERE id = ?", (int(handover_id),)).fetchone()
    return row[0] if row else ""


# ---- the office's list «Продажи → Переданные точками» (the owner 2026-12-05) --------------------------------------------------------

TABS = {"new": "Новые", "work": "В работе", "closed": "Закрытые", "all": "Все"}


def counts(conn) -> Dict[str, int]:
    """{tab: N} of the list; «new» lights the item of the menu."""
    row = conn.execute("SELECT SUM(outcome = '' AND taken_at IS NULL), SUM(outcome = '' AND taken_at IS NOT NULL), SUM(outcome != ''), COUNT(*) "
                       "FROM chat_handover").fetchone()
    return {"new": int(row[0] or 0), "work": int(row[1] or 0), "closed": int(row[2] or 0), "all": int(row[3] or 0)}


def listing(conn, tab: str = "new", point_id: Optional[int] = None, kind: str = "", limit: int = 200) -> List[dict]:
    """The requests of a tab, newest first, with the client's name of the chat and the order's number."""
    where = {"new": "h.outcome = '' AND h.taken_at IS NULL", "work": "h.outcome = '' AND h.taken_at IS NOT NULL", "closed": "h.outcome != ''"}.get(tab, "1")
    sql, args = "SELECT %s, COALESCE(c.peer_name, '') FROM chat_handover h LEFT JOIN avito_chat c ON c.id = h.chat_row AND h.chat_row > 0 WHERE %s" % (
        ", ".join("h." + f.strip() for f in FIELDS.split(",")), where), []
    if point_id is not None:
        sql, args = sql + " AND h.point_id = ?", args + [int(point_id)]
    if kind in KINDS:
        sql, args = sql + " AND COALESCE(NULLIF(h.kind, ''), 'chat') = ?", args + [kind]
    out = []
    for r in conn.execute(sql + " ORDER BY h.id DESC LIMIT ?", args + [int(limit)]):
        row = _row(r[:-1])
        row["peer"] = r[-1]
        row["outcome_name"] = OUTCOMES.get(row["outcome"], row["outcome"])
        out.append(row)
    return out


# ---- the order of a handed client made the usual way (the owner 2026-12-05): an order of the handed chat (avito_chat.order_id) or of the
# phone of the request at its point, made at or after the handover, that names no point yet and is no cart of the clients' catalog, is bound
# to the request (as «Создать заказ» would: «Передал ПВЗ», the point's bonus and KPI by the rules as they are). Once per request (LINK_MARK):
# a point the office later takes off by hand is not put back.

LINK_MARK = "chat_handover_order:"          # app_state: "<LINK_MARK><handover id>" -> the order bound, or "skipped" / "refused: <why>"
LINK_AUTHOR = "система"
LINK_DAYS = 60                              # the handovers looked at: of the last two months


def _candidate(conn, h: dict) -> Optional[tuple]:
    """(order, created, source) the request would take, else None."""
    if h["chat_row"]:
        row = conn.execute("SELECT o.id, o.created_at, o.source FROM avito_chat c JOIN order_card o ON o.id = c.order_id WHERE c.id = ? "
                           "AND c.order_id > 0 AND o.created_at >= ?", (h["chat_row"], h["at"])).fetchone()
        if row is not None and not conn.execute("SELECT 1 FROM chat_handover l WHERE l.kind = 'chat' AND l.chat_row = ? AND l.id > ? AND l.at <= ?",
                                                (h["chat_row"], h["id"], row[1])).fetchone():
            return row
    if h["phone"]:
        from .connections import normalize_phone
        for order_id, created, source, phone in conn.execute("SELECT id, created_at, source, client_phone FROM order_card WHERE point_id = ? "
                                                             "AND created_at >= ? AND client_phone != '' ORDER BY id", (h["point_id"], h["at"])):
            if normalize_phone(phone) == h["phone"]:
                return order_id, created, source
    return None


def link_orders(conn, now: str) -> List[int]:
    """Bind the orders made the usual way to their requests (see above). Returns the orders bound. Never raises for one request; commits."""
    from . import orders, point_payouts
    since = (datetime.fromisoformat(now[:19]) - timedelta(days=LINK_DAYS)).isoformat(timespec="seconds")
    rows = [_row(r) for r in conn.execute("SELECT %s FROM chat_handover h WHERE at >= ? AND point_id IS NOT NULL AND outcome = '' "
                                          "AND order_id IS NULL AND NOT EXISTS (SELECT 1 FROM app_state s WHERE s.key = ? || h.id) ORDER BY id"
                                          % FIELDS, (since, LINK_MARK)).fetchall()]
    bound = []
    for h in rows:
        mark = LINK_MARK + str(h["id"])
        try:
            found = _candidate(conn, h)
            if found is None:
                continue
            order_id, _created, source = found
            if source == "shop" or conn.execute("SELECT 1 FROM order_handoff WHERE order_id = ? UNION ALL SELECT 1 FROM order_source_point "
                                                "WHERE order_id = ? UNION ALL SELECT 1 FROM chat_handover WHERE order_id = ?",
                                                (order_id, order_id, order_id)).fetchone():
                store.set_state(conn, mark, "skipped")              # the order names its point (or is a cart) already: as it is
                conn.commit()
                continue
            if conn.execute("UPDATE order_card SET source = 'pvz' WHERE id = ? AND source != 'pvz'", (order_id,)).rowcount:
                orders.add_event(conn, order_id, now, LINK_AUTHOR, "field", "Откуда клиент: «Передал ПВЗ» — клиента передала точка «%s» (%s%s)" % (
                    h["point_name"], h["source"], " " + h["ref"] if h["chat_row"] else ""))
            point_payouts.set_source_point(conn, order_id, str(h["point_id"]), None, now, LINK_AUTHOR)
            store.set_state(conn, mark, str(order_id))
            conn.execute("UPDATE chat_handover SET order_id = ?, outcome = 'order', outcome_at = COALESCE(outcome_at, ?), "
                         "outcome_by = CASE WHEN outcome_by = '' THEN ? ELSE outcome_by END WHERE id = ?", (order_id, now, LINK_AUTHOR, h["id"]))
            store.write_audit(conn, now, LINK_AUTHOR, "chat_handover_order", {"handover": h["id"], "chat": h["chat_row"] or None, "order": order_id,
                                                                              "point": h["point_id"]})
            conn.commit()
            _close_tasks(conn, _task_ids(h["tasks"]), "done", LINK_AUTHOR, now)
            bound.append(order_id)
        except point_payouts.PayoutError as err:                    # a closed period (#168/#181): the money of before stays, once
            conn.rollback()
            store.set_state(conn, mark, "refused: %s" % str(err)[:200])
            conn.commit()
        except Exception:
            conn.rollback()
            logging.getLogger("tires_sync.orders").exception("the order of handover %s could not be bound", h["id"])
    return bound


def handed_orders(conn, point_id: Optional[int] = None) -> Dict[int, dict]:
    """{order: {"handover", "chat", "point_id", "point", "at", "kind"}} of the orders of the requests («Создать заказ», link_orders) whose point
    is still the one that handed the client over; of one point with `point_id`."""
    sql = ("SELECT h.order_id, h.id, h.chat_row, h.point_id, h.point_name, h.at, COALESCE(NULLIF(h.kind, ''), 'chat') FROM chat_handover h "
           "JOIN order_source_point p ON p.order_id = h.order_id AND p.point_id = h.point_id WHERE h.order_id IS NOT NULL")
    args: list = []
    if point_id is not None:
        sql, args = sql + " AND h.point_id = ?", [int(point_id)]
    return {r[0]: {"handover": r[1], "chat": r[2], "point_id": r[3], "point": r[4], "at": r[5], "kind": r[6]} for r in conn.execute(sql, args)}


def move_marks(conn) -> int:
    """Once (store._migrate): the orders bound before 2026-12-05 by LINK_MARK only get their order_id and outcome. Idempotent."""
    moved = 0
    for key, value in conn.execute("SELECT key, value FROM app_state WHERE key LIKE ? AND value GLOB '[0-9]*'", (LINK_MARK + "%",)).fetchall():
        handover_id = key[len(LINK_MARK):]
        if handover_id.isdigit():
            moved += conn.execute("UPDATE chat_handover SET order_id = ?, outcome = 'order', outcome_at = COALESCE(outcome_at, at), "
                                  "outcome_by = CASE WHEN outcome_by = '' THEN ? ELSE outcome_by END WHERE id = ? AND order_id IS NULL",
                                  (int(value), LINK_AUTHOR, int(handover_id))).rowcount
    conn.commit()
    return moved


def marks(conn) -> Dict[str, Dict]:
    """The marks «Передан точкой «X»» / «Передан вами» (the owner 2026-12-05) of the chats, the calls and the orders a point handed a client
    over from, for good (a history): {"chat": {chat_row: m}, "call": {call id: m}, "order": {order: m}}, m = {"point_id", "point", "open":
    nobody took it yet}. The requests (their chat, call, order) and the orders made on «Передано с точки» before 2026-12-05 (order_handoff)."""
    from . import orders
    found: Dict[str, Dict] = {"chat": {}, "call": {}, "order": {}}
    first = orders.FROM_POINT[0]
    for order_id, point_id, name, kind, chat_row, call_id, taken, code in conn.execute(
            "SELECT h.order_id, h.point_id, COALESCE(p.name, ''), COALESCE(s.kind, ''), s.chat_row, COALESCE(s.call_id, ''), s.taken_at, "
            "COALESCE(g.code, '') FROM order_handoff h LEFT JOIN point p ON p.id = h.point_id LEFT JOIN order_handoff_source s ON s.order_id = h.order_id "
            "LEFT JOIN order_card c ON c.id = h.order_id LEFT JOIN order_stage g ON g.id = c.stage_id WHERE h.point_id IS NOT NULL ORDER BY h.order_id"):
        mark = {"point_id": point_id, "point": name, "open": not taken and code == first}
        found["order"][order_id] = mark
        if kind == "call" and call_id.isdigit():
            found["call"][int(call_id)] = mark
        if kind == "chat" and chat_row:
            found["chat"][int(chat_row)] = mark
    for kind, chat_row, call_id, point_id, name, taken, outcome in conn.execute(
            "SELECT COALESCE(NULLIF(kind, ''), 'chat'), chat_row, call_id, point_id, point_name, taken_at, outcome FROM chat_handover "
            "WHERE point_id IS NOT NULL AND outcome != 'cancelled' ORDER BY id"):
        mark = {"point_id": point_id, "point": name, "open": taken is None and not outcome}
        if chat_row:
            found["chat"][chat_row] = mark
        if kind == "call" and str(call_id or "").isdigit():
            found["call"][int(call_id)] = mark
    for order_id, h in handed_orders(conn).items():
        found["order"].setdefault(order_id, {"point_id": h["point_id"], "point": h["point"], "open": False})
    return found


def mark_for(found: Dict[str, Dict], kind: str, key, viewer_point: Optional[int]) -> Optional[dict]:
    """The mark as this person sees it: the office — «Передан точкой «X»»; a point — «Передан вами» of its own handovers only, nothing of
    another point's. None: no mark."""
    try:
        mark = found.get(kind, {}).get(int(key)) if key is not None else None
    except (TypeError, ValueError):
        return None
    if mark is None:
        return None
    named = "«%s»" % mark["point"] if mark["point"] else ""
    if kind == "chat":                                            # a chat (the owner 2026-12-05): «Передано точкой «X»», the point's «(вами)»
        text = ("Передано точкой %s" % named).strip()
        if viewer_point is not None:
            return dict(mark, text=text + " (вами)", mine=True) if mark["point_id"] == viewer_point else None
        return dict(mark, text=text, mine=False)
    if viewer_point is not None:
        return dict(mark, text="Передан вами", mine=True) if mark["point_id"] == viewer_point else None
    return dict(mark, text=("Передан точкой %s" % named).strip(), mine=False)

