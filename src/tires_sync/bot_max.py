"""The Max transport of the bot-seller (bot.py; the owner 2026-12-08: «Max — так же, после добавления аккаунта в админке»): the same engine,
the messages drawn with Max's buttons. The token of the bot in «Подключения → Боты» (the panel's secrets, kind «bot_max»); no token or
the bot off: nothing is sent and the webhook answers 404.

Max Bot API (dev.max.ru; the fields as the official Go client max-bot-api-client-go has them, 2026-12): the address
https://platform-api.max.ru (another one may be set in the settings: Max moves its hosts), the token in the header Authorization.
POST /messages?user_id=<id> {"text", "attachments": [{"type": "inline_keyboard", "payload": {"buttons": [[{"type": "callback", "text",
"payload"}]]}}, {"type": "image", "payload": {"url"}}]}; a button {"type": "request_contact", "text"} asks the buyer's number;
POST /answers?callback_id=<id> {"notification"}; POST /subscriptions {"url", "update_types", "secret"} and DELETE /subscriptions?url=…
(the webhook; Max sends the secret in the header X-Max-Bot-Api-Secret); GET /me. An update: {"update_type": "message_created",
"timestamp", "message": {"sender": {"user_id", "name", "username"}, "recipient": {"chat_id", "chat_type", "user_id"}, "body": {"mid",
"text", "attachments": [{"type": "contact", "payload": {"vcf_info", "max_info"}}]}}} or {"update_type": "message_callback",
"callback": {"callback_id", "payload", "user"}, "message": {...}}; «bot_started» {"chat_id", "user", "payload"} — the buyer pressed
«Начать», "payload" — the mark of the link max.ru/<бот>?start=<метка> (read as «/start <метка>»: size-…, kanal, partner). Only the dialogs
(chat_type «dialog») are read; the bot answers a buyer by his user_id.

What the owner needs: a bot of Max is made only by a verified organization, ИП or самозанятый on the platform «MAX для партнёров», after
the bot passes moderation; then its token goes here."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from typing import Optional, Tuple
from urllib.parse import quote

from . import bot, connections, store
from .secretbox import SecretKeyError
from .transport import Transport, urllib_transport

KIND = "bot_max"
HOOK_PATH = "/hook/max/"
HOOK_KEY = "bot_max_hook"
API = "https://platform-api.max.ru"
MAX_BODY = 64 * 1024
TOKEN = re.compile(r"^[A-Za-z0-9_\-.:]{20,300}$")
SECRET = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
TEXT_LIMIT = 4000
PHONE = re.compile(r"TEL[^:\n]*:([+\d][\d\s()\-]{6,20})", re.IGNORECASE)


class MaxError(bot.SendError):
    pass


def config(conn) -> dict:
    return connections.get_config(conn, KIND, 0)


def is_on(conn) -> bool:
    return bool(config(conn).get("on"))


def api_base(conn) -> str:
    base = str(config(conn).get("api") or "").strip().rstrip("/")
    return base if base.startswith("https://") else API


def token(conn, box) -> str:
    if box is None:
        return ""
    try:
        return connections.get_secret(conn, box, KIND, 0, "bot_token") or ""
    except SecretKeyError:
        return ""


def save_token(conn, box, value: str, now: str, author: str) -> None:
    value = str(value or "").strip()
    if not TOKEN.match(value):
        raise ValueError("Токен бота Max: так, как его дала платформа MAX для партнёров.")
    connections.set_secret(conn, box, KIND, 0, "bot_token", value, now, author)


def save_api(conn, value: str, now: str, author: str) -> None:
    value = str(value or "").strip().rstrip("/")
    if value and not re.match(r"^https://[A-Za-z0-9.-]+\.[A-Za-z]{2,}$", value):
        raise ValueError("Адрес API Max: https://имя-сервера, без пути.")
    _set_config(conn, now, author, api=value)


def _set_config(conn, now: str, author: str, **changes) -> None:
    data = config(conn)
    data.update(changes)
    connections.set_config(conn, KIND, 0, data, now, author)


def call(http: Transport, base: str, tok: str, method: str, path: str, payload=None):
    if not tok:
        raise MaxError("Бот Max не настроен: нет токена.")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Authorization": tok}
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        status, _h, raw = http(method, base + path, headers, body)
    except OSError:
        raise MaxError("Max недоступен: нет связи с сервером.") from None
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeError, AttributeError):
        data = {}
    if status != 200 or (isinstance(data, dict) and data.get("success") is False):
        text = str((data or {}).get("message") or "")[:200].replace(tok, "***") if isinstance(data, dict) else ""
        raise MaxError("Max отклонил запрос (код %s)%s." % (status, (": " + text) if text else ""))
    return data


def attachments(out: bot.Out) -> list:
    found = []
    photo = str(out.get("photo") or "")
    if photo.startswith("https://"):
        found.append({"type": "image", "payload": {"url": photo}})
    rows = [[({"type": "link", "text": label[:64], "url": data} if str(data).startswith("https://") else
              {"type": "callback", "text": label[:64], "payload": data[:64]}) for label, data in row] for row in (out.get("buttons") or []) if row]
    if out.get("ask_phone"):
        rows = [[{"type": "request_contact", "text": "📞 Отправить мой номер"}]] + rows
    elif out.get("menu") and not rows:                   # Max has no keyboard under the chat: the menu as buttons of the message
        codes = {label: code for code, label in bot.MENU_DATA.items()}
        menu = out.get("menu_rows") or [[(label, codes[label]) for label in row] for row in bot.MENU]
        rows = [[{"type": "callback", "text": label, "payload": code} for label, code in row] for row in menu]
    if rows:
        found.append({"type": "inline_keyboard", "payload": {"buttons": rows}})
    return found


def send(http: Transport, base: str, tok: str, user_id: str, out: bot.Out) -> None:
    """One message to a buyer by his user_id; a photo Max cannot take: the text with the buttons alone."""
    text = str(out.get("text") or "")[:TEXT_LIMIT]
    found = attachments(out)
    if out.get("edit_id"):                               # a button of the catalog: the message it was under is edited (PUT), else a new one
        try:
            call(http, base, tok, "PUT", "/messages?message_id=%s" % quote(str(out["edit_id"]), safe=""), {"text": text, "attachments": found})
            return
        except MaxError:
            pass
    path = "/messages?user_id=%s" % quote(str(user_id), safe="")
    try:
        call(http, base, tok, "POST", path, {"text": text, "attachments": found})
        return
    except MaxError:
        if not any(a["type"] == "image" for a in found):
            raise
    call(http, base, tok, "POST", path, {"text": text, "attachments": [a for a in found if a["type"] != "image"]})


def sender(conn, box, http: Transport = urllib_transport) -> Optional[bot.Sender]:
    tok = token(conn, box)
    if not tok or not is_on(conn):
        return None
    base = api_base(conn)
    return lambda chat_id, out: send(http, base, tok, chat_id, out)


def _person(user) -> dict:
    user = user if isinstance(user, dict) else {}
    name = str(user.get("name") or " ".join(p for p in (str(user.get("first_name") or ""), str(user.get("last_name") or "")) if p)).strip()
    return {"name": name, "username": str(user.get("username") or "")}


def phone_of(attachments_) -> str:
    """The number of a contact the buyer sent (its vCard «TEL…:»), '' when none."""
    for a in attachments_ or []:
        if isinstance(a, dict) and a.get("type") == "contact":
            payload = a.get("payload") or {}
            found = PHONE.search(str(payload.get("vcf_info") or ""))
            if found:
                return found.group(1).strip()
            info = payload.get("max_info") or payload.get("tam_info") or {}
            if isinstance(info, dict) and info.get("phone"):
                return str(info["phone"])
    return ""


def event_of(update: dict) -> Optional[Tuple[str, dict, str]]:
    """(the buyer's user_id, the event for bot.handle, the id of a pressed button) of an update; None: nothing for the bot."""
    if not isinstance(update, dict):
        return None
    kind = update.get("update_type")
    if kind == "message_callback":
        cb = update.get("callback") or {}
        user = cb.get("user") or {}
        if not user.get("user_id"):
            return None
        mid = ((update.get("message") or {}).get("body") or {}).get("mid")
        return str(user["user_id"]), dict(_person(user), data=str(cb.get("payload") or ""), message_id=mid), str(cb.get("callback_id") or "")
    if kind == "bot_started":
        user = update.get("user") or {}
        if not user.get("user_id"):
            return None
        mark = str(update.get("payload") or "").strip()[:128]      # the deep link max.ru/<бот>?start=<метка> (BotStartedUpdate.payload)
        return str(user["user_id"]), dict(_person(user), text=("/start " + mark) if mark else "/start"), ""
    if kind != "message_created":
        return None
    msg = update.get("message") or {}
    if (msg.get("recipient") or {}).get("chat_type") not in (None, "dialog"):
        return None
    sender_ = msg.get("sender") or {}
    if not sender_.get("user_id") or sender_.get("is_bot"):
        return None
    body = msg.get("body") or {}
    event = _person(sender_)
    phone = phone_of(body.get("attachments"))
    if phone:
        event["phone"] = phone
    else:
        event["text"] = str(body.get("text") or "")
    return str(sender_["user_id"]), event, ""


def update_id(update: dict) -> str:
    """Max has no id of an update: the message's mid, or the callback's id, or the moment with the user."""
    if not isinstance(update, dict):
        return ""
    if update.get("callback"):
        cid = (update.get("callback") or {}).get("callback_id")
        return ("cb:" + str(cid)) if cid else ""
    mid = ((update.get("message") or {}).get("body") or {}).get("mid")
    if mid:
        return "m:" + str(mid)
    stamp, user = update.get("timestamp"), (update.get("user") or {}).get("user_id")
    return "t:%s:%s" % (stamp, user) if stamp and user else ""      # no id: never taken for a repeat


def answer_button(http: Transport, base: str, tok: str, callback_id: str) -> None:
    if callback_id:
        try:
            call(http, base, tok, "POST", "/answers?callback_id=%s" % quote(callback_id, safe=""), {"notification": ""})
        except MaxError:
            pass


def _hook_url(conn, box) -> str:
    """The address Max was subscribed to (to unsubscribe it), '' when none or unreadable."""
    if box is None:
        return ""
    try:
        return connections.get_secret(conn, box, KIND, 0, "hook_url") or ""
    except SecretKeyError:
        return ""


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def hook_ok(conn, secret: str, header: str) -> bool:
    stored = store.get_state(conn, HOOK_KEY) or ""
    if not stored or not SECRET.match(secret or "") or not is_on(conn):
        return False
    return hmac.compare_digest(_hash(secret), stored) and hmac.compare_digest((header or "").encode("utf-8"), secret.encode("utf-8"))


def turn_on(conn, box, base: str, now: str, author: str, http: Transport = urllib_transport) -> str:
    base = str(base or "").rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("Адрес панели снаружи должен начинаться с https://.")
    tok = token(conn, box)
    if not tok:
        raise ValueError("Сначала сохраните токен бота Max.")
    api = api_base(conn)
    me = call(http, api, tok, "GET", "/me") or {}
    old = _hook_url(conn, box)
    if old:
        try:
            call(http, api, tok, "DELETE", "/subscriptions?url=%s" % quote(old, safe=""))
        except MaxError:
            pass
    secret = secrets.token_urlsafe(32)
    url = base + HOOK_PATH + secret
    call(http, api, tok, "POST", "/subscriptions", {"url": url, "update_types": ["message_created", "message_callback", "bot_started"],
                                                    "secret": secret})
    store.set_state(conn, HOOK_KEY, _hash(secret))
    connections.set_secret(conn, box, KIND, 0, "hook_url", url, now, author)      # the address holds the secret: kept encrypted
    name = str(me.get("username") or me.get("name") or "") if isinstance(me, dict) else ""
    _set_config(conn, now, author, on=True, username=name, hook_at=now)
    return name


def turn_off(conn, box, now: str, author: str, http: Transport = urllib_transport) -> None:
    tok = token(conn, box)
    old = _hook_url(conn, box)
    store.set_state(conn, HOOK_KEY, "")
    _set_config(conn, now, author, on=False)
    if tok and old:
        try:
            call(http, api_base(conn), tok, "DELETE", "/subscriptions?url=%s" % quote(old, safe=""))
        except MaxError:
            pass


def take(conn, update: dict, now: str, load: bot.Loader, send_fn: bot.Sender, answer=None, dedupe: bool = True, before_send=None) -> int:
    """dedupe=False: the repeats are already kept off by bot_inbox (the webhook)."""
    uid = update_id(update)
    found = event_of(update)
    if found is None or (dedupe and uid and bot.seen(conn, "max", uid, now)):
        return 0
    user_id, event, callback_id = found
    if answer and callback_id:
        answer(callback_id)
    d, outs = bot.handle(conn, "max", user_id, event, now, load)
    if before_send is not None:                         # bot_inbox: the answers kept before the first is sent (a restart sends the rest)
        send_fn = before_send(d, outs, send_fn)
    return bot.deliver(conn, d, outs, send_fn, now)
