"""«Настройки → Уведомления → Каналы» (the owner 2026-12-10): where the office's news go besides the panel's own Telegram of before.

Four channels, each with its recipients and its table of switches (what goes there):
- «Telegram-бот»: the owner's own bot (e.g. the bot of the site's requests), its token kept encrypted; none — the panel's bot of
  «Подключения → Telegram». The chat ids: «Получить chat id» reads getUpdates (a person writes /start to the bot first). Every call goes
  along the route of tg_route (the relay), as notify.py.
- «ВКонтакте»: the messages of the community (the key of «Подключения → ВКонтакте», as vk_send to the points); recipients are the numbers
  of the VK pages (the community writes only to who wrote to it).
- «Max»: the bot of «Подключения → Боты → Max» (bot_max; or an own token), the recipients' user_id.
- «WhatsApp»: no sending without a paid gateway; the address of its API and its key are kept, the channel stays off by default and
  sends nothing: the choice of the provider is to be made (nothing invented here).

The news (EVENTS): a new order by its source (Avito with the account, the site, the bot, B2B), a new request (a call back from the site,
«Стать партнёром»), a client handed over by a point, «Списание КМ», the critical news (critical.tell), the period report. Each message of
a new order or request says where it came from: «Авито (аккаунт N)», «Сайт», «Бот Telegram», «B2B: клиент», «Передала точка X».

Only the new: every source has its cursor (app_state); the first look only remembers where it is, so switching a channel on never sends
the past (and a long pause sends at most BATCH messages and one «и ещё N»). The panel's Telegram of before (telegram_news, order_notify,
critical) is untouched: its people and switches stay as they were; the table shows it as the row «Telegram панели».
Nothing here raises to its caller: a failed sending is printed and kept as the channel's last result."""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from . import connections, store
from .secretbox import SecretKeyError
from .transport import Transport, urllib_transport

KIND = "notify_channels"            # the connection setting: {"channels": {name: {...}}}
SECRET = "notify_channel"           # the secrets: "<name>_token" (telegram, max), "whatsapp_key"
UPTO = "notify_ch_upto:"            # app_state: "<UPTO><source>" -> the last id passed on
LAST = "notify_ch_last:"            # app_state: "<LAST><channel>" -> JSON {"at", "ok", "text"} of the last sending
BATCH = 10                          # at most this many messages of one source per look; the rest is one line «и ещё N»

CHANNELS: Dict[str, str] = {"telegram": "Telegram-бот", "vk": "ВКонтакте", "max": "Max", "whatsapp": "WhatsApp"}
EVENTS: List[Tuple[str, str]] = [
    ("order_avito", "Новый заказ: Авито"),
    ("order_site", "Новый заказ: сайт"),
    ("order_bot", "Новый заказ: бот (Telegram, Max)"),
    ("order_b2b", "Новый B2B-заказ"),
    ("request", "Новая заявка или перезвон"),
    ("handover", "Точка передала клиента"),
    ("km", "Списание КМ"),
    ("critical", "Критичное: Авито не принял (402), не ушло клиенту, фид, сбои"),
    ("report", "Отчёт за период"),
    ("tiktak", "Автодействие Тик-Так (сообщение сотруднику)"),
]
EVENT_NAMES = dict(EVENTS)
WHATSAPP_NOTE = "Нужен платный сервис-шлюз WhatsApp; выбор провайдера — уточняется. Пока ничего не отправляется."
_TG_CHAT = re.compile(r"^(-?\d{1,20}|@[A-Za-z0-9_]{5,32})$")
_DIGITS = re.compile(r"^\d{1,20}$")
_PHONE = re.compile(r"^\+?\d{10,15}$")
_TG_TOKEN = re.compile(r"^[0-9]+:[A-Za-z0-9_-]{10,}$")


class ChannelError(Exception):
    pass


# ---- the settings ---------------------------------------------------------------------------------------------------------------------

def _all(conn) -> dict:
    found = connections.get_config(conn, KIND, 0).get("channels")
    return found if isinstance(found, dict) else {}


def get(conn, name: str) -> dict:
    """The channel's settings: {"on", "to": [recipients], "kinds": {event: bool}, "url" (WhatsApp)}; a new channel: off, every news ticked."""
    raw = _all(conn).get(name)
    raw = raw if isinstance(raw, dict) else {}
    kinds = raw.get("kinds") if isinstance(raw.get("kinds"), dict) else {}
    return {"on": bool(raw.get("on")),
            "to": [str(x) for x in raw.get("to") or [] if str(x).strip()],
            "kinds": {k: bool(kinds.get(k, True)) for k, _ in EVENTS}, "url": str(raw.get("url") or "")}


def recipients_of(name: str, text: str) -> List[str]:
    """The recipients written one per line (or by commas): checked by the channel's own kind of address."""
    items = [x.strip() for x in re.split(r"[\s,;]+", str(text or "")) if x.strip()]
    check = {"telegram": _TG_CHAT, "vk": _DIGITS, "max": _DIGITS, "whatsapp": _PHONE}[name]
    wrong = [x for x in items if not check.match(x) or x in ("0", "-0")]
    if wrong:
        hint = {"telegram": "chat id — число (у группы с минусом) или @имя канала",
                "vk": "номер страницы ВКонтакте — только цифры", "max": "user_id в Max — только цифры",
                "whatsapp": "телефон: +7XXXXXXXXXX"}[name]
        raise ChannelError("Получатель «%s» не подходит: %s." % (wrong[0][:40], hint))
    out: List[str] = []
    for x in items:
        if x not in out:
            out.append(x)
    if len(out) > 20:
        raise ChannelError("Не больше 20 получателей у канала.")
    return out


def clean_url(value: str) -> str:
    value = str(value or "").strip()
    if value and not re.match(r"^https://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/[^\s?#]*)?$", value):
        raise ChannelError("Адрес API шлюза: https://… без «?» и «#».")
    return value


def save(conn, box, name: str, on: bool, to: List[str], kinds: Dict[str, bool], now: str, author: str, url: Optional[str] = None,
         token: Optional[str] = None) -> dict:
    """Save one channel (the journal says what changed, never a key). `token`: None or '' keeps the saved one. Turning a channel on
    sends nothing of the past: the sources' cursors are where the panel is now (look_new keeps them moving even with every channel off)."""
    if name not in CHANNELS:
        raise ChannelError("Нет такого канала.")
    old = get(conn, name)
    if on and not to:
        raise ChannelError("Чтобы включить канал, впишите хотя бы одного получателя.")
    if token:
        token = token.strip()
        if name == "telegram" and not _TG_TOKEN.match(token):
            raise ChannelError("Токен Telegram-бота: так, как его дал @BotFather (число:буквы).")
        if box is None:
            raise ChannelError("Ключи не сохраняются: мастер-ключ панели недоступен.")
        connections.set_secret(conn, box, SECRET, 0, "whatsapp_key" if name == "whatsapp" else name + "_token", token, now, author)
    new = {"on": bool(on), "to": list(to), "kinds": {k: bool(kinds.get(k)) for k, _ in EVENTS}, "url": clean_url(url) if url is not None else old["url"]}
    data = connections.get_config(conn, KIND, 0)
    channels = dict(data.get("channels")) if isinstance(data.get("channels"), dict) else {}
    channels[name] = new
    connections.set_config(conn, KIND, 0, {**data, "channels": channels}, now, author)
    store.write_audit(conn, now, author, "notify_channel", {
        "channel": name, "on": new["on"], "recipients": len(new["to"]), "token": bool(token),
        "kinds_on": [k for k, _ in EVENTS if new["kinds"][k]],
        "changed": sorted(k for k in ("on", "to", "kinds", "url") if new[k] != old[k]) + (["token"] if token else [])})
    _start_cursors(conn)
    conn.commit()
    return new


def _secret(conn, box, name: str) -> str:
    if box is None:
        return ""
    try:
        return connections.get_secret(conn, box, SECRET, 0, name) or ""
    except SecretKeyError:
        return ""


def has_own_token(conn, name: str) -> bool:
    key = "whatsapp_key" if name == "whatsapp" else name + "_token"
    return bool(conn.execute("SELECT 1 FROM secret WHERE kind = ? AND owner_id = 0 AND name = ?", (SECRET, key)).fetchone())


def _telegram_token(conn, box) -> str:
    own = _secret(conn, box, "telegram_token")
    if own or box is None:
        return own
    try:
        return connections.get_secret(conn, box, "telegram", 0, "bot_token") or ""
    except SecretKeyError:
        return ""


def last(conn, name: str) -> dict:
    try:
        found = json.loads(store.get_state(conn, LAST + name) or "{}")
    except ValueError:
        found = {}
    return found if isinstance(found, dict) else {}


def _remember(conn, name: str, now: str, ok: bool, text: str) -> None:
    try:
        store.set_state(conn, LAST + name, json.dumps({"at": now[:16].replace("T", " "), "ok": bool(ok), "text": text[:300]}, ensure_ascii=False))
        conn.commit()
    except Exception:                                             # noqa: BLE001 - only the note of the result
        _rollback(conn)


# ---- the sending ----------------------------------------------------------------------------------------------------------------------

def _send_one(conn, box, name: str, to: str, text: str, http: Transport, seed: str) -> None:
    """One message to one recipient of the channel; ChannelError (never a key in it) when it did not go."""
    if name == "telegram":
        from . import notify
        token = _telegram_token(conn, box)
        if not token:
            raise ChannelError("нет токена бота: впишите его здесь или в «Подключения → Telegram»")
        try:
            notify.send_message(token, to, text, http=http)
        except notify.NotifyError as err:
            raise ChannelError(str(err)) from None
    elif name == "vk":
        from . import vk_send
        send = vk_send.sender_for(conn, box, http=http)
        if send is None:
            raise ChannelError("нет ключа сообщества: «Подключения → ВКонтакте»")
        try:
            send(to, text, random_id=vk_send.stable_id(seed))
        except vk_send.VkError as err:
            raise ChannelError(str(err)) from None
    elif name == "max":
        from . import bot_max
        token = _secret(conn, box, "max_token") or bot_max.token(conn, box)
        if not token:
            raise ChannelError("нет токена бота Max: «Подключения → Боты» или здесь")
        try:
            bot_max.call(http, bot_max.api_base(conn), token, "POST", "/messages?user_id=%s" % to, {"text": text[:bot_max.TEXT_LIMIT]})
        except bot_max.MaxError as err:
            raise ChannelError(str(err)) from None
    else:
        raise ChannelError(WHATSAPP_NOTE)


def send(conn, box, name: str, text: str, now: str, http: Transport = urllib_transport, test: bool = False) -> dict:
    """The text to every recipient of the channel (the same text to the same recipient within the hour is a repeat: not again, except a
    test). Returns {"sent": n, "failed": [..]}; the result is kept as the channel's last one. Never raises."""
    from . import notify
    out = {"sent": 0, "failed": []}
    try:
        channel = get(conn, name)
        if not channel["to"]:
            out["failed"].append("нет получателей")
        conn.commit()                                              # no write of the base held while a service answers
    except Exception as err:                                      # noqa: BLE001
        _rollback(conn)
        out["failed"].append(type(err).__name__)
        return out
    for to in channel["to"]:
        key = "channel|%s|%s|%s" % (name, to, text)
        try:
            if not test and notify.sent_recently(conn, key, now):
                continue
            _send_one(conn, box, name, to, text, http, key + "|" + now[:13])
            if not test:
                notify.remember_sent(conn, key, now)
                conn.commit()
            out["sent"] += 1
        except ChannelError as err:
            out["failed"].append("%s: %s" % (to, err))
        except Exception as err:                                  # noqa: BLE001 - one recipient: the others still go
            _rollback(conn)
            out["failed"].append("%s: %s" % (to, type(err).__name__))
    ok = out["sent"] > 0 and not out["failed"]
    _remember(conn, name, now, ok, ("Тест: " if test else "") + ("отправлено %d" % out["sent"]) +
              ("; не ушло — %s" % "; ".join(out["failed"]) if out["failed"] else ""))
    if out["failed"] and not test:
        print("уведомления «%s»: не ушло — %s" % (CHANNELS[name], "; ".join(out["failed"])[:300]), file=sys.stderr)
    return out


def fanout(conn, box, kind: str, text: str, now: str, http: Transport = urllib_transport) -> int:
    """The news `kind` to every channel switched on with it ticked (WhatsApp sends nothing yet). Returns how many channels took it.
    Never raises."""
    took = 0
    try:
        names = [n for n in CHANNELS if n != "whatsapp" and get(conn, n)["on"] and get(conn, n)["kinds"].get(kind)]
    except Exception as err:                                      # noqa: BLE001
        _rollback(conn)
        print("уведомления по каналам: не проверено (%s)" % type(err).__name__, file=sys.stderr)
        return 0
    for name in names:
        if send(conn, box, name, text, now, http=http)["sent"]:
            took += 1
    return took


def test(conn, box, name: str, now: str, http: Transport = urllib_transport) -> dict:
    return send(conn, box, name, "Tires Sync: проверка канала «%s». Сюда будут приходить уведомления панели." % CHANNELS[name], now,
                http=http, test=True)


def chat_ids(conn, box, http: Transport = urllib_transport, token: str = "") -> List[dict]:
    """«Получить chat id»: who wrote to the bot lately (getUpdates, not acknowledged: the bot's own reading is not disturbed).
    [{"id", "name"}]. ChannelError with a plain reason (no token, a webhook is set — the site reads this bot itself)."""
    from . import tg_route
    token = (token or "").strip() or _telegram_token(conn, box)
    if not _TG_TOKEN.match(token or ""):
        raise ChannelError("Сначала впишите токен бота (или подключите бота в «Подключения → Telegram»).")
    try:
        status, _, raw = tg_route.call(http, "GET", "bot%s/getUpdates?limit=100" % token, {}, None)
    except Exception:                                             # noqa: BLE001 - never a trace with the token's address
        raise ChannelError("Telegram недоступен: нет связи (проверьте ретранслятор в «Подключения → Боты»).") from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, AttributeError):
        data = {}
    if status == 409:
        raise ChannelError("У бота включён вебхук (его читает сайт или другой сервис): chat id так не узнать. Узнайте его у @userinfobot "
                           "и впишите вручную.")
    if status != 200 or not isinstance(data, dict) or not data.get("ok"):
        raise ChannelError("Telegram не отдал сообщения бота (код %s)." % status)
    found: Dict[str, str] = {}
    for upd in data.get("result") or []:
        msg = (upd or {}).get("message") or (upd or {}).get("channel_post") or (upd or {}).get("my_chat_member") or {}
        chat = msg.get("chat") or {}
        if chat.get("id") is None:
            continue
        name = chat.get("title") or " ".join(p for p in (chat.get("first_name"), chat.get("last_name")) if p) or chat.get("username") or ""
        found[str(chat["id"])] = str(name)[:80]
    try:                                                          # the panel's bot: the minute of the chats reads it (messenger_tg) and keeps who wrote
        from . import messenger_tg
        if token == messenger_tg._token(conn, box):
            for key, value in messenger_tg.seen(conn).items():
                found.setdefault(key, value)
    except Exception:                                             # noqa: BLE001
        pass
    return [{"id": k, "name": v} for k, v in found.items()]


# ---- the news: labels and texts --------------------------------------------------------------------------------------------------------

def _base(conn, base: str = "") -> str:
    return (base or store.get_state(conn, "public_base") or "").rstrip("/")


def source_label(conn, order_id: int) -> str:
    """Where the order came from, in plain words: «Авито (аккаунт N)», «Сайт», «Бот Telegram», «B2B: клиент», «Передала точка X»."""
    row = conn.execute("SELECT source, point_id FROM order_card WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        return ""
    source, point_id = row
    if source == "site" or conn.execute("SELECT 1 FROM site_order WHERE order_id = ?", (order_id,)).fetchone():
        return "Сайт"
    if source == "shop" or conn.execute("SELECT 1 FROM shop_order WHERE order_id = ?", (order_id,)).fetchone():
        login = (conn.execute("SELECT login FROM shop_order WHERE order_id = ?", (order_id,)).fetchone() or [""])[0]
        name = (conn.execute("SELECT display_name FROM panel_user_role WHERE login = ?", (login,)).fetchone() or [""])[0] if login else ""
        return "B2B: %s" % (name or login or "клиент")
    if source == "bot":
        t = conn.execute("SELECT d.transport FROM bot_message m JOIN bot_dialog d ON d.id = m.dialog_id WHERE m.order_id = ? "
                         "ORDER BY m.id LIMIT 1", (order_id,)).fetchone()
        return "Бот Max" if t and t[0] == "max" else "Бот Telegram"
    if source == "pvz":
        name = (conn.execute("SELECT name FROM point WHERE id = ?", (point_id,)).fetchone() or [""])[0] if point_id else ""
        return "Передала точка %s" % (name or "")
    account = conn.execute("SELECT account_id FROM avito_chat WHERE order_id = ? UNION ALL SELECT account_id FROM avito_call WHERE order_id = ? "
                           "LIMIT 1", (order_id, order_id)).fetchone()
    if account:
        name = (conn.execute("SELECT name FROM account WHERE id = ?", (account[0],)).fetchone() or [""])[0]
        return "Авито (аккаунт %d%s)" % (account[0], " «%s»" % name if name else "")
    return "Авито" if source == "avito" else ""


def order_text(conn, order_id: int, base: str = "") -> str:
    from . import orders
    card = orders.get_card(conn, order_id)
    if card is None:
        return ""
    who = ", ".join(p for p in (card.get("client_name") or "", connections.format_phone(card["client_phone"]) if card.get("client_phone") else "") if p)
    items = "; ".join("%s × %s" % (i["name"], i["qty"]) for i in card.get("items") or [])[:500]
    link = _base(conn, base)
    lines = ["Новый заказ №%d — %s" % (order_id, source_label(conn, order_id) or "панель")]
    if who:
        lines.append(who)
    if items:
        lines.append(items)
    if link:
        lines.append("%s/orders/%d" % (link, order_id))
    return "\n".join(lines)


def _orders(where: str):
    def rows(conn, upto: int, top: int, base: str) -> List[Tuple[int, str]]:
        found = conn.execute("SELECT id FROM order_card c WHERE id > ? AND id <= ? AND %s "
                             "AND id NOT IN (SELECT into_order FROM order_merge) ORDER BY id" % where, (upto, top)).fetchall()
        return [(r[0], order_text(conn, r[0], base)) for r in found]
    return rows


AVITO_LINKED = ("(c.avito_chat != '' OR EXISTS (SELECT 1 FROM avito_call a WHERE a.order_id = c.id) "
                "OR EXISTS (SELECT 1 FROM avito_chat h WHERE h.order_id = c.id))")
WAIT = "notify_ch_avito_wait"       # app_state: JSON {order id: created_at} of the Avito orders not yet tied to a chat or call
WAIT_SPAN = timedelta(hours=24)     # tied later (the coordinator 2026-12-10): the news once, when tied within 24 h of the making


def _avito_orders(conn, upto: int, top: int, base: str) -> List[Tuple[int, str]]:
    """The new Avito orders: tied to a chat or call — the news now; not yet — they wait (WAIT) for the tie within WAIT_SPAN."""
    out, waiting = [], {}
    for oid, created, linked in conn.execute(
            "SELECT c.id, c.created_at, %s FROM order_card c WHERE c.id > ? AND c.id <= ? AND c.source = 'avito' "
            "AND c.id NOT IN (SELECT into_order FROM order_merge) ORDER BY c.id" % AVITO_LINKED, (upto, top)).fetchall():
        if linked:
            out.append((oid, order_text(conn, oid, base)))
        else:
            waiting[str(oid)] = str(created or "")[:19]
    if waiting:
        found = _wait_read(conn)
        old = store.get_state(conn, WAIT)
        found.update(waiting)
        _wait_write(conn, old, found)
        conn.commit()
    return out


def _wait_read(conn) -> Dict[str, str]:
    try:
        found = json.loads(store.get_state(conn, WAIT) or "{}")
    except ValueError:
        found = {}
    return {str(k): str(v) for k, v in found.items()} if isinstance(found, dict) else {}


def _wait_write(conn, old: Optional[str], new: Dict[str, str]) -> bool:
    """Write the waiting list only if nobody changed it meanwhile (of two callers one wins)."""
    value = json.dumps(new, sort_keys=True)
    if old is None:
        return conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (WAIT, value)).rowcount == 1
    return conn.execute("UPDATE app_state SET value = ? WHERE key = ? AND value = ?", (value, WAIT, old)).rowcount == 1


def _avito_tied_later(conn, now: str, base: str) -> List[Tuple[int, str]]:
    """The waiting Avito orders tied to a chat or call by now (the news once); older than WAIT_SPAN or gone — off the list, no news."""
    old = store.get_state(conn, WAIT)
    found = _wait_read(conn)
    if not found:
        return []
    border = (datetime.fromisoformat(now[:19]) - WAIT_SPAN).isoformat(timespec="seconds")
    keep, out = {}, []
    for oid, created in found.items():
        row = conn.execute("SELECT %s FROM order_card c WHERE c.id = ?" % AVITO_LINKED, (int(oid),)).fetchone()
        if row is None or created < border:
            continue
        if row[0]:
            out.append((int(oid), order_text(conn, int(oid), base)))
        else:
            keep[oid] = created
    if keep == found:
        return []
    if not _wait_write(conn, old, keep):
        conn.rollback()                                            # another caller took them
        return []
    conn.commit()
    return out


def _site_orders(conn, upto: int, top: int, base: str) -> List[Tuple[int, str]]:
    return [(r[0], order_text(conn, r[0], base)) for r in
            conn.execute("SELECT order_id FROM site_order WHERE order_id > ? AND order_id <= ? ORDER BY order_id", (upto, top)).fetchall()]


def _b2b_orders(conn, upto: int, top: int, base: str) -> List[Tuple[int, str]]:
    from . import order_arrive
    return [(r[0], order_text(conn, r[0], base)) for r in
            conn.execute("SELECT order_id FROM shop_order WHERE order_id > ? AND order_id <= ? ORDER BY order_id", (upto, top)).fetchall()
            if not order_arrive.is_rest(conn, r[0])]                   # the rest of «Получил частично» is no new order


def _callbacks(conn, upto: int, top: int, base: str) -> List[Tuple[int, str]]:
    from . import site_api
    link = _base(conn, base)
    out = []
    for cid, phone, name, comment, when in conn.execute(
            "SELECT id, phone, name, comment, when_code FROM site_callback WHERE id > ? AND id <= ? ORDER BY id", (upto, top)):
        lines = ["Новая заявка: перезвонить — Сайт", ", ".join(p for p in (name, connections.format_phone(phone)) if p),
                 "Когда: %s" % site_api.WHEN.get(when, when)]
        if comment:
            lines.append(" ".join(str(comment).split())[:300])
        if link:
            lines.append(link + "/tasks")
        out.append((cid, "\n".join(x for x in lines if x)))
    return out


def _partner_leads(conn, upto: int, top: int, base: str) -> List[Tuple[int, str]]:
    link = _base(conn, base)
    out = []
    for rid, payload in conn.execute("SELECT id, payload FROM b2b_request WHERE kind = 'partner' AND id > ? AND id <= ? ORDER BY id", (upto, top)):
        try:
            data = json.loads(payload or "{}")
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        who = ", ".join(str(data.get(k) or "") for k in ("name", "company", "phone") if data.get(k))
        out.append((rid, "Новая заявка «Стать партнёром» — Сайт%s%s" % ("\n" + who[:300] if who else "", "\n" + link + "/b2b/requests" if link else "")))
    return out


def _handovers(conn, upto: int, top: int, base: str) -> List[Tuple[int, str]]:
    from . import telegram_news
    return [(i, text) for i, text, _skip in telegram_news._handovers(conn, upto, top, base)]


# source -> (the news, SQL of the newest id, its rows)
SOURCES = {
    "order_avito": ("order_avito", "SELECT COALESCE(MAX(id), 0) FROM order_card", _avito_orders),
    "order_bot": ("order_bot", "SELECT COALESCE(MAX(id), 0) FROM order_card", _orders("source = 'bot' AND created_by = 'bot'")),
    "order_site": ("order_site", "SELECT COALESCE(MAX(order_id), 0) FROM site_order", _site_orders),
    "order_b2b": ("order_b2b", "SELECT COALESCE(MAX(order_id), 0) FROM shop_order", _b2b_orders),
    "callback": ("request", "SELECT COALESCE(MAX(id), 0) FROM site_callback", _callbacks),
    "partner": ("request", "SELECT COALESCE(MAX(id), 0) FROM b2b_request WHERE kind = 'partner'", _partner_leads),
    "handover": ("handover", "SELECT COALESCE(MAX(id), 0) FROM chat_handover", _handovers),
}


def _start_cursors(conn) -> None:
    """A source without a cursor starts where the panel is now: the past is never sent."""
    for source, (_kind, newest, _rows) in SOURCES.items():
        conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (UPTO + source, str(conn.execute(newest).fetchone()[0])))


def look_new(conn, box, now: str, http: Transport = urllib_transport, base: str = "") -> int:
    """Pass the new orders, requests and handovers on to the channels once (the minute of the chats and right after an action). The
    cursor of a source moves before the sending, from the value read (of two callers at once only one sends). Returns how many news."""
    passed = 0
    try:
        _start_cursors(conn)
        conn.commit()
        wanted = {k for n in CHANNELS if n != "whatsapp" for k, v in get(conn, n)["kinds"].items() if v and get(conn, n)["on"]}
    except Exception as err:                                      # noqa: BLE001
        _rollback(conn)
        print("уведомления по каналам: не проверено (%s)" % type(err).__name__, file=sys.stderr)
        return 0
    for source, (kind, newest, rows_of) in SOURCES.items():
        rows: List[Tuple[int, str]] = []
        try:
            top = int(conn.execute(newest).fetchone()[0])
            key = UPTO + source
            upto = store.get_state(conn, key) or "0"
            if top > int(upto):
                if conn.execute("UPDATE app_state SET value = ? WHERE key = ? AND value = ?", (str(top), key, upto)).rowcount == 1:
                    conn.commit()
                    if kind in wanted:                         # nobody wants them: the cursor moved, nothing piles up for later
                        rows = [r for r in rows_of(conn, int(upto), top, base) if r[1]]
                else:
                    conn.rollback()                            # another caller took them
        except Exception as err:                                  # noqa: BLE001
            _rollback(conn)
            print("уведомления по каналам «%s»: не проверено (%s)" % (source, type(err).__name__), file=sys.stderr)
        if source == "order_avito" and kind in wanted:
            try:
                rows += [r for r in _avito_tied_later(conn, now, base) if r[1]]
            except Exception as err:                              # noqa: BLE001
                _rollback(conn)
                print("уведомления по каналам: привязанные позже заказы Авито не проверены (%s)" % type(err).__name__, file=sys.stderr)
        texts = [t for _i, t in rows[:BATCH]]
        if len(rows) > BATCH:
            texts.append("%s: и ещё %d — смотрите в панели." % (EVENT_NAMES[kind], len(rows) - BATCH))
        for text in texts:
            fanout(conn, box, kind, text, now, http=http)
            passed += 1
    return passed


def channel_rows(conn, box) -> List[dict]:
    """The page: the channels with their settings and the last result."""
    out = []
    for name, title in CHANNELS.items():
        c = get(conn, name)
        c.update(name=name, title=title, last=last(conn, name), own_token=has_own_token(conn, name), to_text="\n".join(c["to"]))
        out.append(c)
    return out


def _rollback(conn) -> None:
    try:
        conn.rollback()
    except Exception:                                             # noqa: BLE001
        pass
