"""«Подключения → Сайт → Что выгружать» (the owner 2026-12-07): what of the loads goes to the site, apart from Avito.

Two modes. «Как на Авито» (the default; nothing saved means it): the exclusions of the general settings, exactly as site_catalog took them
before (filters.exclusion_reason, tyres on «На ОТХ» give way as in the feed). «Свои настройки»: the brands, the seasons, studded or not (a
winter tyre only), the radii, the type of the car and the suppliers checked here; a tyre of ours at a point is shown whatever they say while
«Шины на точках показывать всегда» is on. Old production («старше …») never goes, as on Avito. The price is the same in both modes
(pricing.position_price): a position without a price never goes. The feed and Avito never read this. Kept in app_state as JSON."""
from __future__ import annotations

import json
from typing import Dict, Iterable, List, Optional

from . import filters, pricing, store
from .suppliers import supplier_of_id

KEY = "site_catalog_filter"
MODES = ("avito", "own")
SEASONS = {"summer": "Летние", "winter": "Зимние", "all": "Всесезонные"}
STUDS = {"studded": "Шипованные", "plain": "Нешипованные"}
CAR_TYPES = {"": "Легковые и внедорожники", "C": "Лёгкогрузовые (C)", "LT": "Грузовые (LT)"}


def car_of(offer) -> str:
    return (getattr(offer, "car_type", "") or "").strip().upper()


def car_label(car: str) -> str:
    return CAR_TYPES.get(car, car)


def default() -> dict:
    return {"mode": "avito", "brands": [], "seasons": list(SEASONS), "studs": list(STUDS), "radii": [], "car_types": [], "suppliers": [],
            "points_always": True}


def _items(value) -> list:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("Настройка «Что выгружать» повреждена: ожидался список.")
    return list(value)


def clean(raw) -> dict:
    """A rule as kept: unknown keys dropped, the lists sorted and of the right kind. A field of a wrong type (not a list): ValueError,
    and saved() reads the rule as «Как на Авито» — the tab never fails on it."""
    raw = raw if isinstance(raw, dict) else {}
    raw = dict(raw, **{k: _items(raw.get(k)) for k in ("brands", "seasons", "studs", "radii", "car_types", "suppliers")})
    out = default()
    out["mode"] = raw.get("mode") if raw.get("mode") in MODES else "avito"
    out["brands"] = sorted({str(b) for b in raw.get("brands") or [] if str(b).strip()})
    out["seasons"] = [s for s in SEASONS if s in set(raw.get("seasons") or [])]
    out["studs"] = [s for s in STUDS if s in set(raw.get("studs") or [])]
    out["radii"] = sorted({int(r) for r in raw.get("radii") or [] if str(r).strip().isdigit()})
    out["car_types"] = sorted({str(c).strip().upper() for c in raw.get("car_types") or []})
    out["suppliers"] = sorted({int(s) for s in raw.get("suppliers") or [] if str(s).strip().isdigit()})
    out["points_always"] = bool(raw.get("points_always", True))
    return out


def saved(conn) -> Optional[dict]:
    raw = store.get_state(conn, KEY)
    if not raw:
        return None
    try:
        return clean(json.loads(raw))
    except (ValueError, TypeError):
        return None


def get(conn) -> dict:
    return saved(conn) or default()


def admits(offer, settings, rule: dict, on_oth: bool) -> bool:
    """Whether the position may go to the site by the rule (the price and the minimum are site_catalog's)."""
    if rule.get("mode") != "own":
        return filters.exclusion_reason(offer, settings, on_oth=on_oth) is None
    if filters.is_aged(offer):
        return False
    if on_oth and rule.get("points_always", True):
        return True
    season = offer.season.value
    if offer.brand_key not in rule["brands"] or season not in rule["seasons"]:
        return False
    if season == "winter" and ("studded" if offer.studded else "plain") not in rule["studs"]:
        return False
    return (int(offer.diameter) in rule["radii"] and car_of(offer) in rule["car_types"]
            and supplier_of_id(offer.goods_id) in rule["suppliers"])


def choices(conn, offers: Iterable, settings, brand_label) -> dict:
    """What the page offers to check, from the loads: the brands with a price (the number of priced positions), the radii, the types of
    car, the suppliers; `seed` — the rule «Свои настройки» starts from when nothing was saved: what Avito sells now."""
    from . import connections
    brands: Dict[str, dict] = {}
    radii, cars, avito_brands = set(), set(), set()
    for o in offers:
        if not (10 <= int(o.diameter) <= 30):
            continue
        radii.add(int(o.diameter))
        cars.add(car_of(o))
        price = pricing.position_price(o, settings)
        if not price or price <= 0:
            continue
        entry = brands.setdefault(o.brand_key, {"key": o.brand_key, "name": brand_label(o), "count": 0})
        entry["count"] += 1
        if filters.exclusion_reason(o, settings) is None:
            avito_brands.add(o.brand_key)
    suppliers = [{"id": s["id"], "name": s["name"]} for s in connections.list_suppliers(conn)]
    seed = default()
    seed.update(mode="own", brands=sorted(avito_brands), radii=sorted(r for r in radii if r >= settings.min_diameter),
                car_types=sorted(c for c in cars if c != "LT"), suppliers=[s["id"] for s in suppliers])
    return {"brands": sorted(brands.values(), key=lambda b: b["name"].casefold()), "radii": sorted(radii),
            "cars": [{"key": c, "name": car_label(c)} for c in sorted(cars)], "suppliers": suppliers, "seed": seed}


def from_form(form) -> dict:
    return clean({"mode": form.get("mode"), "brands": form.getlist("brand"), "seasons": form.getlist("season"),
                  "studs": form.getlist("stud"), "radii": form.getlist("radius"), "car_types": form.getlist("car"),
                  "suppliers": form.getlist("supplier"), "points_always": form.get("points_always") == "1"})


def changes(was: dict, now: dict) -> List[str]:
    """What changed, in words for the journal."""
    out = []
    if was["mode"] != now["mode"]:
        out.append("режим: " + ("свои настройки" if now["mode"] == "own" else "как на Авито"))
    for key, name in (("brands", "бренды"), ("seasons", "сезоны"), ("studs", "шипы"), ("radii", "радиусы"), ("car_types", "тип авто"),
                      ("suppliers", "поставщики")):
        on = [str(v) for v in now[key] if v not in was[key]]
        off = [str(v) for v in was[key] if v not in now[key]]
        if on or off:
            out.append("%s%s%s" % (name, (" +" + ", ".join(on[:20]) + ("…" if len(on) > 20 else "")) if on else "",
                                   (" −" + ", ".join(off[:20]) + ("…" if len(off) > 20 else "")) if off else ""))
    if was["points_always"] != now["points_always"]:
        out.append("шины на точках всегда: " + ("да" if now["points_always"] else "нет"))
    return out


def check(rule: dict) -> None:
    """«Свои настройки» with nothing checked in a group would leave the site without tyres: refused."""
    if rule["mode"] != "own":
        return
    for key, name in (("brands", "бренд"), ("seasons", "сезон"), ("radii", "радиус"), ("car_types", "тип авто"),
                      ("suppliers", "поставщика")):
        if not rule[key]:
            raise ValueError("Отметьте хотя бы один %s — иначе сайт останется без шин." % name)


def save(conn, rule: dict, now: str, author: str, counts: Optional[dict] = None) -> List[str]:
    """Keep the rule; the journal gets what changed (and the preview's numbers). The catalog takes it at its next refresh."""
    was = get(conn)
    rule = clean(rule)
    check(rule)
    store.set_state(conn, KEY, json.dumps(rule, ensure_ascii=False, sort_keys=True))
    said = changes(was, rule)
    detail = {"mode": rule["mode"], "changes": said}
    if counts:
        detail.update({k: counts.get(k) for k in ("now", "then", "removed", "added")})
    store.write_audit(conn, now, author, "site_filters", detail)
    return said


BIG_CUT = 0.2          # «Сохранить» asks first when the save takes off this share of the catalog of the site or more (review 2026-12-07)


def digest(rule: dict) -> str:
    """The mark of the boxes the window of a big cut was shown for: other boxes under «Да, сохранить» are asked about again."""
    import hashlib
    return hashlib.sha256(json.dumps(clean(rule), sort_keys=True).encode("utf-8")).hexdigest()[:16]


def needs_confirm(counts: dict) -> bool:
    return counts["now"] > 0 and counts["removed"] >= BIG_CUT * counts["now"]


def on_site(conn) -> set:
    return {r[0] for r in conn.execute("SELECT goods_id FROM site_catalog WHERE removed_rev = 0")}


def preview(conn, offers: Iterable, settings, rule: dict, today: str, unavailable: Iterable[int] = ()) -> dict:
    """«Сейчас на сайте N → станет M (снимется X, добавится Y)» by the loads read now: as site_catalog.refresh would do it (a supplier
    whose load is not used keeps its rows)."""
    from . import site_catalog
    skip = set(unavailable or ())
    have = on_site(conn)
    then = set(site_catalog.build(conn, offers, settings, None, None, today, rule=rule))
    removed = {g for g in have - then if supplier_of_id(g) not in skip}
    added = then - have
    return {"now": len(have), "then": len(have) - len(removed) + len(added), "removed": len(removed), "added": len(added)}
