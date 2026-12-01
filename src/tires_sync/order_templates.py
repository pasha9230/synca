"""Message templates of the Orders section: text with {variables} for the client or the point's manager."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import List, Tuple

from .orders import POINT_GOODS, OrderError
from .oth_sale import IN_STOCK

AUDIENCES = {"client": "клиенту", "manager": "менеджеру"}
VARIABLES = {
    "client_name": "Клиент", "client_phone": "Телефон", "order_no": "Номер заказа", "items": "Позиции", "total": "Сумма", "point": "Точка",
    "point_address": "Адрес точки", "manager": "Менеджер", "delivery_date": "Дата доставки", "delivery_time": "Время доставки",
    "items_full": "Позиции подробно", "webmim_number": "Номер заказа WebMIM", "transfer_number": "Номер перемещения", "hold_until": "Резерв до", "order_date": "Дата оформления",
    "point_hours": "График точки", "point_map": "Точка на Яндекс Картах", "oth_orders": "Заказ, с ОТХ которого шины",
    "items_lines": "Позиции построчно", "oth_source": "Откуда шины с ОТХ",
    "order_label": "Номер заказа: WebMIM, если есть, иначе панели"}     # never empty (the owner 2026-12-01: № of the order in every message)
HOLD_DAYS = 3                                    # the point keeps the reservation three days from the arrival of the goods
SAMPLES = (
    ("Клиенту: заказ оформлен", "client",
     "Заказ {webmim_number} оформлен на перемещение.\nТерритория {point_address}\n\n{items_full}\n\nХранение резерва до {hold_until}\n\n"
     "Покупатель {client_name} {client_phone}\n\n! Обратите внимание. К оплате принимаем наличные.\n\n"
     "По факту перемещения шин в пункт выдачи будет сообщение (тут в чате) и локация на Яндекс Картах."),
    ("Менеджеру: заказ оформлен", "manager",
     "Заказ {webmim_number} оформлен на перемещение.\nТерритория {point_address}\n\n{items_full}\n\nПокупатель {client_name} {client_phone}"),
)
ARRIVED_SAMPLE = ("Клиенту: товар на точке, можно забирать", "client",              # goes by itself after the point's «приехал» (order_manager); the owner's text 2026-10-21
                  "Заказ {webmim_number} приехал в пункт выдачи, можно забирать.\nТерритория {point_address}\nГрафик работы {point_hours}\n"
                  "Локация на Яндекс Картах {point_map}\n\n{items}\n\nХранение резерва до {hold_until}\n\nПокупатель {client_name} {client_phone}\n\n"
                  "! Обратите внимание. К оплате принимаем наличные.")
# goes by itself on the last day of the reservation from 12:30 (order_reserve, the owner 2026-11-02); the owner's text 2026-11-06: the client
# answers with a date (order_reserve._reply_step)
RESERVE_SAMPLE = ("Клиенту: срок резерва истекает", "client",
                  "Здравствуйте! Планируете забрать заказ? резерв истекает сегодня. Если планируете забрать, сообщите дату")
# goes to the point when an order whose tyres all come from «На ОТХ» is moved straight to «Товар на точке» (oth_sale, the owner 2026-10-30);
# the owner's text 2026-11-04, without the panel's number of the new order; {oth_source}: «Шины с ОТХ (заказ №…)», «Шины со своего остатка» or both
OTH_POINT_SAMPLE = ("Точке: шины с ОТХ отложены под клиента", "manager",
                    "{oth_source} отложены под нового клиента:\n\n{items_lines}\n\n"
                    "Покупатель: {client_name}\nТелефон: {client_phone}\nНе продавать другим, резерв до {hold_until}.")
# the question to the point on the seventh day of «На ОТХ», a banner of its «Рабочее место» (order_oth.ask_seventh_day, the owner 2026-11-02)
OTH_ASK_SAMPLE = ("Точке: ОТХ 7-й день", "manager", "Заказ выдали или он на точке?")
SAMPLES = SAMPLES + (ARRIVED_SAMPLE, RESERVE_SAMPLE, OTH_POINT_SAMPLE, OTH_ASK_SAMPLE)
# «Автосообщение клиенту» (order_autosend, the owner 2026-11-05/06): the default text of the form, the manager may change it before it goes;
# no variables, so that nothing is lacking when it goes. The words wait for the owner's own (the report of lane/autotask-date).
AUTOSEND_ASK_SAMPLE = ("Клиенту: автосообщение «решили ли брать»", "client",
                       "Здравствуйте! Подскажите, пожалуйста, вы решили, будете брать шины? Если остались вопросы, напишите, мы ответим.")
AUTOSEND_DEAL_SAMPLE = ("Клиенту: автосообщение по договорённости", "client",
                        "Здравствуйте! Пишем, как договаривались. Подскажите, пожалуйста, всё в силе?")
SAMPLES = SAMPLES + (AUTOSEND_ASK_SAMPLE, AUTOSEND_DEAL_SAMPLE)        # before those of another city: they stay the last (test_intercity)
# an order to another city (order_intercity, the owner 2026-11-02): on placing, instead of «Клиенту: заказ оформлен» (order_placed), and when
# the point handed it to the courier of the transport company; {track_line} is empty while there is no track number (never «не хватает»)
VARIABLES.update(city="Город доставки", carrier="Транспортная компания", track="Трек-номер", track_line="Строка трек-номера")
OPTIONAL = {"track_line"}
INTERCITY_PLACED_SAMPLE = ("Клиенту: заказ в другой город оформлен", "client",
                           "Заказ {webmim_number} оформлен с доставкой в город {city} транспортной компанией {carrier}.\n\n{items_full}\n\n"
                           "Покупатель {client_name} {client_phone}\n\nКогда передадим заказ в {carrier}, сообщим здесь в чате.")
INTERCITY_SHIPPED_SAMPLE = ("Клиенту: заказ отправлен", "client",
                            "Заказ {webmim_number} отправлен в город {city} транспортной компанией {carrier}.{track_line}\n\nСпасибо за покупку!")
SAMPLES = SAMPLES + (INTERCITY_PLACED_SAMPLE, INTERCITY_SHIPPED_SAMPLE)
RETIRED = {RESERVE_SAMPLE[0]: ("Добрый день. Срок резерва истекает. Вы отказываетесь от выкупа шин или нужно продлить ожидание? "   # the owner
                               "Готовы перевести предоплату в 10%, чтобы они вас ещё ждали?",                                         # 2026-10-23
                               "Добрый день. Срок хранения вашего заказа №{webmim_number} истекает {hold_until}. Если вы уже забрали заказ — "
                               "спасибо, не обращайте внимания. Если нужно продлить ожидание, напишите нам."),                         # 2026-10-26
           OTH_POINT_SAMPLE[0]: ("Шины с ОТХ (заказ №{oth_orders}) отложены под нового клиента: заказ №{order_no}, {client_name}, {client_phone}, "
                                 "{items}. Не продавать другим, резерв до {hold_until}.",)}                                           # 2026-11-04
FIELDS = "id, name, audience, body"
MAX_NAME, MAX_BODY = 80, 2000
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


def _row(row) -> dict:
    return dict(zip([f.strip() for f in FIELDS.split(",")], row))


def list_templates(conn) -> List[dict]:
    return [_row(r) for r in conn.execute("SELECT %s FROM order_template ORDER BY id" % FIELDS)]


def get_template(conn, template_id) -> dict:
    row = conn.execute("SELECT %s FROM order_template WHERE id = ?" % FIELDS, (template_id,)).fetchone()
    if row is None:
        raise OrderError("Такого шаблона нет.")
    return _row(row)


def _check(name, audience, body):
    name, body = str(name or "").strip(), str(body or "").strip()
    if not name or len(name) > MAX_NAME:
        raise OrderError("Название шаблона: от 1 до %d знаков." % MAX_NAME)
    if audience not in AUDIENCES:
        raise OrderError("Адресат шаблона выбран неверно.")
    if not body or len(body) > MAX_BODY:
        raise OrderError("Текст шаблона: от 1 до %d знаков." % MAX_BODY)
    unknown = sorted({m for m in PLACEHOLDER.findall(body) if m not in VARIABLES})
    if unknown:
        raise OrderError("Неизвестная подстановка: %s. Доступны: %s." % (", ".join("{%s}" % u for u in unknown), ", ".join("{%s}" % v for v in VARIABLES)))
    return name, audience, body


def add_template(conn, name, audience, body) -> int:
    name, audience, body = _check(name, audience, body)
    cur = conn.execute("INSERT INTO order_template (name, audience, body) VALUES (?,?,?)", (name, audience, body))
    conn.commit()
    return cur.lastrowid


def update_template(conn, template_id, name, audience, body) -> None:
    get_template(conn, template_id)
    name, audience, body = _check(name, audience, body)
    conn.execute("UPDATE order_template SET name = ?, audience = ?, body = ? WHERE id = ?", (name, audience, body, template_id))
    conn.commit()


def delete_template(conn, template_id) -> None:
    get_template(conn, template_id)
    if conn.execute("SELECT COUNT(*) FROM order_rule WHERE template_id = ?", (template_id,)).fetchone()[0]:
        raise OrderError("Шаблон используется правилами: сначала уберите их.")
    conn.execute("DELETE FROM order_template WHERE id = ?", (template_id,))
    conn.commit()


def money(value) -> str:
    """1254567 -> '1 254 567', 313641.75 -> '313 641.75' (no exponent, no trailing zeros)."""
    text = ("{:,.2f}".format(float(value))).replace(",", " ")
    return text[:-3] if text.endswith(".00") else text


def _date(value: str) -> str:
    parts = str(value or "").split("-")
    return "%s.%s.%s" % (parts[2], parts[1], parts[0]) if len(parts) == 3 else str(value or "")


def _order_date(conn, card: dict, now) -> str:
    """The day the order last entered «Заказ оформлен» (from the journal); today by panel time (Moscow, UTC+3) if it never did."""
    from .orders import list_events, list_stages
    placed = next((st["name"] for st in list_stages(conn) if st["code"] == "placed"), None)
    if placed:
        suffix = "→ «%s»" % placed
        for event in list_events(conn, card["id"]):              # newest first
            if event["kind"] == "stage" and event["text"].endswith(suffix):
                return _date(str(event["at"])[:10])
    if (card.get("stage") or {}).get("code") == "placed" and card.get("entered_at"):      # the stage was renamed after the entry: the stay in it began then
        return _date(str(card["entered_at"])[:10])
    today = datetime.fromisoformat(now) if now else datetime.now(timezone.utc) + timedelta(hours=3)
    return today.strftime("%d.%m.%Y")


def values(conn, card: dict, now=None) -> dict:
    """The value of every variable for a card; an empty string where the card has nothing. `now`: local ISO time of the panel.
    {delivery_time}: the card's old time, else the point's usual one, as WebMIM gets it (the card has no time since 2026-11-02)."""
    point = card.get("point") or {}
    address = point.get("address") or ""                 # the address written for the point; else the one of its Avito address
    if not address and point.get("avito_address_id"):
        row = conn.execute("SELECT address_text FROM avito_address WHERE address_id = ? AND address_text IS NOT NULL LIMIT 1",
                           (point["avito_address_id"],)).fetchone()
        address = row[0] if row else ""
    items = card.get("items") or []
    full = "\n\n".join("Товар %s\n%sКол-во %d шт\nЦена ед. %s ₽\nСумма %s ₽" % (
        i["name"], "" if i["goods_id"] == POINT_GOODS else "Код %s\n" % (i.get("code") or i["goods_id"]), i["qty"], money(i["sale_unit"]),
        money(float(i["sale_unit"]) * i["qty"])) for i in items)                    # a tyre of the point has no code: no line «Код»
    lines = "\n\n".join("%s\nКол-во %d\n%sЦена %s ₽" % (
        i["name"], i["qty"], "" if i["goods_id"] == POINT_GOODS else "Код %s\n" % (i.get("code") or i["goods_id"]), money(i["sale_unit"]))
        for i in items if int(i["qty"]) >= 1)                                       # a position given on to another order (0 pieces) is not here
    try:                                  # the reserve runs from the day the goods arrive at the point; before they arrive: the planned delivery day + 3
        base = card.get("reserve_until") or ""
        if (card.get("stage") or {}).get("code") == "oth":
            base = ""                                                   # «На ОТХ» keeps nothing for a client: no date (the owner 2026-10-30)
        elif not base and card.get("delivery_date"):
            base = (date.fromisoformat(card["delivery_date"]) + timedelta(days=HOLD_DAYS)).isoformat()
        hold = date.fromisoformat(base).strftime("%d.%m.%Y") if base else ""
    except (KeyError, ValueError):
        hold = ""
    from .orders import totals
    total = totals(items)["sale"] if items else 0
    return {
        "client_name": card.get("client_name", ""), "client_phone": card.get("client_phone", ""), "order_no": str(card["id"]),
        "order_label": str(card.get("webmim_number") or card["id"]),
        "items": "; ".join("%s × %d" % (i["name"], i["qty"]) for i in items), "total": money(total) if items else "",
        "point": point.get("name", ""), "point_address": address, "manager": point.get("name", ""),
        "delivery_date": _date(card.get("delivery_date", "")) or (IN_STOCK if card.get("in_stock") else ""), "delivery_time": card.get("delivery_time") or point.get("default_time") or "",
        "items_full": full, "webmim_number": card.get("webmim_number", ""), "transfer_number": card.get("transfer_number", ""), "hold_until": hold, "order_date": _order_date(conn, card, now),
        "point_hours": point.get("hours") or "", "point_map": point.get("map_url") or "",
        "oth_orders": _oth_orders(conn, card["id"]), "items_lines": lines, "oth_source": _oth_source(conn, card["id"]), **_intercity(card)}


def _intercity(card: dict) -> dict:
    """{city}, {carrier}, {track}, {track_line} of an order to another city (orders.get_card's «intercity»)."""
    data = card.get("intercity") or {}
    track = data.get("track") or ""
    return {"city": data.get("city") or "", "carrier": data.get("carrier") or "", "track": track,
            "track_line": "\nТрек-номер: %s" % track if track else ""}


def _oth_taken(conn, card_id) -> Tuple[List[str], bool]:
    """Where the tyres «с ОТХ» of the order come from: the numbers of their orders, as the point knows them (order_manager.label: WebMIM's, else
    the panel's) — the first order of a chain, the one the tyres were bought by; and whether some are of «Свой остаток (ОТХ)», which has no order."""
    from .oth_sale import first_order
    found, own = [], False
    for (item_id,) in conn.execute("SELECT t.item_id FROM order_item_oth t JOIN order_item i ON i.id = t.item_id WHERE t.order_id = ? "
                                   "AND t.undone_at = '' AND i.qty >= 1 ORDER BY t.item_id", (card_id,)):     # a position given on (A → B → C) is not here
        first = first_order(conn, item_id)
        if not first:
            own = True
            continue
        row = conn.execute("SELECT webmim_number FROM order_card WHERE id = ?", (first,)).fetchone()
        number = str((row[0] if row else "") or first)
        if number not in found:
            found.append(number)
    return found, own


def _oth_orders(conn, card_id) -> str:
    """The orders the tyres «с ОТХ» of the order lie at the point for (_oth_taken); never a number for those of the own stock."""
    return ", ".join(_oth_taken(conn, card_id)[0])


def _oth_source(conn, card_id) -> str:
    """The start of the point's message (the owner 2026-11-04): what the tyres are, by where they come from; '' for an order with none «с ОТХ»."""
    numbers, own = _oth_taken(conn, card_id)
    parts = (["с ОТХ (заказ №%s)" % ", ".join(numbers)] if numbers else []) + (["со своего остатка"] if own else [])
    return "Шины " + " и ".join(parts) if parts else ""


def render(conn, card: dict, body: str, now=None, mark: bool = False) -> Tuple[str, List[str]]:
    """The text of a template for a card and the names of the values it lacks (those variables are left out of the text; `mark`: put
    «[name]» in their place, the draft a person reads while a value is lacking, never sent: unfilled)."""
    return fill(body, values(conn, card, now), mark)


def fill(body: str, data: dict, mark: bool = False) -> Tuple[str, List[str]]:
    """The text of a template with these values ({variable: text}) and the names of those it lacks (render; vk_point_fix rebuilds a point's
    message with the values of the order as they are now)."""
    missing: List[str] = []

    def put(match):
        key = match.group(1)
        if not data.get(key) and key in OPTIONAL:
            return ""
        if not data.get(key):
            label = VARIABLES.get(key, key)
            if label not in missing:
                missing.append(label)
            return "[%s]" % label if mark else ""
        return data[key]
    return PLACEHOLDER.sub(put, body), missing


def unfilled(text: str) -> List[str]:
    """The marks of a draft left in a text («[Номер заказа WebMIM]», render(mark=True)): such a text never goes to anybody."""
    labels = "|".join(re.escape(label) for label in sorted(VARIABLES.values(), key=len, reverse=True))
    return re.findall(r"\[(?:%s|Номер[^\]\n]*)\]" % labels, str(text or ""))


def add_samples(conn) -> int:
    """The owner's texts as templates (a template of the same name is left alone, unless it still has a retired sample's text word for word).
    Returns how many were added."""
    have = {t["name"] for t in list_templates(conn)}
    for name, retired in RETIRED.items():                    # an old sample kept word for word becomes the new one; a text the owner changed stays
        sample = next(body for n, _a, body in SAMPLES if n == name)
        conn.execute("UPDATE order_template SET body = ? WHERE name = ? AND body IN (%s)" % ",".join("?" * len(retired)), (sample, name) + retired)
    conn.commit()
    added = 0
    for name, audience, body in SAMPLES:
        if name not in have:
            add_template(conn, name, audience, body)
            added += 1
    return added
