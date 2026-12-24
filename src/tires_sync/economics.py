"""Unit economics of a tire: what it costs us, what it brings and what is left.

The owner sells below the supplier price on purpose; the money is made on the supplier's terms: a discount at purchase,
a bonus (a percent of the price that comes back to the account) and a monthly bonus (ЕЖ) for cash purchases. All of it is
counted from the supplier's price (the price in the unload)."""
from __future__ import annotations

from typing import Dict, Iterable, Optional

SMALL_MAX = 17            # «до R17 вкл.» is small, everything above is large (the same split the pricing uses)


def size_class(diameter: int) -> str:
    return "small" if diameter <= SMALL_MAX else "large"


def pick_terms(rows: Iterable[dict], brand_key: str, season: str, diameter: int, day: str, pricing: Optional[dict] = None) -> Optional[dict]:
    """The supplier's terms in force on this day: the one choice of «Условия расчёта» (calc_terms.pick) — the most exact term wins
    (season, then one R, then «до/выше R17», then any), of it the latest start date not after the day. `pricing` (calc_terms.pricing_of):
    the term as it counts (bonus or discount brand, calc_terms.counted); None: as typed — what an order's position keeps (its money and
    its sale count it when read: orders._item, sales.add_sale)."""
    from .calc_terms import pick
    return pick(rows, brand_key, season, diameter, day, pricing)


def unit(price: float, sale: float, terms: Optional[dict], fee_pct: float = 0.0, promo_pct: float = 0.0, pieces: int = 1,
         clearance: bool = False) -> Dict[str, float]:
    """Money of one tire (pieces=1) or of a set (pieces=4): supplier price → what we pay and get back → margin. The margin is the one
    expected profit of a position (calc_terms.profit_parts: (sale − purchase MIM) + purchase × (supplier % + ЕЖ %), the owner 2026-12-07)
    less the commission and the promotion of Avito, two lines of their own. `terms` as counted (calc_terms.counted): the supplier % =
    discount + bonus (0 for a discount brand); a moved row's discount stays apart only for the line «cost» (the purchase less it)."""
    from .calc_terms import profit_parts
    t = terms or {}
    discount, bonus, monthly = (float(t.get(k) or 0.0) for k in ("discount_pct", "bonus_pct", "monthly_pct"))
    parts = profit_parts(price, sale, bonus, monthly, discount, clearance=clearance)     # a supplier's sale: no bonus, no discount
    cost, bonus_rub, monthly_rub = parts["cost"], parts["bonus"], parts["ezh"]
    fee, promo = sale * fee_pct / 100.0, sale * promo_pct / 100.0
    margin = parts["profit"] - fee - promo
    out = {"price": price, "sale": sale, "cost": cost, "bonus": bonus_rub, "monthly": monthly_rub, "fee": fee, "promo": promo,
           "margin": margin}
    out = {key: round(value * pieces, 2) for key, value in out.items()}
    out["margin_pct_price"] = round(100.0 * margin / price, 2) if price else 0.0
    out["margin_pct_sale"] = round(100.0 * margin / sale, 2) if sale else 0.0
    out["has_terms"] = terms is not None
    out["general"] = bool(t.get("general"))          # only the general ЕЖ: «бонус не задан» (calc_terms.general_term, 2026-12-24)
    return out
