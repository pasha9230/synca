"""«Аналитика рекламы» as files («Выгрузить», export_any, the owner 2026-12-10): the table of the ads (the rows the page shows, groups and
ads, with every column of ads_tree.COLUMNS but the live bid) and the two tables under the charts (by day, by brand), for the period,
the grouping and the filters of the page. The margin, the profit after the ads and ROMI are MONEY fields. Read only."""
from __future__ import annotations

from typing import Iterable, List

from . import ads_tree, export_any
from .export_any import MONEY, OFFICE, Field

MONEY_KEYS = {"margin", "profit", "romi"}

TABLE = export_any.Spec("ads", "Аналитика рекламы", [
    Field("label", "Группа / объявление", OFFICE, 40), Field("kind", "Строка", OFFICE, 12), Field("depth", "Уровень", OFFICE, 8),
    Field("account", "Аккаунт", OFFICE, 18), Field("ad_id", "Наш Id", OFFICE, 14), Field("avito_id", "Номер на Авито", OFFICE, 14)]
    + [Field(key, label, MONEY if key in MONEY_KEYS else OFFICE, 14) for key, label, _tip in ads_tree.COLUMNS if key != "bid"],
    default=("label", "kind") + ads_tree.SHOWN_DEFAULT, filename="reklama")

DAYS = export_any.Spec("ads_days", "Расход и продажи по дням", [
    Field("day", "День", OFFICE, 12), Field("spend", "Расход, ₽", OFFICE, 14), Field("pieces", "Продано шин", OFFICE, 10)], filename="reklama-dni")

BRANDS = export_any.Spec("ads_brands", "Реклама по брендам", [
    Field("name", "Бренд", OFFICE, 18), Field("spend", "Расход, ₽", OFFICE, 14), Field("pieces", "Продано шин", OFFICE, 10),
    Field("cpa", "На шину, ₽", OFFICE, 12), Field("profit", "Прибыль после рекламы, ₽", MONEY, 16)], filename="reklama-brendy")

KINDS = {"group": "группа", "ad": "объявление"}


def _day(value) -> str:
    value = str(value or "")
    return "%s.%s.%s" % (value[8:10], value[5:7], value[:4]) if len(value) >= 10 else value


def table_rows(data: dict) -> Iterable[dict]:
    """The «Итого» first, then the rows of the tree as shown (the line «Показаны первые…» is not a row)."""
    total = data.get("total") or {}
    if total:
        yield dict({k: total["m"].get(k) for k, _l, _t in ads_tree.COLUMNS if k != "bid"}, label="Итого", kind="итого", depth=0)
    for r in data.get("rows") or []:
        if r["kind"] not in KINDS:
            continue
        ad = r.get("ad") or {}
        row = {k: r["m"].get(k) for k, _l, _t in ads_tree.COLUMNS if k != "bid"}
        row.update(label=r["label"], kind=KINDS[r["kind"]], depth=r["depth"] + 1, account=r.get("account", "") if r["kind"] == "ad" else "",
                   ad_id=ad.get("ad_id") or "", avito_id=ad.get("avito_id") or "")
        yield row


def day_rows(data: dict) -> List[dict]:
    return [{"day": _day(d["day"]), "spend": d["spend"], "pieces": d["pieces"]} for d in data.get("series") or []]


def brand_rows(data: dict) -> List[dict]:
    return [{"name": b["name"], "spend": b["m"]["spend"], "pieces": b["m"]["pieces"], "cpa": b["m"]["cpa"], "profit": b["m"]["profit"]}
            for b in data.get("brands") or []]


SPECS = {"table": (TABLE, table_rows), "days": (DAYS, day_rows), "brands": (BRANDS, brand_rows)}
