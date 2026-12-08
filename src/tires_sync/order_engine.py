"""The automation engine of the Orders section: a rule fires on entering a stage or hanging in it and makes a task.

Nothing goes out of the panel by itself: a message is prepared as text, and only a person's press sends it to the client (send_task), to the
manager of the point in VK (send_point_task) or ticks it off. The one exception is order_placed (the owner 2026-10-23).
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from . import chats, order_points as points, order_rules as rules, order_templates as templates, orders, store, vk_send
from .orders import OrderError

MAX_CHAIN = 3
TASK_FIELDS = "id, order_id, rule_id, entered_at, kind, arg, stage_id, status, title, body, result, created_at, done_at"
STATUS_NAMES = {"pending": "ждёт", "running": "выполняется", "done": "выполнено", "skipped": "пропущено", "error": "ошибка"}


def _task(row) -> dict:
    return dict(zip([f.strip() for f in TASK_FIELDS.split(",")], row))


def list_tasks(conn, card_id, statuses=None) -> List[dict]:
    out = [_task(r) for r in conn.execute("SELECT %s FROM order_task WHERE order_id = ? ORDER BY id" % TASK_FIELDS, (card_id,))]
    return [t for t in out if statuses is None or t["status"] in statuses]


def get_task(conn, task_id) -> dict:
    row = conn.execute("SELECT %s FROM order_task WHERE id = ?" % TASK_FIELDS, (task_id,)).fetchone()
    if row is None:
        raise OrderError("Такой задачи нет.")
    return _task(row)


def waiting_counts(conn) -> Dict[int, int]:
    """Cards with tasks that wait for a person (pending, or failed and not yet looked at)."""
    return {r[0]: r[1] for r in conn.execute("SELECT order_id, COUNT(*) FROM order_task WHERE status IN ('pending', 'error') GROUP BY order_id")}


def _describe(conn, rule: dict) -> str:
    stage_name = ""
    if rule["action"] == "move":
        stage_name = orders.get_stage(conn, int(rule["arg"]))["name"]
    return {"remind": rule["arg"], "tag_add": "Добавить тег «%s»" % rule["arg"], "tag_remove": "Убрать тег «%s»" % rule["arg"],
            "move": "Перенести в «%s»" % stage_name, "record_sale": "Записать продажу"}.get(rule["action"], "")


def _make_task(conn, card: dict, rule: dict, now: str, chain: Tuple[int, ...]) -> bool:
    """One task per rule per stay in the stage; False when this stay already has it."""
    status, body, result = "pending", "", ""
    if rule["action"] == "message":
        template = templates.get_template(conn, rule["template_id"])
        text, missing = templates.render(conn, card, template["body"])
        title = template["name"]
        if missing:
            status, result = "error", "Не хватает: %s." % ", ".join(missing)
        else:
            body = text
        from . import message_texts
        if not message_texts.enabled_name(conn, template["name"]):
            status, result = "skipped", message_texts.OFF_RESULT     # ТЗ 108: switched off in «Шаблоны сообщений»: nothing goes
        elif conn.execute("SELECT 1 FROM order_task WHERE order_id = ? AND rule_id = ? AND kind = 'message' AND arg = ? AND status != 'skipped'",
                        (card["id"], PLACED_RULE, str(rule["template_id"]))).fetchone():
            status, result = "skipped", PLACED_SKIP              # the same text is the order's already, made after WebMIM: never a second one
        elif template["audience"] == "client" and rule["stage_id"] == (orders._placed_stage(conn) or {}).get("id") and conn.execute(
                "SELECT 1 FROM order_task WHERE order_id = ? AND kind = 'message' AND arg = ? AND status = 'done'",
                (card["id"], str(rule["template_id"]))).fetchone():
            status, result = "skipped", SENT_SKIP                # back in «Заказ оформлен»: the client heard «оформлен» already (a point
                                                                 # may be another one now: its message is prepared as before)
        elif template["audience"] == "client" and (card.get("intercity") or {}).get("on") and (
                template["name"] in PICKUP_TEMPLATES or (card.get("stage") or {}).get("code") == "done"):
            status, result = "skipped", INTERCITY_SKIP           # to another city (order_intercity): «оформлен» has its own text, no pickup;
                                                                 # the client's texts of «Выполнено» never (the owner 2026-11-02: the tyres are on the way)
        elif template["audience"] == "manager" and points.in_panel(card.get("point")):
            status, result = "skipped", PANEL_SKIP               # the point works in the panel: nothing to it in VK, nobody has to skip it by hand
    else:
        title = _describe(conn, rule)
    cur = conn.execute("INSERT OR IGNORE INTO order_task (order_id, rule_id, entered_at, kind, arg, stage_id, status, title, body, result, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (card["id"], rule["id"], card["entered_at"], rule["action"], str(rule["template_id"]) if rule["action"] == "message" else rule["arg"],
                        card["stage_id"], status, title, body, result, now))
    if cur.rowcount != 1:                                          # this stay already has the task (a second worker, a second tick)
        conn.commit()
        return False
    orders.add_event(conn, card["id"], now, "правило №%d" % rule["id"], "rule",
                     "%s: %s" % ("Задача создана" if status == "pending" else "Задача пропущена (%s)" % result if status == "skipped"
                                 else "Задача не подготовлена", title), level="red" if status == "error" else "grey")
    conn.commit()
    if status == "pending" and rule["mode"] == "auto" and rule["action"] not in ("message", "remind"):
        run_task(conn, cur.lastrowid, now, "правило №%d" % rule["id"], chain)
    return True


def _applies(rule: dict, card: dict) -> bool:
    return bool(rule["enabled"]) and (rule["point_id"] is None or rule["point_id"] == card["point_id"])


def fire_enter(conn, card_id, now: str, chain: Tuple[int, ...] = (), of_point: Optional[int] = None) -> int:
    """The rules of the stage the card has just entered. `chain` is the stages passed through by rules in this go. `of_point`: only the rules
    set up for that point (the card got the point after it entered the stage; the general rules ran then)."""
    card = orders.get_card(conn, card_id)
    chain = chain or (card["stage_id"],)
    made = 0
    for rule in rules.list_rules(conn, card["stage_id"]):
        if rule["trigger"] == "enter" and (of_point is None or rule["point_id"] == of_point) and _applies(rule, card):
            made += 1 if _make_task(conn, card, rule, now, chain) else 0
            card = orders.get_card(conn, card_id)                  # an auto rule may have changed it (tags, stage)
            if card["stage_id"] != chain[-1]:
                break                                              # moved on: the rules of the new stage were run by that move
    return made


def fire_stale(conn, now: str) -> int:
    """The `stale` rules: the card has been in the stage for at least `hours`. Run from the hourly timer."""
    when = datetime.fromisoformat(now)
    made = 0
    for rule in rules.list_rules(conn):
        if rule["trigger"] != "stale" or not rule["enabled"]:
            continue
        if orders.get_stage(conn, rule["stage_id"])["kind"] != "open":          # finished orders do not «hang»
            continue
        for (card_id,) in conn.execute("SELECT id FROM order_card WHERE stage_id = ?", (rule["stage_id"],)).fetchall():
            card = orders.get_card(conn, card_id)
            try:
                waited = (when - datetime.fromisoformat(card["entered_at"])).total_seconds()
            except ValueError:
                continue
            if waited >= rule["hours"] * 3600 and _applies(rule, card):
                try:
                    made += 1 if _make_task(conn, card, rule, now, (card["stage_id"],)) else 0
                except Exception:                                  # one broken card must not stop the tick for the others
                    conn.rollback()
                    logging.getLogger("tires_sync.orders").exception("stale rule %s failed for card %s", rule["id"], card_id)
    return made


PLACED_RULE = -2                                                   # the «rule» number of the messages after «Оформить в WebMIM» (order_placed)
ARRIVED_RULE = -3                                                  # «можно забирать» that did not go by itself (order_manager._tell_arrived)
REVIEW_RULE = -7                                                   # «Клиенту: просьба оставить отзыв» as a task (review_ask; −5, −6 order_wait)
PLACED_SKIP = "подготовлено после оформления в WebMIM"
SENT_SKIP = "это сообщение по заказу уже отправлено"
INTERCITY_SKIP = "заказ в другой город: у него свои сообщения клиенту"
PICKUP_TEMPLATES = ("Клиенту: заказ оформлен", templates.ARRIVED_SAMPLE[0], templates.RESERVE_SAMPLE[0])     # order_placed.CLIENT_TEMPLATE …
PANEL_SKIP = "точка работает в панели: в ВК ей не пишем, заказ виден на её «Рабочем месте»"
RUNNING_TIMEOUT = 600                                              # seconds; a task «running» longer than this was cut off (a killed worker)


def message_body(conn, task: dict, card: dict) -> Optional[str]:
    """The template text a message task is built from: its template's (the id in `arg`); «можно забирать» with the sample's text or the one
    without the number (no template id kept, or it is gone) — the text it is made from now (order_manager). None: there is none."""
    if str(task["arg"]).isdigit():
        try:
            return templates.get_template(conn, int(task["arg"]))["body"]
        except OrderError:
            pass
    if task["rule_id"] == ARRIVED_RULE:
        from . import order_manager as mgr
        return mgr._oth_arrived_body(conn, card) or mgr._arrived_body(conn)
    if task["rule_id"] == REVIEW_RULE:                             # the text of «Шаблоны сообщений» as it is now
        from . import message_texts
        return message_texts.body(conn, message_texts.REVIEW_ASK)
    return None


def draft(conn, task: dict, now: str) -> str:
    """The text of a message that lacks values, «[name]» in place of each: shown to read, never to send (the owner 2026-11-04: a client got
    the marks); '' when it has no template text. Never raises."""
    try:
        card = orders.get_card(conn, task["order_id"])
        body = message_body(conn, task, card)
        return templates.render(conn, card, body, now, mark=True)[0] if body else ""
    except Exception:                                              # it only reads: no rollback of what the page wrote before it
        logging.getLogger("tires_sync.orders").exception("the draft of message task %s", task["id"])
        return ""


def refresh_tasks(conn, card_id, now: str) -> None:
    """Bring the waiting tasks of a card up to date: a message is built from the card as it is now (a lacking value filled in later makes
    an error task usable again, a value taken away makes it an error), and a task stuck in «running» after a killed worker comes back."""
    when = datetime.fromisoformat(now)
    card = None
    for task in list_tasks(conn, card_id, ("pending", "error", "running")):
        if task["status"] == "running":
            limit = chats.STALE_SENDING if task["kind"] == "message" else RUNNING_TIMEOUT       # a message: the same bound as its send mark
            try:
                stuck = (when - datetime.fromisoformat(task["done_at"])).total_seconds() > limit
            except (TypeError, ValueError):
                stuck = True
            if stuck:
                conn.execute("UPDATE order_task SET status = 'pending' WHERE id = ? AND status = 'running'", (task["id"],))
            continue
        if task["kind"] != "message":
            continue
        card = card or orders.get_card(conn, card_id)
        try:
            body = message_body(conn, task, card)
        except Exception:                                          # the card still opens; the task stays as it was (it only reads,
                                                                   # no rollback: the rest of this refresh is kept)
            logging.getLogger("tires_sync.orders").exception("the text of message task %s of card %s", task["id"], card_id)
            continue
        if body is None:
            continue
        text, missing = templates.render(conn, card, body, now)
        status, body, result = ("error", "", "Не хватает: %s." % ", ".join(missing)) if missing else ("pending", text, "")
        if (status, body, result) != (task["status"], task["body"], task["result"]):
            conn.execute("UPDATE order_task SET status = ?, body = ?, result = ? WHERE id = ? AND status IN ('pending', 'error')", (status, body, result, task["id"]))
    conn.commit()


def _finish(conn, task: dict, status: str, result: str, now: str, author: str, text: str = "") -> None:
    cur = conn.execute("UPDATE order_task SET status = ?, result = ?, done_at = ? WHERE id = ? AND status IN ('pending', 'running', 'error')",
                       (status, result, now, task["id"]))
    if cur.rowcount != 1:                                          # somebody finished it first: no second line in the feed
        conn.commit()
        return
    orders.add_event(conn, task["order_id"], now, author, "rule", "%s: %s%s%s" % (task["title"], STATUS_NAMES[status], " (%s)" % result if result else "",
                                                                       ":\n" + text if text else ""),   # a sent message: its text is in the journal
                     level="red" if status == "error" else "grey")            # by the status: the client's words never colour the record
    if status == "done":
        resolve_done(conn, task, now, author)
    conn.commit()


def resolve_done(conn, task: dict, now: str, author: str) -> None:
    """The task is done: its earlier red records «не подготовлена / не отправлено …» close by themselves (order_alerts.resolve_message_done).
    Never raises: a send that went is never undone by its alerts."""
    from . import order_alerts
    try:
        order_alerts.resolve_message_done(conn, task, _whom(conn, task), now, author)
    except Exception:                                              # noqa: BLE001
        logging.getLogger("tires_sync.orders").exception("the alerts of done task %s", task.get("id"))


def _whom(conn, task: dict) -> str:
    """To whom the message task speaks in its records «Сообщение <whom> … не отправлено»: «клиенту», «точке» or ''."""
    return {"client": "клиенту", "manager": "точке"}.get(audience(conn, task), "")


RESOLVE_DONE_AUTHOR = "сверка выполненных задач"
RESOLVE_DONE_AUDIT = "alerts_resolve_done"


def _not_later(at, done_at) -> bool:
    """The record was made not later than the task was done. Both are written by the order's own clock (Moscow time: the panel's local_iso,
    the commands' moscow_now); a stamp that does not read is never taken for an old one."""
    try:
        return datetime.fromisoformat(str(at)) <= datetime.fromisoformat(str(done_at))
    except (TypeError, ValueError):
        return False


def resolve_done_backlog(conn, now: str, author: str = RESOLVE_DONE_AUTHOR, apply: bool = False) -> List[dict]:
    """Tasks done before resolve_done was there (the owner 2026-11-08, orders 539/540/542) left their red records open: the same check of
    order_alerts.resolve_message_done for every done task, but only for the records made not later than the task was done (review
    2026-11-08: the order went back to the stage, the task of the same rule for the new stay failed: its record is alive). The records it
    would close (each once), newest order last; closed only with apply, and the run is put in the journal (RESOLVE_DONE_AUDIT).
    A skipped or cancelled task is no fix: only status 'done' counts."""
    from . import order_alerts
    found: Dict[int, dict] = {}
    for row in conn.execute("SELECT %s FROM order_task WHERE status = 'done' ORDER BY order_id, id" % TASK_FIELDS).fetchall():
        task = _task(row)
        whom = _whom(conn, task)
        for event in order_alerts.message_done_open(conn, task, whom):
            if _not_later(event["at"], task["done_at"]):
                found.setdefault(event["id"], event)
    if apply:
        for event_id in found:
            order_alerts.resolve(conn, event_id, now, author)
        store.write_audit(conn, now, author, RESOLVE_DONE_AUDIT, {"closed": len(found), "orders": sorted({e["order_id"] for e in found.values()})})
    return list(found.values())


def run_task(conn, task_id, now: str, author: str, chain: Tuple[int, ...] = ()) -> str:
    """Do what the task says (or tick it off for a message and a reminder). Returns the status it ends in."""
    task = get_task(conn, task_id)
    if task["kind"] == "message" and task["status"] in ("pending", "error"):
        refresh_tasks(conn, task["order_id"], now)                 # the text goes out as the card is now
        task = get_task(conn, task_id)
        if task["status"] == "error":
            raise OrderError(task["result"])
    if task["status"] != "pending":
        raise OrderError("Эта задача уже обработана.")
    claim = conn.execute("UPDATE order_task SET status = 'running', done_at = ? WHERE id = ? AND status = 'pending'", (now, task_id))
    conn.commit()
    if claim.rowcount != 1:                                        # a double press or a second worker got there first
        raise OrderError("Эта задача уже выполняется или выполнена.")
    try:
        return _do_task(conn, task, now, author, chain)
    except BaseException:
        conn.rollback()
        conn.execute("UPDATE order_task SET status = 'pending' WHERE id = ? AND status = 'running'", (task_id,))
        conn.commit()
        raise


def _do_task(conn, task: dict, now: str, author: str, chain: Tuple[int, ...]) -> str:
    card = orders.get_card(conn, task["order_id"])
    action, arg = task["kind"], task["arg"]
    if action in ("message", "remind"):
        _finish(conn, task, "done", "отправлено вручную" if action == "message" else "", now, author)
        return "done"
    if action in ("move", "record_sale") and (card["entered_at"] != task["entered_at"] or card["stage_id"] != task["stage_id"]):
        _finish(conn, task, "skipped", "заказ уже ушёл с этого этапа", now, author)
        return "skipped"
    try:
        if action in ("tag_add", "tag_remove"):
            if not arg:
                raise OrderError("В задаче нет тега.")
            tags = [t for t in card["tags"] if t != arg]
            if action == "tag_add":
                tags = card["tags"] + [arg] if arg not in card["tags"] else card["tags"]
            orders.update_card(conn, card["id"], {"tags": ",".join(tags)}, now, author)
        elif action == "move":
            if not arg.isdigit():
                raise OrderError("В задаче нет этапа назначения.")
            target = int(arg)
            chain = chain or (card["stage_id"],)
            if target in chain or len(chain) >= MAX_CHAIN:
                raise OrderError("Петля правил: заказ уже был на этом этапе или правил в цепочке слишком много.")
            if not orders.move_card(conn, card["id"], target, now, author, None, chain=chain + (target,)):
                raise OrderError("Заказ уже на этом этапе или его перенесли раньше.")
        elif action == "record_sale":
            if card["sale_ids"]:                                       # written already (order_autosale, the button): never twice
                _finish(conn, task, "skipped", "продажа уже записана", now, author)
                return "skipped"
            orders.record_sales(conn, card["id"], now[:10], now, author, now[:10])
        else:
            raise OrderError("Неизвестное действие.")
    except OrderError as err:
        conn.rollback()
        _finish(conn, task, "error", str(err), now, author)
        return "error"
    _finish(conn, task, "done", "", now, author)
    return "done"


SENT_TO_CLIENT = "отправлено клиенту"


def audience(conn, task: dict) -> str:
    """Who a message task is for: the audience of its template («client», «manager»); empty for another task or a template gone.
    «Можно забирать» that waited (ARRIVED_RULE) is the client's always, with the owner's template or with the sample."""
    if task["kind"] == "message" and task.get("rule_id") in (ARRIVED_RULE, REVIEW_RULE):
        return "client"
    if task["kind"] != "message" or not str(task["arg"]).isdigit():
        return ""
    try:
        return templates.get_template(conn, int(task["arg"]))["audience"]
    except OrderError:
        return ""


def _no_marks(text: str) -> None:
    """A text with a mark of a draft left in it is never sent, whoever pressed what."""
    left = templates.unfilled(text)
    if left:
        raise OrderError("Текст не отправлен: в нём остались незаполненные поля %s. Заполните их." % ", ".join(left))


NO_CHAT_WHY = "У заказа нет чата Авито: отправьте текст вручную и отметьте «Отправлено вручную»."
NO_SEND_WHY = "У аккаунта чата выключена отправка ответов (Подключения → Авито → аккаунт)."
FIELD_MISSING = "В поле «Чат Авито» ссылка, которой нет в чатах панели — проверьте ссылку или аккаунт."
FIELD_UNLINKED = "Чат %s из поля «Чат Авито» отвязан от заказов: привяжите его в окне заказа кнопкой «Привязать» и повторите."
FIELD_BUSY = "Чат %s из поля «Чат Авито» сейчас оформляется в заказ: повторите через минуту."
FIELD_BOUND = "Чат %s привязан по полю «Чат Авито»"
FIELD_OTHER = "Чат %s из поля «Чат Авито» — чат заказа №%d другого клиента (телефон или имя не совпадают): проверьте ссылку."


def _chats(conn, where: str, arg) -> List[dict]:
    return [{"id": r[0], "account_id": r[1], "may": bool(r[2] and r[3]), "order": r[4] if r[4] and r[4] > 0 else None, "unlinked": bool(r[5]),
             "busy": r[4] == -1} for r in conn.execute(
        "SELECT c.id, c.account_id, a.chats_enabled, a.chats_send, c.order_id, c.unlinked FROM avito_chat c LEFT JOIN account a ON a.id = c.account_id "
        "WHERE " + where + " ORDER BY c.last_at DESC, c.id DESC", (arg,))]


def field_chat(conn, order_id) -> Tuple[Optional[dict], str]:
    """The chat of the panel the order's field «Чат Авито» names (the owner 2026-12-08: a link typed in the field is where its messages go
    when no chat is bound), with "field": True and "order": the order it is bound to (None: free); or why there is none. A chat the owner
    unlinked is not taken (avito_chat.unlinked: never bound by itself), nor one a deal is being made of right now."""
    from . import chat_deals as deals
    row = conn.execute("SELECT avito_chat FROM order_card WHERE id = ?", (int(order_id),)).fetchone()
    field = str(row[0] if row else "").strip()
    if not field:
        return None, NO_CHAT_WHY
    chat_row = deals.chat_of_field(conn, field)
    if chat_row is None:                                           # an ad's page or a word is no chat; a chat's page the panel has not is
        return None, FIELD_MISSING if orders.CHAT_REF.match(field) or deals.AVITO_CHAT_PAGE.match(field) else NO_CHAT_WHY
    chat = _chats(conn, "c.id = ?", chat_row)[0]
    if chat["busy"]:
        return None, FIELD_BUSY % deals.ref(chat_row)
    if chat["unlinked"] and chat["order"] is None:
        return None, FIELD_UNLINKED % deals.ref(chat_row)
    if chat["order"] is not None and chat["order"] != int(order_id):    # a chat of another order: only that order's client is this one
        from . import order_chain
        other = conn.execute("SELECT client_phone, client_name FROM order_card WHERE id = ?", (chat["order"],)).fetchone()
        mine = conn.execute("SELECT client_phone, client_name FROM order_card WHERE id = ?", (int(order_id),)).fetchone()
        from . import clients
        one_phone = bool(clients.normalize(mine[0])) != bool(clients.normalize(other[0])) if other and mine else True
        if one_phone or not order_chain._same_client(tuple(mine), tuple(other)):    # a phone on one side only: never by the name
            return None, FIELD_OTHER % (deals.ref(chat_row), chat["order"])
    return dict(chat, field=True), ""


def client_chats(conn, order_id) -> Tuple[List[dict], str]:
    """The chats a message to the client of the order may go to, newest first: the chats bound to it (an added order without one: the
    chat of the order it was added to, order_chain.chat_order); with none, the chat its field «Чат Авито» names (field_chat). Or why none."""
    from . import order_chain
    chats_ = _chats(conn, "c.order_id = ?", order_chain.chat_order(conn, order_id))
    if chats_:
        return chats_, ""
    chat, why = field_chat(conn, order_id)
    return ([chat] if chat else []), why


def send_target(conn, task: dict, prefer=None) -> Tuple[Optional[dict], str]:
    """The Avito chat a message to the client goes to (the preferred chat when it is the order's and may write, else the newest that may),
    and why it cannot go when there is none. Messages to the manager never go to a chat of the client. An order added to a client's order
    without a chat of its own writes to that order's chat (order_chain.chat_order, #83 stage 2); an order with no chat bound, to the chat
    its field «Чат Авито» names (field_chat, the owner 2026-12-08)."""
    if audience(conn, task) != "client":
        return None, "Это сообщение не клиенту: в чат Авито оно не отправляется."
    chats_, why = client_chats(conn, task["order_id"])
    if not chats_:
        return None, why
    may = [c for c in chats_ if c["may"]]
    if not may:
        return None, NO_SEND_WHY
    return next((c for c in may if c["id"] == prefer), may[0]), ""


def take_field_chat(conn, order_id, chat: dict, now: str, author: str) -> None:
    """Before a send to the chat of the field «Чат Авито» (field_chat): a free one is bound to the order the way a person binds it
    (chat_deals.bind_chat, «Чат … привязан по полю «Чат Авито»»); a chat of another order stays that order's. OrderError when it was taken
    meanwhile (nothing goes: the person looks again)."""
    if not chat or not chat.get("field") or chat.get("order") is not None:
        return
    from . import chat_deals as deals
    result = deals.bind_chat(conn, int(order_id), chat["id"], "field", now, author)
    if result["state"] == "linked":
        orders.add_event(conn, int(order_id), now, author, "chat", FIELD_BOUND % deals.ref(chat["id"]))
        conn.commit()
    elif result["state"] != "same":
        raise OrderError("Чат %s из поля «Чат Авито» только что занят другим заказом: обновите страницу." % deals.ref(chat["id"]))


def note_field_send(conn, order_id, chat: dict, title: str, now: str, author: str) -> None:
    """A message went to the chat of another order named by the field «Чат Авито»: the journal says which (not saved)."""
    if chat and chat.get("field") and chat.get("order") is not None and chat["order"] != int(order_id):
        from . import chat_deals as deals
        orders.add_event(conn, int(order_id), now, author, "chat", "Сообщение %sотправлено в чат %s заказа №%d (из поля «Чат Авито»)"
                         % ("«%s» " % title if title else "", deals.ref(chat["id"]), chat["order"]))


IN_PANEL = "Точка «%s» работает в панели: в ВК ей не пишем, заказ виден на её «Рабочем месте». Это сообщение можно пропустить."


def point_target(conn, task: dict) -> Tuple[Optional[dict], str]:
    """The point a message to the manager goes to in VK (the order's point with a bound VK, not working in the panel), and why it cannot go
    when there is none.
    Messages to the client never go to a point."""
    if audience(conn, task) != "manager":
        return None, "Это сообщение не менеджеру точки: в ВК оно не отправляется."
    point = orders.get_card(conn, task["order_id"]).get("point")
    if not point:
        return None, "У заказа нет точки: выберите точку в окне заказа или отправьте текст сами и отметьте «Отправлено вручную»."
    if points.in_panel(point):                                     # the owner 2026-10-23: the bot writes nothing to a point in the panel
        return None, IN_PANEL % point["name"]
    if not str(point.get("vk_peer_id") or "").strip():
        return None, "У точки «%s» не привязан ВК (Подключения → Точки): отправьте текст сами и отметьте «Отправлено вручную»." % point["name"]
    return point, ""


def vk_random_id(task: dict) -> int:
    """The random_id of VK for a task: the same for every press of it, so VK does not deliver a repeat (after a cut-off answer) twice."""
    seed = "task-%d-%s" % (task["id"], "".join(ch for ch in str(task["created_at"]) if ch.isdigit()))
    return int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16) % (2 ** 31 - 2) + 1


SENT_TO_POINT = "отправлено точке в ВК"
NO_VK_KEY = "ВК не настроен: нет ключа сообщества (Подключения → ВК). Отправьте текст сами и отметьте «Отправлено вручную»."


def _refuse_off(conn, task: dict) -> None:
    """ТЗ 108: a message switched off in «Шаблоны сообщений» goes to nobody, a person's press included (OrderError)."""
    from . import message_texts
    off = (not message_texts.enabled(conn, message_texts.REVIEW_ASK) if task["rule_id"] == REVIEW_RULE
           else not message_texts.enabled_name(conn, task["title"]))
    if off:
        raise OrderError("Сообщение «%s» выключено в «Настройка → Шаблоны сообщений»: не отправляется." % task["title"])


def send_point_task(conn, task_id, text: str, send, now: str, author: str, point_id=None, bot: bool = False) -> str:
    """Send a message task to the manager of the order's point in VK by a person's press (or order_placed): `send(peer_id, text, random_id=)`
    is vk_send.sender_for, None without the key of the community. The task is taken first (a double press finds it taken); a failed send
    leaves the task waiting, and a repeat carries the same random_id. `point_id`: the point the window named. `bot`: sent by itself
    (order_placed), so signed «(бот) » (the owner 2026-10-24); a person's press is not. Returns the point's name."""
    task = get_task(conn, task_id)
    if task["kind"] != "message":
        raise OrderError("Это не сообщение.")
    _refuse_off(conn, task)
    if task["status"] in ("pending", "error", "running"):
        refresh_tasks(conn, task["order_id"], now)
        task = get_task(conn, task_id)
        if task["status"] == "error":
            raise OrderError(task["result"])
    if task["status"] != "pending":
        raise OrderError("Эта задача уже выполняется или выполнена.")
    _no_marks(text)
    point, why = point_target(conn, task)
    if point is None:
        raise OrderError(why)
    if point_id is not None and point["id"] != point_id:          # the window named another point: never send where the person did not see
        raise OrderError("Точка заказа изменилась: обновите страницу.")
    if send is None:
        raise OrderError(NO_VK_KEY)
    if len(text.strip()) > vk_send.VK_LIMIT:                       # VK would cut it: never a shortened text marked as sent in full
        raise OrderError("Текст для ВК не больше %d знаков: сократите его в окне «Сообщения по заказу»." % vk_send.VK_LIMIT)
    claim = conn.execute("UPDATE order_task SET status = 'running', done_at = ? WHERE id = ? AND status = 'pending'", (now, task_id))
    conn.commit()
    if claim.rowcount != 1:
        raise OrderError("Эта задача уже выполняется или выполнена.")
    peer, body = str(point["vk_peer_id"]).strip(), text
    try:
        from .order_manager import signed
        body = signed(text) if bot else text
        message_id = send(peer, body, random_id=vk_random_id(task))
    except BaseException as err:
        conn.rollback()
        conn.execute("UPDATE order_task SET status = 'pending', done_at = NULL WHERE id = ? AND status = 'running'", (task_id,))
        conn.commit()
        if isinstance(err, vk_send.VkError) and str(err).startswith("ВК недоступен"):     # no answer: VK may have taken it
            raise vk_send.VkError("%s Неизвестно, ушло ли: повторите тем же нажатием, текст не меняйте (ВК не задвоит его)." % err) from None
        raise
    conn.execute("UPDATE order_task SET body = ? WHERE id = ? AND status = 'running'", (text, task_id))
    from . import vk_point_fix                                     # its number: corrected when the order's data change
    vk_point_fix.remember(conn, task["order_id"], peer, message_id, body.strip(), vk_point_fix.TASK, now,
                          template=lambda card: message_body(conn, task, card))     # rebuilt by it when the order changes
    _finish(conn, task, "done", "%s (точка «%s»)%s" % (SENT_TO_POINT, point["name"], "" if text.strip() == str(task["body"] or "").strip() else ", текст изменён"),
            now, author, text)
    return point["name"]


_SENT_TO_CLIENT_RECORD = re.compile(r"^(?P<title>.+?): выполнено \(%s[^\n]*\):\n" % SENT_TO_CLIENT)
_PLACED_RECORD = re.compile(r"^(?P<head>Сообщение клиенту после оформления в WebMIM \(«[^\n]*»\)):?\n")
_CHAT_REPLY_RECORD = "Отправлен ответ клиенту: "
_CLIENT_WROTE_RECORD = "Клиент написал: "                         # chats: the client's last words («после закрытия» quotes none)


def for_point(event: dict) -> dict:
    """A record of the journal of an order NOT from the point's own Avito account as its manager sees it: a message to the client and the
    client's words are named, their text is not (the client's correspondence, «Права точек», the owner 2026-10-22). The message to the point
    itself keeps its text. The point's own orders and the owner: every record whole."""
    text = str(event.get("text") or "")
    ours = event.get("kind") == "rule"                             # the panel's own records only: a person's note is never cut
    sent = ours and _SENT_TO_CLIENT_RECORD.match(text)
    placed = ours and _PLACED_RECORD.match(text)
    if sent:
        text = "Клиенту отправлено сообщение «%s»" % sent.group("title")
    elif placed:                                                   # the hook's record of a message to the client (with its text before 2026-10-23)
        text = placed.group("head")
    elif event.get("kind") == "chat" and text.startswith(_CHAT_REPLY_RECORD):       # chats.send_reply: the reply's first words
        text = _CHAT_REPLY_RECORD.rstrip(": ")
    elif event.get("kind") == "chat" and text.startswith(_CLIENT_WROTE_RECORD):
        text = "Клиент написал сообщение"
    else:
        return event
    return dict(event, text=text)


def new_messages(conn, card_id, moved_at: str) -> List[dict]:
    """The waiting messages (to anybody) that the move made at `moved_at` has just created: the window «Сообщения по заказу» opens for them."""
    return [t for t in list_tasks(conn, card_id, ("pending",)) if t["kind"] == "message" and t["created_at"] == moved_at]


def send_task(conn, task_id, text: str, deliver, now: str, author: str, prefer=None) -> str:
    """Send a message task to the client by a person's press: `deliver(chat_row, text, token)` sends it (chats.send_reply). The task is taken
    first (a double press finds it taken) and the send mark is the task's own, so the same task is never sent twice; a failed send leaves
    the task waiting. Returns the chat row it went to."""
    task = get_task(conn, task_id)
    if task["kind"] != "message":
        raise OrderError("Это не сообщение.")
    _refuse_off(conn, task)
    if task["status"] in ("pending", "error", "running"):               # running: one cut off by a killed panel comes back after a while
        refresh_tasks(conn, task["order_id"], now)
        task = get_task(conn, task_id)
        if task["status"] == "error":
            raise OrderError(task["result"])
    if task["status"] != "pending":
        raise OrderError("Эта задача уже выполняется или выполнена.")
    _no_marks(text)
    chat, why = send_target(conn, task, prefer)
    if chat is None:
        raise OrderError(why)
    if prefer is not None and chat["id"] != prefer:                # the window named another chat: never send where the person did not see
        raise OrderError("Чат Ч-%d больше не может принять это сообщение: обновите страницу." % prefer)
    take_field_chat(conn, task["order_id"], chat, now, author)    # a free chat of the field: bound first, as a person binds it
    claim = conn.execute("UPDATE order_task SET status = 'running', done_at = ? WHERE id = ? AND status = 'pending'", (now, task_id))
    conn.commit()
    if claim.rowcount != 1:
        raise OrderError("Эта задача уже выполняется или выполнена.")
    token = task_token(task)
    earlier = conn.execute("SELECT 1 FROM chat_send_log WHERE token = ? AND status = 'sent'", (token,)).fetchone()
    try:
        deliver(chat["id"], text, token)                           # an earlier press that went out is not sent again (the mark says «sent»)
    except BaseException:
        conn.rollback()
        conn.execute("UPDATE order_task SET status = 'pending', done_at = NULL WHERE id = ? AND status = 'running'", (task_id,))
        conn.commit()
        raise
    if earlier:                                                    # its record was lost: the text in the chat is the one of that press, not this one
        _finish(conn, task, "done", SENT_TO_CLIENT + " раньше (текст — в чате)", now, author)
        return chat["id"]
    conn.execute("UPDATE order_task SET body = ? WHERE id = ? AND status = 'running'", (text, task_id))
    note_field_send(conn, task["order_id"], chat, task["title"], now, author)
    _finish(conn, task, "done", SENT_TO_CLIENT + ("" if text.strip() == str(task["body"] or "").strip() else ", текст изменён"), now, author, text)
    if token.startswith("arrived-"):                               # «…Отправьте вручную.» of «Входящие» about it: answered, nobody writes it twice
        try:
            chats._inbox_done(conn, token, now, "отправлено из «Сообщений по заказу»")
        except Exception:
            conn.rollback()
    return chat["id"]


def task_token(task: dict) -> str:
    """The send mark of a message task: «task-<id>-<digits of created_at>»; «можно забирать» that waited (ARRIVED_RULE) keeps the mark of its
    arrival («arrived-…», order_manager): one mark for the message sent by itself, by a press or after a chat is bound — never two sends."""
    if task.get("rule_id") == ARRIVED_RULE and str(task.get("entered_at") or "").startswith("arrived-"):
        return task["entered_at"]
    return "task-%d-%s" % (task["id"], "".join(ch for ch in task["created_at"] if ch.isdigit()))


def task_of_token(conn, token) -> Optional[dict]:
    """The message task whose send mark `token` is (task_token), or None: another mark, or the task is gone."""
    arrived = re.fullmatch(r"arrived-(\d+)-\d*", str(token or ""))
    if arrived:                                                    # the order is in the mark: the UNIQUE index (order, rule, entered_at) finds it
        row = conn.execute("SELECT %s FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ?" % TASK_FIELDS,
                           (int(arrived.group(1)), ARRIVED_RULE, str(token))).fetchone()
        return _task(row) if row else None
    found = re.fullmatch(r"task-(\d+)-(\d*)", str(token or ""))
    if not found:
        return None
    row = conn.execute("SELECT %s FROM order_task WHERE id = ?" % TASK_FIELDS, (int(found.group(1)),)).fetchone()
    if row is None:
        return None
    task = _task(row)
    return task if "".join(ch for ch in str(task["created_at"]) if ch.isdigit()) == found.group(2) else None


def close_after_send(conn, token, text: str, now: str, how: str) -> bool:
    """The minute's sync delivered the message of a task (sent again after a 402, sent again once after it was not found) or found it in the
    chat (chats.settle_sends): the task is done, as after a person's press, and not left «ждёт». False when there is no such task waiting."""
    task = task_of_token(conn, token)
    if task is None or task["kind"] != "message" or task["status"] not in ("pending", "running", "error"):
        return False
    if text and text.strip() != str(task["body"] or "").strip():
        conn.execute("UPDATE order_task SET body = ? WHERE id = ? AND status IN ('pending', 'running', 'error')", (text, task["id"]))
    _finish(conn, task, "done", "%s системой (%s)" % (SENT_TO_CLIENT, how), now, chats.SYSTEM, text)
    return True


def sent_by_hand(conn, task_id, now: str, author: str) -> None:
    """«Отправлено вручную» of a message: a person wrote it themselves — also while it lacks a value; never sent by
    the panel after it. Its «Не дошло клиенту» (order_unsent) is closed and the lines of «Входящие» about its send mark are answered (as
    unsent.sent_by_hand): nobody writes it to the client a second time."""
    task = get_task(conn, task_id)
    if task["kind"] != "message":
        raise OrderError("Это не сообщение.")
    if task["status"] not in ("pending", "error"):
        raise OrderError("Это сообщение уже отправляется или обработано.")
    cur = conn.execute("UPDATE order_task SET status = 'done', result = ?, done_at = ? WHERE id = ? AND status IN ('pending', 'error')",
                       ("отправлено вручную", now, task_id))
    if cur.rowcount != 1:                                          # a send or another press got there first
        conn.rollback()
        raise OrderError("Это сообщение уже отправляется или обработано.")
    token = task_token(task)
    conn.execute("UPDATE order_unsent SET closed_at = ?, closed_by = ? WHERE token = ? AND closed_at IS NULL", (now, author, token))
    orders.add_event(conn, task["order_id"], now, author, "rule", "%s: %s (отправлено вручную)" % (task["title"], STATUS_NAMES["done"]), level="grey")
    resolve_done(conn, task, now, author)
    conn.commit()
    chats._inbox_close(conn, token, now, "Итог: отправлено вручную из «Сообщений по заказу» (%s)." % author, alerts=True)


def skip_task(conn, task_id, now: str, author: str) -> None:
    task = get_task(conn, task_id)
    if task["status"] not in ("pending", "error"):
        raise OrderError("Эта задача уже обработана.")
    _finish(conn, task, "skipped", "", now, author)
