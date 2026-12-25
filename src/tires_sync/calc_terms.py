"""«Настройки → Условия расчёта» (the owner 2026-11-30): the one table of the supplier's terms — the order's expected margin and the unit
economics («Юнит-экономика») read it, nothing else (the old supplier_terms is moved here once and is no longer read).

A term: a brand of the supplier, a season (any / winter / summer / all-season), a size (any / «до R17 вкл.» / «выше R17» / one R),
«Условия поставщика %» and «ЁЖ %» (our own percent), «Действует с». The expected margin of a position = the purchase (supplier_price × qty)
× (supplier % + ЁЖ %) / 100. The rows moved from supplier_terms keep their split (discount, bonus, markdown) so the unit economics
count exactly as before. Terms are typed here by hand only (the owner 2026-12-01): the table upload and «Применить уценки к ценам» are gone;
the rows they wrote stay as they are. A term never reaches the prices: those are typed in «Бренды и наценки».

History: a term is never changed nor deleted. A new term of the same brand, season and size is a new version: the one whose «Действует с»
is the latest on the day wins (on the same day, the one saved last). The day of an order: the day of the WebMIM invoice, else the day the order
was made. Priority: an exact term beats a general one — season first, then the size (one R, then «до/выше R17», then any); no term → None.

Bonus or discount (the owner 2026-12-03, `kind_of` / `counted`, the one rule of every money path): the supplier's % of a brand is either a
BONUS (paid back later: it adds to the profit) or a DISCOUNT (already inside the WebMIM price «Цена MIM», the price we really paid: adding it
again counts it twice). Told by the brand's % in «Бренды и наценки» (the feed's active pricing, «BRAND|season» → pct_small / pct_large) for
the position's season and size (≤ R17 small, > R17 large): a markdown (< 0) or exactly 0 = bonus brand → supplier % + ЁЖ %
(the owner 2026-12-04: «(бонус − уценка) + ЕЖ»; with no bonus the term is 0 and only ЁЖ is left); a markup (> 0) = discount brand → ЁЖ % only (the supplier % is not added and the purchase gets no further discount). Unknown →
bonus (as before 2026-12-03, never made up): the brand (or its season) not in the pricing, no pricing at all; the position's season not
priced and the brand's other seasons of that size not all > 0; the size not known and the two sizes of different signs. The brand key is
exact («S2:…» of another warehouse is its own brand). The sign is the one IN FORCE ON THE DAY of the order or the sale (the owner
2026-12-04, brand_history.DatedPricing): a change of a brand's % from the 1st never turns the orders and sales before it."""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Iterable, List, Optional

from . import store

ANY_SEASON = ""                          # «все» сезоны
SEASONS = {ANY_SEASON: "Все сезоны", "winter": "Зима", "summer": "Лето", "all": "Всесезон"}
ANY_RADIUS = 0                           # «все» радиусы
SIZE_CLASSES = {"": "", "small": "до R17 вкл.", "large": "выше R17"}
SMALL_MAX = 17                           # the split of the pricing and of the unit economics (economics.size_class)
RADII = (12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24)
LIMITS = (-50.0, 50.0)
COLUMNS = ("id, brand_key, season, radius, size_class, supplier_pct, our_pct, discount_pct, bonus_pct, markdown_pct, valid_from, created,"
           " author, source, replaced")
EDITORS = frozenset({"owner", "partner"})
MOVED_KEY = "calc_terms.moved_supplier_terms"
OLD_DEFAULT_DAY = "2026-10-01"           # an old row without any day (the owner 2026-11-30)
BONUS, DISCOUNT = "bonus", "discount"    # the kind of a brand's supplier % (kind_of)
KIND_NAMES = {BONUS: "бонус", DISCOUNT: "скидка в цене MIM"}


def pricing_of(conn) -> dict:
    """The feed's active «Бренды и наценки» ({"BRAND|season": {"pct_small", "pct_large"}}) with its journal (brand_history.DatedPricing:
    `.at(day)` the pricing in force on a day); empty when the settings are not made yet."""
    from . import brand_history
    from .settings_store import SettingsNotInitialized, get_active
    try:
        pricing = get_active(conn)[1].get("pricing") or {}
    except SettingsNotInitialized:
        pricing = {}
    from . import supplier_sale                              # «Распродажа поставщика» (2026-12-10): THE purchase of a sale position
    return attach_general(conn, supplier_sale.attach(conn, brand_history.dated(conn, pricing)))


# --- «ЕЖ для всех товаров» (the owner 2026-12-24: «ЕЖ есть для всех», «админ-панель всему голова»; before: «ЕЖ по всем брендам
# одинаковый, 10» 01.12, «ЕЖ наш остаётся фиксированным всегда» 10.12) ----------------------------------------------------------------
# A position with no term of «Условия расчёта» still gets our ЕЖ: the general % of ⚙ on the page «Условия расчёта», a list of versions
# with «Действует с» (the latest not after the day wins), a history and «Отменить». Its bonus is 0 and it is marked «бонус не задан». A
# brand's own term keeps its own «ЁЖ %» (the brand's own value) and adds its bonus. The general ЕЖ never counts on the days counted
# already: the verified import rows (finance_verified_row, up to its last day) and a closed period (finance_period) never change.

GENERAL_KEY = "calc_terms.general_ezh"
GENERAL_SEED = {"pct": 10.0, "from": "2026-11-27"}     # the first version until the owner saves one (the owner 2026-12-24: «сейчас 10 %»,
                                                       # the panel counts the money itself from 27.11); shown and changed in ⚙
GENERAL_ATTR = "_general_ezh"


def _versions(conn) -> List[dict]:
    import json
    raw = store.get_state(conn, GENERAL_KEY)
    try:
        got = json.loads(raw) if raw else None
    except ValueError:
        got = None
    if isinstance(got, dict) and isinstance(got.get("versions"), list):
        return [v for v in got["versions"] if isinstance(v, dict)]
    return [dict(GENERAL_SEED, id=1, at="", by="начальное значение (владелец 24.12)", undone="")]


def general_ezh(conn, today: str = "") -> dict:
    """{"pct" (in force today, None: none), "from", "versions" (newest first, with "state": current / future / old / undone)}."""
    versions = _versions(conn)
    live = sorted((v for v in versions if not v.get("undone")), key=lambda v: (v["from"], v["id"]))
    today = today[:10] or "9999-12-31"
    now = [v for v in live if v["from"] <= today]
    current = now[-1] if now else None
    shown = []
    for v in sorted(versions, key=lambda v: v["id"], reverse=True):
        state = "undone" if v.get("undone") else "future" if v["from"] > today else "current" if v is current else "old"
        shown.append(dict(v, state=state))
    return {"pct": current["pct"] if current else None, "from": current["from"] if current else "", "versions": shown}


def _save_versions(conn, versions: List[dict]) -> None:
    import json
    store.set_state(conn, GENERAL_KEY, json.dumps({"versions": versions}, ensure_ascii=False))


def add_general_ezh(conn, value, valid_from, now: str, author: str) -> dict:
    """A new version of «ЕЖ для всех товаров» (0–50 %, «Действует с»); the old ones stay (the history). The sales written keep their money
    (their recount: «Пересчитать продажи», «было → станет»). The journal keeps «было → станет»."""
    pct = _pct(value, "ЕЖ для всех товаров")
    if pct < 0:
        raise ValueError("ЕЖ для всех товаров: от 0 до %g %%." % LIMITS[1])
    day = _day(valid_from)
    versions = _versions(conn)
    was = general_ezh(conn, day)["pct"]
    new = {"id": max([v["id"] for v in versions] + [0]) + 1, "pct": pct, "from": day, "at": now, "by": author, "undone": ""}
    _save_versions(conn, versions + [new])
    store.write_audit(conn, now, author, "calc_terms_general_ezh", {"было": was, "станет": pct, "с": day, "id": new["id"]})
    return new


def undo_general_ezh(conn, version_id, now: str, author: str) -> dict:
    """«Отменить» a version: marked undone (kept in the history); the one before it counts again. The first version is never undone
    alone (a new one replaces it)."""
    versions = _versions(conn)
    found = next((v for v in versions if str(v["id"]) == str(version_id)), None)
    if found is None or found.get("undone"):
        raise ValueError("Такой версии нет или она уже отменена: обновите страницу.")
    if sum(1 for v in versions if not v.get("undone")) < 2:
        raise ValueError("Это единственное значение: чтобы изменить ЕЖ, сохраните новое.")
    found["undone"], found["undone_by"] = now, author
    _save_versions(conn, versions)
    store.write_audit(conn, now, author, "calc_terms_general_ezh_undo", {"id": found["id"], "pct": found["pct"], "с": found["from"]})
    return found


def general_first_day(conn) -> str:
    """The earliest «Действует с» of a live version (the recount looks at the sales from it)."""
    days = [v["from"] for v in _versions(conn) if not v.get("undone")]
    return min(days) if days else "9999-12-31"


def attach_general(conn, pricing):
    """pricing_of: the general ЕЖ rides on the pricing every money path already passes (an attribute, as the supplier's sale)."""
    try:
        versions = sorted(((v["from"], v["id"], float(v["pct"])) for v in _versions(conn) if not v.get("undone")))
        try:
            closed = [tuple(r) for r in conn.execute("SELECT start_day, end_day FROM finance_period")]
        except Exception:                # noqa: BLE001 - a base without «Раздел прибыли»: nothing is closed
            closed = []
        try:
            verified = (conn.execute("SELECT MAX(day) FROM finance_verified_row").fetchone() or [None])[0] or ""
        except Exception:                # noqa: BLE001 - no import table: nothing verified
            verified = ""
        setattr(pricing, GENERAL_ATTR, {"versions": versions, "closed": closed, "verified": str(verified)[:10]})
    except AttributeError:
        pass
    return pricing


def general_on(pricing, day: Optional[str]) -> Optional[float]:
    """The general ЕЖ % on `day` (the version in force then), or None: no general ЕЖ given with the pricing (a plain dict: as before
    2026-12-24), no day, no version yet, a day of the verified import, a closed period, or 0 %."""
    got = getattr(pricing, GENERAL_ATTR, None) if pricing is not None else None
    day = str(day or "")[:10]
    if not got or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None
    if (got["verified"] and day <= got["verified"]) or any(start <= day <= end for start, end in got["closed"]):
        return None
    pct = None
    for start, _id, value in got["versions"]:
        if start <= day:
            pct = value
    return pct or None


def general_term(pct: float, brand_key: str, day: str) -> dict:
    """The term of a position without a term of its own: no supplier % (no bonus), our ЕЖ only, marked "general" («бонус не задан»)."""
    return {"id": 0, "brand_key": brand_key, "season": ANY_SEASON, "radius": ANY_RADIUS, "size_class": "", "supplier_pct": 0.0,
            "our_pct": float(pct), "discount_pct": 0.0, "bonus_pct": 0.0, "monthly_pct": float(pct), "markdown_pct": 0.0,
            "valid_from": str(day)[:10], "general": True}


def _diameter(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def kind_of(pricing: Optional[dict], brand_key: str, season: str, diameter, day: Optional[str] = None) -> str:
    """BONUS or DISCOUNT of a position (the module's doc): the sign of the brand's % in «Бренды и наценки» in force on `day` (pricing_of
    keeps the journal; a plain dict or no day: as it is); unknown → BONUS."""
    if day and hasattr(pricing, "at"):
        pricing = pricing.at(day)
    if not pricing or not brand_key:
        return BONUS
    d = _diameter(diameter)
    sides = ("pct_small",) if 0 < d <= SMALL_MAX else ("pct_large",) if d > SMALL_MAX else ("pct_small", "pct_large")
    rule = pricing.get("%s|%s" % (brand_key, season or ""))
    rules = [rule] if isinstance(rule, dict) else [r for k, r in pricing.items()
                                                  if isinstance(r, dict) and k.rpartition("|")[0] == brand_key]
    values = []
    for r in rules:
        for side in sides:
            try:
                values.append(float(r[side]))
            except (KeyError, TypeError, ValueError):
                return BONUS
    return DISCOUNT if values and all(v > 0 for v in values) else BONUS


def counted(term: Optional[dict], pricing: Optional[dict], brand_key: str, season: str, diameter, day: Optional[str] = None) -> Optional[dict]:
    """The term as it counts for this position: a copy with "kind" and "supplier_counted" (the supplier % that adds to the profit: all of
    it for a bonus brand, 0 for a discount one); for a discount brand also discount_pct = bonus_pct = 0 (the unit economics' shape:
    economics.unit then takes the purchase at the WebMIM price and adds only ЁЖ). The same term again gives the same (idempotent).
    No term: the general ЕЖ (general_on: «ЕЖ есть для всех», the owner 2026-12-24) when the pricing carries it and the day takes it."""
    if not term:
        pct = general_on(pricing, day)
        if pct is None:
            return term
        term = general_term(pct, brand_key, day)
    kind = kind_of(pricing, brand_key, season, diameter, day)
    if term.get("supplier_pct") is not None:
        supplier = float(term["supplier_pct"])
    else:                                                    # a term of an order's position kept in the unit shape only
        supplier = float(term.get("discount_pct") or 0) + float(term.get("bonus_pct") or 0)
    out = dict(term, kind=kind, supplier_counted=supplier if kind == BONUS else 0.0)
    if kind == DISCOUNT:
        out.update(discount_pct=0.0, bonus_pct=0.0)
    return out


def next_month_start(today: str) -> str:
    """The default «Действует с»: the 1st of the next month."""
    d = date.fromisoformat(today[:10])
    return (date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)).isoformat()


def size_label(t: dict) -> str:
    if t.get("radius"):
        return "R%d" % t["radius"]
    return SIZE_CLASSES.get(t.get("size_class") or "", "") or "все радиусы"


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


def _size(value) -> tuple:
    """The form's «Радиус»: '' all, «small»/«large», «17» or «R17» one radius → (radius, size_class)."""
    text = str(value or "").strip()
    if text in ("small", "large"):
        return ANY_RADIUS, text
    text = text.upper().lstrip("R")
    try:
        radius = int(text) if text else ANY_RADIUS
    except ValueError:
        raise ValueError("Радиус: «все», «до R17», «выше R17» или число, например 17.")
    if radius != ANY_RADIUS and not 10 <= radius <= 30:
        raise ValueError("Радиус: от R10 до R30.")
    return radius, ""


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
    radius, size_class = _size(row.get("radius"))
    return {"brand_key": brand, "season": season, "radius": radius, "size_class": size_class,
            "supplier_pct": _pct(row.get("supplier_pct"), "Условия поставщика"), "our_pct": _pct(row.get("our_pct"), "ЁЖ"),
            "valid_from": _day(row.get("valid_from"))}


def _insert(conn, term: dict, now: str, author: str, source: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO calc_terms (brand_key, season, radius, size_class, supplier_pct, our_pct, discount_pct, bonus_pct, markdown_pct,"
        " valid_from, created, author, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (term["brand_key"], term["season"], term["radius"], term.get("size_class") or "", term["supplier_pct"], term["our_pct"],
         term.get("discount_pct"), term.get("bonus_pct"), term.get("markdown_pct"), term["valid_from"], now, author, source))
    return cur.lastrowid


def add_term(conn, row: dict, now: str, author: str, brand_keys: Optional[Iterable[str]] = None) -> int:
    """A new version: always a new row; the old ones stay as they were (the history)."""
    term = prepare(row, brand_keys)
    with conn:
        new_id = _insert(conn, term, now, author)
    store.write_audit(conn, now, author, "calc_term_added", dict(term, id=new_id))
    return new_id


def list_terms(conn, with_replaced: bool = False) -> List[dict]:
    """The terms that count; with_replaced: the page's history too (the rows a CSV of the same day replaced, while the upload was there)."""
    names = [c.strip() for c in COLUMNS.split(",")]
    rows = conn.execute("SELECT %s FROM calc_terms%s ORDER BY brand_key, season, radius, size_class, valid_from DESC, id DESC"
                        % (COLUMNS, "" if with_replaced else " WHERE replaced = ''")).fetchall()
    return [dict(zip(names, r)) for r in rows]


def as_unit(t: dict) -> dict:
    """A term in the shape of the unit economics (economics.unit, order_item.terms): the split of a moved row as
    it was; a typed term is all bonus (the margin is the same: discount and bonus add up), no markdown."""
    discount = float(t["discount_pct"]) if t.get("discount_pct") is not None else 0.0
    bonus = float(t["bonus_pct"]) if t.get("bonus_pct") is not None else float(t["supplier_pct"]) - discount
    size = t.get("size_class") or ("" if t.get("radius") else "all")       # «all»: the old shape of «все радиусы»
    return dict(t, discount_pct=discount, bonus_pct=bonus, monthly_pct=float(t["our_pct"]), size_class=size)


def _key(t: dict) -> tuple:
    return (t["brand_key"], t.get("season") or "", t.get("radius") or 0, t.get("size_class") or "")


def with_state(terms: List[dict], today: str) -> List[dict]:
    """Each term marked: «current» (in force today for its brand, season and size), «future» (from a later day), «old» (replaced)."""
    current = {}
    for t in terms:
        if t["valid_from"] <= today and not t.get("replaced"):
            best = current.get(_key(t))
            if best is None or (t["valid_from"], t["id"]) > (best["valid_from"], best["id"]):
                current[_key(t)] = t
    out = []
    for t in terms:
        state = "old" if t.get("replaced") else "future" if t["valid_from"] > today else ("current" if current.get(_key(t)) is t else "old")
        out.append(dict(t, state=state, total_pct=round(t["supplier_pct"] + t["our_pct"], 2), size=size_label(t),
                        season_name=SEASONS.get(t["season"], t["season"])))
    return out


def grouped(terms: List[dict], today: str, query: str = "") -> List[dict]:
    """The page by brand: [{"brand", "current", "planned", "history"}], the current ones from the general to the exact."""
    wanted = query.strip().casefold()
    groups = {}
    for t in with_state(terms, today):
        label = re.sub(r"^S\d+:", "", t["brand_key"])
        if wanted and wanted not in label.casefold():
            continue
        g = groups.setdefault(t["brand_key"], {"brand": t["brand_key"], "label": label, "current": [], "planned": [], "history": []})
        g[{"current": "current", "future": "planned", "old": "history"}[t["state"]]].append(t)
    for g in groups.values():
        g["current"].sort(key=lambda t: (t["season"] != "", t["season"], t["radius"] != 0 or t["size_class"] != "", t["size_class"], t["radius"]))
        g["planned"].sort(key=lambda t: (t["valid_from"], t["season"], t["radius"]))
        g["history"].sort(key=lambda t: (t["valid_from"], t["id"]), reverse=True)
    return sorted(groups.values(), key=lambda g: g["label"].casefold())


def _size_level(t: dict, diameter: int) -> Optional[int]:
    """2: the term names this radius; 1: its class «до/выше R17»; 0: any size; None: not this tyre."""
    radius = t.get("radius") or 0
    if radius:
        return 2 if radius == diameter else None
    size = t.get("size_class") or ""
    if size in ("", "all"):                          # «all»: the shape of an old row (economics.pick_terms callers)
        return 0
    return 1 if size == ("small" if diameter <= SMALL_MAX else "large") else None


def pick(terms: Iterable[dict], brand_key: str, season: str, diameter, day: str, pricing: Optional[dict] = None) -> Optional[dict]:
    """The term of a position on that day: the most exact one that holds (the season first, then the size: one R, «до/выше R17», any),
    of it the version in force on the day (the latest «Действует с» not after the day; on the same day the one saved last).
    The one choice of the order's line and of the unit economics (economics.pick_terms). With `pricing` (pricing_of): the term as it
    counts (`counted`: bonus or discount); without: the term as typed (kept on an order's position, counted when its money is read)."""
    diameter = _diameter(diameter)
    best, best_key = None, None
    for t in terms:
        if t["brand_key"] != brand_key or t["valid_from"] > day:
            continue
        exact_season = (t.get("season") or "") != ANY_SEASON
        if exact_season and t["season"] != season:
            continue
        level = _size_level(t, diameter)
        if level is None:
            continue
        key = (exact_season, level, t["valid_from"], t.get("id") or 0)
        if best_key is None or key > best_key:
            best, best_key = t, key
    return best if pricing is None else counted(best, pricing, brand_key, season, diameter, day)


def expected_margin(item: dict, terms: Iterable[dict], day: str, pricing: Optional[dict] = None) -> Optional[dict]:
    """{"purchase", "pct", "margin", "term", "kind"} of one position: purchase = supplier_price × qty, margin = purchase × pct / 100,
    pct = the supplier % that counts (`counted`: none for a discount brand) + ЁЖ %; None when no term holds for it or its purchase is not
    known. `pricing`: pricing_of(conn) — every caller of the panel passes it (None: as before 2026-12-03, all bonus)."""
    try:
        price, qty = float(item.get("supplier_price") or 0), int(item.get("qty") or 0)
    except (TypeError, ValueError):
        return None
    if price <= 0 or qty <= 0:
        return None
    term = pick(terms, item.get("brand_key") or "", item.get("season") or "", item.get("diameter"), day,
                pricing if pricing is not None else {})
    if term is None:
        return None
    from .supplier_sale import is_hand, is_marked, purchase_of    # a supplier's sale: its price is the purchase, no bonus (the owner 2026-12-10)
    price, clearance = purchase_of(pricing, item.get("goods_id"), day, price, is_hand(item), is_marked(item))   # a hand one beats it (2026-12-12)
    purchase = price * qty
    supplier, ezh = (0.0 if clearance else float(term["supplier_counted"])), float(term["our_pct"])
    pct = supplier + ezh
    return {"purchase": round(purchase, 2), "pct": round(pct, 2), "margin": round(purchase * pct / 100.0, 2), "term": term,
            "kind": term["kind"], "supplier_pct": round(supplier, 2), "ezh_pct": round(ezh, 2),
            "bonus": round(purchase * supplier / 100.0, 2), "ezh": round(purchase * ezh / 100.0, 2), "clearance": clearance,
            "general": bool(term.get("general"))}


def profit_parts(purchase: float, sale: float, supplier_pct: float, ezh_pct: float, discount_pct: float = 0.0, clearance: bool = False) -> dict:
    """THE formula of the expected profit of a position (the owner 2026-12-07), unrounded: profit = (sale − purchase MIM) + purchase MIM ×
    (supplier % + ЕЖ %) / 100. `supplier_pct`: the supplier % that counts (calc_terms.counted: 0 for a discount brand); a moved row of the
    old «Условия поставщика» may hold a part of it as a discount at purchase (`discount_pct`, then supplier_pct is its bonus part only):
    the same sum, kept apart for the line «cost» of the unit economics. A sale below the purchase (a concession) gives a negative diff: it
    takes its part off the bonus. {"cost": purchase less the discount, "diff": sale − cost, "bonus", "ezh", "profit"}. Each caller rounds as
    it always did: position_profit (the card, the table) per part to kopecks, economics.unit (the unit economics, a sale, an order's
    position) once at the end; the commission and the promotion of Avito are not in it (economics.unit takes them off after)."""
    if clearance:                        # a supplier's sale (the owner 2026-12-10): «просто итоговая цена» — no bonus, no discount; ЕЖ stays
        supplier_pct = discount_pct = 0.0
    purchase = float(purchase)
    cost = purchase * (1 - float(discount_pct) / 100.0)
    bonus, ezh = purchase * float(supplier_pct) / 100.0, purchase * float(ezh_pct) / 100.0
    diff = float(sale) - cost
    return {"cost": cost, "diff": diff, "bonus": bonus, "ezh": ezh, "profit": diff + bonus + ezh}


def position_profit(item: dict, terms: Iterable[dict], day: str, pricing: Optional[dict] = None) -> Optional[dict]:
    """The expected profit of one position by the owner's rule (2026-12-07): profit = (sale − purchase MIM) + purchase MIM × (bonus % + ЕЖ %),
    the bonus 0 for a discount brand; a sale below the purchase (a concession) takes its difference off the bonus. expected_margin's keys
    plus "name", "sale" (None without a sale price), "diff" (sale − purchase) and "profit" (None without a sale price). None: no purchase,
    no pieces or no term (as expected_margin). The one count of the order card, of the order's positions and of the table (order_sheet)."""
    one = expected_margin(item, terms, day, pricing)
    if one is None:
        return None
    try:
        sale = float(item.get("sale_unit") or 0) * int(item.get("qty") or 0)
    except (TypeError, ValueError):
        sale = 0.0
    if sale > 0:                         # profit_parts; the card shows each part in kopecks and the profit as their sum (as before)
        parts = profit_parts(one["purchase"], sale, one["supplier_pct"], one["ezh_pct"], clearance=one.get("clearance", False))
        diff = round(parts["diff"], 2)
        return dict(one, name=item.get("name") or "", sale=round(sale, 2), diff=diff, profit=round(diff + one["bonus"] + one["ezh"], 2))
    return dict(one, name=item.get("name") or "", sale=None, diff=None, profit=None)


def order_margin(items: Iterable[dict], terms: Iterable[dict], day: str, pricing: Optional[dict] = None) -> Optional[dict]:
    """The order's line: {"margin" (bonus + ЕЖ ₽), "pct" (of the purchase of the counted positions), "counted", "missing", "day"}; None without
    a single position that has a term (no value, not 0). The expected profit of the counted positions (position_profit, the owner 2026-12-07):
    "sale", "purchase", "diff" (sale − purchase), "bonus", "ezh" (₽), "profit" (None when a counted position has no sale price yet:
    "no_sale"), "lines" (each counted position), "supplier_pct" / "ezh_pct" (one value when all the positions have it, else None), "kind"
    (bonus when any position is a bonus one)."""
    terms = list(terms)
    margin, purchase, counted, missing, sale, bonus, ezh, no_sale = 0.0, 0.0, 0, 0, 0.0, 0.0, 0.0, 0
    lines = []
    for item in items:
        try:
            nothing = float(item.get("supplier_price") or 0) <= 0 or int(item.get("qty") or 0) <= 0
        except (TypeError, ValueError):
            nothing = True
        if nothing:                      # no purchase (0 pieces, no price): not a position «без условий», it is not counted at all
            continue
        one = position_profit(item, terms, day, pricing)
        if one is None:
            missing += 1
            continue
        counted += 1
        margin += one["margin"]
        purchase += one["purchase"]
        bonus += one["bonus"]
        ezh += one["ezh"]
        if one["sale"] is None:
            no_sale += 1
        else:
            sale += one["sale"]
        lines.append(one)
    if not counted:
        return None
    one_value = lambda key: lines[0][key] if all(x[key] == lines[0][key] for x in lines) else None   # noqa: E731
    diff = None if no_sale else round(sale - purchase, 2)
    return {"margin": round(margin, 2), "pct": round(100.0 * margin / purchase, 1) if purchase else 0.0, "counted": counted,
            "missing": missing, "day": day, "purchase": round(purchase, 2), "sale": round(sale, 2), "diff": diff,
            "bonus": round(bonus, 2), "ezh": round(ezh, 2),
            "profit": None if no_sale else round(sum(x["profit"] for x in lines), 2),
            "no_sale": no_sale, "lines": lines, "supplier_pct": one_value("supplier_pct"), "ezh_pct": one_value("ezh_pct"),
            "kind": BONUS if any(x["kind"] == BONUS for x in lines) else DISCOUNT,
            "no_bonus": sum(1 for x in lines if x.get("general")), "general": all(x.get("general") for x in lines)}       # «бонус не задан»: only the general ЕЖ (2026-12-24)


def order_day(conn, card: dict) -> str:
    """The day the terms are taken on: the WebMIM invoice of the order, else the day it was made. The rest of an order that came in parts
    (order_arrive): the day of the client's one order."""
    from .order_sheet import _invoice_day
    from .order_arrive import root_of
    first = root_of(conn, card["id"]) if card.get("id") else None
    if first and first != card["id"]:
        row = conn.execute("SELECT id, created_at, webmim_id, webmim_number FROM order_card WHERE id = ?", (first,)).fetchone()
        if row:
            card = dict(zip(("id", "created_at", "webmim_id", "webmim_number"), row))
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
    return order_margin(items, list_terms(conn), order_day(conn, card), pricing_of(conn))


# --- the move of «Условия поставщика» of «Юнит-экономика» (supplier_terms), once ----------------------------------------------------------

def moved_row(old: dict) -> dict:
    """One supplier_terms row as a calc_terms row: supplier % = discount + bonus, ЁЖ = monthly (ЕЖ), the size class as it was, the split
    and the markdown kept; «Действует с» = its own start date, else the day it was made, else 01.10.2026."""
    start = str(old.get("valid_from") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
        start = str(old.get("created") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
        start = OLD_DEFAULT_DAY
    size = old.get("size_class") or "all"
    discount, bonus = float(old.get("discount_pct") or 0), float(old.get("bonus_pct") or 0)
    return {"brand_key": old["brand_key"], "season": old["season"], "radius": ANY_RADIUS, "size_class": "" if size == "all" else size,
            "supplier_pct": discount + bonus, "our_pct": float(old.get("monthly_pct") or 0), "discount_pct": discount, "bonus_pct": bonus,
            "markdown_pct": float(old.get("markdown_pct") or 0), "valid_from": start}


def move_supplier_terms(conn, now: str) -> Optional[dict]:
    """Once (the mark MOVED_KEY): every supplier_terms row into calc_terms; supplier_terms stays as it is, unread. An old «все радиусы»
    row that came after an older «до/выше R17» row of its brand and season is also written for that size: the old rule «the latest day
    wins» gave it to those tyres, and here the exact size would win — so the unit economics count as before. The report goes to the journal:
    {"rows", "written", "report": [{"было", "станет"}]}. None: moved already."""
    if store.get_state(conn, MOVED_KEY):
        return None
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")              # two processes starting at once: one moves, the other sees the mark
    try:
        if store.get_state(conn, MOVED_KEY):
            conn.rollback()
            return None
        result = _move(conn, now)
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (MOVED_KEY, now))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if result["rows"]:
        store.write_audit(conn, now, "система", "calc_terms_moved", {"rows": result["rows"], "written": result["written"],
                                                                    "report": result["report"]})     # «было → станет», row by row
    return result


def _move(conn, now: str) -> dict:
    cols = "id, brand_key, season, size_class, markdown_pct, discount_pct, bonus_pct, monthly_pct, valid_from, created"
    old = [dict(zip(cols.split(", "), r)) for r in conn.execute("SELECT %s FROM supplier_terms ORDER BY valid_from, id" % cols)]
    plan = []                                         # (valid_from, order on the day: copies first, the exact ones last, old id, row)
    for o in old:
        new = moved_row(o)
        plan.append((new["valid_from"], 1 if new["size_class"] else 0, o["id"], new, o))
        if not new["size_class"]:
            for size in ("small", "large"):
                earlier = any(x["brand_key"] == o["brand_key"] and x["season"] == o["season"] and x["size_class"] == size
                              and moved_row(x)["valid_from"] < new["valid_from"] for x in old)
                if earlier:
                    plan.append((new["valid_from"], 0, o["id"], dict(new, size_class=size), o))
    plan.sort(key=lambda p: (p[0], p[1], p[2]))
    report = []
    for _day_, _order, old_id, new, o in plan:
        _insert(conn, new, now, "перенос из «Юнит-экономики»", "supplier_terms:%d" % old_id)
        report.append({"было": "%s · %s · %s: уценка %s %%, скидка %s %%, бонус %s %%, ЕЖ %s %%, с %s" % (
                           o["brand_key"], o["season"], o["size_class"], o["markdown_pct"], o["discount_pct"], o["bonus_pct"],
                           o["monthly_pct"], o["valid_from"]),
                       "станет": "%s · %s · %s: поставщик %s %% (скидка %s + бонус %s), ЁЖ %s %%, уценка %s %%, с %s" % (
                           new["brand_key"], SEASONS.get(new["season"], new["season"]), size_label(new), round(new["supplier_pct"], 2),
                           new["discount_pct"], new["bonus_pct"], new["our_pct"], new["markdown_pct"], new["valid_from"])})
    return {"rows": len(old), "written": len(plan), "report": report}


# --- «Позиции без условий поставщика» (the plan of «Расчеты» 2026-12-07): only shown, nothing is filled in by itself -------------------

MISSING_DAYS = 30


def _season(value) -> str:
    """The season a term is picked by (as the unit economics, economics_view.season_of): winter / summer, else all-season."""
    return value if value in ("winter", "summer", "all") else "all"


def without_terms(conn, today: str, days: int = MISSING_DAYS) -> List[dict]:
    """The brands whose positions are sold in the last `days` days (the sales, not reversed) or are in the feed now (published_state ×
    the supplier's card) and have no term of «Условия расчёта» in force today: their bonus and ЕЖ are not counted anywhere (pick → None).
    [{"brand", "label", "feed" (positions in the feed), "sold" (tyres sold), "sizes" (["Зима R16, R17", …])}], the most sold first; [] when
    every position has a term. Today's term, not the sale's day: a term added now takes the brand off the list at once."""
    from datetime import timedelta
    import json
    terms = list_terms(conn)
    start = (date.fromisoformat(today[:10]) - timedelta(days=int(days) - 1)).isoformat()
    out: dict = {}

    known: dict = {}                       # (brand, season, R) → has a term today: one pick per size, not per position

    def mark(brand: str, season: str, diameter) -> Optional[dict]:
        if not brand:
            return None
        key = (brand, season, _diameter(diameter))
        if key not in known:
            known[key] = pick(terms, brand, season, diameter, today) is not None
        if known[key]:
            return None
        row = out.setdefault(brand, {"brand": brand, "label": re.sub(r"^S\d+:", "", brand), "feed": 0, "sold": 0, "sizes": set()})
        d = _diameter(diameter)
        row["sizes"].add((season, d))
        return row

    for brand, season, diameter, pieces in conn.execute(
            "SELECT brand_key, season, diameter, SUM(pieces) FROM sale WHERE reversed_at IS NULL AND day >= ? AND day <= ?"
            " GROUP BY brand_key, season, diameter", (start, today[:10])):
        row = mark(brand, _season(season), diameter)
        if row is not None:
            row["sold"] += int(pieces or 0)
    goods = sorted({r[0] for r in conn.execute("SELECT DISTINCT goods_id FROM published_state")})
    for i in range(0, len(goods), 500):
        part = goods[i:i + 500]
        for (data,) in conn.execute("SELECT data FROM catalog_item WHERE goods_id IN (%s)" % ",".join("?" * len(part)), part):
            try:
                d = json.loads(data)
            except ValueError:
                continue
            row = mark(str(d.get("brand_key") or ""), _season(d.get("season")), d.get("diameter"))
            if row is not None:
                row["feed"] += 1
    for row in out.values():                 # «Зима R16, R17», one line per season
        seasons: dict = {}
        for s, d in sorted(row["sizes"]):
            seasons.setdefault(s, []).append("R%d" % d if d else "")
        row["sizes"] = [(SEASONS.get(s, s) + " " + ", ".join(x for x in radii if x)).strip() for s, radii in seasons.items()]
    return sorted(out.values(), key=lambda r: (-r["sold"], -r["feed"], r["label"].casefold()))
