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
        if row is not None and row[1] == "done" and row[0] == entered:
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
    when the keys cannot be read (then a due send waits). Returns the counts {"sent", "task", "skipped", "unknown", "failed", "closed"}."""
    from . import chats, order_manager
    made = {"sent": 0, "task": 0, "skipped": 0, "unknown": 0, "failed": 0, "closed": _close_left(conn, now)}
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
        asked = conn.execute("SELECT order_id FROM review_ask WHERE status IN ('sent', 'task', 'unknown') AND (order_id IN (%s) OR chat_row = ?) "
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
