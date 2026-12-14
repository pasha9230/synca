"""«Заказы → Списание КМ» as files («Выгрузить», export_any, the owner 2026-12-10): «К списанию» and «Списано» as filtered, the columns of
the files of before by default, «Итого» at the end as before. «Ожидаемый бонус ₽» and its note — to whoever sees the section, as on its page and in the
file of before #265 (the owner 2026-12-11: the operator gets the file as before). Read only."""
from __future__ import annotations

from typing import Iterable, List

from . import export_any, km_queue
from .export_any import OFFICE, Field

QUEUE = export_any.Spec("km_queue", "К списанию", [
    Field("number", "№ MIM", OFFICE, 12), Field("id", "Заказ", OFFICE, 8), Field("since", "Дата", OFFICE, 11), Field("point", "Точка", OFFICE, 16),
    Field("items", "Позиции", OFFICE, 60), Field("pieces", "Шт", OFFICE, 6), Field("stage", "Этап", OFFICE, 18), Field("days", "Ждёт, дн", OFFICE, 9),
    Field("row_of", "Строка таблицы", OFFICE, 16), Field("bonus", km_queue.BONUS_HEAD, OFFICE, 14), Field("note", "Пометка", OFFICE, 24)],
    filename="km")

DONE = export_any.Spec("km_done", "Списано", [
    Field("number", "№ MIM", OFFICE, 12), Field("id", "Заказ", OFFICE, 8), Field("items", "Позиции", OFFICE, 60), Field("point", "Точка", OFFICE, 16),
    Field("pieces", "Шт", OFFICE, 6), Field("day", "Дата отметки", OFFICE, 13), Field("how", "Как отмечено", OFFICE, 24), Field("who", "Кто", OFFICE, 16)],
    filename="km-spisano")


def queue_rows(rows: List[dict]) -> Iterable[dict]:
    for r in rows:
        yield {"number": r["number"], "id": r["id"], "since": (r["since"] or "")[:10], "point": r["point"], "items": "; ".join(r["items"]),
               "pieces": r["pieces"], "stage": r["stage"], "days": r["days"], "row_of": "заказ №%d" % r["row_of"] if r["row_of"] else "",
               "bonus": r["bonus"]["sum"], "note": km_queue.bonus_text(r["bonus"])}


def queue_total(rows: List[dict]) -> dict:
    return {"id": len(rows), "pieces": sum(r["pieces"] for r in rows), "bonus": km_queue.total_bonus(rows)["sum"]}


def done_rows(rows: List[dict]) -> Iterable[dict]:
    for r in rows:
        yield {"number": r["number"], "id": r["id"], "items": "; ".join(r["items"]), "point": r["point"], "pieces": r["pieces"], "day": r["day"],
               "how": r["how"], "who": r["who"]}


def done_total(rows: List[dict]) -> dict:
    return {"id": len(rows), "pieces": sum(r["pieces"] for r in rows)}
