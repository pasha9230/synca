"""The choice «Подключения → Сайт → Что выгружать» of PR #198 (2026-12-07), read only: it became the blocks of the channel «Сайт» of
«Каналы продаж» (channels.py). A rule «Свои настройки» saved there is read as the site's blocks (what it did not tick among the values
of the loads is off) until the site's blocks are saved in «Каналы продаж»; «Как на Авито» or nothing saved: «Как общие».
As everywhere in the channels, the general exclusions stay above the site and tyres at the points («На ОТХ») go."""
from __future__ import annotations

import json
from typing import Dict, Iterable, Optional, Set

from . import store
from .suppliers import supplier_of_id

KEY = "site_catalog_filter"
MODES = ("avito", "own")
SEASONS = ("summer", "winter", "all")
STUDS = ("studded", "plain")


def car_of(offer) -> str:
    return (getattr(offer, "car_type", "") or "").strip().upper()


def _items(value) -> list:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("a list was expected")
    return list(value)


def clean(raw) -> dict:
    """A rule as kept: unknown keys dropped, the lists of the right kind. A field of a wrong type: ValueError (saved() reads «как общие»)."""
    raw = raw if isinstance(raw, dict) else {}
    lists = {k: _items(raw.get(k)) for k in ("brands", "seasons", "studs", "radii", "car_types", "suppliers")}
    return {"mode": raw.get("mode") if raw.get("mode") in MODES else "avito",
            "brands": sorted({str(b) for b in lists["brands"] if str(b).strip()}),
            "seasons": [s for s in SEASONS if s in set(lists["seasons"])],
            "studs": [s for s in STUDS if s in set(lists["studs"])],
            "radii": sorted({int(r) for r in lists["radii"] if str(r).strip().isdigit()}),
            "car_types": sorted({str(c).strip().upper() for c in lists["car_types"]}),
            "suppliers": sorted({int(s) for s in lists["suppliers"] if str(s).strip().isdigit()})}


def saved(conn) -> Optional[dict]:
    raw = store.get_state(conn, KEY)
    if not raw:
        return None
    try:
        return clean(json.loads(raw))
    except (ValueError, TypeError):
        return None


def legacy_offs(conn, offers: Iterable) -> Optional[Dict[str, Set[str]]]:
    """The saved rule «Свои настройки» as the blocks of «Каналы продаж»: {block: the values of the loads it did not tick}; None when
    nothing of the kind was saved."""
    rule = saved(conn)
    if not rule or rule["mode"] != "own":
        return None
    seen = {"brands": set(), "seasons": set(SEASONS), "studs": set(STUDS), "radii": set(), "cars": set(), "suppliers": set()}
    for o in offers:
        seen["brands"].add(o.brand_key)
        seen["radii"].add(str(int(o.diameter)))
        seen["cars"].add(car_of(o))
        seen["suppliers"].add(str(supplier_of_id(o.goods_id)))
    ticked = {"brands": set(rule["brands"]), "seasons": set(rule["seasons"]), "studs": set(rule["studs"]),
              "radii": {str(r) for r in rule["radii"]}, "cars": set(rule["car_types"]), "suppliers": {str(s) for s in rule["suppliers"]}}
    return {block: seen[block] - ticked[block] for block in seen}
