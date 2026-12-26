"""The Telegram transport of the bot-seller (bot.py): the token in «Подключения → Боты» (the panel's secrets, kind «bot_tg»), the webhook
Telegram calls (/hook/telegram/<secret>, checked by the hash of the secret and the header X-Telegram-Bot-Api-Secret-Token), the messages
drawn with Telegram's buttons. No token or the bot off: nothing is sent and the webhook answers 404.

Why a webhook and not a reading: the server has a public https address (the webhooks of Avito and VK live there already), an answer comes
at once and no process waits on Telegram. «Включить бота» sets the webhook (setWebhook), «Выключить» removes it (deleteWebhook).
On the owner's computer Telegram is reached only through his proxy: urllib reads HTTPS_PROXY by itself (transport.urllib_transport).

Telegram Bot API (core.telegram.org/bots/api): sendMessage / sendPhoto (photo by its https link, caption ≤ 1024), reply_markup —
inline_keyboard [[{text, callback_data ≤ 64 bytes}]] or a keyboard with {text, request_contact} (the buyer sends the own number),
answerCallbackQuery, setWebhook {url, secret_token, allowed_updates, drop_pending_updates}, deleteWebhook, getMe. An update: {update_id,
message: {chat: {id, type}, from: {first_name, last_name, username}, text, contact: {phone_number, user_id}}} or {update_id,
callback_query: {id, data, from, message: {chat}}}. Only the private chats are read."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from typing import Optional, Tuple

from . import bot, connections, store, tg_route
from .secretbox import SecretKeyError
from .transport import Transport, urllib_transport

KIND = "bot_tg"
HOOK_PATH = "/hook/telegram/"
HOOK_KEY = "bot_tg_hook"                # app_state: sha256 of the secret of the webhook's address ('' — none)
MAX_BODY = 64 * 1024
TOKEN = re.compile(r"^[0-9]{5,15}:[A-Za-z0-9_-]{30,60}$")
SECRET = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
TEXT_LIMIT, CAPTION_LIMIT = 4000, 1024


class TelegramError(bot.SendError):
    pass


# ---- the settings --------------------------------------------------------------------------------------------------------------------

def config(conn) -> dict:
    return connections.get_config(conn, KIND, 0)


def is_on(conn) -> bool:
    return bool(config(conn).get("on"))


def token(conn, box) -> str:
    """The token, '' when none or unreadable (never raises)."""
    if box is None:
        return ""
    try:
        return connections.get_secret(conn, box, KIND, 0, "bot_token") or ""
    except SecretKeyError:
        return ""


def save_token(conn, box, value: str, now: str, author: str) -> None:
    value = str(value or "").strip()
    if not TOKEN.match(value):
        raise ValueError("Токен бота: так, как его дал @BotFather (цифры, двоеточие, буквы).")
    connections.set_secret(conn, box, KIND, 0, "bot_token", value, now, author)


def _set_config(conn, now: str, author: str, **changes) -> None:
    data = config(conn)
    data.update(changes)
    connections.set_config(conn, KIND, 0, data, now, author)


# ---- the API -------------------------------------------------------------------------------------------------------------------------

def call(http: Transport, tok: str, method: str, payload: Optional[dict] = None):
    """POST to the bot API, the result; any failure is a TelegramError that never carries the token."""
    if not TOKEN.match(tok or ""):
        raise TelegramError("Telegram-бот не настроен: нет токена.")
    body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    try:
        status, _h, raw = tg_route.call(http, "POST", "bot%s/%s" % (tok, method), {"Content-Type": "application/json"}, body)   # relay / proxy
    except OSError:
        raise TelegramError("Telegram недоступен: нет связи с сервером.") from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, AttributeError):
        data = {}
    if status != 200 or not data.get("ok"):
        text = str(data.get("description") or "")[:200].replace(tok, "***")
        raise TelegramError("Telegram отклонил запрос %s (код %s)%s." % (method, status, (": " + text) if text else ""))
    return data.get("result")


def button(label: str, data: str) -> dict:
    """A button under a message: a link («Маршрут»: data is an https address) or a press (callback_data ≤ 64 bytes)."""
    if str(data).startswith("https://"):
        return {"text": label[:64], "url": data}
    return {"text": label[:64], "callback_data": data[:64]}


def markup(out: bot.Out) -> Optional[dict]:
    if out.get("ask_phone"):
        rows = [[{"text": "📞 Отправить мой номер", "request_contact": True}]]
        if out.get("consent"):                             # the contacts «as in other bots»: the text of the consent beside the number
            from . import bot_contacts
            rows.append([{"text": bot_contacts.CONSENT_LABEL}])
        return {"keyboard": rows, "resize_keyboard": True, "one_time_keyboard": True}
    rows = [[button(label, data) for label, data in row] for row in (out.get("buttons") or []) if row]
    if rows:
        return {"inline_keyboard": rows}
    if out.get("menu") or out.get("remove_kb"):           # the menu under the chat (it also takes the place of the phone's keyboard)
        return menu_keyboard(out)
    return None


MENU_KEYBOARD = {"keyboard": [[{"text": label} for label in row] for row in bot.MENU], "resize_keyboard": True, "is_persistent": True}


def menu_keyboard(out: bot.Out) -> dict:
    """The menu under the chat: the catalog's own (bot_catalog.menu_rows: [(label, code)]) when given, else the one of before."""
    rows = out.get("menu_rows")
    if not rows:
        return MENU_KEYBOARD
    return {"keyboard": [[{"text": label} for label, _code in row] for row in rows], "resize_keyboard": True, "is_persistent": True}


def _edit(http: Transport, tok: str, chat_id: str, out: bot.Out, reply: Optional[dict]) -> bool:
    """A button of the catalog: the message it was under is edited (editMessageText / editMessageMedia). True — done; False — it could not
    be (a text to a photo, too old, deleted): that message is removed and a new one is sent."""
    raw = str(out.get("edit_id") or "")
    if not raw or not reply or "inline_keyboard" not in reply:
        return False
    mid = int(raw) if raw.isdigit() else raw
    text = str(out.get("text") or "")
    photo = str(out.get("photo") or "")
    try:
        if photo.startswith("https://") and len(text) <= CAPTION_LIMIT:
            call(http, tok, "editMessageMedia", {"chat_id": chat_id, "message_id": mid, "reply_markup": reply,
                                                 "media": {"type": "photo", "media": photo, "caption": text}})
        else:
            call(http, tok, "editMessageText", {"chat_id": chat_id, "message_id": mid, "text": text[:TEXT_LIMIT], "reply_markup": reply,
                                                "disable_web_page_preview": True})
        return True
    except TelegramError as err:
        if "not modified" in str(err):
            return True
    try:
        call(http, tok, "deleteMessage", {"chat_id": chat_id, "message_id": mid})
    except TelegramError:
        pass
    return False


def send(http: Transport, tok: str, chat_id: str, out: bot.Out) -> None:
    """One message of the bot: a photo with its caption when it has an https photo (a photo Telegram cannot take: the text alone)."""
    reply = markup(out)
    if out.get("remove_kb") and reply and "inline_keyboard" in reply:          # the keyboard of the phone goes first, then the buttons
        call(http, tok, "sendMessage", {"chat_id": chat_id, "text": "Номер получен.", "reply_markup": menu_keyboard(out)})
    if out.get("edit_id") and _edit(http, tok, chat_id, out, reply):
        return
    text = str(out.get("text") or "")
    photo = str(out.get("photo") or "")
    if photo.startswith("https://") and len(text) <= CAPTION_LIMIT:
        payload = {"chat_id": chat_id, "photo": photo, "caption": text}
        if reply:
            payload["reply_markup"] = reply
        try:
            call(http, tok, "sendPhoto", payload)
            return
        except TelegramError:
            pass
    if not text:
        return
    payload = {"chat_id": chat_id, "text": text[:TEXT_LIMIT], "disable_web_page_preview": True}
    if reply:
        payload["reply_markup"] = reply
    call(http, tok, "sendMessage", payload)


def sender(conn, box, http: Transport = urllib_transport) -> Optional[bot.Sender]:
    """The sender of the bot, None while it is off or has no token."""
    tok = token(conn, box)
    if not tok or not is_on(conn):
        return None
    return lambda chat_id, out: send(http, tok, chat_id, out)


def event_of(update: dict) -> Optional[Tuple[str, dict, str]]:
    """(chat id, the event for bot.handle, the id of a pressed button to answer) of an update; None: nothing for the bot (a group, a channel,
    an edit)."""
    if not isinstance(update, dict):
        return None
    query = update.get("callback_query")
    if isinstance(query, dict):
        msg = query.get("message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") != "private" or chat.get("id") is None:
            return None
        return str(chat["id"]), dict(_person(query.get("from")), data=str(query.get("data") or ""), label=_label(msg, query.get("data")),
                                     message_id=msg.get("message_id")), str(query.get("id") or "")
    msg = update.get("message")
    if not isinstance(msg, dict):
        return None
    chat = msg.get("chat") or {}
    if chat.get("type") != "private" or chat.get("id") is None:
        return None
    event = _person(msg.get("from"))
    contact = msg.get("contact")
    if isinstance(contact, dict) and contact.get("phone_number"):
        event["phone"] = str(contact["phone_number"])
        sender_id = (msg.get("from") or {}).get("id")      # the own number: contact.user_id == from.id (another's has another or none)
        event["contact_own"] = sender_id is not None and contact.get("user_id") is not None and str(contact["user_id"]) == str(sender_id)
    elif isinstance(msg.get("photo"), list) and msg["photo"]:
        best = photo_of(msg["photo"])                       # a photo of the buyer (bot.handle → bot_ask, the switch «photos»)
        if best:
            event["photo"] = best
            event["caption"] = str(msg.get("caption") or "")
        else:
            event["text"] = ""
    else:
        event["text"] = str(msg.get("text") or "")
    return str(chat["id"]), event, ""


PHOTO_PICK = 5 * 1024 * 1024        # the largest size of the photo not above this (the notifications' sendPhoto takes ≤ 10 MB)


def photo_of(sizes: list) -> str:
    """The file_id of the largest size of a photo (Telegram gives several) within PHOTO_PICK; '' — none."""
    good = [p for p in sizes if isinstance(p, dict) and p.get("file_id") and int(p.get("file_size") or 0) <= PHOTO_PICK]
    if not good:
        return ""
    best = max(good, key=lambda p: (int(p.get("width") or 0) * int(p.get("height") or 0), int(p.get("file_size") or 0)))
    return str(best["file_id"])[:300]


def _person(who) -> dict:
    who = who if isinstance(who, dict) else {}
    name = " ".join(p for p in (str(who.get("first_name") or ""), str(who.get("last_name") or "")) if p).strip()
    return {"name": name, "username": str(who.get("username") or "")}


def _label(msg: dict, data) -> str:
    """The text of the pressed button (for the journal), from the keyboard of the message it was under."""
    for row in ((msg.get("reply_markup") or {}).get("inline_keyboard") or []):
        for button in row or []:
            if isinstance(button, dict) and button.get("callback_data") == data:
                return str(button.get("text") or "")
    return str(data or "")


def answer_button(http: Transport, tok: str, query_id: str) -> None:
    if query_id:
        try:
            call(http, tok, "answerCallbackQuery", {"callback_query_id": query_id})
        except TelegramError:
            pass


# ---- the webhook ---------------------------------------------------------------------------------------------------------------------

def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def hook_ok(conn, secret: str, header: str) -> bool:
    """The address's secret is ours and Telegram sent the same in its header."""
    stored = store.get_state(conn, HOOK_KEY) or ""
    if not stored or not SECRET.match(secret or "") or not is_on(conn):
        return False
    return hmac.compare_digest(_hash(secret), stored) and hmac.compare_digest((header or "").encode("utf-8"), secret.encode("utf-8"))


def turn_on(conn, box, base: str, now: str, author: str, http: Transport = urllib_transport) -> str:
    """«Включить бота»: a new secret, setWebhook to <base>/hook/telegram/<secret>, the bot's name (getMe). Returns its @name."""
    base = str(base or "").rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("Адрес панели снаружи должен начинаться с https://.")
    tok = token(conn, box)
    if not tok:
        raise ValueError("Сначала сохраните токен бота.")
    me = call(http, tok, "getMe") or {}
    secret = secrets.token_urlsafe(32)
    call(http, tok, "setWebhook", {"url": base + HOOK_PATH + secret, "secret_token": secret,
                                   "allowed_updates": ["message", "callback_query"], "drop_pending_updates": True})
    store.set_state(conn, HOOK_KEY, _hash(secret))
    _set_config(conn, now, author, on=True, username=str(me.get("username") or ""), hook_at=now)
    return str(me.get("username") or "")


def turn_off(conn, box, now: str, author: str, http: Transport = urllib_transport) -> None:
    """«Выключить»: the webhook removed (when Telegram answers), the address stops answering at once."""
    tok = token(conn, box)
    store.set_state(conn, HOOK_KEY, "")
    _set_config(conn, now, author, on=False)
    if tok:
        try:
            call(http, tok, "deleteWebhook", {"drop_pending_updates": True})
        except TelegramError:
            pass


def take(conn, update: dict, now: str, load: bot.Loader, send_fn: bot.Sender, answer=None, dedupe: bool = True, before_send=None) -> int:
    """One update of the webhook: a repeat is skipped, the event goes to the engine, the answers are sent and kept. The messages sent.
    dedupe=False: the repeats are already kept off by bot_inbox (the webhook), the mark of bot_seen is not set before the answer."""
    uid = update.get("update_id") if isinstance(update, dict) else None
    if uid is None or (dedupe and bot.seen(conn, "tg", str(uid), now)):
        return 0
    found = event_of(update)
    if found is None:
        return 0
    chat_id, event, query = found
    if answer and query:
        answer(query)
    d, outs = bot.handle(conn, "tg", chat_id, event, now, load)
    if before_send is not None:                         # bot_inbox: the answers kept before the first is sent (a restart sends the rest)
        send_fn = before_send(d, outs, send_fn)
    return bot.deliver(conn, d, outs, send_fn, now)
