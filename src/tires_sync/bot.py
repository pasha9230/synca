"""The bot-seller of tyres (the owner 2026-12-04 and 2026-12-08, item 9): a buyer writes in plain words («нужна зима 205/55 R16», «шипы
на 17») or presses the buttons of the radius, the width, the profile, the season and the studs; the bot answers with 3–5 offers of the
catalog — a photo, the price, the stock in words as the site says it (never the exact number) — and two buttons: «Выбрать» (the checkout
of bot_order.py: the pieces, the point, the name, the phone, «Подтвердить» → an order «Новый» of «Воронка 1», «Откуда» «Бот») and
«Позвоните мне» (a task «Перезвонить» to the people of the requests, as the site's request). The menu under the chat (the owner
2026-12-10): «Подобрать шины», «Мои заказы», «Связаться»; the stages of an order of the bot are told to its buyer by bot_notify.py.

One engine, the transports apart (bot_telegram.py, bot_max.py): an event in, a list of messages out ({"text", "photo", "buttons":
[[(label, data)]], "ask_phone", "remove_kb"}), each transport draws them its own way. No model and no paid service: the words are read by
bot_parse (regular expressions and a dictionary).

What the bot offers: the catalog of the site (site_catalog.build: the suppliers' loads, the owner's exclusions, the price of the site,
its minimum stock) — «как сайт», the default — or the channel «Бот» of «Каналы продаж» (its «Что выгружать», prices, own brands) when the
owner chose «Свои настройки» in «Подключения → Боты». The purchase price, the points and the phones never reach a buyer.

The bot never answers about the terms (сроки, оплата, доставка, гарантия): «уточнит менеджер» and the button to be called. Every message
in and out is kept (bot_dialog / bot_message): «Чаты → Бот» of the panel, where a person may answer by hand.

The scenario of 2026-12-25 (bot_setup: every switch off by default — then all of this is as before): the answers without a manager (faq),
a question to the manager in Telegram (ask, bot_ask.py), /start with a mark (links: size-…, kanal; the mark is kept as state["src"] and
written to the order), delivery and mounting in the order (bot_order), the request of a partner by /start partner (bot_partner.py)."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from . import bot_parse, clients, store

log = logging.getLogger(__name__)

TRANSPORTS = {"tg": "Telegram", "max": "Max"}
MODE_KEY = "bot_catalog_mode"          # app_state: "site" (default) — as the site; "own" — the channel «Бот» of «Каналы продаж»
TO_KEY = "bot_to"                      # app_state: the login the requests of the bot go to; '' — as the site's requests (site_api.recipients)
MODES = {"site": "Как сайт", "own": "Свои настройки канала «Бот»"}
SHOW = 5                               # offers in one answer (the owner: 3–5)
SET = 4                                # «Хочу эти»: a set of four (fewer when fewer are there)
DAY_LIMIT = 5                          # the default of «Заказов в день из одного чата» (LIMIT_KEY); the calls of one dialog a day too
LIMIT_KEY = "bot_day_limit"            # app_state: the owner's number (1–50)
LIMIT_MAX = 50
TEXT_MAX = 1000
BUTTONS_MAX = 24                       # options of one question (radii, widths, profiles)
TTL = timedelta(minutes=10)
CO_KEEP = timedelta(hours=6)           # a greeting keeps the checkout only this long after its last step; older — left, the start
SEASON_WORDS = {"winter": "Зимние", "summer": "Летние", "all": "Всесезонные"}
MANAGER = ("Это подскажет менеджер: сроки, оплату, доставку и гарантию он уточнит сам. Нажмите «Позвоните мне» — "
           "он свяжется с вами.")
ASK_PHONE = ("Чтобы менеджер связался с вами, отправьте номер телефона кнопкой ниже или напишите его, например +7 900 000-00-00.")
HELP = ("Напишите размер, например: «205/55 R16 зима», — или выберите его кнопками.")
MENU_PICK, MENU_ORDERS, MENU_CONTACT = "Подобрать шины", "Мои заказы", "Связаться"
MENU = [[MENU_PICK], [MENU_ORDERS, MENU_CONTACT]]           # the buttons always under the chat (Telegram); Max: a row of buttons
MENU_DATA = {"pick": MENU_PICK, "orders": MENU_ORDERS, "contact": MENU_CONTACT}
GREETING = ("Здравствуйте! Я помогу подобрать шины из наличия и оформить заказ. Нажмите «Подобрать шины» внизу "
            "или сразу напишите размер, например «205/55 R16 зима».")


def contact_text(conn) -> str:
    """«Связаться»: «менеджер ответит в этом чате» only while the questions go to him (the switch «ask»); else the call (the map 2026-12-26)."""
    from . import bot_setup
    return bot_setup.text(conn, "contact" if bot_setup.on(conn, "ask") else "contact_call")


def pick_label(conn) -> str:
    """The button that starts a choice now: «Каталог» with the catalog on, else «Подобрать шины»."""
    from . import bot_catalog
    return bot_catalog.M_CAT if bot_catalog.on(conn) else MENU_PICK


def pick_hint(conn) -> str:
    return "Нажмите «%s»" % pick_label(conn)


Out = dict


class SendError(Exception):
    """A message the messenger did not take (no network, refused): the text never carries a key."""


# ---- the settings --------------------------------------------------------------------------------------------------------------------

def mode(conn) -> str:
    """"own" only while the channel «Бот» is there; else "site"."""
    from . import channels
    return "own" if store.get_state(conn, MODE_KEY) == "own" and channels.bot_row(conn) is not None else "site"


def manager(conn) -> str:
    return store.get_state(conn, TO_KEY) or ""


def day_limit(conn) -> int:
    """«Заказов в день из одного чата» (the owner 2026-12-10): more orders of one chat a day are refused (a flood); the default DAY_LIMIT."""
    raw = store.get_state(conn, LIMIT_KEY) or ""
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= LIMIT_MAX else DAY_LIMIT


def save_settings(conn, *, new_mode: str, to: str, now: str, author: str, limit=None) -> None:
    from . import channels, site_api
    if new_mode not in MODES:
        raise ValueError("Выберите, что предлагает бот.")
    if to and to not in {m["login"] for m in site_api.managers(conn)}:
        raise ValueError("Такого сотрудника офиса нет.")
    detail = {"mode": new_mode, "to": to}
    if limit is not None and str(limit).strip() != "":
        raw = str(limit).strip()
        if not raw.isdigit() or not 1 <= int(raw) <= LIMIT_MAX:
            raise ValueError("Заказов в день из одного чата: число от 1 до %d." % LIMIT_MAX)
        if int(raw) != day_limit(conn):
            detail["limit"] = "%d → %d" % (day_limit(conn), int(raw))
        store.set_state(conn, LIMIT_KEY, str(int(raw)))
    channels.ensure_bot(conn, now, author)
    store.set_state(conn, MODE_KEY, new_mode)
    store.set_state(conn, TO_KEY, to)
    store.write_audit(conn, now, author, "bot_settings", detail)


def recipients(conn) -> List[str]:
    """Whom a request of the bot goes to: the chosen manager while an active one of the office, else as the site's requests."""
    from . import site_api
    chosen = manager(conn)
    if chosen and chosen in {m["login"] for m in site_api.managers(conn)}:
        return [chosen]
    return site_api.recipients(conn)


def responsible(conn) -> str:
    from . import shop_cart, site_api
    chosen = manager(conn)
    if chosen and chosen in {m["login"] for m in site_api.managers(conn)}:
        return chosen
    return shop_cart.responsible(conn)


# ---- the catalog --------------------------------------------------------------------------------------------------------------------

_cache: Dict[tuple, Tuple[datetime, dict]] = {}

Loader = Callable[[], tuple]           # () → (offers, settings, ref, brand_map); offers None: no loads yet


def catalog(conn, load: Loader, today: str) -> Dict[str, tuple]:
    """goods_id → (the tire as the site's catalog has it, inner) of what the bot offers now, built once per TTL (and at once after a change
    of «Каналы продаж» or of the settings)."""
    from . import channel_feed, channels, site_catalog
    how = mode(conn)
    row = channels.bot_row(conn) if how == "own" else None
    key = (how, row["id"] if row else 0, channel_feed.store_version(conn), today)
    hit = _cache.get(key)
    now = datetime.utcnow()
    if hit and now - hit[0] < TTL:
        return hit[1]
    offers, settings, ref, brand_map = load()
    if offers is None:
        return hit[1] if hit else {}
    if row is not None:
        items = channel_feed.build(conn, row, settings, offers, ref, brand_map, day=today)
    else:
        items = site_catalog.build(conn, offers, settings, ref, brand_map, today)
    _cache.clear()
    _cache[key] = (now, items)
    return items


def stock_words(total: int) -> str:
    """The stock as the site words it (the owner 2026-12-05): 2–12 «мало», 13–24 «более 12», 25–48 «более 24», more «много»."""
    if total > 48:
        return "много"
    if total > 24:
        return "более 24"
    if total > 12:
        return "более 12"
    return "мало"


def _money(value) -> str:
    return "{:,}".format(int(value)).replace(",", " ")


DIMS = (("width", "width"), ("profile", "profile"), ("diameter", "diameter"))     # the owner 2026-12-10: width, profile, radius


def _fits(tire: dict, q: dict) -> bool:
    for key, field in DIMS:
        if q.get(key) and int(tire[field]) != int(q[key]):
            return False
    if q.get("season") and tire["season"] != q["season"]:
        return False
    if q.get("studs") in (True, False) and q.get("season") == "winter" and bool(tire["studded"]) != bool(q["studs"]):
        return False
    return True


def _pool(items: Dict[str, tuple], q: dict) -> List[dict]:
    found = [t for t, _i in items.values() if _fits(t, q)]
    found.sort(key=lambda t: (t["offer"]["price"], t["title"], t["id"]))
    return found


def _rows(buttons: List[tuple], per: int = 4) -> List[List[tuple]]:
    return [buttons[i:i + per] for i in range(0, len(buttons), per)]


SEASON_ROW = [("Зима", "s:winter"), ("Лето", "s:summer"), ("Всесезонные", "s:all")]
SEASON_BUTTONS = {"winter": ("Зима", "s:winter"), "summer": ("Лето", "s:summer"), "all": ("Всесезонные", "s:all")}
QUESTIONS = {"diameter": ("Какой радиус (диаметр диска)?", "R%d", "d"), "width": ("Какая ширина шины?", "%d", "wd"),
             "profile": ("Какой профиль (высота)?", "%d", "h")}


def _card(tire: dict, mount: Optional[Dict[int, int]] = None) -> Out:
    """One offer: the photo, the name, the season, the price of one and of a set, the stock in words; «Хочу эти». `mount` ({radius: the
    price of mounting a set}, «на шаг впереди» on): «Комплект 4 шт — N ₽» and «с монтажом» when the owner set the price of that radius."""
    price = int(tire["offer"]["price"])
    total = int(tire["offer"]["totalQty"])
    qty = min(SET, total)
    season = SEASON_WORDS.get(tire["season"], "")
    if tire["season"] == "winter":
        season += ", шипы" if tire["studded"] else ", без шипов"
    sums = "%s ₽ за 1 шт · %s ₽ за %d шт" % (_money(price), _money(price * qty), qty)
    if mount is not None and qty == SET:
        sums = "%s ₽ за 1 шт · комплект %d шт — %s ₽" % (_money(price), SET, _money(price * SET))
        fit = mount.get(int(tire.get("diameter") or 0))
        if fit:
            sums += ", с монтажом %s ₽" % _money(price * SET + fit)
    lines = [tire["title"], season, sums, "В наличии: " + stock_words(total)]
    return {"text": "\n".join(l for l in lines if l), "photo": (tire.get("images") or [""])[0],
            "buttons": [[("Выбрать", "buy:" + tire["id"])]]}


def _search(items: Dict[str, tuple], state: dict, lead: str = "", conn=None) -> List[Out]:
    """The next question (the size: width, profile, radius; then the season; then the studs of a winter tyre) — a single choice is taken
    by itself — or the offers, SHOW at a time with «Ещё» / «Назад»."""
    q = state.setdefault("q", {})
    head_text = ((lead + "\n") if lead else "")
    from . import bot_setup
    ahead = conn is not None and bot_setup.on(conn, "ahead")
    pool = _pool(items, q)
    if not pool:
        text = "По этим условиям сейчас ничего нет в наличии."
        if q.get("season") or q.get("studs") is not None:
            text += " Попробуйте другой сезон или напишите другой размер."
        return [{"text": head_text + text, "buttons": [[("Новый подбор", "new"), ("Позвоните мне", "call")]]}]
    for key, _field in DIMS:
        if q.get(key):
            continue
        values = sorted({int(t[key]) for t in pool})
        if len(values) == 1:
            q[key] = values[0]
            continue
        question, label, code = QUESTIONS[key]
        buttons = [(label % v, "%s:%d" % (code, v)) for v in values[:BUTTONS_MAX]]
        rows_ = _rows(buttons, 4) + ([[("Не знаю размер", "nosize")]] if ahead and not any(q.get(k) for k, _f in DIMS) else [])
        return [{"text": head_text + question + ("" if len(values) <= BUTTONS_MAX else " Или напишите размер."), "buttons": rows_}]
    if not q.get("season"):
        seasons = [s_ for s_ in ("winter", "summer", "all") if any(t["season"] == s_ for t in pool)]
        if len(seasons) > 1:
            return [{"text": head_text + "Какой сезон?", "buttons": [[SEASON_BUTTONS[s_] for s_ in seasons]]}]
        q["season"] = seasons[0] if seasons else ""
    if q.get("season") == "winter" and q.get("studs") is None:
        kinds = {bool(t["studded"]) for t in pool}
        if len(kinds) > 1:
            return [{"text": head_text + "Шипованные или без шипов?",
                     "buttons": [[("Шипованные", "st:1"), ("Без шипов", "st:0")], [("Не важно", "st:any")]]}]
        q["studs"] = "any"
    start = max(int(state.get("offset") or 0), 0)
    if start >= len(pool):
        start = 0
    state["offset"] = start
    shown = pool[start:start + SHOW]
    mount = bot_setup.mount_prices(conn) if ahead else None
    out = [_card(t, mount) for t in shown]
    rest = len(pool) - start - len(shown)
    size = "%s/%s R%s" % (q.get("width"), q.get("profile"), q.get("diameter"))
    head = "Нашлось вариантов: %d (%s). Показаны %d–%d." % (len(pool), size, start + 1, start + len(shown))
    rows: List[List[tuple]] = []
    pages = [b for b in (("« Назад", "back") if start > 0 else None, ("Ещё (%d) »" % rest, "more") if rest > 0 else None) if b]
    if pages:
        rows.append(pages)
    rows.append([("Новый подбор", "new"), ("Позвоните мне", "call")])
    return ([{"text": lead}] if lead else []) + out + [{"text": head + " Нажмите «Выбрать» под шиной, чтобы оформить заказ.", "buttons": rows}]


# ---- the dialogs and the journal ----------------------------------------------------------------------------------------------------

def dialog(conn, transport: str, chat_id: str, name: str, username: str, now: str) -> dict:
    """The dialog of the chat (made with the first message); its name follows what the messenger says."""
    chat_id = str(chat_id)[:64]
    conn.execute("INSERT INTO bot_dialog (transport, chat_id, name, username, created_at, updated_at) VALUES (?,?,?,?,?,?) "
                 "ON CONFLICT(transport, chat_id) DO NOTHING", (transport, chat_id, name[:120], username[:64], now, now))
    if name or username:
        conn.execute("UPDATE bot_dialog SET name = CASE WHEN ? != '' THEN ? ELSE name END, username = CASE WHEN ? != '' THEN ? ELSE username END "
                     "WHERE transport = ? AND chat_id = ?", (name[:120], name[:120], username[:64], username[:64], transport, chat_id))
    row = conn.execute("SELECT id, name, username, phone, state FROM bot_dialog WHERE transport = ? AND chat_id = ?", (transport, chat_id)).fetchone()
    try:
        state = json.loads(row[4] or "{}")
    except ValueError:
        state = {}
    return {"id": row[0], "transport": transport, "chat_id": chat_id, "name": row[1], "username": row[2], "phone": row[3],
            "state": state if isinstance(state, dict) else {}}


def _save(conn, d: dict, now: str) -> None:
    conn.execute("UPDATE bot_dialog SET state = ?, phone = ?, updated_at = ? WHERE id = ?",
                 (json.dumps(d["state"], ensure_ascii=False), d["phone"], now, d["id"]))


def note(conn, dialog_id: int, direction: str, text: str, now: str, author: str = "", failed: bool = False, order_id: int = 0) -> None:
    conn.execute("INSERT INTO bot_message (dialog_id, at, dir, text, author, failed, order_id) VALUES (?,?,?,?,?,?,?)",
                 (dialog_id, now, direction, str(text or "")[:TEXT_MAX * 2], author, 1 if failed else 0, order_id))
    if direction == "in":
        conn.execute("UPDATE bot_dialog SET unread = unread + 1, updated_at = ? WHERE id = ?", (now, dialog_id))
    else:
        conn.execute("UPDATE bot_dialog SET updated_at = ? WHERE id = ?", (now, dialog_id))


def seen(conn, transport: str, update_id: str, now: str) -> bool:
    """True when this update was already taken (a messenger repeats one it thinks lost); marks it taken. The marks of more than two days go."""
    cut = (datetime.fromisoformat(now[:19]) - timedelta(days=2)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM bot_seen WHERE at < ?", (cut,))
    taken = conn.execute("INSERT OR IGNORE INTO bot_seen (transport, update_id, at) VALUES (?,?,?)",
                         (transport, str(update_id)[:64], now)).rowcount == 0
    conn.commit()
    return taken


# ---- one event -----------------------------------------------------------------------------------------------------------------------

def handle(conn, transport: str, chat_id: str, event: dict, now: str, load: Loader) -> Tuple[dict, List[Out]]:
    """(the dialog, the answers) to one event of a buyer: {"text"} a message, {"data", "label"} a button, {"phone"} a contact; "name" and
    "username" as the messenger gives them. The event is in the journal; the answers are kept by deliver() once sent."""
    d = dialog(conn, transport, chat_id, str(event.get("name") or ""), str(event.get("username") or ""), now)
    d["contact_own"] = event.get("contact_own")          # Telegram: the contact is the sender's own (True), another's (False); else None
    text = " ".join(str(event.get("text") or "").split())[:TEXT_MAX]
    data = str(event.get("data") or "")[:64]
    phone = clients.normalize(event.get("phone") or "") if event.get("phone") else ""
    photo = str(event.get("photo") or "")[:300]
    caption = " ".join(str(event.get("caption") or "").split())[:TEXT_MAX]
    shown = text or ("[кнопка] " + str(event.get("label") or data) if data else "") or ("[номер телефона] " + clients.display(phone) if phone else "") \
        or (("[фото] " + caption).strip() if photo else "")
    note(conn, d["id"], "in", shown or "[сообщение без текста]", now)
    conn.commit()                                     # the message is kept whatever the answer does
    try:
        if phone:
            out = _phone(conn, d, phone, now, load)
        elif data:
            out = _button(conn, d, data, now, load)
        elif text:
            out = _text(conn, d, text, now, load)
        elif photo:
            out = _photo(conn, d, photo, caption, now)
        else:
            out = [{"text": "Я понимаю только текст. " + HELP}]
    except Exception:
        conn.rollback()
        log.exception("the bot failed on a message")
        out = [{"text": "Не получилось ответить. Попробуйте ещё раз или нажмите «Позвоните мне».", "buttons": [[("Позвоните мне", "call")]]}]
    _dress(conn, d, event, out)
    if d["state"].get("co"):
        d["state"]["co_at"] = now                        # the last step of the checkout (a greeting keeps it only CO_KEEP after)
    else:
        d["state"].pop("co_at", None)
    _save(conn, d, now)
    conn.commit()
    return d, out


def _photo(conn, d, file_id: str, caption: str, now: str) -> List[Out]:
    """A photo of the buyer (Telegram): to the manager as a question (bot_ask 'photo', with «Ответить») while «photos» and «ask» are on;
    else as before — the bot reads text only."""
    from . import bot_ask, bot_setup
    d["state"].pop("ask", None)
    order_id = int(d["state"].pop("ask_order", 0) or 0)
    if not (bot_setup.on(conn, "photos") and bot_setup.on(conn, "ask")):
        return [{"text": "Я понимаю только текст. " + HELP}]
    bot_ask.queue(conn, d, (("По заказу №%d: " % order_id) if order_id else "") + caption, now, kind="photo", ref=order_id, file=file_id)
    return [{"text": bot_setup.text(conn, "ask_done"), "menu": True}]


def _dress(conn, d, event, out: List[Out]) -> None:
    """The catalog on (bot_catalog): the menu under the chat is its own («Каталог», «Поиск», …); a button of the catalog edits the message it
    was under (the transport gets its id as "edit_id")."""
    from . import bot_catalog
    if not bot_catalog.on(conn):
        return
    for o in out:
        if o.get("menu") or o.get("remove_kb"):
            o["menu_rows"] = bot_catalog.menu_rows(d)
    mid = event.get("message_id")
    if mid and out and out[0].get("edit"):
        out[0]["edit_id"] = str(mid)[:120]            # Max: «mid.» and a long hex — never cut short


def _items(conn, load, now):
    return catalog(conn, load, now[:10])


def _reset(state: dict) -> None:
    """A new start: the search and the checkout go, the name the buyer gave and the mark he came with stay."""
    kept = {k: state[k] for k in ("client_name", "src", "pmark", "last_size") if state.get(k)}
    state.clear()
    state.update(kept)


SRC_WORDS = {"kanal": "пришёл из канала", "partner": "пришёл по ссылке для партнёров"}


def source_words(src) -> str:
    """The mark of /start as the comment of an order says it."""
    src = str(src or "")
    if src in SRC_WORDS:
        return "Источник: " + SRC_WORDS[src]
    if src.startswith("size-"):
        return "Источник: ссылка на размер (%s)" % src
    return "Источник: метка ссылки «%s»" % src


def _payload(text: str) -> str:
    """The mark of «/start <mark>» (Telegram's deep link: A–Z, a–z, 0–9, _ and -, at most 64)."""
    head, _sep, rest = text.strip().partition(" ")
    if head.lower() != "/start":
        return ""
    return "".join(ch for ch in rest.strip() if ch.isascii() and (ch.isalnum() or ch in "_-"))[:64]


def _start(conn, d, text, now, load) -> List[Out]:
    """/start (a greeting word): the greeting; with a mark (links on) — the search of a size, the greeting of the channel; «partner» (partners
    on) — the request of a partner. An unknown mark: the greeting, the mark kept."""
    from . import bot_partner, bot_setup
    state = d["state"]
    mark = _payload(text)
    _reset(state)
    links = bot_setup.on(conn, "links")
    if mark and links:
        state["src"] = mark.lower()
    if mark.lower() == "partner" and bot_setup.on(conn, "partners"):
        state["pmark"] = 1                                  # «Партнёрам» in the menu of the catalog (bot_catalog.menu_rows)
        return bot_partner.start(conn, d)
    if mark and links:
        low = mark.lower()
        if low.startswith("size-"):
            got = bot_parse.size(low[5:].replace("-", " ").replace("_", " "))
            if got.get("width") and got.get("profile"):
                from . import bot_catalog
                if bot_catalog.on(conn):                     # the catalog: the steps of that size (the season with its numbers)
                    state["cat"] = {"q": dict(got, _auto=[]), "f": {}, "off": 0, "view": "q"}
                    return [{"text": bot_setup.text(conn, "cat_greet"), "menu": True}] + bot_catalog.step(conn, d, _items(conn, load, now))
                state["q"] = dict(got)
                state["offset"] = 0
                return _search(_items(conn, load, now), state, conn=conn)
        if low == "kanal":
            return [{"text": bot_setup.text(conn, "greet_kanal"), "menu": True}]
    from . import bot_catalog
    if bot_catalog.on(conn):                                # the greeting with the menu, then the first step of the catalog at once
        return [{"text": bot_setup.text(conn, "cat_greet"), "menu": True}] + bot_catalog.start(conn, d, _items(conn, load, now))
    return [{"text": GREETING, "menu": True}]


def _faq(conn, d, text, got, now, load) -> Optional[List[Out]]:
    """The answers without a manager (faq on): the texts of the topics asked; «подскажет менеджер» (a discount, an invoice, a question of no
    known topic) — and the question goes to the manager when «ask» is on, else the button «Позвоните мне». None — not a question."""
    from . import bot_ask, bot_setup
    found = bot_parse.topics(text)
    if not found and not got["question"]:
        return None
    answers = [_faq_text(conn, t) for t in found if t != "manager"]
    manager_ = "manager" in found or not answers
    buttons = []
    if manager_:
        answers.append(bot_setup.text(conn, "faq_manager"))
        if bot_setup.on(conn, "ask"):
            bot_ask.queue(conn, d, text, now)
            answers.append(bot_setup.text(conn, "ask_done"))
        else:
            buttons = [[("Позвоните мне", "call")]]
    lead = "\n\n".join(a for a in answers if a)
    if got["size"]:
        return None if not lead else _sized(conn, d, got, now, load, lead)
    return [dict({"text": lead}, **({"buttons": buttons} if buttons else {}))]


def _faq_text(conn, topic: str) -> str:
    from . import bot_order, bot_setup
    body = bot_setup.text(conn, "faq_" + topic)
    if topic == "points":
        lines = "\n".join("• " + bot_order._point_line(p) for p in bot_order.points(conn)) or "• адреса подскажет менеджер"
        body = body.replace("{points}", lines)
    if topic == "delivery":
        body = body.replace("{zones}", bot_setup.zones_line(conn))
    return body.strip()


def _menu_word(text: str) -> str:
    """The button of the menu the text is ("pick" / "orders" / "contact"), '' — none."""
    plain = "".join(ch for ch in text.lower() if ch.isalpha() or ch == " ").strip()
    for code, label in MENU_DATA.items():
        if plain == label.lower():
            return code
    return ""


def _menu(conn, d, code, now, load) -> List[Out]:
    from . import bot_order
    state = d["state"]
    if code == "pick":
        state.pop("q", None)
        state.pop("co", None)
        state["offset"] = 0
        return _search(_items(conn, load, now), state, conn=conn)
    if code == "orders":
        return bot_order.mine(conn, d)
    from . import bot_catalog, bot_setup
    if bot_setup.on(conn, "ask"):                            # the next text goes to the manager (bot_ask)
        state["ask"] = 1
    if bot_catalog.on(conn):
        return bot_catalog.contact(conn, d)
    return [{"text": contact_text(conn), "buttons": [[("Позвоните мне", "call")]]}]


def _cat_menu(conn, d, code, now, load) -> List[Out]:
    """The menu of the catalog (bot_catalog): «Каталог», «Поиск», «Мои заказы», «Связаться», «Партнёрам»."""
    from . import bot_catalog, bot_partner, bot_setup
    state = d["state"]
    if code in ("cat", "search"):
        state.pop("co", None)
    if code == "cat":
        return bot_catalog.start(conn, d, _items(conn, load, now))
    if code == "search":
        return [{"text": bot_setup.text(conn, "cat_search"), "buttons": [[("Каталог", "c:new")]]}]
    if code == "partner" and state.get("pmark") and bot_setup.on(conn, "partners"):
        return bot_partner.start(conn, d)
    if code == "partner":
        return bot_catalog.start(conn, d, _items(conn, load, now))
    return _menu(conn, d, code, now, load)


COMMANDS = {"/zakazy": "orders", "/vopros": "contact"}


def _command(text: str) -> str:
    """«/zakazy», «/zakazy@имя_бота» → «/zakazy»; '' — not a command."""
    word = text.strip().lower()
    return word.split("@", 1)[0] if word.startswith("/") and " " not in word else ""


def _addresses(conn) -> List[Out]:
    """/adresa: the texts of «Ответы без менеджера» when on, else the points with their addresses as the checkout shows them."""
    from . import bot_order, bot_setup
    if bot_setup.on(conn, "faq"):
        return [{"text": _faq_text(conn, "points"), "menu": True}]
    found = bot_order.points(conn)
    if not found:
        return [{"text": bot_setup.text(conn, "points_none"), "buttons": [[("Позвоните мне", "call")]]}]
    return [{"text": bot_setup.text(conn, "points_head") + "\n" + "\n".join("• " + bot_order._point_line(p) for p in found), "menu": True}]


def _keeps_checkout(state: dict, text: str, now: str) -> bool:
    """A greeting proper during a live checkout of an order (its last step within CO_KEEP): the checkout stays. «Меню», «начать»,
    «старт», /start, the request of a partner and a checkout left long ago — the start, as before."""
    co = state.get("co") or {}
    if not co.get("step") or co.get("flow") == "partner" or not bot_parse.is_greeting(text):
        return False
    try:
        at = datetime.fromisoformat(str(state.get("co_at") or "")[:19])
        return datetime.fromisoformat(now[:19]) - at <= CO_KEEP
    except ValueError:
        return False


def _co_hello(conn, d) -> List[Out]:
    """A greeting in the middle of the checkout: the checkout stays (the map 2026-12-26), «Отменить» to leave it."""
    from . import bot_order, bot_setup
    return [{"text": bot_setup.text(conn, "co_hello"), "buttons": [bot_order.cancel_row()]}]


NO_SIZE = re.compile(r"не\s+знаю\s+(?:какой\s+|свой\s+)?размер|(?:где|как)\s+(?:посмотреть|узнать|найти)\s+(?:свой\s+)?размер", re.IGNORECASE)


def _no_size(conn) -> List[Out]:
    """«Не знаю размер» («на шаг впереди»): where the size is written; no scheme, no choice by the car."""
    from . import bot_setup
    return [{"text": bot_setup.text(conn, "size_help"), "buttons": [[("Подобрать кнопками", "new"), ("Позвоните мне", "call")]]}]


def _text(conn, d, text, now, load) -> List[Out]:
    from . import bot_ask, bot_order, bot_partner, bot_setup
    state = d["state"]
    missed = int(state.pop("miss", 0) or 0)
    asking = state.pop("ask", None)
    asked_order = int(state.pop("ask_order", 0) or 0)          # «Мои заказы → Вопрос №…»: the question carries the order
    if bot_parse.is_hello(text):
        if _keeps_checkout(state, text, now):                # a greeting during a live checkout: it stays
            return _co_hello(conn, d)
        return _start(conn, d, text, now, load)
    from . import bot_contacts
    if bot_setup.on(conn, "contacts") and bot_contacts.FORGET.search(text):     # «удалите мои данные»: a task to the people of the requests
        return bot_contacts.forget(conn, d, text, now)
    if bot_contacts.on(conn, d) and text.strip("📄 ").lower() == "текст согласия":
        return bot_contacts.show_consent(conn, d)
    if bot_setup.on(conn, "ahead") and NO_SIZE.search(text):
        return _no_size(conn)
    from . import bot_catalog
    if bot_catalog.on(conn):
        cat_word = bot_catalog.menu_word(text)
        if cat_word:
            return _cat_menu(conn, d, cat_word, now, load)
    command = _command(text)
    word = _menu_word(text) or COMMANDS.get(command, "")       # the commands work whatever the switches (the map 2026-12-26)
    if word:
        return _menu(conn, d, word, now, load)
    if command == "/adresa":
        return _addresses(conn)
    if asking and bot_setup.on(conn, "ask"):                 # after «Связаться» / two misses: this text is the question
        if asked_order:
            bot_ask.queue(conn, d, "По заказу №%d: %s" % (asked_order, text), now, ref=asked_order)
        else:
            bot_ask.queue(conn, d, text, now)
        return [{"text": bot_setup.text(conn, "ask_done"), "menu": True}]
    co = state.get("co") or {}
    step = co.get("step")
    if step == "address" and not bot_parse.size(text):
        return bot_order.take_address(conn, d, text, _items(conn, load, now))
    if step == "paddr" and not bot_parse.size(text):
        return bot_partner.take_address(conn, d, text)
    if step == "qty_other":
        sized = bot_parse.size(text)
        if sized.get("width") and sized.get("profile"):         # a size is not a wrong number: asked again
            return [{"text": bot_setup.text(conn, "qty_size"), "buttons": [bot_order.cancel_row()]}]
        return bot_order.quantity(conn, d, text, _items(conn, load, now), now)
    if step == "name" and not bot_parse.size(text):
        return bot_order.take_name(conn, d, text, _items(conn, load, now))
    if step in ("foreign", "known") and bot_parse.is_phone(text):    # a typed number instead of the buttons: as on «phone»
        co.pop("phone_wait", None)
        step = co["step"] = "phone"
    if step == "phone" and (bot_parse.is_phone(text) or not bot_parse.size(text)):
        return bot_order.take_phone(conn, d, clients.normalize(text) if bot_parse.is_phone(text) else "", _items(conn, load, now), how="typed",
                                    now=now)
    if state.get("pending") and bot_parse.is_phone(text):
        found = clients.normalize(text)
        if found:
            return _phone(conn, d, found, now, load, how="typed")
    got = bot_parse.parse(text)
    if bot_setup.on(conn, "faq"):
        answered = _faq(conn, d, text, got, now, load)
        if answered is not None:
            return answered
    if got["question"] and not got["size"]:
        return [{"text": MANAGER, "buttons": [[("Позвоните мне", "call")]]}]
    if bot_parse.is_phone(text):
        found = clients.normalize(text)
        if found and _needs_consent(conn, d, found):          # the contacts on: the consent first, the number is not kept yet
            return _consent_ask(conn, d, {"kind": "keep"})
        if found:
            d["phone"] = found
            return [{"text": "Номер %s записал. Если нужен звонок менеджера, нажмите «Позвоните мне»." % clients.display(found),
                     "buttons": [[("Позвоните мне", "call")]]}]
    if bot_catalog.on(conn):                                 # the search in plain words: the list, «нет» with the near ones, «не понял»
        return bot_catalog.search(conn, d, text, _items(conn, load, now)) or bot_catalog.not_understood(conn, d)
    if not got["size"] and got["season"] is None and got["studs"] is None:
        if bot_setup.on(conn, "ask") and missed + 1 >= 2:    # twice in a row: the next text goes to the manager
            state["ask"] = 1
            return [{"text": bot_setup.text(conn, "ask_again"), "buttons": [[("Подобрать кнопками", "new"), ("Позвоните мне", "call")]]}]
        state["miss"] = missed + 1
        return [{"text": "Не понял размер. " + HELP, "buttons": [[("Подобрать кнопками", "new"), ("Позвоните мне", "call")]]}]
    return _sized(conn, d, got, now, load, MANAGER if got["question"] else "")


def _sized(conn, d, got, now, load, lead: str) -> List[Out]:
    """A size, a season or the studs written: a new search (the checkout begun is left)."""
    state = d["state"]
    state.pop("co", None)                                    # a new search: the checkout begun is left
    q = state.setdefault("q", {})
    if got["size"]:
        for key in ("width", "profile", "diameter") + (() if got["season"] or got["studs"] is not None else ("season", "studs")):
            q.pop(key, None)                                 # a new size: the season and the studs are asked again (unless written)
        q.update(got["size"])
    if got["season"]:
        if got["season"] != q.get("season"):
            q.pop("studs", None)
        q["season"] = got["season"]
    if got["studs"] is not None:
        q["studs"] = got["studs"]
    state["offset"] = 0
    return _search(_items(conn, load, now), state, lead, conn=conn)


def _button(conn, d, data, now, load) -> List[Out]:
    from . import bot_order, bot_partner
    state = d["state"]
    state.pop("ask", None)
    state.pop("ask_order", None)
    state.pop("miss", None)
    q = state.setdefault("q", {})
    code, _sep, value = data.partition(":")
    from . import bot_catalog
    if bot_catalog.on(conn):
        if code == "c":
            return bot_catalog.button(conn, d, value, _items(conn, load, now), now)
        if code in bot_catalog.MENU_CODES or code in ("pick", "new"):
            return _cat_menu(conn, d, {"pick": "cat", "new": "cat"}.get(code, code), now, load)
    if code in MENU_DATA:
        return _menu(conn, d, code, now, load)
    if code == "new":
        _reset(state)
        return _search(_items(conn, load, now), state, conn=conn)
    if code == "call":
        return _ask_or_do(conn, d, {"kind": "call"}, now, load)
    if code == "buy" and value:
        return bot_order.start(conn, d, value, _items(conn, load, now), now)
    co = state.get("co") or {}
    if code == "co" and value == "x":
        return bot_order.cancel(d)
    if code == "ok" and value:
        return bot_order.confirm(conn, d, value, _items(conn, load, now), now)
    if code == "ed" and co.get("step") == "confirm":
        return bot_order.edit(conn, d, value, _items(conn, load, now))
    if code == "oq":
        return bot_order.order_question(conn, d, value)
    if code in ("ox", "oxy"):
        return bot_order.cancel_ask(conn, d, value, code == "oxy", now)
    if code == "oxn":
        return bot_order.mine(conn, d)
    if code == "q" and co.get("step") in ("qty", "qty_other"):
        return bot_order.quantity(conn, d, value, _items(conn, load, now), now)
    if code == "p" and co.get("step") == "point":
        return bot_order.pick_point(conn, d, value, _items(conn, load, now))
    if code == "dl" and co.get("step") == "how" and value in ("pick", "ship"):
        return bot_order.how(conn, d, value, _items(conn, load, now))
    if code == "z" and co.get("step") == "zone":
        return bot_order.pick_zone(conn, d, value, _items(conn, load, now))
    if code == "mt" and co.get("step") == "mount" and value in ("0", "1"):
        return bot_order.mount(conn, d, value, _items(conn, load, now))
    if code == "pt" and co.get("flow") == "partner":
        return bot_partner.button(conn, d, value)
    if code == "pk" and value:
        return bot_partner.confirm(conn, d, value, now)
    if code == "nm" and value == "edit":
        from . import bot_contacts
        return bot_contacts.edit_name(conn, d)
    if code == "nm" and co.get("step") == "name":
        return bot_order.take_name(conn, d, "\x00keep", _items(conn, load, now))
    if code == "ph" and value == "new":
        return bot_order.change_phone(d, conn)
    if code in ("kc", "pc", "cs"):
        from . import bot_contacts
        if code == "cs":
            return bot_contacts.show_consent(conn, d)
        if code == "kc" and co.get("step") == "known":
            return bot_contacts.known(conn, d, value, _items(conn, load, now))
        if code == "pc" and co.get("step") == "foreign":
            return bot_contacts.foreign(conn, d, value, _items(conn, load, now), now)
    if code == "nosize":
        return _no_size(conn)
    if code in ("more", "back"):
        state["offset"] = max(int(state.get("offset") or 0) + (SHOW if code == "more" else -SHOW), 0)
        return _search(_items(conn, load, now), state, conn=conn)
    if code in ("d", "wd", "h") and value.isdigit():
        key = {"d": "diameter", "wd": "width", "h": "profile"}[code]
        q[key] = int(value)
        state["offset"] = 0
        return _search(_items(conn, load, now), state, conn=conn)
    if code == "s" and value in SEASON_WORDS:
        if q.get("season") != value:
            q.pop("studs", None)
        q["season"] = value
        state["offset"] = 0
        return _search(_items(conn, load, now), state, conn=conn)
    if code == "st" and value in ("0", "1", "any"):
        q["season"] = "winter"
        q["studs"] = "any" if value == "any" else value == "1"
        state["offset"] = 0
        return _search(_items(conn, load, now), state, conn=conn)
    return [{"text": "Эта кнопка устарела. %s или напишите размер." % pick_hint(conn), "menu": True}]


def _needs_consent(conn, d, phone: str = "") -> bool:
    """The contacts «as in other bots» on (Telegram) and no consent of the current version for this number: asked before it is kept,
    with the text and the rule of the checkout (bot_contacts.ask_phone)."""
    from . import bot_contacts
    if not bot_contacts.on(conn, d):
        return False
    return not bot_contacts.has_consent(conn, dict(d, phone=phone or d.get("phone") or ""))


def _consent_ask(conn, d, action: dict) -> List[Out]:
    from . import bot_setup
    d["state"]["pending"] = action
    return [{"text": bot_setup.text(conn, "contact_ask"), "ask_phone": True, "consent": True}]


def _ask_or_do(conn, d, action: dict, now, load) -> List[Out]:
    if _needs_consent(conn, d):
        return _consent_ask(conn, d, action)
    if d["phone"]:
        return _do(conn, d, action, now, load)
    d["state"]["pending"] = action
    return [{"text": ASK_PHONE, "ask_phone": True}]


def _phone(conn, d, phone, now, load, how: str = "contact") -> List[Out]:
    from . import bot_order
    if (d["state"].get("co") or {}).get("step") in ("phone", "foreign", "known"):   # a contact on «номер другого человека?» / «всё верно?» — as on «phone»
        d["state"]["co"].pop("phone_wait", None)
        return bot_order.take_phone(conn, d, phone, _items(conn, load, now), how="contact", own=d.get("contact_own"), now=now)
    if not phone:
        return [{"text": "Не похоже на номер телефона. " + ASK_PHONE, "ask_phone": True}]
    if _needs_consent(conn, d, phone):
        if not d["state"].get("pending"):                    # a number sent unasked: the consent first, the number not kept
            return _consent_ask(conn, d, {"kind": "keep"})
        from . import bot_contacts                           # sent after the text of the consent: as in the checkout, the consent
        bot_contacts.record(conn, d, phone, "contact_other" if how == "contact" and d.get("contact_own") is False else how, now)
    d["phone"] = phone
    action = d["state"].pop("pending", None)
    if action and action.get("kind") == "keep":
        action = None
    if not action:
        return [{"text": "Номер %s записал. Если нужен звонок менеджера, нажмите «Позвоните мне»." % clients.display(phone), "remove_kb": True,
                 "buttons": [[("Позвоните мне", "call")]]}]
    out = _do(conn, d, action, now, load)
    out[0]["remove_kb"] = True
    return out


def _over_limit(conn, d, now) -> bool:
    """The calls of one dialog a day (as many as the orders: «Заказов в день из одного чата»)."""
    state = d["state"]
    if state.get("day") != now[:10]:
        state["day"], state["made"] = now[:10], 0
    if int(state.get("made") or 0) >= day_limit(conn):
        return True
    state["made"] = int(state.get("made") or 0) + 1
    return False


def _open_callback(conn, d) -> bool:
    """A task «Перезвонить» of the bot for this phone is still open: a second «Позвоните мне» makes none."""
    client = clients._by_phone(conn, d["phone"])
    return bool(client) and conn.execute("SELECT 1 FROM callback_task WHERE client_id = ? AND created_by = 'bot' AND done_at IS NULL "
                                         "AND cancelled_at IS NULL LIMIT 1", (client,)).fetchone() is not None


def _do(conn, d, action: dict, now, load) -> List[Out]:
    if action.get("kind") == "buy":                          # «Хочу эти» asked before the checkout came: the checkout of those tyres
        from . import bot_order
        return bot_order.start(conn, d, str(action.get("goods") or ""), _items(conn, load, now), now)
    if _open_callback(conn, d):
        return [{"text": "Заявка уже передана менеджеру: он перезвонит на номер %s." % clients.display(d["phone"]),
                 "buttons": [[("Новый подбор", "new")]]}]
    if _over_limit(conn, d, now):
        return [{"text": "Заявки за сегодня уже переданы менеджеру. Он свяжется с вами."}]
    make_callback(conn, d, now)
    return [{"text": "Спасибо! Передал менеджеру: он перезвонит на номер %s." % clients.display(d["phone"]),
             "buttons": [[("Новый подбор", "new")]]}]


# ---- the requests --------------------------------------------------------------------------------------------------------------------

def _who(d: dict) -> str:
    return ", ".join(p for p in (d["name"], ("@" + d["username"]) if d["username"] else "", clients.display(d["phone"])) if p)


def _client(conn, d: dict, now: str) -> int:
    found = clients._by_phone(conn, d["phone"])
    if found:
        return found
    client_id = clients._new_client(conn, d["name"] or "Покупатель из бота", now, "bot")
    clients._add_phone(conn, client_id, d["phone"])
    return client_id


def make_callback(conn, d: dict, now: str) -> List[int]:
    """«Позвоните мне»: a task «Перезвонить» to each recipient (the time to call as the site's «как можно скорее»), a row of their bell."""
    from . import critical, site_api, tasks
    to = recipients(conn)
    client_id = _client(conn, d, now)
    conn.commit()
    where = TRANSPORTS.get(d["transport"], d["transport"])
    q = d["state"].get("q") or {}
    looked = "%s/%s R%s" % (q.get("width") or "?", q.get("profile") or "?", q.get("diameter") or "?") if q else ""
    note_text = " · ".join(p for p in ("Бот %s" % where, ("искал: " + looked + (" " + SEASON_WORDS.get(q.get("season"), "").lower() if q.get("season") else "")) if looked else "",
                                       "переписка: «Чаты → Бот»") if p)
    made = []
    for login in to:
        made.append(tasks.add(conn, kind="callback", title="Заявка из бота: %s" % _who(d), due_at=site_api.due_of("asap", now), note=note_text,
                              now=now, author="bot", assignee=login, owner_login=to[0], client_id=client_id))
    critical.note(conn, to, "Бот %s «Позвоните мне»: %s. Задача «Перезвонить» в «Задачах»." % (where, _who(d)), now)
    store.write_audit(conn, now, "bot", "bot_callback", {"dialog": d["id"], "tasks": made, "to": to})
    return made


# ---- sending -------------------------------------------------------------------------------------------------------------------------

Sender = Callable[[str, Out], None]    # (chat id, message) → sent, or SendError


def deliver(conn, d: dict, outs: List[Out], send: Sender, now: str, author: str = "") -> int:
    """Send the answers one by one and keep each in the journal (one not taken: marked «не доставлено», the next still tried). The number sent."""
    sent = 0
    for out in outs:
        failed = False
        try:
            send(d["chat_id"], out)
            sent += 1
        except SendError as err:
            failed = True
            log.warning("the bot's message was not delivered: %s", err)
        note(conn, d["id"], "out", out.get("text") or "", now, author=author, failed=failed, order_id=int(out.get("order_id") or 0))
        conn.commit()
    return sent


def reply(conn, dialog_id: int, text: str, who: str, now: str, sender_for: Callable[[str], Optional[Sender]]) -> bool:
    """A person's answer from «Чаты → Бот». False: the bot of that transport is off (nothing sent, nothing kept)."""
    text = str(text or "").strip()[:TEXT_MAX * 2]
    if not text:
        raise ValueError("Пустое сообщение не отправляется.")
    row = conn.execute("SELECT id, transport, chat_id FROM bot_dialog WHERE id = ?", (dialog_id,)).fetchone()
    if row is None:
        raise ValueError("Такого диалога нет.")
    send = sender_for(row[1])
    if send is None:
        return False
    d = {"id": row[0], "transport": row[1], "chat_id": row[2]}
    deliver(conn, d, [{"text": text}], send, now, author=who)
    store.write_audit(conn, now, who, "bot_reply", {"dialog": dialog_id})
    return True


# ---- the journal for the panel -------------------------------------------------------------------------------------------------------

def dialogs(conn, limit: int = 300) -> List[dict]:
    out = []
    for r in conn.execute("SELECT d.id, d.transport, d.name, d.username, d.phone, d.updated_at, d.unread, "
                          "(SELECT text FROM bot_message m WHERE m.dialog_id = d.id ORDER BY m.id DESC LIMIT 1), "
                          "(SELECT dir FROM bot_message m WHERE m.dialog_id = d.id ORDER BY m.id DESC LIMIT 1) "
                          "FROM bot_dialog d ORDER BY d.updated_at DESC, d.id DESC LIMIT ?", (limit,)):
        out.append({"id": r[0], "transport": r[1], "transport_name": TRANSPORTS.get(r[1], r[1]), "name": r[2] or "Без имени",
                    "username": r[3], "phone": clients.display(r[4]) if r[4] else "", "at": r[5], "unread": r[6], "last": r[7] or "",
                    "last_dir": r[8] or ""})
    return out


def messages(conn, dialog_id: int, limit: int = 500) -> List[dict]:
    rows = conn.execute("SELECT at, dir, text, author, failed, order_id FROM bot_message WHERE dialog_id = ? ORDER BY id DESC LIMIT ?",
                        (dialog_id, limit)).fetchall()
    return [{"at": r[0], "dir": r[1], "text": r[2], "author": r[3], "failed": bool(r[4]), "order_id": r[5]} for r in reversed(rows)]


def read(conn, dialog_id: int) -> None:
    conn.execute("UPDATE bot_dialog SET unread = 0 WHERE id = ?", (dialog_id,))
    conn.commit()


def unread(conn) -> int:
    row = conn.execute("SELECT COUNT(*) FROM bot_dialog WHERE unread > 0").fetchone()
    return int(row[0] or 0)
