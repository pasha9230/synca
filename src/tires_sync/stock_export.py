"""«Товар и фид → Остатки по местам» as a file («Выгрузить», export_any, the owner 2026-12-10): every row of the filters (all the pages).
No money in it. Read only."""
from __future__ import annotations

from typing import Iterable, List

from . import export_any, stock_places
from .export_any import OFFICE, Field

SPEC = export_any.Spec("stock", "Остатки по местам", [
    Field("goods_id", "Id позиции", OFFICE, 14), Field("code", "Код (артикул)", OFFICE, 16), Field("name", "Позиция", OFFICE, 44),
    Field("brand", "Бренд", OFFICE, 16), Field("size", "Размер", OFFICE, 14), Field("season", "Сезон", OFFICE, 12),
    Field("kind", "Место", OFFICE, 18), Field("place", "Где", OFFICE, 24), Field("qty", "Шт.", OFFICE, 8), Field("order", "Заказ", OFFICE, 10),
    Field("status", "Подробно", OFFICE, 30), Field("sale", "В продаже, шт", OFFICE, 10)],
    default=("goods_id", "code", "name", "brand", "size", "season", "kind", "place", "qty", "order", "status"), filename="ostatki")


def rows(found: List[dict]) -> Iterable[dict]:
    for r in found:
        yield {"goods_id": r.get("goods_id", ""), "code": r.get("code", ""), "name": r.get("name", ""), "brand": r.get("brand", ""),
               "size": r.get("size", ""), "season": r.get("season_label", ""), "kind": stock_places.KINDS.get(r.get("kind"), r.get("kind") or ""),
               "place": r.get("place", ""), "qty": r.get("qty"), "order": r.get("number") or r.get("order_id") or "", "status": r.get("status", ""),
               "sale": r.get("sale") if r.get("kind") == "oth" else None}
