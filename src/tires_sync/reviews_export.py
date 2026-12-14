"""«Отзывы» as a file («Выгрузить», export_any, the owner 2026-12-10): the reviews of the source chosen (an Avito account or «Яндекс
Карты») under the filters of the tab, every page. No money in it. Read only."""
from __future__ import annotations

from typing import Iterable, List

from . import export_any
from .export_any import OFFICE, Field

LINK_WORDS = {"manual": "подтверждён", "possible": "возможно"}

SPEC = export_any.Spec("reviews", "Отзывы", [
    Field("source", "Откуда", OFFICE, 18), Field("day", "Дата", OFFICE, 11), Field("score", "Оценка", OFFICE, 8), Field("author", "Автор", OFFICE, 20),
    Field("text", "Отзыв", OFFICE, 60), Field("item", "Объявление", OFFICE, 30), Field("answered", "Есть ответ", OFFICE, 10),
    Field("answer", "Ответ", OFFICE, 50), Field("order", "Заказ", OFFICE, 9), Field("link", "Привязка к заказу", OFFICE, 14)],
    default=("source", "day", "score", "author", "text", "answered", "order"), filename="otzyvy")


def _day(value) -> str:
    value = str(value or "")
    return "%s.%s.%s" % (value[8:10], value[5:7], value[:4]) if len(value) >= 10 else value


def avito_rows(found: List[dict], account_name: str) -> Iterable[dict]:
    for r in found:
        yield {"source": "Авито · %s" % account_name, "day": _day(r.get("created_at")), "score": r.get("score"), "author": r.get("sender_name", ""),
               "text": r.get("text", ""), "item": r.get("item_title", ""), "answered": "да" if r.get("answer_id") else "нет",
               "answer": r.get("answer_text") or "", "order": r.get("order_id") or "",
               "link": LINK_WORDS.get(r.get("link_kind"), "") if r.get("order_id") else ""}


def yandex_rows(found: List[dict]) -> Iterable[dict]:
    for r in found:
        yield {"source": "Яндекс · %s" % r.get("point_name", ""), "day": _day(r.get("day")), "score": r.get("score"), "author": r.get("author", ""),
               "text": r.get("text", ""), "item": "", "answered": "да" if r.get("answered") else "нет", "answer": r.get("answer_text") or "",
               "order": r.get("order_id") or "", "link": LINK_WORDS.get(r.get("link_kind"), "") if r.get("order_id") else ""}
