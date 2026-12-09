"""«Подробнее» of a brand in the client's panel and on the buyer's page (the owner 2026-12-09): the texts of the Shinteka site
(data/brand_texts.json, made from the site's brands-seed.ts: a tagline and paragraphs; only well-known facts) and the two countries —
of the brand and of the plant. The plant is shown only where it is known: the supplier's mark in the name (origin.made_in, #216) or
the owner's word for a brand or a model («B2B → Настройки → Страна производства», app_state, journal «b2b_made_rule»). Nothing is made
up: no mark and no word — only the country of the brand. The Avito feed never reads the owner's word here (origin.py stays the feed's)."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

from . import origin, store

MADE_KEY = "shop.made_rules"
MAX_RULES = 300
MAX_TEXT = 60


@lru_cache(maxsize=1)
def _texts() -> dict:
    path = Path(__file__).resolve().parent / "data" / "brand_texts.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"brands": {}, "_aliases": {}}


def slug(label: str) -> str:
    """«IKON TYRES» -> ikon-tyres; the site's slug of a brand name."""
    return re.sub(r"[^0-9a-zа-яё]+", "-", (label or "").lower()).strip("-")


def key_of(label: str) -> str:
    """The site's key of the texts (its brandKey): the key itself, an alias, or the slug without «-tyres» / «-tires» / …"""
    data, s = _texts(), slug(label)
    if s in data.get("brands", {}):
        return s
    if s in data.get("_aliases", {}):
        return data["_aliases"][s]
    return re.sub(r"-(tyres|tires|tire|tyre|rubber)$", "", s)


def texts(label: str) -> Optional[dict]:
    """{"tagline", "about": [paragraphs]} of the brand, or None (the site has no text for it)."""
    return _texts().get("brands", {}).get(key_of(label))


# ---- the country of the plant by the owner's word ---------------------------------------------------------------------------------

class MadeError(ValueError):
    pass


def rules(conn) -> List[dict]:
    try:
        kept = json.loads(store.get_state(conn, MADE_KEY) or "[]")
    except (TypeError, ValueError):
        return []
    return [r for r in kept if isinstance(r, dict) and r.get("brand") and r.get("country")] if isinstance(kept, list) else []


def _clean(text) -> str:
    return " ".join(str(text or "").split())[:MAX_TEXT]


def add_rule(conn, form, now: str, author: str) -> bool:
    """A word of the owner: «brand [model] — made in country»; the same brand and model again replaces its country."""
    brand, model, country = _clean(form.get("brand")), _clean(form.get("model")), _clean(form.get("country"))
    if not brand or not country:
        raise MadeError("Впишите бренд и страну производства (модель — по желанию).")
    kept = [r for r in rules(conn) if not (r["brand"].lower() == brand.lower() and r.get("model", "").lower() == model.lower())]
    if len(kept) >= MAX_RULES:
        raise MadeError("Правил не больше %d." % MAX_RULES)
    kept.append({"brand": brand, "model": model, "country": country})
    kept.sort(key=lambda r: (r["brand"].lower(), r.get("model", "").lower()))
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (MADE_KEY, json.dumps(kept, ensure_ascii=False)))
    store.write_audit(conn, now, author, "b2b_made_rule", {"brand": brand, "model": model, "country": country})
    conn.commit()
    return True


def drop_rule(conn, index, now: str, author: str) -> bool:
    kept = rules(conn)
    try:
        i = int(index)
    except (TypeError, ValueError):
        return False
    if not 0 <= i < len(kept):
        return False
    gone = kept.pop(i)
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (MADE_KEY, json.dumps(kept, ensure_ascii=False)))
    store.write_audit(conn, now, author, "b2b_made_rule", dict(gone, removed=True))
    conn.commit()
    return True


def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace("ё", "е").split())


class Countries:
    """One read of the owner's words for a page: line(item) — «Бренд: Италия · Производство: Россия» / «Бренд: Италия»."""

    def __init__(self, conn):
        self.by_model: Dict[tuple, str] = {}
        self.by_brand: Dict[str, str] = {}
        for r in rules(conn):
            for key in {key_of(r["brand"]), _norm(r["brand"])}:
                if r.get("model"):
                    self.by_model[(key, _norm(r["model"]))] = r["country"]
                else:
                    self.by_brand[key] = r["country"]

    def made(self, brand_label: str, brand_key: str, model: str, name_orig: str) -> str:
        """The owner's word (the model first, then the brand), else the supplier's mark in the name, else ""."""
        keys = [k for k in (key_of(brand_label), key_of(brand_key), _norm(brand_label), _norm(brand_key)) if k]
        for k in keys:
            if (k, _norm(model)) in self.by_model:
                return self.by_model[(k, _norm(model))]
        for k in keys:
            if k in self.by_brand:
                return self.by_brand[k]
        return origin.made_in(name_orig or "")

    def line(self, item) -> str:
        o = item.offer
        label = item.brand_label or item.brand
        brand_c = origin.brand_country(label, getattr(o, "brand_key", ""), getattr(o, "country", ""))
        made = self.made(label, item.brand, getattr(o, "model_raw", "") or "", getattr(o, "name_orig", "") or "")
        return countries_line(brand_c, made)


def countries_line(brand_c: str, made: str) -> str:
    """«Бренд: Италия · Производство: Россия»; the plant not known — «Бренд: Италия»; only the plant — «Производство: Китай»."""
    brand_c, made = origin.SHOWN.get(brand_c, brand_c), origin.SHOWN.get(made, made)
    parts = (["Бренд: %s" % brand_c] if brand_c else []) + (["Производство: %s" % made] if made else [])
    return " · ".join(parts)
