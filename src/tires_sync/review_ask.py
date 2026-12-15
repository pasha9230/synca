"""«Попросить отзыв» (the owner 2026-12-01): an order that came to «Выполнено» (a stage of the role «done» in any funnel, orders.ROLES) and has an Avito chat gets, N hours later (setting, 2 by
default) and inside the window of sending (10–20 Moscow by default), the text «Клиенту: просьба оставить отзыв» of «Шаблоны сообщений»
in that chat — once per chain of orders (order_chain), never twice to one chat.

Two levels of switches. The account (avito_reviews «Просить отзыв», off by default): an order whose chat is of an account that does not
ask is not looked at at all — neither a message nor a task. The global «Автозапрос отзывов» (AUTO_KEY, the owner's, off by default): off,
the manager gets a message task with the text (order_engine.REVIEW_RULE, «Отправить» of the card sends it), as the waitlist does.

Not sent (a line in the order's journal says why, the order is settled for good): the client left a review already (avito_reviews.reviewed);
an order of the same chain or the same chat was asked already. Not looked at: an order that entered «Выполнено» before «Просить отзыв» of
its account was turned on, or more than MAX_AGE ago (no sends over the archive). Waits (the next minute looks again): N hours not passed,
outside the window, the client wrote and waits for an answer (our message would wipe «Клиент написал»). A task of an order that left
«Выполнено» before the manager sent it is closed «пропущено». The send goes through order_manager.send_to_client (the send mark, the
account's «отправка ответов», the guards of chats.send_reply)."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from . import avito_reviews, message_texts, order_templates as templates, orders, store
from .order_engine import REVIEW_RULE

AUTO_KEY = "review_autosend"                          # app_state «1»: «Автозапрос отзывов» on (the owner's switch, off by default)
SETTINGS_KEY = "review_ask_settings"                  # app_state: {"hours": N, "start": H, "end": H}
DEFAULTS = {"hours": 2, "start": 10, "end": 20}
EARLIEST, LATEST = 8, 22                              # the window never reaches the night (the review 2026-12-02)
MAX_AGE = timedelta(days=3)                           # an order in «Выполнено» longer than this is not asked (no sends over the archive)
MAX_SENDS = 20                                        # messages per run: the rest go at the next one
AUTHOR = "отзывы"
TITLE = "Попросите клиента оставить отзыв"
SENT = "Просьба об отзыве отправлена: "
AUDIT_AUTO = "review_autosend"
AUDIT_SETTINGS = "review_ask_settings"
log = logging.getLogger("tires_sync.review_ask")


def auto_on(conn) -> bool:
    return store.get_state(conn, AUTO_KEY) == "1"


def set_auto(conn, on: bool, now: str, author: str) -> bool:
    """The owner's switch «Автозапрос отзывов»; audited. True if it changed."""
    if auto_on(conn) == bool(on):
        return False
    if on:
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, '1')", (AUTO_KEY,))
    else:
        conn.execute("DELETE FROM app_state WHERE key = ?", (AUTO_KEY,))
    store.write_audit(conn, now, author, AUDIT_AUTO, {"on": bool(on)})
    conn.commit()
    return True


def settings(conn) -> dict:
    try:
        got = json.loads(store.get_state(conn, SETTINGS_KEY) or "{}")
    except ValueError:
        got = {}
    clean = dict(DEFAULTS)
    if isinstance(got, dict):
        for key in DEFAULTS:
            if isinstance(got.get(key), int) and not isinstance(got.get(key), bool):
                clean[key] = got[key]
    if not (0 <= clean["hours"] <= 48 and EARLIEST <= clean["start"] < clean["end"] <= LATEST):
        clean = dict(DEFAULTS)
    return clean


def set_settings(conn, hours, start, end, now: str, author: str) -> None:
    try:
        hours, start, end = int(hours), int(start), int(end)
    except (TypeError, ValueError):
        raise avito_reviews.ReviewError("Часы — целые числа.") from None
    if not 0 <= hours <= 48:
        raise avito_reviews.ReviewError("Через сколько часов: от 0 до 48.")
    if not EARLIEST <= start < end <= LATEST:
        raise avito_reviews.ReviewError("Окно отправки: начало раньше конца, не раньше %d:00 и не позже %d:00 (ночью не пишем)." % (EARLIEST, LATEST))
    value = {"hours": hours, "start": start, "end": end}
    store.set_state(conn, SETTINGS_KEY, json.dumps(value))
    store.write_audit(conn, now, author, AUDIT_SETTINGS, value)
    conn.commit()


def _at(value) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value or "")[:19])
    except ValueError:
        return None


def _chain_ids(conn, order_id: int) -> List[int]:
    row = conn.execute("SELECT chain FROM order_chain WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        return [order_id]
    return [r[0] for r in conn.execute("SELECT order_id FROM order_chain WHERE chain = ?", (row[0],))] or [order_id]


def _settle(conn, order_id: int, chain_ids: List[int], chat: dict, status: str, why: str, token: str, now: str) -> None:
    conn.execute("INSERT OR IGNORE INTO review_ask (order_id, chain, chat_row, account_id, status, why, token, at) VALUES (?,?,?,?,?,?,?,?)",
                 (order_id, min(chain_ids), chat["id"], chat["account_id"], status, why, token, now))


def _chat(conn, chat_row: int) -> dict:
    row = conn.execute("SELECT id, account_id, item_id, peer_name FROM avito_chat WHERE id = ?", (chat_row,)).fetchone()
    return {"id": row[0], "account_id": row[1], "item_id": row[2], "peer_name": row[3]}


def _close_left(conn, now: str) -> int:
    """The waiting tasks of orders that left «Выполнено» (or entered it anew) are skipped: the request is no longer due."""
    closed = 0
    for task_id, order_id, entered in conn.execute(
            "SELECT t.id, t.order_id, t.entered_at FROM order_task t WHERE t.rule_id = ? AND t.status IN ('pending', 'error')", (REVIEW_RULE,)).fetchall():
        row = conn.execute("SELECT c.entered_at, s.role FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (order_id,)).fetchone()
        if row is not None and row[1] in LIST_ROLES and row[0] == entered:     # «Отправлен в ТК»: a press of a person (2026-12-15)
            continue
        conn.execute("UPDATE order_task SET status = 'skipped', result = ?, done_at = ? WHERE id = ?", ("заказ ушёл из «Выполнено»", now, task_id))
        if row is not None:
            orders.add_event(conn, order_id, now, AUTHOR, "rule", "Просьба об отзыве пропущена: заказ ушёл из «Выполнено»", level="yellow")
        conn.execute("UPDATE review_ask SET status = 'skipped', why = ? WHERE order_id = ? AND status = 'task'", ("заказ ушёл из «Выполнено»", order_id))
        closed += 1
    conn.commit()
    return closed


def _task(conn, card: dict, text: str, why: str, now: str) -> bool:
    made = conn.execute(
        "INSERT OR IGNORE INTO order_task (order_id, rule_id, entered_at, kind, arg, stage_id, status, title, body, result, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (card["id"], REVIEW_RULE, card["entered_at"], "message", "", card["stage_id"], "pending", TITLE, text,
                                         "", now)).rowcount
    if made:
        orders.add_event(conn, card["id"], now, AUTHOR, "rule", "Задача создана: %s (%s)" % (TITLE, why))
    return bool(made)


def tick(conn, now: str, deliver=None, max_sends: int = MAX_SENDS) -> Dict[str, int]:
    """One look (the minute's chats-sync). `now`: Moscow time. `deliver(chat_row, text, token)`: chats.send_reply by the chat's account; None
    when the keys cannot be read (then a due send waits). Returns the counts {"sent", "task", "skipped", "unknown", "failed", "closed", "queued"}
(«queued»: the requests a person put off to the window, sent now)."""
    from . import chats, order_manager
    made = {"sent": 0, "task": 0, "skipped": 0, "unknown": 0, "failed": 0, "closed": _close_left(conn, now)}
    if not message_texts.enabled(conn, message_texts.REVIEW_ASK):     # ТЗ 108: switched off: nothing goes, no task, the queue waits
        made["queued"] = 0
        return made
    made["queued"] = send_queued(conn, now, deliver, max_sends)    # the requests a person put off to the window (2026-12-03)
    asking = avito_reviews.ask_accounts(conn)
    when = _at(now)
    if not asking or when is None:
        return made
    rules = settings(conn)
    oldest = (when - MAX_AGE).isoformat(timespec="seconds")
    rows = conn.execute("SELECT c.id, c.entered_at FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.role = 'done' "
                        "AND c.entered_at >= ? AND c.id NOT IN (SELECT order_id FROM review_ask) ORDER BY c.entered_at, c.id", (oldest,)).fetchall()
    sends = 0
    for order_id, entered in rows:
        entered_at = _at(entered)
        if entered_at is None or when < entered_at + timedelta(hours=rules["hours"]):
            continue
        chat_row, _why = order_manager._client_chat(conn, order_id)
        if chat_row is None:                                       # no chat (or the account may not write): not this rule's
            continue
        chat = _chat(conn, chat_row)
        since = asking.get(chat["account_id"])
        if since is None or entered < since:                       # the account does not ask, or the order is older than its switch
            continue
        chain_ids = _chain_ids(conn, order_id)
        marks = ",".join("?" * len(chain_ids))
        asked = conn.execute("SELECT order_id FROM review_ask WHERE status IN ('sent', 'task', 'unknown', 'queued', 'sending') AND (order_id IN (%s) OR chat_row = ?) "
                             "LIMIT 1" % marks, chain_ids + [chat_row]).fetchone()
        if asked is not None:
            why = "отзыв уже просили по заказу №%d (та же цепочка или тот же чат)" % asked[0]
        elif avito_reviews.reviewed(conn, chain_ids, chat):
            why = "клиент уже оставил отзыв"
        else:
            why = ""
        if why:
            _settle(conn, order_id, chain_ids, chat, "skipped", why, "", now)
            orders.add_event(conn, order_id, now, AUTHOR, "rule", "Просьба об отзыве не отправлена: %s" % why)
            conn.commit()
            made["skipped"] += 1
            continue
        if not rules["start"] <= when.hour < rules["end"]:        # outside the window: the next look in the window sends it
            continue
        if chats._unread(conn, chat_row):                          # the client waits for an answer: our message would count as one
            continue
        card = orders.get_card(conn, order_id)
        body = message_texts.body(conn, message_texts.REVIEW_ASK)
        if not auto_on(conn):
            text, missing = templates.render(conn, card, body, now)
            if missing:
                text = templates.render(conn, card, body, now, mark=True)[0]
            _task(conn, card, text, "«Автозапрос отзывов» выключен", now)
            _settle(conn, order_id, chain_ids, chat, "task", "автозапрос выключен", "", now)
            conn.commit()
            made["task"] += 1
            continue
        if sends >= max_sends:
            continue
        sends += 1
        token = "review-%d-%s" % (order_id, re.sub(r"\D", "", entered or ""))
        status, why, copy = order_manager.send_to_client(conn, card, body, token, deliver, now)
        if status == "sent":
            text = templates.render(conn, card, body, now)[0]
            _settle(conn, order_id, chain_ids, chat, "sent", "", token, now)
            orders.add_event(conn, order_id, now, AUTHOR, "chat", SENT + text, level="green")
            made["sent"] += 1
        elif status == "unknown":
            _settle(conn, order_id, chain_ids, chat, "unknown", why, token, now)
            orders.add_event(conn, order_id, now, AUTHOR, "chat", "Просьба об отзыве: %s. Проверьте чат Авито заказа, повторно не отправляйте." % why,
                             level="red")
            made["unknown"] += 1
        else:
            if deliver is None:                                    # the keys cannot be read now: the next look tries again
                conn.commit()
                continue
            _task(conn, card, copy or templates.render(conn, card, body, now, mark=True)[0], "не отправилось само: %s" % why, now)
            _settle(conn, order_id, chain_ids, chat, "task", why, token, now)
            orders.add_event(conn, order_id, now, AUTHOR, "chat", "Просьба об отзыве не отправлена: %s" % why, level="red")
            made["failed"] += 1
        conn.commit()
    return made


# ---- «Попросить отзыв» by a person (the owner 2026-12-03): the lists «Не оставили» / «Запрошено» and the press «Попросить» --------------

ACTIVE = ("sent", "task", "unknown", "queued", "sending")          # a request of the chain or the chat that stands: never a second one
MAX_MANUAL = 50                                       # orders per press «Попросить выбранных»
LIST_ROLES = ("done", "shipped")                      # «Не оставили»: the closed orders — «Выполнено» and «Отправлен в ТК» (the owner 2026-12-15)
CALL_TITLE = "Попросить клиента оставить отзыв"       # the task «Позвонить» of an order without a chat (one open at a time, 2026-12-15)
CALL_NOTE = "Позвонить и попросить оставить отзыв (у заказа нет чата Авито)"
WAIT_DAYS = 7                                         # «Запрошено»: after 7 days without a review — «нет отзыва N дней»
HOW = {"auto": "авто", "manual": "вручную", "task": "задача менеджеру"}


def _eligible(conn, order_id: int, own: bool = False):
    """(chat, chain ids, why not): a person may ask the order now — closed («Выполнено» or «Отправлен в ТК», LIST_ROLES), with an Avito chat
    that may write, no request of its chain or chat stands, no review is tied to the chain. A press of a person does not look at the account's
    «Просить отзыв» (the owner 2026-12-15: that switch is the automatic's). `own`: its own queued row is not «asked»."""
    from . import order_manager
    row = conn.execute("SELECT s.role FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (int(order_id),)).fetchone()
    if row is None or row[0] not in LIST_ROLES:
        return None, [], "заказ не в «Выполнено» и не в «Отправлен в ТК»"
    chat_row, why = order_manager._client_chat(conn, order_id)
    if chat_row is None:
        return None, [], why
    chat = _chat(conn, chat_row)
    chain_ids = _chain_ids(conn, order_id)
    marks = ",".join("?" * len(chain_ids))
    asked = conn.execute("SELECT order_id FROM review_ask WHERE status IN (%s) AND (order_id IN (%s) OR chat_row = ?) %s LIMIT 1"
                         % (",".join("?" * len(ACTIVE)), marks, "AND NOT (order_id = ? AND status = 'queued')" if own else ""),
                         list(ACTIVE) + chain_ids + [chat_row] + ([int(order_id)] if own else [])).fetchone()
    if asked is not None:
        return chat, chain_ids, "отзыв уже просили по заказу №%d (та же цепочка или тот же чат)" % asked[0]
    if avito_reviews.reviewed(conn, chain_ids, chat):
        return chat, chain_ids, "клиент уже оставил отзыв"
    return chat, chain_ids, ""


def _accounts(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT id, name FROM account")}


def candidates(conn) -> List[dict]:
    """«Не оставили» (the owner 2026-12-15): every closed order of the base (LIST_ROLES, the whole period, whatever the switches) whose client
    left no review and was not asked: no review tied to its chain (Avito, Yandex Maps), none of its chat's ad by the client's name, no request
    of its chain standing (those are in «Запрошено»). Newest first. Each: the chat a request would go to (the same choice as the send,
    order_engine.client_chats) and whether a press may ask it now («can»), else why not («why»: no chat, the account may not write, the chat
    was asked by another order). A few queries for the whole base: the chats, chains, reviews and requests are read at once."""
    from . import order_chain, order_engine as engine
    chain_of = {r[0]: r[1] for r in conn.execute("SELECT order_id, chain FROM order_chain")}
    made_from = {r[0] for r in conn.execute("SELECT order_id FROM order_chain WHERE made_from > 0")}

    def key(order_id):
        return ("c", chain_of[order_id]) if order_id in chain_of else ("o", order_id)

    reviewed = {key(r[0]) for r in conn.execute("SELECT order_id FROM avito_review WHERE order_id IS NOT NULL UNION "
                                                 "SELECT order_id FROM yandex_review WHERE deleted = 0 AND order_id IS NOT NULL")}
    by_name = {(r[0], str(r[1]), avito_reviews._norm(r[2])) for r in conn.execute("SELECT account_id, item_id, sender_name FROM avito_review")}
    asked_keys, asked_chats = set(), {}
    for order_id, chat_row, at in conn.execute("SELECT order_id, chat_row, at FROM review_ask WHERE status IN (%s) ORDER BY at"
                                               % ",".join("?" * len(ACTIVE)), list(ACTIVE)):
        asked_keys.add(key(order_id))
        if chat_row:
            asked_chats[chat_row] = (order_id, at or "")
    bound = {}
    for order_id, row_id, account_id, enabled, send, item_id, peer in conn.execute(
            "SELECT c.order_id, c.id, c.account_id, a.chats_enabled, a.chats_send, c.item_id, c.peer_name FROM avito_chat c "
            "LEFT JOIN account a ON a.id = c.account_id WHERE c.order_id > 0 ORDER BY c.last_at DESC, c.id DESC"):
        bound.setdefault(order_id, []).append({"id": row_id, "account_id": account_id, "may": bool(enabled and send), "item_id": item_id,
                                               "peer_name": peer})
    names = _accounts(conn)
    calls = open_calls(conn)
    found = []
    for order_id, client, phone, mim, entered, field in conn.execute(
            "SELECT c.id, c.client_name, c.client_phone, c.webmim_number, c.entered_at, c.avito_chat FROM order_card c "
            "JOIN order_stage s ON s.id = c.stage_id WHERE s.role IN (%s) ORDER BY c.entered_at DESC, c.id DESC"
            % ",".join("?" * len(LIST_ROLES)), list(LIST_ROLES)).fetchall():
        own = key(order_id)
        if own in reviewed or own in asked_keys:
            continue
        chats_, no_chat = bound.get(order_id), "нет чата Авито"
        if chats_ is None and (order_id in made_from or str(field or "").strip()):     # the chat of the order it was added to, or of the field
            chats_, why_ = engine.client_chats(conn, order_id)
            if not chats_ and why_ and why_ != engine.NO_CHAT_WHY:
                no_chat = why_[:1].lower() + why_[1:].rstrip(".")
        chats_ = chats_ or []
        may = [c for c in chats_ if c["may"]]
        pick = may[0] if may else (chats_[0] if chats_ else None)
        item = {"order_id": order_id, "client": client or "", "phone": phone or "", "mim": mim or "", "done_at": entered or "",
                "account_id": None, "account": "", "chat_row": None, "can": False, "why": "", "asked_at": "", "call_at": calls.get(order_id, "")}
        if pick is not None:
            chat = pick if "item_id" in pick else _chat(conn, pick["id"])
            if chat["item_id"] and (chat["account_id"], str(chat["item_id"]), avito_reviews._norm(chat["peer_name"])) in by_name \
                    and avito_reviews._norm(chat["peer_name"]):
                continue                                           # a review of the chat's ad by the client's name: left already
            item.update(account_id=chat["account_id"], account=names.get(chat["account_id"], ""), chat_row=chat["id"],
                        client=item["client"] or chat["peer_name"] or "")
            if not may:
                item["why"] = "у аккаунта чата выключена отправка ответов"
            elif chat["id"] in asked_chats:
                other, at = asked_chats[chat["id"]]
                item.update(why="в этом чате уже просили%s (заказ №%d)" % (" %s.%s" % (at[8:10], at[5:7]) if len(at) >= 10 else "", other),
                            asked_at=at)
            else:
                item["can"] = True
        else:
            item["why"] = no_chat
        found.append(item)
    return found


def open_calls(conn) -> Dict[int, str]:
    """{order: when its open task «Попросить клиента оставить отзыв» was set} (not done, not cancelled)."""
    return {r[0]: r[1] or "" for r in conn.execute("SELECT order_id, MIN(created_at) FROM callback_task WHERE title = ? AND order_id IS NOT NULL "
                                                   "AND done_at IS NULL AND cancelled_at IS NULL GROUP BY order_id", (CALL_TITLE,))}


def call_task(conn, order_id: int, now: str, author: str, owner_login: str, journal_author: str = "") -> int:
    """«Задача «Позвонить»» of an order without a chat: a task «Перезвонить» with CALL_TITLE; none while one is open (ReviewError)."""
    from . import tasks
    if int(order_id) in open_calls(conn):
        raise avito_reviews.ReviewError("Задача «Позвонить» по заказу №%d уже поставлена и ещё не закрыта." % int(order_id))
    try:
        start = _at(now)                                           # the kind's own term, else an hour from now
        due = (start + timedelta(hours=tasks.default_hours(conn, "callback") or 1)).strftime("%Y-%m-%dT%H:%M") if start else ""
        return tasks.add(conn, kind="callback", title=CALL_TITLE, due_at=due, note=CALL_NOTE, now=now, author=author, owner_login=owner_login,
                         order_id=int(order_id), journal_author=journal_author or author)
    except tasks.TaskError as err:
        conn.rollback()
        raise avito_reviews.ReviewError(str(err)) from None


def not_asked(conn, now: str = "") -> List[dict]:
    """The orders of «Не оставили» a press may ask now (candidates with «can»)."""
    return [c for c in candidates(conn) if c["can"]]


def _upsert(conn, order_id: int, chain_ids: List[int], chat: dict, status: str, why: str, token: str, now: str, how: str, by: str,
            due: str = "") -> None:
    conn.execute("INSERT INTO review_ask (order_id, chain, chat_row, account_id, status, why, token, at, how, by_user, due_at) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (order_id) DO UPDATE SET chain = excluded.chain, chat_row = excluded.chat_row, "
                 "account_id = excluded.account_id, status = excluded.status, why = excluded.why, token = excluded.token, at = excluded.at, "
                 "how = excluded.how, by_user = excluded.by_user, due_at = excluded.due_at",
                 (order_id, min(chain_ids), chat["id"], chat["account_id"], status, why, token, now, how, by, due))


def window_open(conn, now: str) -> bool:
    rules, when = settings(conn), _at(now)
    return when is not None and rules["start"] <= when.hour < rules["end"]


def next_window(conn, now: str) -> str:
    """The start of the next window of sending (today's, if it has not begun yet, else tomorrow's)."""
    rules, when = settings(conn), _at(now)
    start = when.replace(hour=rules["start"], minute=0, second=0, microsecond=0)
    if when >= start:
        start += timedelta(days=1)
    return start.isoformat(timespec="seconds")


def _send(conn, order_id: int, chain_ids: List[int], chat: dict, deliver, now: str, by: str, queued: bool = False) -> str:
    """One request of a person: through order_manager.send_to_client (the send mark, the guards of the chat); the journal of the order.
    The mark is one per order («review-manual-<id>», no time in it): two windows pressing at once send one message — the second finds the
    first one sent (or still sending: «unknown»), never a second text. A request from the queue that did not go becomes the manager's task,
    as the automatic's."""
    from . import order_manager
    card = orders.get_card(conn, order_id)
    body = message_texts.body(conn, message_texts.REVIEW_ASK)
    token = "review-manual-%d" % order_id
    _upsert(conn, order_id, chain_ids, chat, "sending", "", token, now, "manual", by)       # a second window sees the request standing
    conn.commit()
    status, why, copy = order_manager.send_to_client(conn, card, body, token, deliver, now)
    if status == "sent":
        _upsert(conn, order_id, chain_ids, chat, "sent", "", token, now, "manual", by)
        orders.add_event(conn, order_id, now, by, "chat", SENT + templates.render(conn, card, body, now)[0] + " (вручную)", level="green")
    elif status == "unknown":
        _upsert(conn, order_id, chain_ids, chat, "unknown", why, token, now, "manual", by)
        orders.add_event(conn, order_id, now, by, "chat", "Просьба об отзыве: %s. Проверьте чат Авито заказа, повторно не отправляйте." % why, level="red")
    elif queued:
        status = "failed"
        _task(conn, card, copy or templates.render(conn, card, body, now, mark=True)[0], "не отправилось из очереди: %s" % why, now)
        _upsert(conn, order_id, chain_ids, chat, "task", why, token, now, "task", by)
        orders.add_event(conn, order_id, now, AUTHOR, "chat", "Просьба об отзыве из очереди не отправлена: %s" % why, level="red")
    else:
        status = "failed"
        _upsert(conn, order_id, chain_ids, chat, "failed", why, token, now, "manual", by)
        orders.add_event(conn, order_id, now, by, "chat", "Просьба об отзыве не отправлена: %s" % why, level="red")
    conn.commit()
    return status


def ask(conn, order_ids: List[int], deliver, now: str, by: str, queue: bool = False) -> Dict[str, int]:
    """«Попросить» / «Попросить выбранных» (at most MAX_MANUAL): the explicit press of a person sends at once (the switch «Автозапрос»
    is of the automatic only). Outside the window with `queue`: put off to the start of the next window (tick sends it). An order that may not
    be asked (_eligible) is passed. Returns {"sent", "queued", "unknown", "failed", "skipped"}."""
    made = {"sent": 0, "queued": 0, "unknown": 0, "failed": 0, "skipped": 0}
    if not message_texts.enabled(conn, message_texts.REVIEW_ASK):     # ТЗ 108: switched off: a press sends nothing either
        made["skipped"] = len(set(order_ids))
        return made
    later = queue and not window_open(conn, now)
    for order_id in list(dict.fromkeys(int(o) for o in order_ids))[:MAX_MANUAL]:
        chat, chain_ids, why = _eligible(conn, order_id)
        if why:
            made["skipped"] += 1
            continue
        if later:
            due = next_window(conn, now)
            _upsert(conn, order_id, chain_ids, chat, "queued", "", "", now, "manual", by, due)
            orders.add_event(conn, order_id, now, by, "chat", "Просьба об отзыве в очереди: уйдёт в чат Авито %s.%s в %s" % (due[8:10], due[5:7], due[11:16]))
            conn.commit()
            made["queued"] += 1
            continue
        made[_send(conn, order_id, chain_ids, chat, deliver, now, by)] += 1
    return made


def send_queued(conn, now: str, deliver, max_sends: int = MAX_SENDS) -> int:
    """The requests put off by a person go once their moment came and the window is open (the minute's tick), at most `max_sends` a run,
    as the automatic's; a client who waits for our answer is not written to now (the next look). An order no longer to be asked (left
    «Выполнено», a review came) is passed with a line in its journal. Returns the sent ones."""
    from . import chats
    if not window_open(conn, now):
        return 0
    sent, tried = 0, 0
    for order_id, by in conn.execute("SELECT order_id, by_user FROM review_ask WHERE status = 'queued' AND due_at <= ? ORDER BY due_at, order_id",
                                     (now,)).fetchall():
        chat, chain_ids, why = _eligible(conn, order_id, own=True)
        if why:
            conn.execute("UPDATE review_ask SET status = 'skipped', why = ? WHERE order_id = ?", (why, order_id))
            orders.add_event(conn, order_id, now, AUTHOR, "rule", "Просьба об отзыве из очереди не отправлена: %s" % why, level="yellow")
            conn.commit()
            continue
        if deliver is None or tried >= max_sends:                  # the keys cannot be read now, or enough for this run: the next look
            break
        if chats._unread(conn, chat["id"]):                        # the client waits for an answer: our message would count as one
            continue
        tried += 1
        sent += _send(conn, order_id, chain_ids, chat, deliver, now, by or AUTHOR, queued=True) == "sent"
    return sent


def requested(conn, now: str, limit: int = 300) -> List[dict]:
    """«Запрошено»: every request (not the passed ones), newest first — when, how, who, and how it ended: a review tied to the chain (its
    link), still waiting, no review for N days, queued, an error of the send."""
    when = _at(now)
    names = _accounts(conn)
    found = []
    for order_id, chain, account_id, status, why, at, how, by, due, client, mim in conn.execute(
            "SELECT a.order_id, a.chain, a.account_id, a.status, a.why, a.at, a.how, a.by_user, a.due_at, c.client_name, c.webmim_number "
            "FROM review_ask a LEFT JOIN order_card c ON c.id = a.order_id WHERE a.status != 'skipped' ORDER BY a.at DESC, a.order_id DESC LIMIT ?",
            (int(limit),)).fetchall():
        how = how or ("task" if status == "task" else "auto")
        ids = _chain_ids(conn, order_id)
        marks = ",".join("?" * len(ids))
        got = conn.execute("SELECT id, account_id, score FROM avito_review WHERE order_id IN (%s) ORDER BY created_at DESC LIMIT 1" % marks, ids).fetchone()
        ya = None if got else conn.execute("SELECT id, score FROM yandex_review WHERE deleted = 0 AND order_id IN (%s) ORDER BY day DESC LIMIT 1" % marks,
                                           ids).fetchone()
        item = {"order_id": order_id, "client": client or "", "mim": mim or "", "account": names.get(account_id, ""), "at": at, "how": how,
                "how_name": HOW.get(how, how), "by": by or ("система" if how != "manual" else ""), "why": why, "href": "", "state": "", "kind": ""}
        sent_at = at
        if status == "task":
            task = conn.execute("SELECT status, done_at FROM order_task WHERE order_id = ? AND rule_id = ? ORDER BY id DESC LIMIT 1",
                                (order_id, REVIEW_RULE)).fetchone()
            if task is None or task[0] in ("pending", "error", "running"):
                item.update(state="задача ждёт менеджера", kind="pend")
            elif task[0] == "skipped":
                item.update(state="пропущено: %s" % (why or "заказ ушёл из «Выполнено»"), kind="neutral")
            else:
                sent_at = task[1] or at
        if got:
            item.update(state="отзыв получен ★%d" % got[2], kind="ok", href="/reviews?src=a%d&r=%d#r-%d" % (got[1], got[0], got[0]))
        elif ya:
            item.update(state="отзыв на Картах ★%d" % ya[1], kind="ok", href="/reviews?src=yandex&r=%d#y-%d" % (ya[0], ya[0]))
        elif status == "queued":
            item.update(state="в очереди до %s.%s %s" % (due[8:10], due[5:7], due[11:16]), kind="brand")
        elif status == "failed":
            item.update(state="ошибка отправки: %s" % why, kind="err")
        elif status == "unknown":
            item.update(state="неизвестно, ушло ли — проверьте чат", kind="err")
        elif status == "sending":
            item.update(state="отправляется…", kind="neutral")
        elif not item["state"]:
            start = _at(sent_at)
            days = (when - start).days if when and start else 0
            item.update(state=("нет отзыва %d дн." % days) if days >= WAIT_DAYS else "ждём · %d дн." % days,
                        kind="warn" if days >= WAIT_DAYS else "neutral")
        found.append(item)
    return found
