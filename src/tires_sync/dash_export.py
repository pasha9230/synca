"""«Аналитика → Дашборд»: the tables under the charts as files («Выгрузить», export_any, the owner 2026-12-10). The same numbers the
«Таблица» of each chart shows (finance_dash_charts), for the period and the slice of the page. The page is the money right's only; the
sums are MONEY fields all the same. Read only."""
from __future__ import annotations

from typing import Callable, Dict, Iterable, List, Tuple

from . import export_any
from .export_any import MONEY, OFFICE, Field


def _spec(key: str, title: str, fields) -> export_any.Spec:
    return export_any.Spec("dash_" + key, title, fields, filename="dashboard-" + key.replace("_", "-"))


def _pct(value):
    return None if value is None else round(float(value), 1)


TREND = [Field("label", "Период", OFFICE, 14), Field("revenue", "Оборот, ₽", MONEY, 14), Field("profit", "Наценка, ₽", MONEY, 14),
         Field("pieces", "Шин", OFFICE, 8), Field("prev_revenue", "Оборот прошлого периода, ₽", MONEY, 16)]
SHARE = [Field("name", "Название", OFFICE, 22), Field("pieces", "Шин", OFFICE, 8), Field("revenue", "Оборот, ₽", MONEY, 14),
         Field("profit_per_tyre", "Наценка на шину, ₽", MONEY, 14)]

# key → (the spec, the rows of the charts `ch`)
TABLES: Dict[str, Tuple[export_any.Spec, Callable[[dict], Iterable[dict]]]] = {
    "trend_day": (_spec("trend_day", "Оборот и наценка по дням", [Field("label", "День", OFFICE, 14)] + TREND[1:]),
                  lambda ch: ch["trend"]["days"]),
    "trend_week": (_spec("trend_week", "Оборот и наценка по неделям", [Field("label", "Неделя", OFFICE, 14)] + TREND[1:]),
                   lambda ch: ch["trend"]["weeks"]),
    "accounts": (_spec("accounts", "Продажи по аккаунтам", [Field("name", "Аккаунт", OFFICE, 22), Field("revenue", "Оборот, ₽", MONEY, 14),
                                                            Field("pieces", "Шин", OFFICE, 8), Field("share", "Доля, %", MONEY, 9)]),
                 lambda ch: [dict(a, share=_pct(a.get("share"))) for a in ch["accounts"] or []]),
    "sizes": (_spec("sizes", "Топ размеров", [Field("name", "Размер", OFFICE, 16)] + SHARE[1:]), lambda ch: ch["sizes"] or []),
    "brands": (_spec("brands", "Бренды: шины и наценка", [Field("name", "Бренд", OFFICE, 18)] + SHARE[1:]), lambda ch: ch["brands"] or []),
    "funnel": (_spec("funnel", "Путь заказа", [Field("name", "Этап", OFFICE, 22), Field("orders", "Заказов", OFFICE, 10),
                                               Field("pct", "% от новых", OFFICE, 10)]), None),
    "points": (_spec("points", "Наши точки", [Field("name", "Точка", OFFICE, 20), Field("issued", "Выдано шин", OFFICE, 10),
                                                Field("refuse_pct", "Невыкуп, %", OFFICE, 10), Field("accrued", "Начислено, ₽", MONEY, 14)]),
               lambda ch: [dict(p, refuse_pct=_pct(p.get("refuse_pct"))) for p in (ch["points"] or {}).get("rows") or []]),
    "seasons": (_spec("seasons", "Сезон по неделям", [Field("label", "Неделя", OFFICE, 14), Field("winter", "Зима", OFFICE, 8),
                                                      Field("summer", "Лето", OFFICE, 8), Field("all", "Всесезон", OFFICE, 10),
                                                      Field("none", "не указан", OFFICE, 10)]),
                lambda ch: [{"label": w["label"], "winter": w["Зима"], "summer": w["Лето"], "all": w["Всесезон"], "none": w["не указан"]}
                            for w in ch["seasons"] or []]),
    "cash": (_spec("cash", "Деньги по неделям", [Field("label", "Неделя", OFFICE, 14), Field("in", "Пришло, ₽", MONEY, 14),
                                                 Field("out", "Ушло, ₽", MONEY, 14), Field("balance", "Остаток на конец, ₽", MONEY, 16)]),
             lambda ch: (ch["cash"] or {}).get("weeks") or []),
    "waterfall": (_spec("waterfall", "Из наценки в чистую прибыль", [Field("name", "Статья", OFFICE, 30), Field("amount", "Сумма, ₽", MONEY, 14)]),
                  lambda ch: ch["waterfall"] or []),
}


def _funnel(ch: dict) -> List[dict]:
    fn = ch["funnel"] or {}
    steps = fn.get("steps") or []
    top = steps[0]["orders"] if steps else 0
    rows = [{"name": s["name"], "orders": s["orders"], "pct": round(100.0 * s["orders"] / top) if top else 0} for s in steps]
    return rows + [{"name": "Отмена", "orders": fn.get("cancelled", 0)}, {"name": "Невыкуп", "orders": fn.get("refused", 0)}] if steps else []


def heat_spec(ch: dict) -> export_any.Spec:
    """«Когда продаём»: a column a week of the period (as the page's table)."""
    cols = (ch["heat"] or {}).get("cols") or []
    return _spec("heat", "Когда продаём", [Field("day", "День", OFFICE, 10)] + [Field("w%d" % i, str(c), OFFICE, 9) for i, c in enumerate(cols)])


def heat_rows(ch: dict) -> List[dict]:
    out = []
    for r in (ch["heat"] or {}).get("rows") or []:
        row = {"day": r["name"]}
        for i, x in enumerate(r["cells"]):
            row["w%d" % i] = x["pieces"] if x else None
        out.append(row)
    return out


def spec_of(key: str, ch: dict) -> export_any.Spec:
    if key == "heat":
        return heat_spec(ch)
    spec = TABLES[key][0]
    if key.startswith("trend_") and (ch.get("trend") or {}).get("prev") is False:       # «Не сравнивать»: no column of the period before
        return export_any.Spec(spec.section, spec.title, [f for f in spec.fields if f.key != "prev_revenue"], filename=spec.filename)
    return spec


def rows_of(key: str, ch: dict) -> List[dict]:
    if key == "heat":
        return heat_rows(ch)
    if key == "funnel":
        return _funnel(ch)
    return list(TABLES[key][1](ch))


KEYS = tuple(TABLES) + ("heat",)
