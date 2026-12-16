"""«Аналитика» as files («Выгрузить», export_any, the owner 2026-12-10), the fourth part: the tables of «Продажи и воронка» (/analytics),
«Юнит-экономика» (brands, the positions of a brand, «Воронка»), «Продажи» and «Отчёт по заказам» (their own CSV of before is now the
common window: the file by default has the columns of before), «Пункты выдачи → К начислению» and «Аналитика точек».

The same numbers the pages show, for their filters; nothing is counted anew. The sums are MONEY fields (the purchase, the profit, the
bonus + ЕЖ besides by their own «Видеть …»: export_view.FIELD_KIND). Read only."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

from . import export_any, sales
from .export_any import MONEY, OFFICE, Field


def _day(value) -> str:
    value = str(value or "")
    return "%s.%s.%s" % (value[8:10], value[5:7], value[:4]) if len(value) >= 10 else value


def _pct(value, scale: float = 100.0) -> Optional[float]:
    return None if value is None else round(float(value) * scale, 1)


def _brand(key) -> str:
    return re.sub(r"^S\d+:", "", key or "")


# ---- «Продажи и воронка» (/analytics) ------------------------------------------------------------------------------------------
POINTS = export_any.Spec("anl_points", "Выплаты точкам по продажам", [
    Field("point", "Точка", OFFICE, 20), Field("orders", "Заказов", OFFICE, 9), Field("issue_fee", "За выдачу, ₽", MONEY, 13),
    Field("bonus_fee", "Бонусы, ₽", MONEY, 13), Field("point_fee", "Всего точке, ₽", MONEY, 13)], filename="analitika-vyplaty-tochkam")

FUNNEL = export_any.Spec("anl_funnel", "Воронка «чат → заказ → выдан»", [
    Field("label", "Срез", OFFICE, 22), Field("chats", "Чатов", OFFICE, 9), Field("chats_with_order", "С заказом", OFFICE, 10),
    Field("chat_to_order", "Чат → заказ, %", OFFICE, 11), Field("orders", "Заказов", OFFICE, 9), Field("issued", "Выдано", OFFICE, 9),
    Field("cancelled", "Отказ", OFFICE, 9), Field("returned", "Возврат", OFFICE, 9), Field("open", "В работе", OFFICE, 9),
    Field("order_to_issued", "Заказ → выдан, %", OFFICE, 11)], filename="analitika-voronka")

HANDED = export_any.Spec("anl_handed", "Переданные точкой", [
    Field("point", "Точка", OFFICE, 20), Field("handed", "Передан", OFFICE, 9), Field("work", "В работе", OFFICE, 9),
    Field("done", "Выполнен", OFFICE, 9), Field("lost", "Не состоялось", OFFICE, 11), Field("tyres", "Шин выдано", OFFICE, 10),
    Field("rate", "Передан → выполнен, %", OFFICE, 12)], filename="analitika-peredannye")

TIMES = export_any.Spec("anl_times", "Время на этапах", [
    Field("name", "Этап", OFFICE, 24), Field("count", "Пребываний", OFFICE, 11), Field("mean", "В среднем, ч", OFFICE, 11),
    Field("median", "Медиана, ч", OFFICE, 11), Field("stuck", "Зависли сейчас", OFFICE, 11), Field("limit", "Срок этапа, ч", OFFICE, 11)],
    filename="analitika-etapy")

ANALYTICS = {"points": POINTS, "funnel": FUNNEL, "handed": HANDED, "times": TIMES}


def points_rows(money: Optional[dict]) -> List[dict]:
    if not money or not money.get("by_point"):
        return []
    rows = [{k: r.get(k) for k in ("point", "orders", "issue_fee", "bonus_fee", "point_fee")} for r in money["by_point"]]
    return rows + [{"point": "Итого", "orders": money["orders"], "issue_fee": money["issue_fees"], "bonus_fee": money["bonus_fees"],
                    "point_fee": money["point_fees"]}]


def funnel_rows(funnel: dict, slice_name: str) -> List[dict]:
    out = []
    for r in [r for r in funnel["rows"] if r.get("key") != "all"] + [dict(funnel["total"], label="Итого")]:
        has_chats = r.get("chats") is not None
        out.append({"label": r.get("label") or slice_name, "chats": r.get("chats"), "chats_with_order": r.get("chats_with_order") if has_chats else None,
                    "chat_to_order": _pct(r.get("chat_to_order"), 100.0) if r.get("chat_to_order") is not None else None,
                    "orders": r.get("orders"), "issued": r.get("issued"), "cancelled": r.get("cancelled"), "returned": r.get("returned"),
                    "open": r.get("open"), "order_to_issued": _pct(r.get("order_to_issued"))})
    return out


def handed_rows(handed: dict) -> List[dict]:
    if not handed.get("rows"):
        return []
    return [{"point": r.get("point"), "handed": r.get("handed"), "work": r.get("work"), "done": r.get("done"), "lost": r.get("lost"),
             "tyres": r.get("tyres"), "rate": _pct(r.get("rate"))} for r in handed["rows"] + [dict(handed["total"], point="Итого")]]


def times_rows(times: dict) -> List[dict]:
    stuck = {s["name"]: s for s in times.get("stuck") or []}
    out = []
    for s in times.get("stays") or []:
        st = stuck.get(s["name"])
        out.append({"name": s["name"], "count": s.get("count"),
                    "mean": round(s["mean_hours"], 1) if s.get("mean_hours") is not None else None,
                    "median": round(s["median_hours"], 1) if s.get("median_hours") is not None else None,
                    "stuck": st["count"] if st and st.get("count") else None, "limit": st.get("limit_hours") if st and st.get("count") else None})
    return out


# ---- «Юнит-экономика» -----------------------------------------------------------------------------------------------------------
BRANDS = export_any.Spec("anl_econ_brands", "Юнит-экономика по брендам", [
    Field("brand", "Бренд", OFFICE, 18), Field("published", "Публикуется", OFFICE, 11), Field("ads", "Объявлений", OFFICE, 10),
    Field("stock", "Остаток, шт.", OFFICE, 10), Field("sale_total", "Выручка на остатках, ₽", MONEY, 15),
    Field("profit", "Прибыль на остатках, ₽", MONEY, 15), Field("margin_pct", "Маржа от прайса, %", MONEY, 11),
    Field("sold", "Продано за 30 дней, шт.", OFFICE, 11), Field("sold_profit", "Прибыль по факту, ₽", MONEY, 14),
    Field("no_terms", "Без условий, поз.", OFFICE, 10)], filename="yunit-ekonomika-brendy")

ITEMS = export_any.Spec("anl_econ_items", "Позиции бренда", [
    Field("name", "Позиция", OFFICE, 40), Field("season", "Сезон", OFFICE, 10), Field("stock", "Остаток, шт.", OFFICE, 9),
    Field("supplier_price", "Цена поставщика, ₽", MONEY, 13), Field("sale", "Цена продажи, ₽", MONEY, 13), Field("cost", "Закупка, ₽", MONEY, 13),
    Field("bonus", "Бонус + ЕЖ, ₽", MONEY, 12), Field("fee", "Комиссия + реклама, ₽", MONEY, 13), Field("margin", "Прибыль за шину, ₽", MONEY, 13),
    Field("set4", "Прибыль за комплект ×4, ₽", MONEY, 14), Field("margin_pct", "Маржа от прайса, %", MONEY, 11),
    Field("has_terms", "Условия поставщика", OFFICE, 11), Field("sold", "Продано за 30 дней, шт.", OFFICE, 11),
    Field("sold_profit", "Прибыль по факту, ₽", MONEY, 13), Field("status", "Статус", OFFICE, 18)], filename="yunit-ekonomika-pozicii")

ADS_FUNNEL = export_any.Spec("anl_econ_funnel", "Воронка объявлений", [
    Field("title", "Объявление", OFFICE, 40), Field("observed", "Наблюдаем, дн.", OFFICE, 10), Field("price", "Цена, ₽", OFFICE, 12),
    Field("views", "Просмотры", OFFICE, 10), Field("contacts", "Контакты", OFFICE, 10), Field("favorites", "Избранное", OFFICE, 10),
    Field("rate", "Контакт / просмотр, %", OFFICE, 11), Field("pieces", "Продано, шт.", OFFICE, 10), Field("margin", "Маржа, ₽", MONEY, 12),
    Field("label", "Где проседает", OFFICE, 20), Field("advice", "Совет", OFFICE, 40)], filename="voronka-obyavleniy")

SEASONS = {"winter": "зима", "summer": "лето", "all": "всесезонные"}


def brand_rows(brands: List[dict], fact_by_brand: Dict[str, dict]) -> Iterable[dict]:
    for b in brands:
        fact = fact_by_brand.get(b["brand"])
        pot = b.get("potential") or {}
        in_feed = bool(b.get("in_feed"))
        yield {"brand": _brand(b["brand"]), "published": in_feed, "ads": b.get("ads"), "stock": b.get("stock"), "sale_total": b.get("sale_total"),
               "profit": b.get("profit") if in_feed else (pot.get("profit") if pot.get("positions") else None),
               "margin_pct": b.get("margin_pct_price") if in_feed else (pot.get("margin_pct_price") if pot.get("positions") else None),
               "sold": fact["pieces"] if fact else None, "sold_profit": fact["margin"] if fact else None, "no_terms": b.get("no_terms") or None}


def item_rows(rows: List[dict], fact: Dict[str, dict]) -> Iterable[dict]:
    for r in rows:
        u, sold = r.get("unit"), fact.get(r.get("goods_id"))
        yield {"name": r["name"] + (" (%s)" % r["car_type"] if r.get("car_type") else ""), "season": SEASONS.get(r.get("kind") or r.get("season"), r.get("season") or ""),
               "stock": r.get("stock"), "supplier_price": r.get("supplier_price"),
               "sale": u["sale"] if u else None, "cost": u["cost"] if u else None, "bonus": round(u["bonus"] + u["monthly"], 2) if u else None,
               "fee": round(u["fee"] + u["promo"], 2) if u else None, "margin": u["margin"] if u else None,
               "set4": r["set4"]["margin"] if u and r.get("set4") else None, "margin_pct": u["margin_pct_price"] if u else None,
               "has_terms": "есть" if r.get("has_terms") else "нет", "sold": sold["pieces"] if sold else None,
               "sold_profit": sold["margin"] if sold else None, "status": "в фиде" if r.get("state") == "feed" else (r.get("reason") or "")}


def ads_funnel_rows(rows: List[dict]) -> Iterable[dict]:
    for r in rows:
        yield {"title": r.get("title"), "observed": r.get("observed_days"), "price": r.get("price") or None, "views": r.get("views"),
               "contacts": r.get("contacts"), "favorites": r.get("favorites"), "rate": _pct(r.get("rate")) if r.get("views") else None,
               "pieces": r.get("pieces") or None, "margin": r.get("margin") if r.get("pieces") else None,
               "label": (r.get("label") or "") + ("" if r.get("reliable") or r.get("code") == "watching" else " (мало данных)"),
               "advice": r.get("advice") or ""}


ECONOMICS = {"brands": BRANDS, "items": ITEMS, "funnel": ADS_FUNNEL}


# ---- «Продажи» (the CSV of before: the same columns by default) ------------------------------------------------------------
SALES = export_any.Spec("fin_sales", "Продажи", [
    Field("day", "Дата", OFFICE, 11), Field("name", "Позиция", OFFICE, 40), Field("brand", "Бренд", OFFICE, 14), Field("season", "Сезон", OFFICE, 11),
    Field("radius", "Радиус", OFFICE, 8), Field("kind", "Вид", OFFICE, 12), Field("pieces", "Шин", OFFICE, 7),
    Field("price", "Цена поставщика", MONEY, 13), Field("sale", "Выручка", MONEY, 13), Field("cost", "Закупка", MONEY, 13),
    Field("bonus", "Бонус", MONEY, 11), Field("monthly", "ЕЖ", MONEY, 11), Field("fee", "Комиссия", MONEY, 11), Field("promo", "Реклама", MONEY, 11),
    Field("margin", "Прибыль", MONEY, 13), Field("account", "Аккаунт", OFFICE, 16), Field("point", "Точка", OFFICE, 16),
    Field("note", "Заметка", OFFICE, 24), Field("source", "Источник", OFFICE, 10)], filename="sales")


def sales_rows(rows: List[dict], accounts: Dict[int, str]) -> Iterable[dict]:
    for r in rows:
        account = accounts.get(r["account_id"], r["account_id"]) if r["account_id"] is not None else ""
        yield {"day": r["day"], "name": r["name"], "brand": r["brand_key"], "season": sales.SEASON_NAMES.get(r["season"], r["season"]),
               "radius": "R%d" % r["diameter"], "kind": sales.KIND_NAMES.get(r["ad_kind"], r["ad_kind"]), "pieces": r["pieces"],
               "price": r["price_total"], "sale": r["sale_total"], "cost": r["cost_total"], "bonus": r["bonus_total"], "monthly": r["monthly_total"],
               "fee": r["fee_total"], "promo": r["promo_total"], "margin": r["margin_total"], "account": account, "point": r["point"],
               "note": r["note"], "source": sales.SOURCE_NAMES.get(r["source"], r["source"])}


# ---- «Отчёт по заказам» (the CSV of before: the same columns and the lines under the table) ---------------------------------
def report_spec(labels: Dict[str, str]) -> export_any.Spec:
    """The two shares are named as the page names them (order_report.share_labels): one spec a request, the same section."""
    return export_any.Spec("fin_report", "Отчёт по заказам", [
        Field("point", "Точка", OFFICE, 30), Field("orders", "Заказов", OFFICE, 9), Field("pieces", "Шин", OFFICE, 7),
        Field("sale", "Выручка", MONEY, 13), Field("cost", "Закупка", MONEY, 13), Field("margin", "Прибыль", MONEY, 13),
        Field("fee", "Выплата точке", MONEY, 13), Field("net", "Чистая прибыль", MONEY, 13),
        Field("owner", labels.get("owner") or "Доля 1", MONEY, 13), Field("partner", labels.get("partner") or "Доля 2", MONEY, 13)],
        filename="orders-report")


def report_rows(report: dict, manual_name: str) -> List[dict]:
    keys = ("sale", "cost", "margin", "fee", "net", "owner", "partner")
    out = [dict({"point": r["point"], "orders": r["orders"], "pieces": r["pieces"]}, **{k: r[k] for k in keys})
           for r in report["lines"] + [report["total"]]]
    handoff = report.get("handoff") or {}
    if handoff.get("clients"):
        out.append({"point": "Переданные клиенты (входят в строки выше)", "orders": handoff["clients"], "fee": handoff["fee"]})
    manual = report.get("manual")
    if manual:
        out.append({"point": "%s (не входят в итог)" % manual_name, "pieces": manual["pieces"], "sale": manual["sale"], "cost": manual["cost"],
                    "margin": manual["margin"]})
    webmim = report.get("webmim") or {}
    if webmim.get("count"):
        out.append({"point": "Закупка из заказов WebMIM (боевой сервер), позиций", "orders": "%d из %d" % (webmim["count"], webmim["positions"])})
    return out


# ---- «Пункты выдачи → К начислению», «Аналитика точек» ----------------------------------------------------------------------
WAITING = export_any.Spec("payouts_waiting", "К начислению", [
    Field("point", "Точка", OFFICE, 18), Field("arrived", "Приехали", OFFICE, 11), Field("order", "Заказ", OFFICE, 12),
    Field("client", "Клиент", OFFICE, 22), Field("pieces", "Шин", OFFICE, 7), Field("expected", "Ожидается, ₽", MONEY, 12),
    Field("note", "Пометка", OFFICE, 20), Field("status", "Статус", OFFICE, 14)], filename="k-nachisleniyu")

POINT_STATS = export_any.Spec("payouts_points", "Аналитика точек", [
    Field("name", "Точка", OFFICE, 18), Field("to_arrive", "Заказ → приехало, медиана, ч", OFFICE, 13),
    Field("to_arrive_avg", "Заказ → приехало, среднее, ч", OFFICE, 13), Field("to_end", "На точке → итог, медиана, ч", OFFICE, 13),
    Field("to_end_avg", "На точке → итог, среднее, ч", OFFICE, 13), Field("received", "Принято заказов", OFFICE, 10),
    Field("pieces", "Принято шин", OFFICE, 9), Field("issued", "Выдано", OFFICE, 9), Field("handed", "Передано клиентов", OFFICE, 10),
    Field("oth", "Невыкуп, %", OFFICE, 9), Field("oth_n", "Невыкуп, заказов", OFFICE, 9), Field("cancel", "Отмена, %", OFFICE, 9),
    Field("cancel_n", "Отмена, заказов", OFFICE, 9), Field("ret", "Возврат, %", OFFICE, 9), Field("ret_n", "Возврат, заказов", OFFICE, 9),
    Field("open", "Ещё на точке", OFFICE, 9)],
    default=("name", "to_arrive", "to_end", "received", "issued", "handed", "oth", "cancel", "ret", "open"), filename="analitika-tochek")


def waiting_rows(waiting: List[dict], names: Dict[int, str], cards: Dict[int, dict]) -> Iterable[dict]:
    for w in waiting:
        card = cards.get(w["order"])
        notes = (["заказ удалён"] if w.get("deleted") else []) + (["шины на ОТХ"] if w.get("record") else [])
        yield {"point": names.get(w["point_id"], ""), "arrived": _day(w.get("arrived")), "order": (card["label"] if card else w["order"]) or "",
               "client": (card or {}).get("client") or "", "pieces": w.get("pieces"), "expected": w.get("expected"),
               "note": ", ".join(notes), "status": "к начислению"}


def point_stats_rows(rows: List[dict]) -> Iterable[dict]:
    def stat(st, key):
        return st.get(key) if st and st.get("n") else None
    for r in rows:
        share, outcomes = r.get("share") or {}, r.get("outcomes") or {}
        yield {"name": r["name"], "to_arrive": stat(r.get("to_arrive"), "med"), "to_arrive_avg": stat(r.get("to_arrive"), "avg"),
               "to_end": stat(r.get("to_end"), "med"), "to_end_avg": stat(r.get("to_end"), "avg"), "received": r.get("received"),
               "pieces": r.get("pieces"), "issued": r.get("issued"), "handed": r.get("handed"), "oth": share.get("oth"),
               "oth_n": outcomes.get("oth"), "cancel": share.get("cancel"), "cancel_n": outcomes.get("cancel"), "ret": share.get("return"),
               "ret_n": outcomes.get("return"), "open": outcomes.get("open")}
