"""«Передать клиента» from a chat of a point (the owner 2026-11-02, instead of «Передать под заказ» there): the manager of the point hands the
client of a chat of its account to the owner and the partner (Заман). No order is made. The chat is lit in their «Чаты» («передан с точки
<точка>»), each of them gets a task «Взять клиента» (the chat's number, the point, the link of the task leads to the chat) and a Telegram
message. The light goes out when somebody of the office presses «Взять клиента» in the chat (both tasks are done) or closes one of the tasks
(the other one is cancelled). A chat is handed over once until it is taken; then it may be handed over again. Nothing goes to the client,
to Avito nor to WebMIM. The calls and /my-point/handed keep «Передать под заказ» (order_manager.hand_over)."""
from __future__ import annotations

import json
from typing import Dict, Iterable, List, Optional

from . import chats, order_points as points, store, tasks, users

TITLE = "Взять клиента"


class HandoverError(ValueError):
    """A refused handover; the text is for the person."""


OFFICE = ("owner", "partner", "chats")      # who takes a handed client (the owner 2026-12-05: the administrators and the operators)


def recipients(conn) -> List[str]:
    """Whom the client goes to: the owner's login of the alerts and every active user of the office (OFFICE, by the role, never a written
    login; the owner 2026-12-05: «всем им»). The first «Взять клиента» wins, the others' tasks are closed with it."""
    from .order_notify import get_owner_login
    owner = get_owner_login(conn)
    office = sorted(u["login"] for u in users.list_users(conn) if u["role"] in OFFICE and u["active"] and u["login"] != owner)
    return [owner] + office


def taken_by(conn, chat_row: int) -> str:
    """Who took the client of the last handover of this chat (its login), '' when nobody yet."""
    row = conn.execute("SELECT taken_by FROM chat_handover WHERE chat_row = ? AND taken_at IS NOT NULL ORDER BY id DESC LIMIT 1", (chat_row,)).fetchone()
    return str(row[0] or "") if row else ""


def open_of(conn, chat_rows: Optional[Iterable[int]] = None) -> Dict[int, dict]:
    """The chats handed over and not taken yet: {chat_row: {"id", "point", "at", "by"}}; all of them without `chat_rows`."""
    sql, args = "SELECT id, chat_row, point_name, at, handed_by FROM chat_handover WHERE taken_at IS NULL", []
    if chat_rows is not None:
        rows = [int(r) for r in chat_rows]
        if not rows:
            return {}
        sql, args = sql + " AND chat_row IN (%s)" % ",".join("?" * len(rows)), rows
    return {r[1]: {"id": r[0], "point": r[2], "at": r[3], "by": r[4]} for r in conn.execute(sql + " ORDER BY id", args)}


def hand(conn, point_id: int, chat_row: int, who: str, now: str) -> dict:
    """The press of the point's manager. Returns {"id", "point", "tasks", "to"}; raises HandoverError with what is wrong (another account's
    chat, a chat handed over already and not taken). Two presses at once make one handover (the insert asks inside itself)."""
    point = points.get_point(conn, point_id)
    chat = chats.get_chat(conn, chat_row)
    if chat is None:
        raise HandoverError("Такого чата нет.")
    if chat["account_id"] != point.get("avito_account_id"):
        raise HandoverError("Это чат не аккаунта вашей точки: передать из него клиента нельзя.")
    to = recipients(conn)
    cur = conn.execute("INSERT INTO chat_handover (chat_row, point_id, point_name, at, handed_by) SELECT ?, ?, ?, ?, ? "
                       "WHERE NOT EXISTS (SELECT 1 FROM chat_handover WHERE chat_row = ? AND taken_at IS NULL)",
                       (chat_row, point["id"], point["name"], now, who, chat_row))
    if cur.rowcount != 1:
        conn.rollback()
        raise HandoverError("Клиент из этого чата уже передан, его ещё не взяли.")
    handover_id = cur.lastrowid
    ref = "Ч-%d" % chat_row
    title = "%s: чат %s, точка «%s»" % (TITLE, ref, point["name"])
    note = " · ".join(p for p in (chat.get("peer_name") or "", chat.get("item_title") or "") if p)
    made = []
    try:
        for login in to:
            made.append(tasks.add(conn, kind="other", title=title, due_at=now[:16], note=note, now=now, author=who, assignee=login,
                                  owner_login=to[0], chat_row=chat_row))
            conn.execute("UPDATE chat_handover SET tasks = ? WHERE id = ?", (json.dumps(made), handover_id))   # with each task: a stop
            conn.commit()                                                  # between them leaves every task closable
        store.write_audit(conn, now, who, "chat_handover", {"handover": handover_id, "chat": chat_row, "point": point["id"], "to": to, "tasks": made})
    except BaseException:
        conn.rollback()
        conn.execute("DELETE FROM chat_handover WHERE id = ?", (handover_id,))           # tasks.add commits on its way: nothing half-made stays
        if made:
            conn.execute("DELETE FROM callback_task WHERE id IN (%s)" % ",".join("?" * len(made)), made)
        conn.commit()
        raise
    return {"id": handover_id, "point": point["name"], "tasks": made, "to": to}


def message(point_name: str, chat_row: int, link: str = "", handover_id: int = 0) -> str:
    """The Telegram text to the owner and the partner; the number of the handover keeps a new handover of the same chat from being a repeat
    (order_notify.tell_people sends one text to one chat once an hour)."""
    return "Точка «%s» передала клиента из чата Ч-%d%s: возьмите его в работу.%s" % (
        point_name, chat_row, " (передача №%d)" % handover_id if handover_id else "", (" " + link) if link else "")


def _task_ids(raw) -> List[int]:
    try:
        return [int(t) for t in json.loads(raw or "[]")]
    except (TypeError, ValueError):
        return []


def take(conn, chat_row: int, who: str, now: str) -> bool:
    """«Взять клиента» in the chat (the office): the light goes out, the open tasks of the handover are done. False when there is nothing to take."""
    row = conn.execute("SELECT id, tasks FROM chat_handover WHERE chat_row = ? AND taken_at IS NULL ORDER BY id LIMIT 1", (chat_row,)).fetchone()
    if row is None:
        return False
    if conn.execute("UPDATE chat_handover SET taken_at = ?, taken_by = ?, taken_how = 'take' WHERE id = ? AND taken_at IS NULL",
                    (now, who, row[0])).rowcount != 1:
        conn.rollback()
        return False
    conn.commit()                                                          # taken before the tasks: a task closed already rolls back only itself
    _close_tasks(conn, _task_ids(row[1]), "done", who, now)
    store.write_audit(conn, now, who, "chat_handover_taken", {"handover": row[0], "chat": chat_row, "how": "take"})
    return True


def task_closed(conn, task: dict, who: str, now: str) -> None:
    """A task «Взять клиента» closed in «Задачи» (tasks.close): the handover is taken and the other open task of it is cancelled."""
    if not task.get("chat_row"):
        return
    for handover_id, raw in conn.execute("SELECT id, tasks FROM chat_handover WHERE chat_row = ? AND taken_at IS NULL", (task["chat_row"],)).fetchall():
        ids = _task_ids(raw)
        if int(task["id"]) not in ids:
            continue
        if conn.execute("UPDATE chat_handover SET taken_at = ?, taken_by = ?, taken_how = 'task' WHERE id = ? AND taken_at IS NULL",
                        (now, who, handover_id)).rowcount == 1:
            conn.commit()
            _close_tasks(conn, [t for t in ids if t != int(task["id"])], "cancel", who, now)
            store.write_audit(conn, now, who, "chat_handover_taken", {"handover": handover_id, "chat": task["chat_row"], "how": "task", "task": int(task["id"])})


def _close_tasks(conn, ids: List[int], how: str, who: str, now: str) -> None:
    for task_id in ids:
        try:
            tasks.close(conn, task_id, how, now, who)
        except tasks.TaskError:                                            # closed already by hand
            pass


# ---- the order of a client handed over from a chat (the owner 2026-12-05): the point's handed client «наравне» with «Звонки» and the form —
# its bonus of the handoff, its KPI, «Переданные клиенты», «Передан вами». The order is bound to the point as «Какая точка передала
# клиента» (order_source_point, point_payouts.set_source_point: one rule of the money, its closed-period guard), «Откуда клиент» = «Передал
# ПВЗ». Which order: the one the handed chat is bound to (avito_chat.order_id), made at or after the handover (the latest handover before the
# order); an order made before the handover, a cart of the clients' catalog, or an order that names a point already — never. Once per
# handover (LINK_MARK): a point the office later takes off by hand is not put back.

LINK_MARK = "chat_handover_order:"          # app_state: "<LINK_MARK><handover id>" -> the order bound, or "refused: <why>"
LINK_AUTHOR = "система"
LINK_DAYS = 60                              # the handovers looked at: of the last two months


def link_orders(conn, now: str) -> List[int]:
    """Bind the orders of the handed chats (see above). Returns the orders bound. Never raises for one handover; commits."""
    from datetime import datetime, timedelta
    from . import point_payouts
    since = (datetime.fromisoformat(now[:19]) - timedelta(days=LINK_DAYS)).isoformat(timespec="seconds")
    rows = conn.execute("SELECT h.id, h.point_id, h.at, h.chat_row, c.order_id, o.created_at, o.source FROM chat_handover h "
                        "JOIN avito_chat c ON c.id = h.chat_row JOIN order_card o ON o.id = c.order_id "
                        "WHERE h.at >= ? AND h.point_id IS NOT NULL AND c.order_id > 0 AND o.created_at >= h.at "
                        "AND NOT EXISTS (SELECT 1 FROM app_state s WHERE s.key = ? || h.id) "
                        "AND NOT EXISTS (SELECT 1 FROM chat_handover l WHERE l.chat_row = h.chat_row AND l.id > h.id AND l.at <= o.created_at) "
                        "ORDER BY h.id", (since, LINK_MARK)).fetchall()
    bound = []
    for handover_id, point_id, at, chat_row, order_id, created, source in rows:
        mark = LINK_MARK + str(handover_id)
        try:
            if source == "shop" or conn.execute("SELECT 1 FROM order_handoff WHERE order_id = ? UNION ALL SELECT 1 FROM order_source_point "
                                                "WHERE order_id = ?", (order_id, order_id)).fetchone():
                store.set_state(conn, mark, "skipped")              # the order names its point (or is a cart) already: as it is
                conn.commit()
                continue
            was = conn.execute("SELECT source FROM order_card WHERE id = ?", (order_id,)).fetchone()[0]
            conn.execute("UPDATE order_card SET source = 'pvz' WHERE id = ?", (order_id,))
            if was != "pvz":
                from . import orders
                orders.add_event(conn, order_id, now, LINK_AUTHOR, "field", "Откуда клиент: «Передал ПВЗ» — клиента передала точка из чата Ч-%d" % chat_row)
            point_payouts.set_source_point(conn, order_id, str(point_id), None, now, LINK_AUTHOR)
            store.set_state(conn, mark, str(order_id))
            store.write_audit(conn, now, LINK_AUTHOR, "chat_handover_order", {"handover": handover_id, "chat": chat_row, "order": order_id,
                                                                              "point": point_id})
            conn.commit()
            bound.append(order_id)
        except point_payouts.PayoutError as err:                    # a closed period (#168/#181): the money of before stays, once
            conn.rollback()
            store.set_state(conn, mark, "refused: %s" % str(err)[:200])
            conn.commit()
        except Exception:
            conn.rollback()
            import logging
            logging.getLogger("tires_sync.orders").exception("the order of chat handover %s could not be bound", handover_id)
    return bound


def handed_orders(conn, point_id: Optional[int] = None) -> Dict[int, dict]:
    """{order: {"handover", "chat", "point_id", "point", "at"}} of the orders bound to a handover of a chat (link_orders) whose point is still
    the one that handed the client over; of one point with `point_id`."""
    sql = ("SELECT CAST(s.value AS INTEGER), h.id, h.chat_row, h.point_id, h.point_name, h.at FROM app_state s "
           "JOIN chat_handover h ON s.key = ? || h.id JOIN order_source_point p ON p.order_id = CAST(s.value AS INTEGER) AND p.point_id = h.point_id "
           "WHERE s.key LIKE ? AND s.value GLOB '[0-9]*'")
    args: list = [LINK_MARK, LINK_MARK + "%"]
    if point_id is not None:
        sql, args = sql + " AND h.point_id = ?", args + [int(point_id)]
    return {r[0]: {"handover": r[1], "chat": r[2], "point_id": r[3], "point": r[4], "at": r[5]} for r in conn.execute(sql, args)}


def marks(conn) -> Dict[str, Dict]:
    """The marks «Передан точкой «X»» / «Передан вами» (the owner 2026-12-05) of the chats, the calls and the orders a point handed a client
    over from, for good (a history): {"chat": {chat_row: m}, "call": {call id: m}, "order": {order: m}}, m = {"point_id", "point", "open":
    not taken yet}. Chats: «Передать клиента» (the latest handover of the chat) and the chat of a «Передать под заказ»; calls and orders:
    order_handoff (its source, «взяли в работу» = taken or the stage is past «Передано с точки») and the orders of link_orders."""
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
    for handover_id, chat_row, point_id, name, taken in conn.execute(
            "SELECT id, chat_row, point_id, point_name, taken_at FROM chat_handover WHERE point_id IS NOT NULL ORDER BY id"):
        found["chat"][chat_row] = {"point_id": point_id, "point": name, "open": taken is None}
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
