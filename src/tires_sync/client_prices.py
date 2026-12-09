"""The prices a B2B client sells at (the owner 2026-12-08): «Рекомендованная» = our price to the client (its conditions; none — the price of
our Avito feed, which is what the conditions of the role give) + `rec_pct` % (10, a setting of «B2B → Настройки», journal «b2b_rec_pct»);
«Ваша цена» = the client's own «Управление ценами»: a hand price of a tyre, else the % of its most exact rule (brand, season, radius: the
more of them a rule names, the stronger), else the recommended one. Our prices to the client and the Avito feed never change here: this
only reads `price` (the client's purchase) and adds on top of it."""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from . import store

REC_KEY = "shop.rec_pct"
REC_DEFAULT = 10.0
PCT_MIN, PCT_MAX = -50.0, 300.0
PRICE_MAX = 10_000_000
MAX_RULES = 200
MAX_HAND = 500
SEASONS = {"summer": "Лето", "winter": "Зима", "all": "Всесезон"}


class PriceError(ValueError):
    def __init__(self, message: str, field: str = ""):
        super().__init__(message)
        self.field = field


def tens(value: float) -> int:
    """To whole tens of rubles (the catalog's own step)."""
    return int(round(value / 10.0)) * 10


def rec_pct(conn) -> float:
    try:
        value = float(store.get_state(conn, REC_KEY) or REC_DEFAULT)
    except (TypeError, ValueError):
        return REC_DEFAULT
    return value if PCT_MIN <= value <= PCT_MAX else REC_DEFAULT


def _pct(text, name: str = "Наценка", field: str = "pct") -> float:
    raw = str(text or "").strip().replace(",", ".").replace("%", "")
    try:
        value = float(raw)
    except ValueError:
        raise PriceError("%s: число процентов, например 10 или 7,5." % name, field)
    if not PCT_MIN <= value <= PCT_MAX:
        raise PriceError("%s: от %d до %d %%." % (name, PCT_MIN, PCT_MAX), field)
    return round(value, 2)


def save_rec_pct(conn, text, now: str, author: str) -> bool:
    """«Рекомендованная цена клиенту: наша цена + N %» (the owner); True when it changed, the journal keeps was → now."""
    value, before = _pct(text, "Рекомендованная наценка", "rec_pct"), rec_pct(conn)
    if value == before:
        return False
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (REC_KEY, repr(value)))
    store.write_audit(conn, now, author, "b2b_rec_pct", {"was": before, "now": value})
    conn.commit()
    return True


def recommended(price: int, pct: float) -> int:
    return tens(price * (100.0 + pct) / 100.0)


# ---- the client's own prices («Управление ценами») -----------------------------------------------------------------------------------

def rules(conn, login: str) -> List[dict]:
    rows = conn.execute("SELECT id, brand, season, radius, pct FROM client_markup WHERE login = ? ORDER BY brand = '', brand, season = '', "
                        "season, radius = 0, radius", (login,)).fetchall()
    return [{"id": r[0], "brand": r[1], "season": r[2], "radius": r[3], "pct": r[4], "season_label": SEASONS.get(r[2], ""),
             "label": _rule_label(r[1], r[2], r[3])} for r in rows]


def _rule_label(brand: str, season: str, radius: int) -> str:
    parts = [p for p in (brand.upper() if brand else "", SEASONS.get(season, ""), "R%d" % radius if radius else "") if p]
    return " · ".join(parts) or "На все шины"


def save_rule(conn, login: str, form, now: str) -> bool:
    """A rule: the % on all tyres (nothing named) or of a brand / a season / a radius and their mix; the same set again replaces its %."""
    brand = " ".join(str(form.get("brand", "") or "").split()).lower()[:60]
    season = str(form.get("season", "") or "")
    if season not in ("", *SEASONS):
        raise PriceError("Сезон: из списка.", "season")
    radius_text = str(form.get("radius", "") or "").strip().upper().lstrip("R")
    if radius_text and (not radius_text.isdigit() or not 10 <= int(radius_text) <= 30):
        raise PriceError("Радиус: число от 10 до 30, например 17.", "radius")
    radius = int(radius_text or 0)
    pct = _pct(form.get("pct"))
    have = conn.execute("SELECT pct FROM client_markup WHERE login = ? AND brand = ? AND season = ? AND radius = ?",
                        (login, brand, season, radius)).fetchone()
    if have is None and conn.execute("SELECT COUNT(*) FROM client_markup WHERE login = ?", (login,)).fetchone()[0] >= MAX_RULES:
        raise PriceError("Правил не больше %d: удалите ненужные." % MAX_RULES)
    if have is not None and have[0] == pct:
        return False
    conn.execute("INSERT INTO client_markup (login, brand, season, radius, pct, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                 "ON CONFLICT (login, brand, season, radius) DO UPDATE SET pct = excluded.pct", (login, brand, season, radius, pct, now))
    conn.commit()
    return True


def drop_rule(conn, login: str, rule_id) -> bool:
    try:
        rid = int(rule_id)
    except (TypeError, ValueError):
        return False
    done = conn.execute("DELETE FROM client_markup WHERE id = ? AND login = ?", (rid, login)).rowcount   # never another client's rule
    conn.commit()
    return bool(done)


def hand_prices(conn, login: str) -> Dict[str, dict]:
    return {r[0]: {"price": r[1], "label": r[2]} for r in
            conn.execute("SELECT goods_id, price, label FROM client_hand_price WHERE login = ? ORDER BY label", (login,))}


def clean_price(text, field: str = "price") -> int:
    raw = "".join(str(text or "").split()).replace("₽", "").replace(",", ".")
    try:
        value = float(raw)
    except ValueError:
        raise PriceError("Цена: число рублей, например 7500.", field)
    if not 1 <= value <= PRICE_MAX:
        raise PriceError("Цена: от 1 до %d ₽." % PRICE_MAX, field)
    return int(round(value))


def save_hand(conn, login: str, goods_id: str, text, label: str, now: str) -> Optional[int]:
    """A hand price of one tyre (a position the client may see: the panel checked it); empty text takes it away. Returns the price."""
    if not str(text or "").strip():
        conn.execute("DELETE FROM client_hand_price WHERE login = ? AND goods_id = ?", (login, goods_id))
        conn.commit()
        return None
    price = clean_price(text)
    have = conn.execute("SELECT 1 FROM client_hand_price WHERE login = ? AND goods_id = ?", (login, goods_id)).fetchone()
    if have is None and conn.execute("SELECT COUNT(*) FROM client_hand_price WHERE login = ?", (login,)).fetchone()[0] >= MAX_HAND:
        raise PriceError("Ручных цен не больше %d: уберите ненужные." % MAX_HAND)
    conn.execute("INSERT INTO client_hand_price (login, goods_id, price, label, updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT (login, goods_id) "
                 "DO UPDATE SET price = excluded.price, label = excluded.label, updated_at = excluded.updated_at", (login, goods_id, price, label[:200], now))
    conn.commit()
    return price


class Pricer:
    """One read of the client's settings for a page: retail(item) — «Рекомендованная», mine(item) — «Ваша цена»."""

    def __init__(self, conn, login: str):
        self.pct = rec_pct(conn)
        self.rules = rules(conn, login)
        self.hand = hand_prices(conn, login)

    def retail(self, item) -> int:
        if getattr(item, "rec", None):                       # «Продаёт» (b2b_program) on: its recommended price stays (our Avito price)
            return int(item.rec)
        return recommended(int(item.price), self.pct)

    def rule_of(self, item) -> Optional[dict]:
        o = item.offer
        season = getattr(o.season, "value", o.season)
        best, weight = None, -1
        for r in self.rules:
            if r["brand"] and r["brand"] != item.brand:
                continue
            if r["season"] and r["season"] != season:
                continue
            if r["radius"] and r["radius"] != int(o.diameter):
                continue
            w = (4 if r["brand"] else 0) + (2 if r["season"] else 0) + (1 if r["radius"] else 0)
            if w > weight:
                best, weight = r, w
        return best

    def mine(self, item) -> int:
        hand = self.hand.get(item.offer.goods_id)
        if hand:
            return int(hand["price"])
        rule = self.rule_of(item)
        if rule is not None:
            return tens(int(item.price) * (100.0 + rule["pct"]) / 100.0)
        return self.retail(item)


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)
