"""The order made in the bot itself (the owner 2026-12-10): a buyer picks a tyre → the number of pieces (2 / 4 / another) → the point of
pickup (our points with their addresses) → the name → the phone (the messenger's «Отправить мой номер») → the summary with the sum →
«Подтвердить». The panel gets an ordinary order: the first stage of «Воронка 1», «Откуда» «Бот», the position with the bot's price and
the supplier's purchase and terms (as an order of the site), the point, the client of the CRM by the phone, the dialog in the journal.
From there the order lives by every rule of the panel (the manager, the stages, the money, the analytics).

«Мои заказы»: the orders of this chat with the status a buyer sees (site_api.BUYER_STATUS) — the name of the tyres, the pieces, the price
for the buyer; never the purchase, the supplier or the manager's notes.

Guards: a press of «Подтвердить» makes one order only (bot_order.token is the key: a second press, a repeat of the messenger, two
workers at once — the first order is told); at most «Заказов в день из одного чата» (bot.day_limit) orders a day of one chat; the price
and the stock are checked again at «Подтвердить» (changed: a new summary). The terms (сроки, оплата, гарантия) are never promised:
«подтвердит менеджер».

The scenario 2026-12-25 (switch «delivery» of bot_setup, off by default): after the pieces «Заберу на точке» / «Нужна доставка»; a delivery
is a zone with its price (bot_setup.zones: names and sums in the panel), its address; a pickup asks «Монтаж на точке: да / нет» (paid at the
point, not in the sum of the tyres). All of it goes to the summary and to the comment of the order — never into its sums.

The name, the phone (and the address of a delivery) are asked in ONE place, collect_contacts(): the order and the request of a partner
(bot_partner.py) both go through it, so the way the contacts are taken changes there only."""
from __future__ import annotations

import logging
import secrets
import sqlite3
from typing import List, Optional

from . import bot, clients, store

log = logging.getLogger(__name__)

QTY_MAX = 20                                   # «Другое количество»: more than this is a talk with a manager
NAME_MAX = 60
CONFIRMED = "Наличие, цену и срок подтвердит менеджер."
STEPS = ("qty", "qty_other", "how", "zone", "point", "mount", "name", "known", "phone", "foreign", "address", "confirm")
ADDRESS_MAX = 200


def _money(value) -> str:
    return "{:,}".format(int(round(float(value)))).replace(",", " ")


def cancel_row() -> List[tuple]:
    return [("Отменить", "co:x")]


# ---- the points of pickup ------------------------------------------------------------------------------------------------------------

def points(conn) -> List[dict]:
    """Our points of pickup as the site has them (no test points): id, name, address, the link to the map."""
    from . import site_catalog
    return [{"id": p["id"], "name": p["name"], "address": p["address"], "map": p.get("mapUrl") or ""} for p in site_catalog.points(conn)]


def route_url(p: Optional[dict]) -> str:
    """«Маршрут»: the point's own link to the map (https), else Yandex Maps searching its address; '' — no address."""
    if not p:
        return ""
    if str(p.get("map") or "").startswith("https://"):
        return p["map"]
    if not p.get("address"):
        return ""
    from urllib.parse import quote
    return "https://yandex.ru/maps/?text=" + quote("%s, %s" % (p["name"], p["address"]) if p.get("name") else p["address"])


def point_out(conn, p: Optional[dict]) -> List[bot.Out]:
    """«На шаг впереди»: the chosen point, its hours and «Маршрут» (a link button)."""
    from . import bot_setup
    if not p:
        return []
    url = route_url(p)
    out = {"text": "Пункт выдачи: %s\n%s" % (_point_line(p), bot_setup.text(conn, "point_hours"))}
    if url:
        out["buttons"] = [[("Маршрут", url)]]
    return [out]


def _point(conn, point_id) -> Optional[dict]:
    return next((p for p in points(conn) if p["id"] == point_id), None)


def _point_line(p: Optional[dict]) -> str:
    if not p:
        return "уточнит менеджер"
    return p["name"] + (", " + p["address"] if p["address"] else "")


# ---- the limit -------------------------------------------------------------------------------------------------------------------------

def made_today(conn, dialog_id: int, now: str) -> int:
    row = conn.execute("SELECT COUNT(*) FROM bot_order WHERE dialog_id = ? AND order_id > 0 AND substr(created_at, 1, 10) = ?",
                       (dialog_id, now[:10])).fetchone()
    return int(row[0] or 0)


def over_limit(conn, d: dict, now: str) -> bool:
    return made_today(conn, d["id"], now) >= bot.day_limit(conn)


LIMIT_TEXT = "Заказы из этого чата на сегодня уже приняты. Менеджер свяжется с вами; новый заказ можно оформить завтра."


# ---- the steps -----------------------------------------------------------------------------------------------------------------------

def start(conn, d: dict, goods_id: str, items: dict, now: str) -> List[bot.Out]:
    """«Выбрать» under a card: the checkout of these tyres begins with the number of pieces."""
    state = d["state"]
    if over_limit(conn, d, now):
        state.pop("co", None)
        return [{"text": LIMIT_TEXT}]
    found = items.get(goods_id)
    if found is None:
        state.pop("co", None)
        return [{"text": "Этих шин уже нет в наличии. Подберём другие?", "buttons": [[("Новый подбор", "new"), ("Позвоните мне", "call")]]}]
    tire = found[0]
    state["co"] = {"goods": goods_id, "step": "qty"}
    buttons = [("2 шт", "q:2"), ("4 шт", "q:4")]                # always both: the buttons never tell the stock
    from . import bot_setup
    if bot_setup.on(conn, "ahead"):                             # «на шаг впереди»: a set of four first
        buttons.reverse()
    return [{"text": "%s\nЦена: %s ₽ за 1 шт.\n\nСколько штук нужно?" % (tire["title"], _money(tire["offer"]["price"])),
             "buttons": [buttons + [("Другое", "q:other")], cancel_row()]}]


def _tire(items: dict, co: dict) -> Optional[dict]:
    found = items.get(str(co.get("goods") or ""))
    return found[0] if found else None


def _gone(state: dict) -> List[bot.Out]:
    state.pop("co", None)
    return [{"text": "Этих шин уже нет в наличии. Подберём другие?", "buttons": [[("Новый подбор", "new"), ("Позвоните мне", "call")]]}]


def quantity(conn, d: dict, value: str, items: dict, now: str) -> List[bot.Out]:
    state = d["state"]
    co = state.get("co") or {}
    tire = _tire(items, co)
    if tire is None:
        return _gone(state)
    if value == "other":
        co["step"] = "qty_other"
        return [{"text": "Напишите, сколько штук нужно (числом).", "buttons": [cancel_row()]}]
    try:
        qty = int(str(value).strip().split()[0])
    except (ValueError, IndexError):
        return [{"text": "Напишите количество числом, например 4.", "buttons": [cancel_row()]}]
    if qty < 1 or qty > QTY_MAX:
        co["step"] = "qty_other"
        return [{"text": "Можно заказать от 1 до %d шт. Если нужно больше, нажмите «Позвоните мне» — менеджер поможет." % QTY_MAX,
                 "buttons": [[("Позвоните мне", "call")], cancel_row()]}]
    co["qty"] = qty                                             # more than in stock: taken, the manager tells (the stock is never told)
    if co.pop("edit", None) == "qty":                           # «Изменить кол-во» of the summary: the rest is kept, the summary again
        return collect_contacts(conn, d, items)
    from . import bot_setup
    if bot_setup.on(conn, "delivery"):
        co["step"] = "how"
        return [{"text": "Как удобно получить заказ?", "buttons": [[("Заберу на точке", "dl:pick"), ("Нужна доставка", "dl:ship")], cancel_row()]}]
    return _ask_point(conn, d, items)


def how(conn, d: dict, value: str, items: Optional[dict] = None) -> List[bot.Out]:
    """«Заберу на точке» → the point (then mounting); «Нужна доставка» → the zone."""
    from . import bot_setup
    co = d["state"].get("co") or {}
    if value == "ship":
        co.update(how="ship", step="zone", point=0)
        co.pop("mount", None)
        co.pop("address", None)                                 # «Изменить получение»: the address of the delivery is asked again
        zones = bot_setup.zones(conn)
        return [{"text": "Куда доставить? Выберите зону:\n" + "\n".join("• %s — %s ₽" % (n, bot_setup.money(p)) for n, p in zones),
                 "buttons": [[("%s — %s ₽" % (n, bot_setup.money(p)), "z:%d" % i)] for i, (n, p) in enumerate(zones)] + [cancel_row()]}]
    co["how"] = "pick"
    co.pop("zone", None)
    return _ask_point(conn, d, items)


def pick_zone(conn, d: dict, value: str, items: dict) -> List[bot.Out]:
    from . import bot_setup
    co = d["state"].get("co") or {}
    zones = bot_setup.zones(conn)
    if not value.isdigit() or int(value) >= len(zones):
        return how(conn, d, "ship")
    co["zone"] = [zones[int(value)][0], zones[int(value)][1]]
    return collect_contacts(conn, d, items)


def mount(conn, d: dict, value: str, items: dict) -> List[bot.Out]:
    co = d["state"].get("co") or {}
    co["mount"] = value == "1"
    return collect_contacts(conn, d, items)


def _after_point(conn, d: dict, items: Optional[dict]) -> List[bot.Out]:
    co = d["state"]["co"]
    if co.get("how") == "pick":
        co["step"] = "mount"
        return [{"text": "Монтаж на точке нужен? Оплачивается на точке, в сумму шин не входит.",
                 "buttons": [[("Да, поставить на точке", "mt:1"), ("Нет", "mt:0")], cancel_row()]}]
    return collect_contacts(conn, d, items)


def _ask_point(conn, d: dict, items: Optional[dict] = None) -> List[bot.Out]:
    co = d["state"]["co"]
    found = points(conn)
    if len(found) <= 1:                                         # one point (or none: the manager tells): nothing to choose
        co["point"] = found[0]["id"] if found else 0
        return _after_point(conn, d, items)
    co["step"] = "point"
    lines = ["• " + _point_line(p) for p in found]
    return [{"text": "Где удобно забрать заказ?\n" + "\n".join(lines),
             "buttons": [[(p["name"][:30], "p:%d" % p["id"])] for p in found] + [cancel_row()]}]


def pick_point(conn, d: dict, value: str, items: Optional[dict] = None) -> List[bot.Out]:
    """`items`: the catalog, for the summary when the contacts are known already («Изменить точку»)."""
    co = d["state"].get("co") or {}
    if not value.isdigit() or _point(conn, int(value)) is None:
        return _ask_point(conn, d, items)
    co["point"] = int(value)
    from . import bot_setup
    lead = point_out(conn, _point(conn, co["point"])) if bot_setup.on(conn, "ahead") else []
    return lead + _after_point(conn, d, items)


def _ask_name(d: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    co["step"] = "name"
    known = (d["state"].get("client_name") or d["name"] or "").strip()[:NAME_MAX]
    rows = [[(known[:40], "nm:keep")]] if known else []
    return [{"text": "Как к вам обращаться? Напишите имя%s." % (" или нажмите кнопку" if known else ""), "buttons": rows + [cancel_row()]}]


def collect_contacts(conn, d: dict, items: Optional[dict]) -> List[bot.Out]:
    """THE one step of the contacts (the owner chooses between a Mini App and the chat with a consent — it changes here only): the name, the
    phone (unless the dialog has one), the address of a delivery; all there — the summary of the flow (the order, a partner's request)."""
    from . import bot_contacts
    co = d["state"]["co"]
    if bot_contacts.on(conn, d):                                # «as in other bots» (the switch «contacts»): bot_contacts
        asked = bot_contacts.collect(conn, d)
        if asked is not None:
            return asked
    elif not co.get("name"):
        return _ask_name(d)
    elif not d["phone"]:
        co["step"] = "phone"
        return [{"text": "Отправьте номер телефона кнопкой «Отправить мой номер» внизу или напишите его, например +7 900 000-00-00.",
                 "ask_phone": True}]
    if co.get("how") == "ship" and not co.get("address"):
        co["step"] = "address"
        return [{"text": "Напишите адрес доставки: город, улица, дом, квартира или подъезд.", "buttons": [cancel_row()]}]
    if co.get("flow") == "partner":
        from . import bot_partner
        return bot_partner.summary(conn, d)
    return summary(conn, d, items or {})


def take_address(conn, d: dict, text: str, items: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    address = " ".join(str(text or "").split())[:ADDRESS_MAX]
    if len(address) < 5 or not any(ch.isalpha() for ch in address):
        return [{"text": "Напишите адрес словами: город, улица, дом.", "buttons": [cancel_row()]}]
    co["address"] = address
    return collect_contacts(conn, d, items)


def take_name(conn, d: dict, text: str, items: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    if text == "\x00keep":
        name = (d["state"].get("client_name") or d["name"] or "").strip()[:NAME_MAX]
    else:
        name = " ".join(str(text or "").split())[:NAME_MAX]
    if not name or not any(ch.isalpha() for ch in name):
        return [{"text": "Напишите, пожалуйста, имя буквами.", "buttons": [cancel_row()]}]
    co["name"] = name
    co.pop("name_edit", None)
    return collect_contacts(conn, d, items)


def take_phone(conn, d: dict, phone: str, items: dict, how: str = "typed", own=None, now: str = "") -> List[bot.Out]:
    from . import bot_contacts
    if bot_contacts.on(conn, d) and now:
        return bot_contacts.take_phone(conn, d, phone, how, own, items, now)
    if not phone:
        return [{"text": "Не похоже на номер телефона. Отправьте его кнопкой «Отправить мой номер» или напишите, например +7 900 000-00-00.",
                 "ask_phone": True}]
    d["phone"] = phone
    out = collect_contacts(conn, d, items)
    out[0]["remove_kb"] = True
    return out


def summary(conn, d: dict, items: dict, lead: str = "") -> List[bot.Out]:
    """The order as it will be made, with «Подтвердить» (a new token each time: an old summary's button is out of date)."""
    state = d["state"]
    co = state["co"]
    tire = _tire(items, co)
    if tire is None:
        return _gone(state)
    price = int(tire["offer"]["price"])
    qty = int(co["qty"])
    co.update(step="confirm", price=price, token=secrets.token_hex(8))
    lines = [lead] if lead else []
    lines += ["Проверьте заказ:", tire["title"], "%d шт × %s ₽ = %s ₽" % (qty, _money(price), _money(price * qty))]
    if qty > int(tire["offer"]["totalQty"]):
        lines.append("Столько может не оказаться в наличии — менеджер уточнит.")
    lines += receive_lines(conn, co)
    lines += ["Имя: " + co["name"], "Телефон: " + clients.display(d["phone"]), "", CONFIRMED]
    return [{"text": "\n".join(lines), "buttons": [[("✅ Подтвердить", "ok:" + co["token"])]] + change_rows(conn) + edit_rows(conn, d)}]


def change_rows(conn) -> List[List[tuple]]:
    """«Изменить кол-во» / «Изменить точку» («Изменить получение» with the delivery) under the summary of an order (the switch «orders_more»);
    one point and no delivery — nothing to change there."""
    from . import bot_setup
    if not bot_setup.on(conn, "orders_more"):
        return []
    row = [("Изменить кол-во", "ed:qty")]
    if bot_setup.on(conn, "delivery"):
        row.append(("Изменить получение", "ed:how"))
    elif len(points(conn)) > 1:
        row.append(("Изменить точку", "ed:point"))
    return [row]


def edit(conn, d: dict, value: str, items: dict) -> List[bot.Out]:
    """A button «Изменить …» of the summary: back to that step, the name, the phone and the rest kept (the summary comes again after it)."""
    from . import bot_setup
    co = d["state"].get("co") or {}
    if co.get("step") != "confirm" or co.get("flow") == "partner" or not bot_setup.on(conn, "orders_more"):
        return [{"text": "Эта кнопка устарела.", "menu": True}]
    tire = _tire(items, co)
    if tire is None:
        return _gone(d["state"])
    co.pop("token", None)                                       # the old «Подтвердить» is out of date
    if value == "qty":
        co.update(step="qty", edit="qty")
        buttons = [("2 шт", "q:2"), ("4 шт", "q:4")]
        if bot_setup.on(conn, "ahead"):
            buttons.reverse()
        return [{"text": "%s\nЦена: %s ₽ за 1 шт.\n\nСколько штук нужно?" % (tire["title"], _money(tire["offer"]["price"])),
                 "buttons": [buttons + [("Другое", "q:other")], cancel_row()]}]
    if value == "how" and bot_setup.on(conn, "delivery"):
        co["step"] = "how"
        return [{"text": "Как удобно получить заказ?", "buttons": [[("Заберу на точке", "dl:pick"), ("Нужна доставка", "dl:ship")], cancel_row()]}]
    if value == "point":
        return _ask_point(conn, d, items)
    return summary(conn, d, items)


def edit_rows(conn, d: dict) -> List[List[tuple]]:
    """Under a summary: «Другой телефон», «Отменить»; with the contacts «as in other bots» «Изменить имя» too."""
    from . import bot_contacts
    if bot_contacts.on(conn, d):
        return [[("Изменить имя", "nm:edit"), ("Другой телефон", "ph:new")], [("Отменить", "co:x")]]
    return [[("Другой телефон", "ph:new"), ("Отменить", "co:x")]]


def receive_lines(conn, co: dict) -> List[str]:
    """How the order is received, as the summary and the comment of the order say it."""
    from . import bot_setup
    if co.get("how") == "ship" and co.get("zone"):
        return ["Доставка: %s — %s ₽ (в сумму шин не входит)" % (co["zone"][0], bot_setup.money(co["zone"][1])),
                "Адрес доставки: " + str(co.get("address") or "")]
    lines = ["Пункт выдачи: " + _point_line(_point(conn, co.get("point")))]
    if co.get("how") == "pick" and "mount" in co:
        lines.append("Монтаж на точке: " + ("да (оплата на точке, в сумму шин не входит)" if co["mount"] else "нет"))
    return lines


def change_phone(d: dict, conn=None) -> List[bot.Out]:
    co = d["state"].get("co")
    if not co or co.get("step") != "confirm":
        return [{"text": "%s, чтобы оформить заказ." % (bot.pick_hint(conn) if conn is not None else "Нажмите «Подобрать шины»"), "menu": True}]
    from . import bot_contacts
    if conn is not None and bot_contacts.on(conn, d):
        return bot_contacts.change_phone(conn, d)
    co["step"] = "phone"
    return [{"text": "Отправьте новый номер кнопкой «Отправить мой номер» внизу или напишите его.", "ask_phone": True}]


def cancel(d: dict) -> List[bot.Out]:
    co = d["state"].pop("co", None) or {}
    if co.get("flow") == "partner":
        return [{"text": "Заявка отменена.", "menu": True}]
    return [{"text": "Оформление отменено. Можно подобрать другие шины.", "menu": True}]


# ---- «Подтвердить» -------------------------------------------------------------------------------------------------------------------

def _made(conn, token: str) -> Optional[int]:
    row = conn.execute("SELECT order_id FROM bot_order WHERE token = ?", (token,)).fetchone()
    return None if row is None else int(row[0] or 0)


def confirm(conn, d: dict, token: str, items: dict, now: str) -> List[bot.Out]:
    state = d["state"]
    made = _made(conn, token)
    if made is not None:                                        # a second press of the same «Подтвердить»: the first order only
        return [{"text": ("Заказ №%d уже оформлен. Менеджер свяжется с вами." % made) if made else "Заказ уже оформляется, подождите немного.",
                 "menu": True}]
    co = state.get("co") or {}
    if co.get("step") != "confirm" or co.get("token") != token:
        return [{"text": "Эта кнопка устарела. %s, чтобы оформить заказ заново." % bot.pick_hint(conn), "menu": True}]
    if over_limit(conn, d, now):
        state.pop("co", None)
        return [{"text": LIMIT_TEXT, "menu": True}]
    tire = _tire(items, co)
    if tire is None:
        return _gone(state)
    if int(tire["offer"]["price"]) != int(co.get("price") or 0):
        return summary(conn, d, items, lead="Цена изменилась, проверьте ещё раз.")
    try:
        conn.execute("INSERT INTO bot_order (token, dialog_id, order_id, created_at) VALUES (?,?,0,?)", (token, d["id"], now))
        conn.commit()                                           # claimed: a press at the same moment in another worker finds it
    except sqlite3.IntegrityError:
        conn.rollback()
        made = _made(conn, token) or 0
        return [{"text": ("Заказ №%d уже оформлен." % made) if made else "Заказ уже оформляется, подождите немного.", "menu": True}]
    try:
        order_id = make(conn, d, items[co["goods"]], co, now)
    except Exception:
        conn.rollback()
        conn.execute("DELETE FROM bot_order WHERE token = ? AND order_id = 0", (token,))
        conn.commit()
        raise
    state.pop("co", None)
    state["client_name"] = co["name"]
    text = accepted_text(conn, order_id, now)
    from . import bot_setup
    if bot_setup.on(conn, "ahead"):                             # «на шаг впереди»: what is next, in the words of the scenario
        text += "\n\n" + bot_setup.text(conn, "accepted_tail")
    return [{"text": text, "order_id": order_id, "menu": True}]


def accepted_text(conn, order_id: int, now: str) -> str:
    """«Клиенту в бот: заказ принят» of «Шаблонов сообщений»; switched off — only the number of the order (the bot must answer the press)."""
    from . import bot_notify, message_texts, order_templates, orders
    if not message_texts.enabled(conn, message_texts.BOT_ACCEPTED):
        return "Заказ №%d оформлен." % order_id
    values = order_templates.values(conn, orders.get_card(conn, order_id), now)
    return bot_notify.clean(message_texts.text(conn, message_texts.BOT_ACCEPTED, **values)) or ("Заказ №%d оформлен." % order_id)


def make(conn, d: dict, found: tuple, co: dict, now: str) -> int:
    """The order of the panel: «Воронка 1», its first stage, «Откуда» «Бот», the position, the point, the client by the phone (the CRM),
    the dialog in the journal. Nothing goes to the supplier by itself."""
    from . import critical, economics, orders, terms as terms_store
    tire, inner = found
    qty = int(co["qty"])
    where = bot.TRANSPORTS.get(d["transport"], d["transport"])
    point = _point(conn, co.get("point"))
    comment = "Заказ из бота %s%s, диалог №%d («Чаты → Бот»). Подтвердите с покупателем наличие, цену и срок." % (
        where, (" (@%s)" % d["username"]) if d["username"] else "", d["id"])
    extra = (receive_lines(conn, co) if co.get("how") else []) + ([bot.source_words(d["state"].get("src"))] if d["state"].get("src") else [])
    if extra:
        comment += " " + ". ".join(extra) + "."
    fields = {"client_name": co["name"], "client_phone": d["phone"], "source": "bot", "responsible": bot.responsible(conn),
              "point_id": str(point["id"]) if point else "", "comment": comment[:orders.MAX_COMMENT]}
    season = inner["season"] if inner["season"] in ("winter", "summer", "all") else "all"
    card_id = orders.create_card(conn, fields, now, "bot", require_contact=False, commit=False, stage=orders._first_stage(conn), many_open=True)
    orders.add_item(conn, card_id, goods_id=tire["id"], code=inner["code"], name=inner["name"], brand_key=inner["brand_key"], season=season,
                    diameter=inner["diameter"], territory=inner["territory"], qty=qty, sale_unit=int(co["price"]),
                    supplier_price=inner["base_price"], terms=economics.pick_terms(terms_store.list_terms(conn), inner["brand_key"], season,
                                                                                     inner["diameter"], now[:10]),
                    fee_pct=0, promo_pct=0, now=now, author="bot", commit=False)
    orders.add_event(conn, card_id, now, "bot", "note", "Заказ из бота %s: переписка — /chats/bot/%d" % (where, d["id"]))
    conn.execute("UPDATE bot_order SET order_id = ? WHERE token = ?", (card_id, co["token"]))
    conn.commit()
    orders._fire_rules(conn, card_id, now, ())
    try:
        from . import site_api
        site_api.add_notices(conn, card_id, [{"channel": d["transport"], "status": "accepted", "delivered": True, "at": now}], now,
                             source="bot", author="bot")
        told = "Заказ из бота %s №%d: %s — %s, %d шт. Откройте заказ и подтвердите с покупателем." % (
            where, card_id, co["name"] + ", " + clients.display(d["phone"]), tire["title"], qty)
        critical.note(conn, bot.recipients(conn), told, now)
        from . import bot_ask                                   # the people of the bot's requests in Telegram too (switch «staff», on)
        bot_ask.queue(conn, d, "🛒 " + told, now, kind="order", ref=card_id, bell="")
        store.write_audit(conn, now, "bot", "bot_order", {"order": card_id, "dialog": d["id"], "goods": tire["id"], "qty": qty})
    except Exception:                                           # the bell and the journal never take the order back
        conn.rollback()
        log.exception("the bell of the bot's order %s failed", card_id)
    return card_id


# ---- «Мои заказы» --------------------------------------------------------------------------------------------------------------------

SHOWN = 10


def mine(conn, d: dict) -> List[bot.Out]:
    """The orders of this chat (made here; and those of «Хочу эти» before the checkout), newest first, with the buyer's status."""
    from . import site_api
    ids = [r[0] for r in conn.execute(
        "SELECT c.id FROM order_card c WHERE c.id IN (SELECT order_id FROM bot_order WHERE dialog_id = ? AND order_id > 0 "
        "UNION SELECT order_id FROM bot_message WHERE dialog_id = ? AND order_id > 0) ORDER BY c.id DESC LIMIT ?", (d["id"], d["id"], SHOWN))]
    if not ids:
        return [{"text": "Заказов из этого чата пока нет. %s, чтобы выбрать." % bot.pick_hint(conn), "menu": True}]
    from . import bot_setup
    more = bot_setup.on(conn, "orders_more")
    ask = bot_setup.on(conn, "ask")
    blocks, rows = [], []
    for order_id in ids:
        row = conn.execute("SELECT c.created_at, c.point_id FROM order_card c WHERE c.id = ?", (order_id,)).fetchone()
        status = site_api.buyer_status(conn, order_id)
        lines = ["Заказ №%d от %s — %s" % (order_id, _day(row[0]), site_api.BUYER_STATUS.get(status, ""))]
        total = 0.0
        for name, qty, unit in conn.execute("SELECT name, qty, sale_unit FROM order_item WHERE order_id = ? AND qty >= 1 ORDER BY id", (order_id,)):
            lines.append("%s × %d" % (name, qty))
            total += float(unit or 0) * int(qty)
        if total:
            lines.append("Сумма: %s ₽" % _money(total))
        point = _point(conn, int(row[1])) if row[1] and str(row[1]).isdigit() else None
        if point and status not in ("cancelled", "done"):
            lines.append(("Можно забирать: " if status == "ready" else "Пункт выдачи: ") + _point_line(point))
        blocks.append("\n".join(lines))
        if more and status not in ("cancelled", "done") and len(rows) < ACTIVE_ROWS:     # «Маршрут / Вопрос по заказу / Отменить»
            row = []
            url = route_url(point)
            if url:
                row.append(("Маршрут №%d" % order_id, url))
            if ask:
                row.append(("Вопрос №%d" % order_id, "oq:%d" % order_id))
            row.append(("Отменить №%d" % order_id, "ox:%d" % order_id))
            rows.append(row)
    out = {"text": "Ваши заказы:\n\n" + "\n\n".join(blocks) + ("" if rows and ask else "\n\nВопросы по заказу — нажмите «Связаться»."),
           "menu": True}
    if rows:
        out["buttons"] = rows
    return [out]


ACTIVE_ROWS = 5


def active_order(conn, d: dict, value: str) -> int:
    """The order of «Вопрос №…» / «Отменить №…» when it is this chat's and still active; 0 — not."""
    from . import site_api
    if not str(value).isdigit():
        return 0
    order_id = int(value)
    mine_ = conn.execute("SELECT 1 FROM bot_order WHERE dialog_id = ? AND order_id = ? UNION SELECT 1 FROM bot_message WHERE dialog_id = ? "
                         "AND order_id = ? LIMIT 1", (d["id"], order_id, d["id"], order_id)).fetchone()
    if not mine_ or site_api.buyer_status(conn, order_id) in ("cancelled", "done", ""):
        return 0
    return order_id


def order_question(conn, d: dict, value: str) -> List[bot.Out]:
    """«Вопрос №…»: the next text goes to the manager with the number of the order (bot_ask through bot._text)."""
    from . import bot_setup
    order_id = active_order(conn, d, value)
    if not order_id or not bot_setup.on(conn, "orders_more") or not bot_setup.on(conn, "ask"):
        return [{"text": "Эта кнопка устарела. Откройте «Мои заказы» ещё раз.", "menu": True}]
    d["state"]["ask"] = 1
    d["state"]["ask_order"] = order_id
    return [{"text": bot_setup.text(conn, "order_ask")}]


def cancel_ask(conn, d: dict, value: str, sure: bool, now: str) -> List[bot.Out]:
    """«Отменить №…»: asked once more, then a request to the manager (bot_ask 'cancel' + the bell). The bot never cancels the order itself;
    a request already passed is not passed again."""
    from . import bot_ask, bot_setup
    order_id = active_order(conn, d, value)
    if not order_id or not bot_setup.on(conn, "orders_more"):
        return [{"text": "Эта кнопка устарела. Откройте «Мои заказы» ещё раз.", "menu": True}]
    if bot_ask.asked_cancel(conn, d["id"], order_id):
        return [{"text": bot_setup.text(conn, "cancel_again"), "menu": True}]
    if not sure:
        return [{"text": "Заказ №%d. %s" % (order_id, bot_setup.text(conn, "cancel_sure")),
                 "buttons": [[("Да, передать", "oxy:%d" % order_id), ("Нет", "oxn:%d" % order_id)]]}]
    where = bot.TRANSPORTS.get(d["transport"], d["transport"])
    bot_ask.queue(conn, d, "", now, kind="cancel", ref=order_id,
                  bell="Покупатель просит отменить заказ №%d (бот %s, %s). Бот заказ не отменял — свяжитесь с покупателем." % (
                      order_id, where, bot_ask.who(d)))
    store.write_audit(conn, now, "bot", "bot_cancel_ask", {"order": order_id, "dialog": d["id"]})
    return [{"text": bot_setup.text(conn, "cancel_done"), "menu": True}]


def _day(at: str) -> str:
    at = str(at or "")
    return "%s.%s" % (at[8:10], at[5:7]) if len(at) >= 10 else ""
