"""«Каталог» (Товар и фид) as a file («Выгрузить», export_any, the owner 2026-12-10): every position the page finds under its search and
filters (every page of it), one row each, in the page's order. The purchase and the markup only with the right on money (the page hides
the purchase without it, routes_catalog.build). Read only."""
from __future__ import annotations

import re

from . import export_any
from .export_any import ALL, MONEY, OFFICE, Field

SEASONS = {"summer": "Лето", "all": "Всесезон", "winter": "Зима", "winter_studded": "Зима, шипы"}
STATES = {"feed": "В фиде", "no": "Не в фиде", "gone": "Нет у поставщика"}

SPEC = export_any.Spec("catalog", "Каталог", [
    Field("goods_id", "Id позиции", ALL, 14), Field("code", "Код (артикул)", ALL, 16), Field("brand", "Бренд", ALL, 16),
    Field("model", "Модель", ALL, 22), Field("size", "Размер", ALL, 14), Field("radius", "Радиус", ALL, 8),
    Field("season", "Сезон", ALL, 12), Field("car_type", "Тип (C/LT)", ALL, 8), Field("name", "Название", ALL, 50),
    Field("stock", "Остаток", ALL, 10), Field("price", "Цена на Авито, ₽", ALL, 14), Field("state", "Фид", ALL, 14),
    Field("reason", "Почему", ALL, 40), Field("supplier", "Поставщик", ALL, 10), Field("oth", "На ОТХ, шт", OFFICE, 10),
    Field("own", "Своя цена", OFFICE, 16), Field("purchase", "Закупка, ₽", MONEY, 14), Field("markup", "Наценка, ₽", MONEY, 14)],
    default=("goods_id", "code", "brand", "model", "size", "radius", "season", "stock", "price", "state"), filename="catalog")


def row(item: dict) -> dict:
    """One position of routes_catalog.build as the row of the file."""
    price, cost = item.get("price"), item.get("supplier_price")
    stock = item.get("stock_text") or item.get("stock")
    return {"goods_id": item.get("goods_id", ""), "code": item.get("code", ""), "brand": re.sub(r"^S\d+:", "", str(item.get("brand") or "")),
            "model": item.get("model", ""), "size": item.get("size", ""), "radius": "R%s" % item["diameter"] if item.get("diameter") else "",
            "season": SEASONS.get(item.get("kind"), item.get("kind") or ""), "car_type": item.get("car_type", ""), "name": item.get("name", ""),
            "stock": int(stock) if str(stock).isdigit() else stock, "price": price, "state": STATES.get(item.get("state"), item.get("state") or ""),
            "reason": item.get("reason", ""), "supplier": (item.get("supplier_mark") or {}).get("text", ""), "oth": item.get("oth") or "",
            "own": item.get("own_text", ""), "purchase": cost if cost else None,
            "markup": round(price - cost, 2) if isinstance(price, (int, float)) and isinstance(cost, (int, float)) and cost > 0 else None}
