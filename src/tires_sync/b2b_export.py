"""«B2B → Клиенты» and «Ждут оплаты» as files («Выгрузить», export_any, the owner 2026-12-10): the rows the pages list under their filters.
The client's money with us (debt, limit, balance, sums of the orders) is the office's, never a point's nor a client's; our purchase and
profit are not in these lists at all. Read only."""
from __future__ import annotations

from typing import Dict, Iterable, List

from . import export_any
from .export_any import OFFICE, Field

STATUS_WORDS = {"active": "Работает", "paused": "Приостановлен", "off": "Выключен"}

CLIENTS = export_any.Spec("b2b_clients", "B2B-клиенты", [
    Field("name", "Клиент", OFFICE, 28), Field("login", "Логин", OFFICE, 16), Field("kind", "Тип", OFFICE, 16), Field("level", "Уровень", OFFICE, 12),
    Field("legal_name", "Юр. название", OFFICE, 28), Field("inn", "ИНН", OFFICE, 14), Field("legal_address", "Юр. адрес", OFFICE, 30),
    Field("phone", "Телефон", OFFICE, 18), Field("contacts", "Контакты", OFFICE, 40), Field("manager", "Ответственный", OFFICE, 16),
    Field("addresses", "Адресов", OFFICE, 9), Field("orders", "Заказов", OFFICE, 9), Field("debt", "Долг, ₽", OFFICE, 12),
    Field("limit", "Лимит, ₽", OFFICE, 12), Field("balance", "Баланс, ₽", OFFICE, 12), Field("status", "Статус", OFFICE, 14),
    Field("tags", "Теги", OFFICE, 20), Field("source", "Источник", OFFICE, 16), Field("started_on", "Работаем с", OFFICE, 12)],
    default=("name", "login", "kind", "level", "phone", "manager", "addresses", "orders", "debt", "limit", "balance", "status"), filename="b2b-clients")

WAITING = export_any.Spec("b2b_waiting", "Ждут оплаты", [
    Field("id", "Заказ", OFFICE, 10), Field("name", "Клиент", OFFICE, 28), Field("login", "Логин", OFFICE, 16), Field("created", "Дата", OFFICE, 12),
    Field("stage", "Этап", OFFICE, 18), Field("pieces", "Штук", OFFICE, 8), Field("total", "Сумма, ₽", OFFICE, 12), Field("paid", "Оплачено, ₽", OFFICE, 12),
    Field("due", "Осталось оплатить, ₽", OFFICE, 14), Field("pay_word", "Оплата", OFFICE, 14)],
    default=("id", "name", "created", "total", "due"), filename="b2b-zhdut-oplaty")


def _day(value) -> str:
    value = str(value or "")
    return "%s.%s.%s" % (value[8:10], value[5:7], value[:4]) if len(value) >= 10 else value


def client_rows(clients: List[dict], cash: Dict[str, dict], kinds: Dict[str, str], names: Dict[str, str]) -> Iterable[dict]:
    for c in clients:
        money = cash.get(c["login"]) or {}
        yield {"name": c.get("name") or c["login"], "login": c["login"], "kind": kinds.get(c.get("kind"), c.get("kind") or ""),
               "level": c.get("level") or "", "legal_name": c.get("legal_name", ""), "inn": c.get("inn", ""), "legal_address": c.get("legal_address", ""),
               "phone": c.get("phone", ""), "contacts": "; ".join(", ".join(x for x in (p.get("name"), p.get("phone"), p.get("email")) if x)
                                                                   for p in c.get("contacts") or []),
               "manager": names.get(c.get("manager"), c.get("manager") or ""), "addresses": c.get("addresses", 0), "orders": c.get("orders", 0),
               "debt": money.get("debt"), "limit": money.get("limit"), "balance": money.get("balance"),
               "status": STATUS_WORDS.get(c.get("status"), c.get("status") or ""), "tags": c.get("tags", ""), "source": c.get("source", ""),
               "started_on": _day(c.get("started_on"))}


def waiting_rows(rows: List[dict]) -> Iterable[dict]:
    for w in rows:
        yield {"id": w["id"], "name": w.get("name", ""), "login": w.get("login", ""), "created": _day(w.get("created_at")), "stage": w.get("stage", ""),
               "pieces": w.get("pieces"), "total": w.get("total"), "paid": w.get("paid"), "due": w.get("due"), "pay_word": w.get("pay_word", "")}
