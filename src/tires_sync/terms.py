"""The supplier's terms per brand, season and size: the numbers unit economics is made of."""
from __future__ import annotations

import math
from typing import Dict, List, Optional

from . import store


def list_terms(conn) -> List[dict]:
    """The terms of the unit economics: «Настройки → Условия расчёта» (calc_terms), the one table since 2026-11-30, in the shape
    economics.unit and order_item.terms read (discount, bonus, monthly = ЁЖ, markdown)."""
    from . import calc_terms
    return [calc_terms.as_unit(t) for t in calc_terms.list_terms(conn)]


# --- commission and promotion of Avito (percents of the sale price) --------------------------------------------------------

PARAMS_KEY = "economics_params"


def get_params(conn) -> Dict[str, float]:
    import json
    raw = store.get_state(conn, PARAMS_KEY)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return {"fee_pct": float(data.get("fee_pct", 0.0)), "promo_pct": float(data.get("promo_pct", 0.0))}


def set_params(conn, fee, promo, now: str, author: str) -> None:
    import json
    values = {}
    for name, value, label in (("fee_pct", fee, "Комиссия Авито"), ("promo_pct", promo, "Реклама")):
        try:
            number = float(str(value).strip().replace(",", ".") or 0)
        except ValueError:
            raise ValueError("%s: нужно число, получено «%s»" % (label, value))
        if not math.isfinite(number) or not 0 <= number <= 50:
            raise ValueError("%s: допустимо от 0 до 50 %%" % label)
        values[name] = number
    store.set_state(conn, PARAMS_KEY, json.dumps(values))
    store.write_audit(conn, now, author, "economics_params", values)


# --- daily snapshots for the dynamics ----------------------------------------------------------------------------------------

def record_snapshot(conn, day: str, brands: List[dict]) -> None:
    """One row per brand per day (a second run on the same day replaces the first)."""
    with conn:
        conn.execute("DELETE FROM economics_snapshot WHERE day = ?", (day,))
        conn.executemany(
            "INSERT INTO economics_snapshot (day, brand_key, ads, stock, profit, sale_total, price_total, no_terms) VALUES (?,?,?,?,?,?,?,?)",
            [(day, b["brand"], b["ads"], b["stock"], b["profit"], b["sale_total"], b["price_total"], b["no_terms"]) for b in brands])


def snapshot_series(conn, brand: str = "", days: int = 30, today: Optional[str] = None) -> List[dict]:
    """Per day: ads, stock, potential profit, average margin (of the price) for all brands or for one."""
    query = "SELECT day, SUM(ads), SUM(stock), SUM(profit), SUM(sale_total), SUM(no_terms), SUM(price_total) FROM economics_snapshot"
    args: list = []
    where = []
    if brand:
        where.append("brand_key = ?")
        args.append(brand)
    if today:
        where.append("day <= ?")
        args.append(today)
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " GROUP BY day ORDER BY day DESC LIMIT ?"
    rows = conn.execute(query, args + [int(days)]).fetchall()
    out = []
    for day, ads, stock, profit, sale_total, no_terms, price_base in reversed(rows):
        out.append({"day": day, "ads": int(ads), "stock": int(stock), "profit": round(profit, 2), "sale_total": round(sale_total, 2),
                    "no_terms": int(no_terms),
                    "margin_pct": round(100.0 * profit / price_base, 2) if price_base else 0.0})
    return out
