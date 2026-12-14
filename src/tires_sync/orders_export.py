"""The orders as a file («Выгрузить», export_any): the same orders the page lists under the same filters, one row each, newest first. Read
only: nothing is written anywhere. Every text goes into the file as plain text (never as a formula) and without the signs Excel does not
accept. The default fields are the columns of the file of before (HEAD, the owner 2026-10-15…2026-12-04); the person may tick more."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Dict, List, Optional

from . import export_any, orders, oth_sale
from .export_any import ALL, MONEY, OFFICE, Field

HEAD = ["№ заказа", "Создан", "Этап", "Клиент", "Телефон", "Точка", "Ответственный", "Источник", "Теги", "Позиции", "Штук", "Сумма, ₽",
        "Дата доставки", "Номер заказа WebMIM", "Статус WebMIM", "Комментарий", "Чат Авито", "Канал"]
WIDTHS = [10, 17, 22, 28, 18, 16, 16, 18, 24, 60, 8, 14, 14, 18, 18, 40, 16, 18]
KEYS = ["id", "created", "stage", "client", "phone", "point", "responsible", "source", "tags", "items", "qty", "sum", "delivery",
        "webmim_number", "webmim_status", "comment", "chat", "channel"]
WEBMIM = {"Номер заказа WebMIM", "Статус WebMIM"}                    # nor WebMIM (the owner 2026-10-30)
MONEY_COLUMNS = {"Сумма, ₽"}                                        # the sums: never in the file of a point (the owner 2026-10-27)
CHANNEL = {"Канал"}                                                 # the channel of sales of «Раздел прибыли» (2026-12-04): nor that
FORBIDDEN = export_any.FORBIDDEN
# fields the file of before did not have: off by default
MORE = [Field("codes", "Коды позиций", OFFICE, 24), Field("brands", "Бренды", ALL, 20), Field("sizes", "Размеры", ALL, 20),
        Field("cost", "Закупка MIM, ₽", MONEY, 14), Field("bonus", "Бонус + ЕЖ, ₽", MONEY, 14), Field("profit", "Ожидаемая прибыль, ₽", MONEY, 16)]
# the money as the order's card shows it (calc_terms.for_card, one function since 2026-12-07): bonus + ЕЖ and the expected profit; empty
# without a term of «Условия расчёта» (never a made-up number); «Закупка MIM» — the supplier's price × the pieces, as typed
CARD_MONEY = {"bonus", "profit"}


def _text(value) -> str:
    return FORBIDDEN.sub("", str(value or ""))


def _created(value: str) -> str:
    try:
        return datetime.fromisoformat(str(value)).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return _text(value)


def spec(conn, card_money: bool = True) -> export_any.Spec:
    """The fields of «Заказы»: HEAD, then «Свои поля» of the orders (the office's only, 2026-12-02), then MORE. Without `card_money` (the
    card shows «Бонус + ЕЖ» and the profit to calc_terms.EDITORS only) neither of those two."""
    base = [Field(k, h, OFFICE if h in MONEY_COLUMNS | WEBMIM | CHANNEL else ALL, w) for k, h, w in zip(KEYS, HEAD, WIDTHS)]
    from . import custom_fields
    own = [Field("cf%d" % f["id"], f["name"], OFFICE, 20) for f in custom_fields.export_columns(conn, "order")]
    more = [f for f in MORE if card_money or f.key not in CARD_MONEY]
    return export_any.Spec("orders", "Заказы", base + own + more, default=tuple(KEYS + [f.key for f in own]), filename="orders")


def _sizes(items) -> str:
    found = []
    for i in items:
        m = re.search(r"\d{3}/\d{2}\s*Z?R\s?\d{2}(?:[.,]5)?C?", i["name"])
        if m and m.group(0) not in found:
            found.append(m.group(0))
    return ", ".join(found)


def _row(card: dict, hidden=frozenset(), channel: str = "") -> dict:
    items = card["items"]
    money = orders.totals(items)
    return {"id": card["id"], "created": _created(card["created_at"]), "stage": card["stage"]["name"], "client": card["client_name"],
            "phone": card["client_phone"], "point": card["point"]["name"] if card["point"] else "", "responsible": card["responsible"],
            "source": orders.SOURCES.get(card["source"], card["source"]), "tags": ", ".join(t for t in card["tags"] if t.lower() not in hidden),
            "items": "; ".join("%s × %d" % (i["name"], i["qty"]) for i in items), "qty": money["qty"], "sum": money["sale"],
            "delivery": card["delivery_date"] or (oth_sale.IN_STOCK if card.get("in_stock") and card["stage"]["kind"] == "open" else ""),
            "webmim_number": card["webmim_number"], "webmim_status": card["webmim_status"], "comment": card["comment"], "chat": card["avito_chat"],
            "channel": channel, "codes": ", ".join(dict.fromkeys(str(i.get("code") or "") for i in items if i.get("code"))),
            "brands": ", ".join(dict.fromkeys(re.sub(r"^S\d+:", "", str(i.get("brand_key") or "")) for i in items if i.get("brand_key"))), "sizes": _sizes(items),
            "cost": None if any(not float(i["supplier_price"] or 0) > 0 for i in items) else round(sum(float(i["supplier_price"]) * int(i["qty"]) for i in items), 2)}


def order_ids(conn, now: datetime, point_id: Optional[int] = None, tag: str = "", query: str = "", only=None, start: str = "", end: str = "",
              pipeline_id: int = orders.DEFAULT_PIPELINE, returning: str = "", stage: Optional[int] = None) -> List[int]:
    """The orders the page lists under these filters, newest first: the funnel (and its tab «B2B»), the stage, «На возврат», the point,
    the tag, the search, «Дата создания» and `only` (the ids the flags / the selection keep)."""
    data = orders.board(conn, now, point_id=point_id, tag=tag, query=query, returning=returning, pipeline_id=pipeline_id)
    return sorted((c["id"] for col in data["columns"] if stage is None or col["stage"]["id"] == stage for c in col["cards"]
                   if (only is None or c["id"] in only) and (not start or c["created"] >= start) and (not end or c["created"] <= end)), reverse=True)


def rows(conn, ids: List[int], fields, office: bool = True):
    """A dict a order of `ids` for the file. Not the office (a point): no tag nor comment with an account's name (the owner 2026-10-29)."""
    keys = {f.key for f in fields}
    hidden = frozenset() if office else frozenset(orders.account_tags(conn))
    own = [k for k in keys if k.startswith("cf")]
    from . import custom_fields
    own_values = custom_fields.export_values(conn, "order", ids) if own and office else {}
    channels: Dict[int, dict] = {}
    if office and "channel" in keys:
        from . import order_channel
        channels = order_channel.of_orders(conn, ids)
    for card_id in ids:
        card = orders.get_card(conn, card_id)
        if not office:
            card = dict(card, comment=orders.without_account_names(conn, card["comment"]))
        row = _row(card, hidden, (channels.get(card_id) or {}).get("label", ""))
        if office and keys & CARD_MONEY:
            from . import calc_terms
            got = calc_terms.for_card(conn, card) or {}
            row.update(bonus=got.get("margin"), profit=got.get("profit"))
        for k in own:
            row[k] = own_values.get(card_id, {}).get(int(k[2:]), "")
        yield row


def build(conn, now: datetime, point_id: Optional[int] = None, tag: str = "", query: str = "", money: bool = True, only=None, start: str = "",
          end: str = "", pipeline_id: int = orders.DEFAULT_PIPELINE) -> bytes:
    """The .xlsx of the default fields (the file of before); without `money` (a point) no field of the office."""
    s = spec(conn)
    fields = [f for f in s.fields if f.key in export_any.default_keys(s, False, money)]
    ids = order_ids(conn, now, point_id=point_id, tag=tag, query=query, only=only, start=start, end=end, pipeline_id=pipeline_id)
    return export_any.write(s, fields, rows(conn, ids, fields, office=money), "xlsx")
