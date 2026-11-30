"""«Настройки → Условия расчёта» (the owner 2026-11-30): what an order is expected to bring by the supplier's terms.

A term: a brand of the supplier, a season (any / winter / summer / all-season), a radius (any / one R), «Условия поставщика %» and «ЁЖ %»
(our own percent), «Действует с». The expected margin of a position = the purchase (supplier_price × qty) × (supplier % + ЁЖ %) / 100.

History: a term is never changed nor deleted. A new term of the same brand, season and radius is a new version: the one whose «Действует с»
is the latest on the day wins (on the same day, the one saved last). The day of an order: the day of the WebMIM invoice, else the day the order
was made. Priority: brand+season+radius → brand+season → brand+radius → brand; no term → no value (None), never 0.

It is not a markup: the prices and the feed do not read it."""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Iterable, List, Optional

from . import store

ANY_SEASON = ""                          # «все» сезоны
SEASONS = {ANY_SEASON: "все", "winter": "зима", "summer": "лето", "all": "всесезон"}
ANY_RADIUS = 0                           # «все» радиусы
RADII = (12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24)
LIMITS = (-50.0, 50.0)
COLUMNS = "id, brand_key, season, radius, supplier_pct, our_pct, valid_from, created, author"
EDITORS = frozenset({"owner", "partner"})


def next_month_start(today: str) -> str:
    """The default «Действует с»: the 1st of the next month."""
    d = date.fromisoformat(today[:10])
    return (date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)).isoformat()


def _pct(value, label: str) -> float:
    text = re.sub(r"[\s  %]", "", str(value if value is not None else "")).replace("−", "-").replace(",", ".")
    if not text:
        raise ValueError("%s: укажите число." % label)
    try:
        number = float(text)
    except ValueError:
        raise ValueError("%s: нужно число, получено «%s»." % (label, value))
    if not math.isfinite(number) or not LIMITS[0] <= number <= LIMITS[1]:
        raise ValueError("%s: допустимо от %g до %g %%." % (label, LIMITS[0], LIMITS[1]))
    return round(number, 2)


def _day(value) -> str:
    text = str(value or "").strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValueError
        date.fromisoformat(text)
    except ValueError:
        raise ValueError("«Действует с»: нужна дата.")
    return text


def prepare(row: dict, brand_keys: Optional[Iterable[str]] = None) -> dict:
    """A term from the form, checked: ValueError with the words for the person."""
    brand = str(row.get("brand_key") or "").strip()
    if not brand:
        raise ValueError("Выберите бренд.")
    if brand_keys is not None and brand not in set(brand_keys):
        raise ValueError("Такого бренда нет в списке.")
    season = str(row.get("season") or "").strip()
    if season not in SEASONS:
        raise ValueError("Сезон: все, зима, лето или всесезон.")
    radius_text = str(row.get("radius") or "").strip().upper().lstrip("R")
    try:
        radius = int(radius_text) if radius_text else ANY_RADIUS
    except ValueError:
        raise ValueError("Радиус: «все» или число, например 17.")
    if radius != ANY_RADIUS and not 10 <= radius <= 30:
        raise ValueError("Радиус: от R10 до R30.")
    return {"brand_key": brand, "season": season, "radius": radius, "supplier_pct": _pct(row.get("supplier_pct"), "Условия поставщика"),
            "our_pct": _pct(row.get("our_pct"), "ЁЖ"), "valid_from": _day(row.get("valid_from"))}


def add_term(conn, row: dict, now: str, author: str, brand_keys: Optional[Iterable[str]] = None) -> int:
    """A new version: always a new row; the old ones stay as they were (the history)."""
    term = prepare(row, brand_keys)
    with conn:
        cur = conn.execute("INSERT INTO calc_terms (brand_key, season, radius, supplier_pct, our_pct, valid_from, created, author)"
                           " VALUES (?,?,?,?,?,?,?,?)", (term["brand_key"], term["season"], term["radius"], term["supplier_pct"],
                                                        term["our_pct"], term["valid_from"], now, author))
    store.write_audit(conn, now, author, "calc_term_added", dict(term, id=cur.lastrowid))
    return cur.lastrowid


def list_terms(conn) -> List[dict]:
    names = COLUMNS.split(", ")
    rows = conn.execute("SELECT %s FROM calc_terms ORDER BY brand_key, season, radius, valid_from DESC, id DESC" % COLUMNS).fetchall()
    return [dict(zip(names, r)) for r in rows]


def with_state(terms: List[dict], today: str) -> List[dict]:
    """Each term marked: «действует» (in force today for its brand, season and radius), «будет» (from a later day), «заменено»."""
    current = {}
    for t in terms:
        key = (t["brand_key"], t["season"], t["radius"])
        if t["valid_from"] <= today:
            best = current.get(key)
            if best is None or (t["valid_from"], t["id"]) > (best["valid_from"], best["id"]):
                current[key] = t
    out = []
    for t in terms:
        key = (t["brand_key"], t["season"], t["radius"])
        state = "future" if t["valid_from"] > today else ("current" if current.get(key) is t else "old")
        out.append(dict(t, state=state, total_pct=round(t["supplier_pct"] + t["our_pct"], 2)))
    return out


def pick(terms: Iterable[dict], brand_key: str, season: str, diameter, day: str) -> Optional[dict]:
    """The term of a position on that day. Per level (brand+season+radius, brand+season, brand+radius, brand) the version in force
    on the day (the latest «Действует с» not after the day; on the same day the one saved last); the most exact level that has one wins."""
    try:
        diameter = int(diameter or 0)
    except (TypeError, ValueError):
        diameter = 0
    best, best_key = None, None
    for t in terms:
        if t["brand_key"] != brand_key or t["valid_from"] > day:
            continue
        exact_season = t["season"] != ANY_SEASON
        exact_radius = t["radius"] != ANY_RADIUS
        if exact_season and t["season"] != season:
            continue
        if exact_radius and t["radius"] != diameter:
            continue
        key = (exact_season, exact_radius, t["valid_from"], t["id"])     # season beats radius: the owner's order of priority
        if best_key is None or key > best_key:
            best, best_key = t, key
    return best


def expected_margin(item: dict, terms: Iterable[dict], day: str) -> Optional[dict]:
    """{"purchase", "pct", "margin", "term"} of one position: purchase = supplier_price × qty, margin = purchase × pct / 100;
    None when no term holds for it or its purchase is not known."""
    try:
        price, qty = float(item.get("supplier_price") or 0), int(item.get("qty") or 0)
    except (TypeError, ValueError):
        return None
    if price <= 0 or qty <= 0:
        return None
    term = pick(terms, item.get("brand_key") or "", item.get("season") or "", item.get("diameter"), day)
    if term is None:
        return None
    purchase = price * qty
    pct = term["supplier_pct"] + term["our_pct"]
    return {"purchase": round(purchase, 2), "pct": round(pct, 2), "margin": round(purchase * pct / 100.0, 2), "term": term}


def order_margin(items: Iterable[dict], terms: Iterable[dict], day: str) -> Optional[dict]:
    """The order's line: {"margin", "pct" (of the purchase of the counted positions), "counted", "missing", "day"}; None without
    a single position that has a term (no value, not 0)."""
    terms = list(terms)
    margin, purchase, counted, missing = 0.0, 0.0, 0, 0
    for item in items:
        try:
            nothing = float(item.get("supplier_price") or 0) <= 0 or int(item.get("qty") or 0) <= 0
        except (TypeError, ValueError):
            nothing = True
        if nothing:                      # no purchase (0 pieces, no price): not a position «без условий», it is not counted at all
            continue
        one = expected_margin(item, terms, day)
        if one is None:
            missing += 1
            continue
        counted += 1
        margin += one["margin"]
        purchase += one["purchase"]
    if not counted:
        return None
    return {"margin": round(margin, 2), "pct": round(100.0 * margin / purchase, 1) if purchase else 0.0, "counted": counted,
            "missing": missing, "day": day}


def order_day(conn, card: dict) -> str:
    """The day the terms are taken on: the WebMIM invoice of the order, else the day it was made."""
    from .order_sheet import _invoice_day
    try:
        invoice = _invoice_day(conn, card)
    except Exception:                    # the order's money line must never break the card
        invoice = ""
    invoice = str(invoice or "")[:10]
    return invoice if re.fullmatch(r"\d{4}-\d{2}-\d{2}", invoice) else str(card.get("created_at") or "")[:10]


def for_card(conn, card: dict) -> Optional[dict]:
    items = card.get("items") or []
    if not items:
        return None
    return order_margin(items, list_terms(conn), order_day(conn, card))
