"""«Каталог для клиента» and «Мои заказы» as files («Выгрузить», export_any, the owner 2026-12-10): the client's own rows only — its
catalog under its filters (every page) with its own prices, its own orders. Never our purchase, profit, bonus, ЕЖ, nor a supplier's code
(the fields are only what the client's page shows). Read only."""
from __future__ import annotations

from typing import Dict, Iterable, List

from . import export_any
from .export_any import ALL, Field

SEASONS = {"summer": "Лето", "winter": "Зима", "all": "Всесезон"}

CATALOG = export_any.Spec("shop_catalog", "Каталог", [
    Field("brand", "Бренд", ALL, 16), Field("model", "Модель", ALL, 22), Field("size", "Размер", ALL, 14), Field("season", "Сезон", ALL, 12),
    Field("studs", "Шипы", ALL, 8), Field("load", "Индекс нагрузки", ALL, 8), Field("speed", "Индекс скорости", ALL, 8),
    Field("runflat", "RunFlat", ALL, 8), Field("year", "Год", ALL, 8), Field("country", "Страна", ALL, 14), Field("name", "Название", ALL, 44),
    Field("warehouse", "Склад", ALL, 14), Field("stock", "Наличие", ALL, 10), Field("price", "Цена, ₽", ALL, 12), Field("mine", "Рекомендованная цена, ₽", ALL, 14)],
    default=("brand", "model", "size", "season", "stock", "price"), filename="katalog")

ORDERS = export_any.Spec("shop_orders", "Мои заказы", [
    Field("id", "№ заказа", ALL, 10), Field("created", "Дата", ALL, 17), Field("receive", "Получение", ALL, 28), Field("status", "Статус", ALL, 16),
    Field("items", "Позиции", ALL, 60), Field("pieces", "Шт", ALL, 6), Field("total", "Сумма, ₽", ALL, 12), Field("pay", "Оплата", ALL, 14)],
    default=("id", "created", "receive", "status", "total", "pay"), filename="moi-zakazy")


def _text(value) -> str:
    if isinstance(value, bool):
        return "да" if value else ""
    return "" if value is None else str(value)


def catalog_rows(rows: List[dict]) -> Iterable[dict]:
    for r in rows:
        yield {"brand": _text(r.get("brand")), "model": _text(r.get("model")), "size": _text(r.get("size")),
               "season": SEASONS.get(r.get("season"), _text(r.get("season"))), "studs": _text(r.get("studs")), "load": _text(r.get("load")),
               "speed": _text(r.get("speed")), "runflat": _text(r.get("runflat")), "year": _text(r.get("year")), "country": _text(r.get("country")),
               "name": _text(r.get("name")), "warehouse": _text(r.get("warehouse")), "stock": r.get("stock"), "price": r.get("price"), "mine": r.get("mine")}


def _moment(value) -> str:
    value = str(value or "")
    return "%s.%s.%s %s" % (value[8:10], value[5:7], value[:4], value[11:16]) if len(value) >= 16 else value


def order_rows(found: List[dict], pay: Dict[int, str]) -> Iterable[dict]:
    for o in found:
        yield {"id": o["id"], "created": _moment(o.get("created_at")), "receive": _text(o.get("receive")), "status": _text(o.get("status")),
               "items": "; ".join("%s × %d" % (i["name"], i["qty"]) for i in o.get("items") or []), "pieces": sum(int(i["qty"]) for i in o.get("items") or []),
               "total": o.get("total"), "pay": pay.get(o["id"], "")}
