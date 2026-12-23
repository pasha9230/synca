"""«Выплаты точкам» as files («Выгрузить», export_any, the owner 2026-12-10): the rows of the tabs «К выплате» (the items of the payouts),
«Корректировки», «Снятия с кассы» and «История расчётов» for the period, the point and the filters of the page. The page is the money
right's only; the sums are MONEY fields all the same. Read only."""
from __future__ import annotations

from typing import Dict, Iterable, List

from . import export_any
from .export_any import MONEY, OFFICE, Field


def _day(value) -> str:
    value = str(value or "")
    return "%s.%s.%s" % (value[8:10], value[5:7], value[:4]) if len(value) >= 10 else value


def _moment(value) -> str:
    value = str(value or "")
    return "%s %s" % (_day(value), value[11:16]) if len(value) >= 16 else _day(value)


ITEMS = export_any.Spec("payouts", "К выплате", [
    Field("point", "Точка", OFFICE, 18), Field("day", "Дата", OFFICE, 11), Field("what", "Позиция", OFFICE, 36), Field("order", "Заказ", OFFICE, 12),
    Field("client", "Клиент", OFFICE, 22), Field("issue", "За выдачу, ₽", MONEY, 12), Field("issue_pieces", "За выдачу, шт", OFFICE, 9),
    Field("handoff", "Переданный клиент, ₽", MONEY, 12), Field("oth", "С ОТХ, ₽", MONEY, 12), Field("oth_pieces", "С ОТХ, шт", OFFICE, 9),
    Field("kpi", "KPI / корр., ₽", MONEY, 12), Field("total", "Сумма, ₽", MONEY, 12), Field("paid", "Рассчитано, ₽", MONEY, 12),
    Field("due", "Осталось, ₽", MONEY, 12), Field("status", "Статус", OFFICE, 18)],
    default=("point", "day", "what", "client", "issue", "handoff", "oth", "kpi", "total", "paid", "status"), filename="vyplaty-tochkam")

ADJUST = export_any.Spec("payouts_adjust", "Корректировки", [
    Field("point", "Точка", OFFICE, 18), Field("day", "Дата", OFFICE, 11), Field("reason", "Причина", OFFICE, 40),
    Field("amount", "Сумма, ₽", MONEY, 12), Field("paid", "Рассчитано, ₽", MONEY, 12), Field("status", "Статус", OFFICE, 18)],
    filename="korrektirovki-tochek")

CASH = export_any.Spec("payouts_cash", "Снятия с кассы", [
    Field("day", "Дата", OFFICE, 11), Field("point", "Точка", OFFICE, 18), Field("amount", "Сумма, ₽", MONEY, 12), Field("comment", "Комментарий", OFFICE, 30),
    Field("author", "Кто записал", OFFICE, 16), Field("at", "Когда записано", OFFICE, 16), Field("state", "Статус", OFFICE, 20),
    Field("note", "Подтвердил / отменил", OFFICE, 36)],
    default=("day", "point", "amount", "comment", "author", "state"), filename="snyatiya-s-kassy")

HISTORY = export_any.Spec("payouts_history", "История расчётов", [
    Field("at", "Когда", OFFICE, 16), Field("point", "Точка", OFFICE, 18), Field("count", "Позиций", OFFICE, 9), Field("amount", "Сумма, ₽", MONEY, 12),
    Field("author", "Кто", OFFICE, 16), Field("note", "Пометка", OFFICE, 28)], filename="istoriya-raschetov")

CASH_WORDS = {"off": "Отменено", "ok": "Подтверждено офисом"}


def _what(e: dict, card) -> str:
    if e.get("order"):
        return "заказ №%s%s" % (card["label"] if card else e["order"], " (заказ удалён)" if card and card.get("deleted") else "")
    if e["kind"] == "kpi":
        return "Премия KPI за %s, цикл %s" % (e.get("month", ""), e.get("cycle", ""))
    if e["kind"] == "cash":
        return "Сняли с кассы" + (": %s" % e["reason"] if e.get("reason") else "")
    return "Корректировка: %s" % e.get("reason", "")


def item_rows(rows: List[dict], cards: Dict[int, dict]) -> Iterable[dict]:
    for e in rows:
        card = cards.get(e.get("order"))
        yield {"point": e["point"], "day": _day(e["day"]), "what": _what(e, card), "order": (card["label"] if card else e.get("order")) or "",
               "client": (card or {}).get("client") or "", "issue": e.get("issue") or None, "issue_pieces": e.get("issue_pieces") or None,
               "handoff": e.get("handoff") or None, "oth": e.get("oth") or None, "oth_pieces": e.get("oth_pieces") or None,
               "kpi": (e.get("kpi") or e.get("adj")) or None, "total": e["total"], "paid": e["paid_sum"] if e.get("paid") else None,
               "due": e.get("due"), "status": e.get("status_name", "")}


def adjust_rows(rows: List[dict], cancelled_word: str) -> Iterable[dict]:
    for e in rows:
        fx = (e.get("fixed") or {}).get("adj")
        off = bool(fx and fx["amount"] == 0 and str(fx["reason"]).startswith(cancelled_word))
        yield {"point": e["point"], "day": _day(e["day"]), "reason": e.get("reason", "") + ("; " + fx["reason"] if fx else ""),
               "amount": 0 if off else e.get("adj"), "paid": e["paid_sum"] if e.get("paid") else None,
               "status": "Отменена" if off else e.get("status_name", "")}


def cash_rows(rows: List[dict]) -> Iterable[dict]:
    for c in rows:
        note = ("%s, %s: %s" % (c.get("cancelled_by"), _moment(c.get("cancelled_at")), c.get("cancel_reason")) if c["state"] == "off"
                else "%s, %s" % (c.get("confirmed_by"), _moment(c.get("confirmed_at"))) if c["state"] == "ok" else "")
        yield {"day": _day(c["day"]), "point": c["point"], "amount": c["amount"], "comment": c.get("comment") or "", "author": c.get("author", ""),
               "at": _moment(c.get("at")), "state": CASH_WORDS.get(c["state"], "Ждёт подтверждения") + ("; учтено в расчёте" if c.get("settled") else ""),
               "note": note}


def history_rows(rows: List[dict]) -> Iterable[dict]:
    for g in rows:
        notes = (["сняли с кассы"] if g.get("cash") else []) + (["закрытие по %s" % _day(g["close"]["upto"])] if g.get("close") else []) \
            + (["отменено"] if g.get("cancelled") else [])
        yield {"at": _moment(g["at"]), "point": g["point"], "count": g.get("active"), "amount": g["amount"], "author": g.get("author", ""),
               "note": ", ".join(notes)}
