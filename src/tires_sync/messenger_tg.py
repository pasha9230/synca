"""«Чаты → Точки / Клиенты B2B» in Telegram (the owner 2026-12-17): a new message of a point or a B2B client goes to the dialog's responsible
in the panel's bot of the notifications («Подключения → Telegram», the bot of notify.py), «Новое сообщение от …: текст», with the button
«Ответить»; the answer comes back into the dialog of the panel as that person's message (side «office», as written in «Чаты»).

The way back: the bot has no webhook (notify.py reads it with getUpdates: «Получить chat id», the command telegram-inbox), so the minute of
chats-sync reads its updates (poll_tick) and confirms them. What is not an answer is kept for the others: the chats who wrote (SEEN, for
«Получить chat id») and the owner's own messages (KEPT, for telegram-inbox). When the bot-seller («Подключения → Боты») runs on the same
token, its webhook gets the updates: routes_bot gives them to take() first, the polling stays off (Telegram refuses it: 409).

An answer is taken only (1) in a private chat bound to a person («Настройки → Уведомления»: the chat of a panel user, the owner's chat of
«Подключения → Telegram»), (2) as a reply to a notification sent to that very chat, or right after its «Ответить» (15 minutes), and (3) from
a person who may still write in «Чаты» (active, the office, «Чаты: менять»). The notification carries only the other side's own text, the
number of its order, never a price nor another dialog. Only the text is taken (a photo or a file — in the panel).

When: the news go out in the hours of the answers (messenger.settings, 10–18 by default); the messages written outside wait for the start
(one notification per dialog, «и ещё N»). Switched off by «Настройки чата → Уведомлять в Telegram». Nothing here raises to its caller.

The questions of the buyers of the bot-seller (bot_ask.py, the switch «ask» of «Подключения → Боты → Ответы и заказ») ride the same rows:
msgr_tg / msgr_tg_wait keep their dialog as a negative chat id (-bot_dialog.id), the button is «botq:<dialog>»; the answer goes to the buyer
in the bot (bot_ask.answer). They work while that switch is on, whatever «Уведомлять в Telegram» of the chats says."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from . import connections, messenger as ms, store, users
from .transport import Transport, urllib_transport

UPTO = "msgr_tg_upto"            # app_state: the last team_message id passed on (the first look only remembers where it is)
OFFSET = "msgr_tg_offset"        # app_state: the last update_id of the bot read
SEEN = "msgr_tg_seen"            # app_state: JSON {chat id: name} of the chats who wrote to the bot lately («Получить chat id»)
KEPT = "tg_inbox_kept"           # app_state: JSON [update] of the owner's own messages, for the command telegram-inbox
SEEN_MAX, KEPT_MAX = 50, 100
ANSWER_MINUTES = 15              # after «Ответить» the next text of that chat goes to the dialog
BATCH = 200
TEXT_MAX = 1000


# ---- who -------------------------------------------------------------------------------------------------------------------------------

def chats_of(conn, login: str) -> List[str]:
    """The Telegram chats of a person of the office: the chat of «Настройки → Уведомления», the owner's chat of «Подключения → Telegram» for
    the owner's login (as order_notify.tell_people); never a client's nor a point's."""
    from . import order_notify
    if not login or not users.exists(conn, login) or users.get_role(conn, login)["role"] in ("client", "point"):
        return []
    found = []
    mine = str(order_notify.user_chats(conn).get(login) or "").strip()
    if mine:
        found.append(mine)
    if login in order_notify.owner_logins(conn):
        owner_chat = str(connections.get_config(conn, "telegram", 0).get("chat_id") or "").strip()
        if owner_chat and owner_chat not in found:
            found.append(owner_chat)
    return [c for c in found if c.isdigit()]                # a person's own chat only: a group (a minus) never gets the texts


def can_answer(conn, login: str) -> bool:
    from . import roles
    if not login or not users.exists(conn, login) or not users.is_active(conn, login):
        return False
    if users.get_role(conn, login)["role"] in ("client", "point", "viewer"):
        return False
    try:
        return users.level(roles.perms_of(conn, login), "chats") >= users.EDIT
    except Exception:                                       # noqa: BLE001 - no rights read: no answer
        return False


def bound_people(conn) -> Tuple[List[str], List[str]]:
    """(who of the office may answer and has Telegram, who may answer and has none) — the hint of «Настройки чата»."""
    bound, unbound = [], []
    for u in users.list_users(conn):
        if not u["active"] or not can_answer(conn, u["login"]):
            continue
        (bound if chats_of(conn, u["login"]) else unbound).append(u["login"])
    return bound, unbound


def _token(conn, box) -> str:
    if box is None:
        return ""
    try:
        return connections.get_secret(conn, box, "telegram", 0, "bot_token") or ""
    except Exception:                                       # noqa: BLE001 - unreadable: nothing is sent
        return ""


def same_bot(conn, box) -> bool:
    """The bot-seller's webhook runs on the token of the notifications: its updates come there (routes_bot), not by polling."""
    from . import bot_telegram
    mine = _token(conn, box)
    return bool(mine) and bot_telegram.is_on(conn) and bot_telegram.token(conn, box) == mine


def _api(http: Transport, token: str, method: str, payload: dict) -> Tuple[int, dict]:
    """POST to the bot API: (status, the answer); never raises, never shows the token."""
    from . import tg_route
    try:
        status, _h, raw = tg_route.call(http, "POST", "bot%s/%s" % (token, method), {"Content-Type": "application/json"},
                                        json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        data = json.loads(raw.decode("utf-8"))
    except Exception:                                       # noqa: BLE001 - no connection or not JSON
        return 0, {}
    return int(status or 0), data if isinstance(data, dict) else {}


def _say(http: Transport, token: str, chat: str, text: str, markup: Optional[dict] = None, reply_to: int = 0) -> int:
    """A message of the bot; its message_id (0 — not sent)."""
    payload = {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}
    if markup:
        payload["reply_markup"] = markup
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    status, data = _api(http, token, "sendMessage", payload)
    if status != 200 or not data.get("ok"):
        return 0
    return int((data.get("result") or {}).get("message_id") or 0)


# ---- the news ---------------------------------------------------------------------------------------------------------------------------

def _base(conn) -> str:
    try:
        from . import notify_channels
        found = notify_channels._base(conn)
    except Exception:                                       # noqa: BLE001
        return ""
    return found if str(found).startswith("https://") else ""


def _text(conn, row: dict, msgs: List[tuple]) -> str:
    last = msgs[-1]
    body = str(last[2] or "").strip()
    if not body and last[3]:
        body = "[файл]"
    if last[4]:
        label = conn.execute("SELECT COALESCE(NULLIF(webmim_number, ''), id) FROM order_card WHERE id = ?", (last[4],)).fetchone()
        body = (body + "\n" if body else "") + "📦 Заказ №%s" % (label[0] if label else last[4])
    if len(body) > TEXT_MAX:
        body = body[:TEXT_MAX] + "…"
    more = "\n(и ещё %d)" % (len(msgs) - 1) if len(msgs) > 1 else ""
    return "💬 Новое сообщение от %s:\n%s%s\n\nОтветьте на это сообщение или нажмите «Ответить» — ответ уйдёт в чат панели." % (
        ms.name_of(conn, row), body or "—", more)


def notify_tick(conn, box, now: str, http: Transport = urllib_transport) -> int:
    """Every minute (chats-sync): the new messages of the points and the clients → their responsible in Telegram. The notifications sent."""
    try:
        return _notify(conn, box, now, http)
    except Exception as err:                                # noqa: BLE001 - never raises
        conn.rollback()
        print("предупреждение: уведомления чатов точек в Telegram не отправлены (%s)" % type(err).__name__, file=sys.stderr)
        return 0


def _notify(conn, box, now: str, http: Transport) -> int:
    upto = store.get_state(conn, UPTO)
    top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM team_message").fetchone()[0]
    if not ms.settings(conn)["tg"]:                         # switched off: what is written meanwhile is never sent later
        if upto is not None and upto != str(top):
            store.set_state(conn, UPTO, str(top))
        return 0
    if upto is None:                                        # the first look: only the new from now on, never the past
        store.set_state(conn, UPTO, str(top))
        return 0
    if not ms.in_hours(conn, now):
        return 0
    rows = conn.execute("SELECT m.id, m.chat_id, m.body, m.file_id, m.order_id FROM team_message m JOIN team_chat c ON c.id = m.chat_id "
                        "WHERE m.id > ? AND m.side = 'them' AND c.kind IN ('point', 'client') ORDER BY m.id LIMIT ?", (int(upto), BATCH)).fetchall()
    if not rows:
        return 0
    if conn.execute("UPDATE app_state SET value = ? WHERE key = ? AND value = ?", (str(rows[-1][0]), UPTO, upto)).rowcount != 1:
        conn.commit()                                       # another run passes them on
        return 0
    conn.commit()
    token = _token(conn, box)
    if not token:
        return 0
    by_chat: Dict[int, List[tuple]] = {}
    for r in rows:
        by_chat.setdefault(r[1], []).append(r)
    base, sent = _base(conn), 0
    for chat_id, msgs in by_chat.items():
        row = ms.chat(conn, chat_id)
        if not ms.alive(conn, row):
            continue
        login = ms.responsible_of(conn, row)
        if not can_answer(conn, login):
            continue
        keys = [[{"text": "Ответить", "callback_data": "msgr:%d" % chat_id}]]
        if base:
            keys[0].append({"text": "Открыть в панели", "url": "%s/chats/m/%d" % (base, chat_id)})
        text = _text(conn, row, msgs)
        for tg_chat in chats_of(conn, login):
            got = _say(http, token, tg_chat, text, {"inline_keyboard": keys})
            if got:
                conn.execute("INSERT OR REPLACE INTO msgr_tg (tg_chat, tg_msg, chat_id, login, at) VALUES (?,?,?,?,?)",
                             (tg_chat, got, chat_id, login, now))
                conn.commit()
                sent += 1
    return sent


# ---- the answers ------------------------------------------------------------------------------------------------------------------------

def _private(chat: dict, who: dict) -> bool:
    return chat.get("type") == "private" and chat.get("id") is not None and str(chat.get("id")) == str((who or {}).get("id"))


def _answer_to(conn, tg_chat: str, chat_id: int, login: str, text: str, now: str, http: Transport, token: str, reply_to: int) -> None:
    row = ms.chat(conn, chat_id)
    if not ms.alive(conn, row):
        _say(http, token, tg_chat, "Этого диалога больше нет.", reply_to=reply_to)
        return
    if not text.strip():
        _say(http, token, tg_chat, "Из Telegram можно ответить только текстом. Фото и файлы — в панели («Чаты»).", reply_to=reply_to)
        return
    try:
        ms.send(conn, row, login, "office", text, now)
    except ms.MessengerError as err:
        _say(http, token, tg_chat, "Не отправлено: %s" % err, reply_to=reply_to)
        return
    _say(http, token, tg_chat, "✓ Отправлено в чат: %s" % ms.name_of(conn, row), reply_to=reply_to)


def take(conn, box, update: dict, now: str, http: Transport = urllib_transport, token: str = "") -> bool:
    """One update of the bot: True — it was an answer to a dialog (or its button), taken here; False — not ours."""
    try:
        return _take(conn, update, now, http, token or _token(conn, box), box)
    except Exception as err:                                # noqa: BLE001 - never raises
        conn.rollback()
        print("предупреждение: ответ из Telegram в чат точки не принят (%s)" % type(err).__name__, file=sys.stderr)
        return False


def _bot_on(conn) -> bool:
    from . import bot_setup
    return bot_setup.on(conn, "ask")


def _ours(conn, chat_id) -> bool:
    """A row of a dialog of «Чаты» (positive) while their switch is on, of the bot (negative) while «ask» is on."""
    return _bot_on(conn) if int(chat_id) < 0 else bool(ms.settings(conn)["tg"])


def _take(conn, update: dict, now: str, http: Transport, token: str, box=None) -> bool:
    chats_on = bool(ms.settings(conn)["tg"]) if token and isinstance(update, dict) else False
    if not token or not isinstance(update, dict) or not (chats_on or _bot_on(conn)):
        return False
    query = update.get("callback_query")
    if isinstance(query, dict):
        data = str(query.get("data") or "")
        if not (data.startswith("msgr:") and chats_on) and not (data.startswith("botq:") and _bot_on(conn)):
            return False
        _api(http, token, "answerCallbackQuery", {"callback_query_id": str(query.get("id") or "")})
        msg = query.get("message") or {}
        chat = msg.get("chat") or {}
        tg_chat = str(chat.get("id"))
        found = conn.execute("SELECT chat_id, login FROM msgr_tg WHERE tg_chat = ? AND tg_msg = ?", (tg_chat, int(msg.get("message_id") or 0))).fetchone()
        wanted = data[5:] if data.startswith("msgr:") else "-" + data[5:]
        if found is None or str(found[0]) != wanted or not _private(chat, query.get("from")):
            return True
        if tg_chat not in chats_of(conn, found[1]) or not can_answer(conn, found[1]):
            _say(http, token, tg_chat, "Отвечать в этот чат вы больше не можете.")
            return True
        until = (datetime.fromisoformat(now[:19]) + timedelta(minutes=ANSWER_MINUTES)).isoformat(timespec="seconds")
        conn.execute("INSERT OR REPLACE INTO msgr_tg_wait (tg_chat, chat_id, login, until) VALUES (?,?,?,?)", (tg_chat, found[0], found[1], until))
        conn.commit()
        if int(found[0]) < 0:
            _say(http, token, tg_chat, "Напишите ответ покупателю — следующее сообщение уйдёт ему в бот. /cancel — отмена.")
            return True
        row = ms.chat(conn, found[0])
        _say(http, token, tg_chat, "Напишите ответ для: %s — следующее сообщение уйдёт в чат панели. /cancel — отмена." % (
            ms.name_of(conn, row) if row else "диалог"))
        return True
    msg = update.get("message")
    if not isinstance(msg, dict):
        return False
    chat = msg.get("chat") or {}
    if not _private(chat, msg.get("from")):
        return False
    tg_chat, text = str(chat.get("id")), str(msg.get("text") or "")
    target = None
    reply = msg.get("reply_to_message")
    if isinstance(reply, dict):
        target = conn.execute("SELECT chat_id, login FROM msgr_tg WHERE tg_chat = ? AND tg_msg = ?",
                              (tg_chat, int(reply.get("message_id") or 0))).fetchone()
    if target is not None and not _ours(conn, target[0]):
        target = None
    waiting = conn.execute("SELECT chat_id, login FROM msgr_tg_wait WHERE tg_chat = ? AND until >= ?", (tg_chat, now[:19])).fetchone()
    if waiting is not None and not _ours(conn, waiting[0]):
        waiting = None
    if text.strip() == "/cancel":
        if waiting is None:
            return False
        conn.execute("DELETE FROM msgr_tg_wait WHERE tg_chat = ?", (tg_chat,))
        conn.commit()
        _say(http, token, tg_chat, "Отменено.")
        return True
    if target is None:
        if waiting is None or not text.strip():             # a photo or a file after «Ответить»: not an answer, left to the others
            return False
        target = waiting
    conn.execute("DELETE FROM msgr_tg_wait WHERE tg_chat = ?", (tg_chat,))
    conn.commit()
    chat_id, login = target
    if tg_chat not in chats_of(conn, login) or not can_answer(conn, login):
        _say(http, token, tg_chat, "Отвечать в этот чат вы больше не можете.")
        return True
    if int(chat_id) < 0:
        from . import bot_ask
        _say(http, token, tg_chat, bot_ask.answer(conn, box, -int(chat_id), login, text, now, http), reply_to=int(msg.get("message_id") or 0))
        return True
    _answer_to(conn, tg_chat, chat_id, login, text, now, http, token, int(msg.get("message_id") or 0))
    return True


def _keep(conn, update: dict) -> None:
    """Not an answer: the chat is remembered for «Получить chat id», the owner's own message for telegram-inbox."""
    msg = update.get("message") or update.get("channel_post") or update.get("my_chat_member") or {}
    chat = msg.get("chat") or {}
    if chat.get("id") is None:
        return
    seen = _json(store.get_state(conn, SEEN), {})
    name = chat.get("title") or " ".join(p for p in (chat.get("first_name"), chat.get("last_name")) if p) or chat.get("username") or ""
    seen.pop(str(chat["id"]), None)
    seen[str(chat["id"])] = str(name)[:80]
    seen = dict(list(seen.items())[-SEEN_MAX:])
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (SEEN, json.dumps(seen, ensure_ascii=False)))
    owner_chat = str(connections.get_config(conn, "telegram", 0).get("chat_id") or "")
    if owner_chat and str(chat["id"]) == owner_chat and (update.get("message") or update.get("channel_post")):
        kept = _json(store.get_state(conn, KEPT), [])
        kept = (kept + [update])[-KEPT_MAX:]
        conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (KEPT, json.dumps(kept, ensure_ascii=False)))
    conn.commit()


def _json(text, default):
    try:
        found = json.loads(text) if text else default
    except ValueError:
        return default
    return found if isinstance(found, type(default)) else default


def seen(conn) -> Dict[str, str]:
    return _json(store.get_state(conn, SEEN), {})


def take_kept(conn) -> List[dict]:
    """The owner's messages the polling read (telegram-inbox reads them first); they are removed once given."""
    kept = _json(store.get_state(conn, KEPT), [])
    if kept:
        conn.execute("DELETE FROM app_state WHERE key = ?", (KEPT,))
        conn.commit()
    return kept


def poll_tick(conn, box, now: str, http: Transport = urllib_transport) -> int:
    """Every minute (chats-sync): the updates of the bot of the notifications — the answers go to the dialogs. The answers taken."""
    try:
        return _poll(conn, box, now, http)
    except Exception as err:                                # noqa: BLE001 - never raises
        conn.rollback()
        print("предупреждение: ответы из Telegram не прочитаны (%s)" % type(err).__name__, file=sys.stderr)
        return 0


def _poll(conn, box, now: str, http: Transport) -> int:
    if not ms.settings(conn)["tg"] and not _bot_on(conn):
        return 0
    token = _token(conn, box)
    if not token or same_bot(conn, box):
        return 0
    if not conn.execute("SELECT 1 FROM msgr_tg LIMIT 1").fetchone():
        return 0                                            # nothing was ever sent: no answer can come, the bot is left to its readers
    old = store.get_state(conn, OFFSET)
    payload = {"timeout": 0, "limit": 100}
    if old:
        payload["offset"] = int(old) + 1
    status, data = _api(http, token, "getUpdates", payload)
    if status == 409:                                       # a webhook of another service reads this bot
        print("предупреждение: у бота уведомлений включён вебхук — ответы из Telegram не читаются", file=sys.stderr)
        return 0
    if status != 200 or not data.get("ok"):
        return 0
    updates = [u for u in data.get("result") or [] if isinstance(u, dict) and isinstance(u.get("update_id"), int)]
    if not updates:
        return 0
    last = str(max(u["update_id"] for u in updates))
    if old is None:
        claimed = conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (OFFSET, last)).rowcount == 1
    else:
        claimed = conn.execute("UPDATE app_state SET value = ? WHERE key = ? AND value = ?", (last, OFFSET, old)).rowcount == 1
    conn.commit()
    if not claimed:                                         # another run took these
        return 0
    taken = 0
    for update in sorted(updates, key=lambda u: u["update_id"]):
        try:                                                # one bad update never loses the rest of the batch
            if take(conn, box, update, now, http, token):
                taken += 1
            else:
                _keep(conn, update)
        except Exception as err:                            # noqa: BLE001
            conn.rollback()
            print("предупреждение: обновление Telegram %s пропущено (%s)" % (update.get("update_id"), type(err).__name__), file=sys.stderr)
    return taken


def read_upto(conn) -> int:
    """The last update_id the polling has read (telegram-inbox skips them: they are in KEPT or were answers)."""
    try:
        return int(store.get_state(conn, OFFSET) or 0)
    except ValueError:
        return 0
