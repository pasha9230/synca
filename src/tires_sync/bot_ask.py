"""A question of a buyer of the bot-seller goes to the manager in Telegram (the scenario 2026-12-25, «Вопрос менеджеру»; the switch «ask» of
bot_setup, off by default). After «Связаться», after two messages the bot did not understand, or a question «подскажет менеджер» (a discount,
an invoice…), the buyer's text is queued here (bot.handle has no key nor network); forward_tick sends it — right after the answer of the
webhook and every minute (chats-sync) — through the panel's bot of the notifications to the people of the bot's requests (bot.recipients:
«Кому заявки» of «Подключения → Боты», else as the site's), as messenger_tg does for the chats of the points: the text, who wrote, the button
«Ответить» and «Открыть в панели». The answer (a reply to that message, or the next text after «Ответить») goes back to the buyer in the bot
(messenger_tg takes it: the row of msgr_tg carries the dialog as a negative chat id).

The owner 2026-12-26: the same queue (kind) carries
- 'order' / 'lead' — a new order / a partner's request of the bot (ref: the order / the request) with «Открыть в панели» (the switch «staff»,
  ON by default; the bell is written by the caller whatever the switch);
- 'cancel' — «Мои заказы → Отменить»: the buyer asks to cancel the order ref (the bot never cancels it; switch «orders_more»), once per order;
- 'photo' — a photo of the buyer in Telegram (file: its file_id; switches «photos» and «ask»): with the bot of the notifications on the same
  token the file_id is sent as it is; else the bot of the buyers downloads it (getFile, at most PHOTO_MAX) and the bot of the notifications
  uploads it (sendPhoto multipart) — nothing is kept on the panel's disk. Not downloaded: a text «прислал фото» with «Ответить».
Nothing here raises to its caller; the keys and the tokens are never printed."""
from __future__ import annotations

import json
import secrets
import sys
from datetime import datetime, timedelta
from typing import List, Optional

from . import bot, clients, store
from .transport import Transport, urllib_transport

TRIES = 3
KEEP_HOURS = 24                 # a question older than that is not sent any more (the switch was off, the network was down)
BATCH = 20
TEXT_MAX = 1000
REPEAT_MINUTES = 15            # the same text of the same dialog within this: not queued twice (bot_inbox.REDELIVER_MINUTES)
ONCE = ("order", "lead", "cancel")   # one row per (dialog, kind, ref) ever: a repeat of the messenger, a second press
ANSWERED = ("q", "photo")         # «Ответить» under the message (the answer goes back to the buyer in the bot)
PHOTO_MAX = 10 * 1024 * 1024      # sendPhoto of Telegram takes at most 10 MB
CAPTION_MAX = 1024


def allowed(conn) -> set:
    """The kinds whose switch is on: what waits of another kind is never sent later (as «ask» switched off)."""
    from . import bot_setup
    ask = bot_setup.on(conn, "ask")
    return {k for k, ok in (("q", ask), ("photo", ask and bot_setup.on(conn, "photos")), ("cancel", bot_setup.on(conn, "orders_more")),
                            ("order", bot_setup.on(conn, "staff")), ("lead", bot_setup.on(conn, "staff"))) if ok}


def queue(conn, d: dict, text: str, now: str, kind: str = "q", ref: int = 0, file: str = "", bell: Optional[str] = None) -> int:
    """The message waits for forward_tick; a bell row for the people of the requests at once (the panel sees it even without Telegram):
    `bell` None — the words of a question (of a photo), '' — none (the caller wrote its own)."""
    from . import critical
    text = " ".join(str(text or "").split())[:TEXT_MAX]
    if kind in ONCE:
        same = conn.execute("SELECT id FROM bot_ask WHERE dialog_id = ? AND kind = ? AND ref = ? LIMIT 1", (d["id"], kind, int(ref))).fetchone()
    else:
        since = (datetime.fromisoformat(now[:19]) - timedelta(minutes=REPEAT_MINUTES)).isoformat(timespec="seconds")
        same = conn.execute("SELECT id FROM bot_ask WHERE dialog_id = ? AND kind = ? AND text = ? AND file = ? AND at >= ? ORDER BY id DESC LIMIT 1",
                            (d["id"], kind, text, file, since)).fetchone()
    if same:                       # the same question again (a message answered again after a restart, bot_inbox): one to the manager
        return same[0]
    rid = conn.execute("INSERT INTO bot_ask (dialog_id, at, text, kind, ref, file) VALUES (?,?,?,?,?,?)",
                       (d["id"], now, text, kind, int(ref), str(file or ""))).lastrowid
    conn.commit()
    if bell is None:
        where = bot.TRANSPORTS.get(d["transport"], d["transport"])
        bell = ("Фото из бота %s: %s%s. Ответить: «Чаты → Бот»." % (where, who(d), (" — «%s»" % text[:200]) if text else "") if kind == "photo"
                else "Вопрос из бота %s: %s — «%s». Ответить: «Чаты → Бот»." % (where, who(d), text[:200]))
    if bell:
        critical.note(conn, bot.recipients(conn), bell, now)
    return rid


def asked_cancel(conn, dialog_id: int, order_id: int) -> bool:
    """The buyer already asked to cancel this order (the request is passed once)."""
    return conn.execute("SELECT 1 FROM bot_ask WHERE dialog_id = ? AND kind = 'cancel' AND ref = ? LIMIT 1", (dialog_id, int(order_id))).fetchone() is not None


def who(d: dict) -> str:
    return ", ".join(p for p in (d.get("name") or "", ("@" + d["username"]) if d.get("username") else "",
                                 clients.display(d["phone"]) if d.get("phone") else "") if p) or "покупатель"


REPLY_HINT = "Ответьте на это сообщение или нажмите «Ответить» — ответ уйдёт покупателю в бот."


def _message(conn, dialog: dict, text: str, kind: str = "q", ref: int = 0) -> str:
    where = bot.TRANSPORTS.get(dialog["transport"], dialog["transport"])
    if kind in ("order", "lead"):
        return text
    if kind == "cancel":
        return ("🚫 Покупатель просит отменить заказ №%d (бот %s, %s). Бот заказ не отменял: свяжитесь с покупателем и при необходимости "
                "отмените заказ в панели." % (ref, where, who(dialog)))
    if kind == "photo":
        return "📷 Фото из бота %s от %s%s\n\n%s" % (where, who(dialog), (":\n" + text) if text else "", REPLY_HINT)
    head = ("❓ Вопрос по заказу №%d из бота %s от %s" % (ref, where, who(dialog))) if ref else ("❓ Вопрос из бота %s от %s" % (where, who(dialog)))
    return "%s:\n%s\n\n%s" % (head, text or "—", REPLY_HINT)


def _keys(conn, base: str, kind: str, ref: int, dialog_id: int) -> list:
    from . import bot_setup
    row = []
    if kind in ANSWERED or (kind == "cancel" and bot_setup.on(conn, "ask")):    # the answer back to the bot works while «ask» is on
        row.append({"text": "Ответить", "callback_data": "botq:%d" % dialog_id})
    if base:
        if kind == "lead":
            row.append({"text": "Открыть в панели", "url": "%s/b2b/requests" % base})
        elif ref and kind in ("order", "cancel", "q"):
            row.append({"text": "Открыть заказ" if kind != "order" else "Открыть в панели", "url": "%s/orders/%d" % (base, ref)})
        if kind in ANSWERED:
            row.append({"text": "Открыть в панели" if not ref else "Переписка", "url": "%s/chats/bot/%d" % (base, dialog_id)})
    return [row] if row else []


def _photo_bytes(conn, box, http: Transport, file_id: str) -> Optional[bytes]:
    """The photo of the buyer by the bot of the buyers (getFile, then the file); None — not got (no token, too big, no network)."""
    from . import bot_telegram, tg_route
    seller = bot_telegram.token(conn, box)
    if not seller or not file_id:
        return None
    try:
        info = bot_telegram.call(http, seller, "getFile", {"file_id": file_id}) or {}
        path = str(info.get("file_path") or "")
        if not path or int(info.get("file_size") or 0) > PHOTO_MAX:
            return None
        status, _h, body = tg_route.call(http, "GET", "file/bot%s/%s" % (seller, path), {}, None)
    except Exception:                                       # noqa: BLE001 - no network, refused: the text instead (never the token)
        return None
    if status != 200 or not body or len(body) > PHOTO_MAX:
        return None
    return bytes(body)


def _send_photo(conn, box, http: Transport, token: str, chat: str, file_id: str, raw: Optional[bytes], caption: str, markup) -> int:
    """sendPhoto by the bot of the notifications: the file_id itself when it is the same bot, else the bytes (multipart). 0 — not sent."""
    from . import messenger_tg, tg_route
    caption = caption[:CAPTION_MAX]
    if _same(conn, box, token):
        payload = {"chat_id": chat, "photo": file_id, "caption": caption}
        if markup:
            payload["reply_markup"] = markup
        status, data = messenger_tg._api(http, token, "sendPhoto", payload)
    else:
        if raw is None:
            return 0
        boundary = "botphoto" + secrets.token_hex(12)
        fields = [("chat_id", str(chat)), ("caption", caption)] + ([("reply_markup", json.dumps(markup, ensure_ascii=False))] if markup else [])
        parts = [('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, k, v)).encode("utf-8") for k, v in fields]
        parts.append(('--%s\r\nContent-Disposition: form-data; name="photo"; filename="photo.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'
                      % boundary).encode("utf-8"))
        parts += [raw, b"\r\n", ("--%s--\r\n" % boundary).encode("utf-8")]
        try:
            status, _h, body = tg_route.call(http, "POST", "bot%s/sendPhoto" % token, {"Content-Type": "multipart/form-data; boundary=" + boundary},
                                             b"".join(parts))
            data = json.loads(body.decode("utf-8"))
        except Exception:                                   # noqa: BLE001 - no network or not JSON
            return 0
    if status != 200 or not isinstance(data, dict) or not data.get("ok"):
        return 0
    return int((data.get("result") or {}).get("message_id") or 0)


def warning(conn, box) -> str:
    """The line of «Ответы и заказ» when the messages of the bot to the staff reach nobody's Telegram (they stay in the bell): no person
    chosen, no Telegram of the person, no bot of the notifications. '' — all is well (or nothing of it is switched on)."""
    from . import bot_setup, messenger_tg
    if not (bot_setup.on(conn, "staff") or bot_setup.on(conn, "ask")):
        return ""
    from . import site_api
    chosen = bot.manager(conn)
    chosen_ok = bool(chosen) and chosen in {m["login"] for m in site_api.managers(conn)}
    people = bot.recipients(conn)
    with_tg = [p for p in people if messenger_tg.chats_of(conn, p)]
    lines = []
    if not chosen_ok:
        lines.append("Ответственный за заявки бота не выбран: сообщения получают ответственные за заявки сайта. Выбрать — «Подключения → "
                     "Боты» → «Ответственный за заявки бота».")
    if not messenger_tg._token(conn, box):
        lines.append("Бот уведомлений не настроен («Подключения → Telegram»): заказы, заявки и вопросы из бота — только в колокольчике.")
    elif not with_tg:
        lines.append("У ответственного не подключён Telegram: заказы, заявки и вопросы из бота — только в колокольчике. Подключить — "
                     "«Настройки → Уведомления» (Telegram сотрудника).")
    return " ".join(lines)


def forward_tick(conn, box, now: str, http: Transport = urllib_transport) -> int:
    """The questions waiting → Telegram. The messages sent. Never raises."""
    try:
        return _forward(conn, box, now, http)
    except Exception as err:                                # noqa: BLE001 - never raises
        conn.rollback()
        print("предупреждение: вопросы из бота менеджеру не отправлены (%s)" % type(err).__name__, file=sys.stderr)
        return 0


def _forward(conn, box, now: str, http: Transport) -> int:
    from . import messenger_tg, users
    if not conn.execute("SELECT 1 FROM bot_ask WHERE sent_at = '' LIMIT 1").fetchone():
        return 0
    kinds = sorted(allowed(conn))                           # switched off meanwhile: what waits of that kind is never sent later
    conn.execute("UPDATE bot_ask SET sent_at = 'off' WHERE sent_at = '' AND kind NOT IN (%s)" % ",".join("?" * len(kinds)), kinds)
    conn.commit()
    if not kinds:
        return 0
    since = (datetime.fromisoformat(now[:19]) - timedelta(hours=KEEP_HOURS)).isoformat(timespec="seconds")
    conn.execute("UPDATE bot_ask SET sent_at = 'old' WHERE sent_at = '' AND at < ?", (since,))
    conn.commit()
    token = messenger_tg._token(conn, box)
    if not token:
        return 0
    logins = bot.recipients(conn)
    answering = [(login, chat) for login in logins if messenger_tg.can_answer(conn, login) for chat in messenger_tg.chats_of(conn, login)]
    told = [(login, chat) for login in logins if users.exists(conn, login) and users.is_active(conn, login)    # a news: no right to answer needed
            for chat in messenger_tg.chats_of(conn, login)]
    base = messenger_tg._base(conn)
    sent = 0
    for rid, dialog_id, text, tries, kind, ref, file in conn.execute(
            "SELECT id, dialog_id, text, tries, kind, ref, file FROM bot_ask WHERE sent_at = '' ORDER BY id LIMIT ?", (BATCH,)).fetchall():
        people = answering if kind in ANSWERED else told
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
        keys = _keys(conn, base, kind, int(ref or 0), dialog_id)
        markup = {"inline_keyboard": keys} if keys else None
        replies = any(k.get("callback_data") for r in keys for k in r)
        body = _message(conn, dialog, text, kind, int(ref or 0))
        raw, lost = None, False
        if kind == "photo" and not _same(conn, box, token):     # another bot: downloaded once for all the people
            raw = _photo_bytes(conn, box, http, file)
            if raw is None and tries + 1 < TRIES:           # given back: tried again on the next minute
                conn.execute("UPDATE bot_ask SET sent_at = '', tries = tries + 1 WHERE id = ?", (rid,))
                conn.commit()
                continue
            lost = raw is None
        got_any = False
        for login, chat in people:
            if kind == "photo":
                got = 0 if lost else _send_photo(conn, box, http, token, chat, file, raw, body, markup)
                if not got and lost:                        # the photo could not be taken: told in words, the answer still works
                    got = messenger_tg._say(http, token, chat, body.replace("📷 Фото", "📷 Покупатель прислал фото (переслать не удалось; "
                                                                             "попросите прислать ещё раз)", 1), markup)
            else:
                got = messenger_tg._say(http, token, chat, body, markup)
            if got:
                got_any = True
                if replies:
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


def _same(conn, box, token: str) -> bool:
    """The bot of the buyers is the bot of the notifications (one token): its file_id is good as it is."""
    from . import bot_telegram
    return bot_telegram.token(conn, box) == token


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


def rows(conn) -> List[dict]:
    keys = ("id", "dialog_id", "text", "sent_at", "kind", "ref", "file", "tries")
    return [dict(zip(keys, r)) for r in conn.execute("SELECT %s FROM bot_ask ORDER BY id" % ", ".join(keys)).fetchall()]
