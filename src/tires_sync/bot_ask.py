"""A question of a buyer of the bot-seller goes to the manager in Telegram (the scenario 2026-12-25, «Вопрос менеджеру»; the switch «ask» of
bot_setup, off by default). After «Связаться», after two messages the bot did not understand, or a question «подскажет менеджер» (a discount,
an invoice…), the buyer's text is queued here (bot.handle has no key nor network); forward_tick sends it — right after the answer of the
webhook and every minute (chats-sync) — through the panel's bot of the notifications to the people of the bot's requests (bot.recipients:
«Кому заявки» of «Подключения → Боты», else as the site's), as messenger_tg does for the chats of the points: the text, who wrote, the button
«Ответить» and «Открыть в панели». The answer (a reply to that message, or the next text after «Ответить») goes back to the buyer in the bot
(messenger_tg takes it: the row of msgr_tg carries the dialog as a negative chat id). Only text; a photo stays in «Чаты → Бот».
Nothing here raises to its caller; the keys and the tokens are never printed."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from typing import List

from . import bot, clients, store
from .transport import Transport, urllib_transport

TRIES = 3
KEEP_HOURS = 24                 # a question older than that is not sent any more (the switch was off, the network was down)
BATCH = 20
TEXT_MAX = 1000
REPEAT_MINUTES = 15            # the same text of the same dialog within this: not queued twice (bot_inbox.REDELIVER_MINUTES)


def queue(conn, d: dict, text: str, now: str) -> int:
    """The question waits for forward_tick; a bell row for the people of the requests at once (the panel sees it even without Telegram)."""
    from . import critical
    text = " ".join(str(text or "").split())[:TEXT_MAX]
    since = (datetime.fromisoformat(now[:19]) - timedelta(minutes=REPEAT_MINUTES)).isoformat(timespec="seconds")
    same = conn.execute("SELECT id FROM bot_ask WHERE dialog_id = ? AND text = ? AND at >= ? ORDER BY id DESC LIMIT 1", (d["id"], text, since)).fetchone()
    if same:                       # the same question again (a message answered again after a restart, bot_inbox): one to the manager
        return same[0]
    rid = conn.execute("INSERT INTO bot_ask (dialog_id, at, text) VALUES (?,?,?)", (d["id"], now, text)).lastrowid
    conn.commit()
    critical.note(conn, bot.recipients(conn), "Вопрос из бота %s: %s — «%s». Ответить: «Чаты → Бот»." % (
        bot.TRANSPORTS.get(d["transport"], d["transport"]), who(d), text[:200]), now)
    return rid


def who(d: dict) -> str:
    return ", ".join(p for p in (d.get("name") or "", ("@" + d["username"]) if d.get("username") else "",
                                 clients.display(d["phone"]) if d.get("phone") else "") if p) or "покупатель"


def _message(conn, dialog: dict, text: str) -> str:
    return "❓ Вопрос из бота %s от %s:\n%s\n\nОтветьте на это сообщение или нажмите «Ответить» — ответ уйдёт покупателю в бот." % (
        bot.TRANSPORTS.get(dialog["transport"], dialog["transport"]), who(dialog), text or "—")


def forward_tick(conn, box, now: str, http: Transport = urllib_transport) -> int:
    """The questions waiting → Telegram. The messages sent. Never raises."""
    try:
        return _forward(conn, box, now, http)
    except Exception as err:                                # noqa: BLE001 - never raises
        conn.rollback()
        print("предупреждение: вопросы из бота менеджеру не отправлены (%s)" % type(err).__name__, file=sys.stderr)
        return 0


def _forward(conn, box, now: str, http: Transport) -> int:
    from . import bot_setup, messenger_tg
    if not conn.execute("SELECT 1 FROM bot_ask WHERE sent_at = '' LIMIT 1").fetchone():
        return 0
    if not bot_setup.on(conn, "ask"):                       # switched off meanwhile: what waits is never sent later
        conn.execute("UPDATE bot_ask SET sent_at = 'off' WHERE sent_at = ''")
        conn.commit()
        return 0
    since = (datetime.fromisoformat(now[:19]) - timedelta(hours=KEEP_HOURS)).isoformat(timespec="seconds")
    conn.execute("UPDATE bot_ask SET sent_at = 'old' WHERE sent_at = '' AND at < ?", (since,))
    conn.commit()
    token = messenger_tg._token(conn, box)
    if not token:
        return 0
    people = [(login, chat) for login in bot.recipients(conn) if messenger_tg.can_answer(conn, login)
              for chat in messenger_tg.chats_of(conn, login)]
    base = messenger_tg._base(conn)
    sent = 0
    for rid, dialog_id, text, tries in conn.execute("SELECT id, dialog_id, text, tries FROM bot_ask WHERE sent_at = '' ORDER BY id LIMIT ?",
                                                    (BATCH,)).fetchall():
        if conn.execute("UPDATE bot_ask SET sent_at = ? WHERE id = ? AND sent_at = ''", (now, rid)).rowcount != 1:
            conn.rollback()                                 # another run took it
            continue
        conn.commit()
        row = conn.execute("SELECT id, transport, chat_id, name, username, phone FROM bot_dialog WHERE id = ?", (dialog_id,)).fetchone()
        if row is None or not people:
            conn.execute("UPDATE bot_ask SET sent_at = 'none' WHERE id = ?", (rid,))
            conn.commit()
            continue
        dialog = dict(zip(("id", "transport", "chat_id", "name", "username", "phone"), row))
        keys = [[{"text": "Ответить", "callback_data": "botq:%d" % dialog_id}]]
        if base:
            keys[0].append({"text": "Открыть в панели", "url": "%s/chats/bot/%d" % (base, dialog_id)})
        got_any = False
        for login, chat in people:
            got = messenger_tg._say(http, token, chat, _message(conn, dialog, text), {"inline_keyboard": keys})
            if got:
                got_any = True
                conn.execute("INSERT OR REPLACE INTO msgr_tg (tg_chat, tg_msg, chat_id, login, at) VALUES (?,?,?,?,?)",
                             (chat, got, -dialog_id, login, now))
                conn.commit()
        if got_any:
            sent += 1
        elif tries + 1 >= TRIES:
            conn.execute("UPDATE bot_ask SET sent_at = 'failed' WHERE id = ?", (rid,))
        else:                                               # given back: tried again on the next minute
            conn.execute("UPDATE bot_ask SET sent_at = '', tries = tries + 1 WHERE id = ?", (rid,))
        conn.commit()
    if sent:
        store.write_audit(conn, now, "bot", "bot_ask_sent", {"questions": sent})
    return sent


def answer(conn, box, dialog_id: int, login: str, text: str, now: str, http: Transport) -> str:
    """The manager's answer from Telegram → the buyer in the bot; the line for the manager."""
    from . import bot_notify
    if not str(text or "").strip():
        return "Из Telegram можно ответить только текстом. Фото и файлы — в панели («Чаты → Бот»)."
    try:
        if not bot.reply(conn, dialog_id, text, login, now, bot_notify.senders(conn, box, http)):
            return "Не отправлено: бот этого мессенджера выключен."
    except ValueError as err:
        return "Не отправлено: %s" % err
    last = bot.messages(conn, dialog_id, limit=1)
    if last and last[-1]["failed"]:
        return "Не доставлено: мессенджер не принял сообщение. Ответ сохранён в «Чаты → Бот»."
    return "✓ Отправлено покупателю в бот."


def pending(conn) -> List[tuple]:
    return conn.execute("SELECT id, dialog_id, text, sent_at FROM bot_ask ORDER BY id").fetchall()
