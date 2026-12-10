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
«подтвердит менеджер»."""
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
STEPS = ("qty", "qty_other", "point", "name", "phone", "confirm")


def _money(value) -> str:
    return "{:,}".format(int(round(float(value)))).replace(",", " ")


def cancel_row() -> List[tuple]:
    return [("Отменить", "co:x")]


# ---- the points of pickup ------------------------------------------------------------------------------------------------------------

def points(conn) -> List[dict]:
    """Our points of pickup as the site has them (no test points): id, name, address."""
    from . import site_catalog
    return [{"id": p["id"], "name": p["name"], "address": p["address"]} for p in site_catalog.points(conn)]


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
    total = int(tire["offer"]["totalQty"])
    buttons = [(label, data) for label, data, n in (("2 шт", "q:2", 2), ("4 шт", "q:4", 4)) if n <= total]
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
    if qty > int(tire["offer"]["totalQty"]):                    # the exact stock is never told
        co["step"] = "qty_other"
        return [{"text": "Столько сейчас нет в наличии. Напишите меньшее количество или нажмите «Позвоните мне».",
                 "buttons": [[("Позвоните мне", "call")], cancel_row()]}]
    co["qty"] = qty
    return _ask_point(conn, d)


def _ask_point(conn, d: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    found = points(conn)
    if len(found) <= 1:                                         # one point (or none: the manager tells): nothing to choose
        co["point"] = found[0]["id"] if found else 0
        return _ask_name(d)
    co["step"] = "point"
    lines = ["• " + _point_line(p) for p in found]
    return [{"text": "Где удобно забрать заказ?\n" + "\n".join(lines),
             "buttons": [[(p["name"][:30], "p:%d" % p["id"])] for p in found] + [cancel_row()]}]


def pick_point(conn, d: dict, value: str) -> List[bot.Out]:
    co = d["state"].get("co") or {}
    if not value.isdigit() or _point(conn, int(value)) is None:
        return _ask_point(conn, d)
    co["point"] = int(value)
    return _ask_name(d)


def _ask_name(d: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    co["step"] = "name"
    known = (d["state"].get("client_name") or d["name"] or "").strip()[:NAME_MAX]
    rows = [[(known[:40], "nm:keep")]] if known else []
    return [{"text": "Как к вам обращаться? Напишите имя%s." % (" или нажмите кнопку" if known else ""), "buttons": rows + [cancel_row()]}]


def take_name(conn, d: dict, text: str, items: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    if text == "\x00keep":
        name = (d["state"].get("client_name") or d["name"] or "").strip()[:NAME_MAX]
    else:
        name = " ".join(str(text or "").split())[:NAME_MAX]
    if not name or not any(ch.isalpha() for ch in name):
        return [{"text": "Напишите, пожалуйста, имя буквами.", "buttons": [cancel_row()]}]
    co["name"] = name
    if d["phone"]:
        return summary(conn, d, items)
    co["step"] = "phone"
    return [{"text": "Отправьте номер телефона кнопкой «Отправить мой номер» внизу или напишите его, например +7 900 000-00-00.",
             "ask_phone": True}]


def take_phone(conn, d: dict, phone: str, items: dict) -> List[bot.Out]:
    if not phone:
        return [{"text": "Не похоже на номер телефона. Отправьте его кнопкой «Отправить мой номер» или напишите, например +7 900 000-00-00.",
                 "ask_phone": True}]
    d["phone"] = phone
    out = summary(conn, d, items)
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
    lines += ["Проверьте заказ:", tire["title"], "%d шт × %s ₽ = %s ₽" % (qty, _money(price), _money(price * qty)),
              "Пункт выдачи: " + _point_line(_point(conn, co.get("point"))), "Имя: " + co["name"], "Телефон: " + clients.display(d["phone"]),
              "", CONFIRMED]
    return [{"text": "\n".join(lines), "buttons": [[("✅ Подтвердить", "ok:" + co["token"])], [("Другой телефон", "ph:new"), ("Отменить", "co:x")]]}]


def change_phone(d: dict) -> List[bot.Out]:
    co = d["state"].get("co")
    if not co or co.get("step") != "confirm":
        return [{"text": "Нажмите «Подобрать шины», чтобы оформить заказ.", "menu": True}]
    co["step"] = "phone"
    return [{"text": "Отправьте новый номер кнопкой «Отправить мой номер» внизу или напишите его.", "ask_phone": True}]


def cancel(d: dict) -> List[bot.Out]:
    d["state"].pop("co", None)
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
        return [{"text": "Эта кнопка устарела. Нажмите «Подобрать шины», чтобы оформить заказ заново.", "menu": True}]
    if over_limit(conn, d, now):
        state.pop("co", None)
        return [{"text": LIMIT_TEXT, "menu": True}]
    tire = _tire(items, co)
    if tire is None:
        return _gone(state)
    if int(co["qty"]) > int(tire["offer"]["totalQty"]):
        co["step"] = "qty_other"
        return [{"text": "Столько этих шин уже нет в наличии. Напишите меньшее количество или нажмите «Позвоните мне».",
                 "buttons": [[("Позвоните мне", "call")], cancel_row()]}]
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
    return [{"text": accepted_text(conn, order_id, now), "order_id": order_id, "menu": True}]


def accepted_text(conn, order_id: int, now: str) -> str:
    """«Клиенту в бот: заказ принят» of «Шаблонов сообщений»; switched off — only the number of the order (the bot must answer the press)."""
    from . import message_texts, order_templates, orders
    if not message_texts.enabled(conn, message_texts.BOT_ACCEPTED):
        return "Заказ №%d оформлен." % order_id
    values = order_templates.values(conn, orders.get_card(conn, order_id), now)
    return message_texts.text(conn, message_texts.BOT_ACCEPTED, **values).strip() or ("Заказ №%d оформлен." % order_id)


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
        critical.note(conn, bot.recipients(conn), "Заказ из бота %s №%d: %s — %s, %d шт. Откройте заказ и подтвердите с покупателем." % (
            where, card_id, co["name"] + ", " + clients.display(d["phone"]), tire["title"], qty), now)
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
        return [{"text": "Заказов из этого чата пока нет. Нажмите «Подобрать шины», чтобы выбрать.", "menu": True}]
    blocks = []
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
    return [{"text": "Ваши заказы:\n\n" + "\n\n".join(blocks) + "\n\nВопросы по заказу — нажмите «Связаться».", "menu": True}]


def _day(at: str) -> str:
    at = str(at or "")
    return "%s.%s" % (at[8:10], at[5:7]) if len(at) >= 10 else ""
