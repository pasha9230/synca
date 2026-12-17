"""The catalog of the site (API v1, stage 2, the owner 2026-12-07): what the site may sell, kept in site_catalog with the rev of its last change.

There is no feed of its own for the site: the positions are those of the suppliers' loads (as the cycle reads them) that the feed of Avito
would sell — the same exclusions of the owner (filters.exclusion_reason; tyres on «На ОТХ» give way as in the feed), narrowed by «Каналы
продаж → Сайт → Что выгружать» (channels.py, the owner 2026-12-07) — and the price of the general settings (pricing.position_price:
brand × season, no own price of an account) or, by «Цена на сайте», as an Avito account or with the site's own corrections. A position whose whole stock (the
supplier's + ours at the points) is below «Минимальный остаток для показа на сайте» is not sent (the owner 2026-12-05). The stock of the
supplier and of each point is an exact number (the site words it). The purchase price is never in what the site reads.

refresh() is called by the cycle and the stock pass (cli): one rev for everything that changed in that run; a position gone gets removed_rev.
A supplier whose load was not used this time keeps its rows as they were; an empty set never empties a filled catalog."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Dict, Iterable, List, Optional, Tuple

from . import brand_info, origin, oth_stock, pricing, store
from .suppliers import supplier_of_id

REV_KEY = "site_catalog_rev"
PAGE_MAX = 500
OFFERS_MAX = 200
_YEAR = re.compile(r"(19|20)\d{2}")


def rev(conn) -> int:
    raw = store.get_state(conn, REV_KEY)
    return int(raw) if raw and raw.isdigit() else 0


def _brand(offer, ref, brand_map) -> str:
    from .catalog import resolve_brand
    found = resolve_brand(offer.brand_key, ref or {}, brand_map) if ref else None
    return found or (offer.brand_raw or "").strip() or re.sub(r"^S\d+:", "", offer.brand_key).upper()


def _year(text: str) -> Optional[int]:
    match = _YEAR.search(str(text or ""))
    return int(match.group(0)) if match else None


def point_stock(conn) -> Dict[str, Dict[int, int]]:
    """goods_id → {point id: pieces of ours there} (oth_stock.by_point: «На ОТХ» and «Свой остаток (ОТХ)», no test point)."""
    from . import b2b_methods
    found: Dict[str, Dict[int, int]] = {}
    skip = b2b_methods.point_ids(conn)                     # a B2B client's point is not ours to show (2026-12-10)
    for (gid, pid), qty in oth_stock.by_point(conn).items():
        if qty > 0 and pid not in skip:
            found.setdefault(gid, {})[pid] = found.setdefault(gid, {}).get(pid, 0) + int(qty)
    return found


def build(conn, offers: Iterable, settings, ref=None, brand_map=None, today: str = "", site=None,
          least: Optional[int] = None) -> Dict[str, Tuple[dict, dict]]:
    """goods_id → (the TsTire of the site without rev/updatedAt, the inner fields an order needs). Pure of the base but the stock of the
    points, the setting of the minimum and the channel «Сайт» of «Каналы продаж» (channels.site_settings: «Что выгружать» and the price
    of the site; `site`: other settings of the site, for «было → станет»). `least`: another minimum of the whole stock (an added channel,
    channel_feed.py); None: the site's «Минимальный остаток»."""
    from . import channels, filters, site_api
    least = site_api.min_stock(conn) if least is None else least
    offers = list(offers)
    site = channels.site_settings(conn, settings, offers) if site is None else site
    at_points = point_stock(conn)
    own = own_photos(conn)
    lands = brand_info.Countries(conn)       # madeIn: the plant, one rule with the client's card (#216, #245); `country` stays the brand's
    out = {}
    for o in offers:
        if not (100 <= int(o.width) <= 400 and 0 <= int(o.height) <= 100 and 10 <= int(o.diameter) <= 30):
            continue                                              # the site's schema refuses such a size
        ours = at_points.get(o.goods_id, {})
        if filters.exclusion_reason(o, site, on_oth=bool(ours)):
            continue
        price = pricing.position_price(o, site)
        if not price or price <= 0:
            continue
        supplier = max(int(o.stock or 0), 0)
        total = supplier + sum(ours.values())
        if total < max(least, 1):
            continue
        stock = ([{"kind": "supplier", "qty": supplier}] if supplier else []) + [
            {"kind": "point", "pointId": pid, "qty": qty, "readyDate": today} for pid, qty in sorted(ours.items())]
        brand = _brand(o, ref, brand_map)
        model = " ".join((o.model_raw or "").split())
        car = (o.car_type or "").strip().upper()
        title = " ".join(("%s %s %d/%d R%d %s%s" % (brand, model, o.width, o.height, o.diameter, o.load or "", o.speed or "")).split())
        tire = {"id": o.goods_id, "article": o.code or "", "brand": brand, "model": model, "supplierName": " ".join((o.name or "").split())[:500],
                "title": title[:500], "width": int(o.width), "profile": int(o.height), "diameter": int(o.diameter),
                "loadIndex": str(o.load or "")[:20], "speedIndex": str(o.speed or "")[:10], "season": o.season.value, "studded": bool(o.studded),
                "runflat": bool(o.runflat), "xl": bool(o.xl), "carType": "C" if car == "C" else "", "homologation": o.homologation or "",
                "country": o.country or "", "madeIn": made_in(lands, o, brand, model), "dotYear": _year(o.mnf_year), "images": images(own, o),
                "offer": {"id": o.goods_id, "price": int(price), "price4": int(price) * 4, "totalQty": total, "stock": stock, "available": True}}
        inner = {"code": o.code or "", "name": title[:200], "brand_key": o.brand_key, "season": o.season.value, "diameter": int(o.diameter),
                 "territory": o.territory_rn or "", "base_price": float(o.base_price)}
        out[o.goods_id] = (tire, inner)
    return out


def made_in(lands, offer, brand: str, model: str) -> Optional[str]:
    """The country the tyre was made in (the site's madeIn, the owner 2026-12-17): the owner's word «B2B → Настройки → Страна
    производства» for the model, then the brand, else the supplier's mark in the name («… CN» / «China» / «Китай»), in the words of the
    client's card («Китай»); None when not known — never guessed by the brand. The suppliers' «country» (SBRANDCOUNTRY) is the brand's."""
    bare = re.sub(r"^S\d+:", "", getattr(offer, "brand_key", "") or "")
    made = lands.made(brand, bare, model, getattr(offer, "name_orig", "") or "")
    return origin.SHOWN.get(made, made) or None


def own_photos(conn):
    """Our own photos of the tires for the site (photo_library.own_photos_for): the links the primary account sends to Avito, else
    those of the first other account that has them; None when own photos are off or no account has them."""
    from . import connections, photo_library
    ids = [connections.PRIMARY_ACCOUNT] + [a["id"] for a in connections.list_accounts(conn) if a["id"] != connections.PRIMARY_ACCOUNT]
    for account_id in ids:
        found = photo_library.own_photos_for(conn, account_id, connections.photo_address(conn, account_id))
        if found is not None and found.by_set:
            return found
    return None


def images(own, offer) -> List[str]:
    """The photos of one tire on the site, the best first: as the ad of one tire on Avito (photo_library.image_urls with is_pack False:
    three_quarter, set4, the card of one tire, crop), then the supplier's link. Only https, no repeats, not more than 10."""
    from . import photo_library
    urls = photo_library.image_urls(own, offer, False, (offer.image or "").strip() or None)
    return [u for u in urls if u.lower().startswith("https://")][:photo_library.MAX_IMAGES]


def _hash(tire: dict) -> str:
    return hashlib.sha256(json.dumps(tire, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def refresh(conn, items: Dict[str, Tuple[dict, dict]], now: str, unavailable: Iterable[int] = ()) -> dict:
    """Write the catalog of this run: the new and the changed positions get the next rev, the ones gone get removed_rev (not those of a
    supplier whose load was not used). Nothing changed: the rev stays. {"rev", "changed", "removed"}; a ping catalog.changed is queued."""
    skip = set(unavailable or ())
    have = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT goods_id, hash, removed_rev FROM site_catalog")}
    if not items and any(removed == 0 for _h, removed in have.values()):
        return {"rev": rev(conn), "changed": 0, "removed": 0, "skipped": True}
    changed = [(gid, t, i, _hash(t)) for gid, (t, i) in items.items() if have.get(gid) != (_hash(t), 0)]
    gone = [gid for gid, (_h, removed) in have.items() if removed == 0 and gid not in items and supplier_of_id(gid) not in skip]
    if not changed and not gone:
        return {"rev": rev(conn), "changed": 0, "removed": 0}
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        new = rev(conn) + 1
        for gid, tire, inner, digest in changed:
            conn.execute("INSERT INTO site_catalog (goods_id, hash, rev, data, inner, updated_at, removed_rev) VALUES (?,?,?,?,?,?,0) "
                         "ON CONFLICT(goods_id) DO UPDATE SET hash = excluded.hash, rev = excluded.rev, data = excluded.data, "
                         "inner = excluded.inner, updated_at = excluded.updated_at, removed_rev = 0",
                         (gid, digest, new, json.dumps(tire, ensure_ascii=False), json.dumps(inner, ensure_ascii=False), now))
        for gid in gone:
            conn.execute("UPDATE site_catalog SET removed_rev = ?, rev = ?, updated_at = ? WHERE goods_id = ?", (new, new, now, gid))
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (REV_KEY, str(new)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    from . import site_hooks
    site_hooks.enqueue(conn, "catalog.changed", {"rev": new, "changed": len(changed), "removed": len(gone)}, now)
    if gone:                                                     # stage 3: the site's open orders holding a position gone
        import logging
        from . import site_orders
        try:
            site_orders.unavailable(conn, gone, now)
        except Exception:                                        # noqa: BLE001 — never breaks the cycle; the site reconciles by /changes
            conn.rollback()
            logging.getLogger(__name__).exception("offer.unavailable failed")
    return {"rev": new, "changed": len(changed), "removed": len(gone)}


def refresh_from(conn, parsed, settings, ref, now: str) -> Optional[dict]:
    """The cycle's hook: only while the site is connected (a key issued). None: not connected."""
    from . import site_api
    if parsed is None or not site_api.has_key(conn):
        return None
    items = build(conn, parsed.offers.values(), settings, ref, store.load_brand_map(conn), now[:10])
    return refresh(conn, items, now, getattr(parsed, "unavailable", ()) or ())


# ---- what the site reads ------------------------------------------------------------------------------------------------------------

def _tire(row) -> dict:
    tire = json.loads(row[1])
    tire["rev"] = int(row[2])
    tire["updatedAt"] = _iso(row[3])
    return tire


def _iso(moscow: str) -> str:
    return (moscow or "")[:19] + "+03:00" if moscow else ""


def page(conn, cursor: str, limit: int, since: Optional[int] = None) -> dict:
    """The positions on the site now (since `since`: changed after that rev), by goods_id after `cursor`; nextCursor None at the end."""
    args: list = [cursor or ""]
    where = "removed_rev = 0 AND goods_id > ?"
    if since is not None:
        where += " AND rev > ?"
        args.append(since)
    rows = conn.execute("SELECT goods_id, data, rev, updated_at FROM site_catalog WHERE %s ORDER BY goods_id LIMIT ?" % where,
                        args + [limit + 1]).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": [_tire(r) for r in rows], "nextCursor": rows[-1][0] if more and rows else None, "rev": rev(conn)}


def removed_since(conn, since: int) -> List[str]:
    return [r[0] for r in conn.execute("SELECT goods_id FROM site_catalog WHERE removed_rev > ? ORDER BY goods_id", (since,))]


def one(conn, goods_id: str) -> Optional[dict]:
    row = conn.execute("SELECT goods_id, data, rev, updated_at FROM site_catalog WHERE goods_id = ? AND removed_rev = 0", (goods_id,)).fetchone()
    return _tire(row) if row else None


def inner_of(conn, goods_id: str) -> Optional[Tuple[dict, dict]]:
    """(TsTire, inner) of a position on the site now, for an order."""
    row = conn.execute("SELECT goods_id, data, rev, updated_at, inner FROM site_catalog WHERE goods_id = ? AND removed_rev = 0",
                       (goods_id,)).fetchone()
    return (_tire(row), json.loads(row[4] or "{}")) if row else None


def offers(conn, ids: List[str]) -> List[dict]:
    out = []
    for gid in ids:
        tire = one(conn, gid)
        if tire is not None:
            out.append(tire["offer"])
    return out


def points(conn) -> List[dict]:
    """The points (TsPoint) without the test ones; the fields of the showcase are the site's own (not kept here yet): defaults."""
    from . import b2b_methods
    test = oth_stock._test_points(conn) | b2b_methods.point_ids(conn)
    out = []
    for r in conn.execute("SELECT id, name, address, hours, map_url, manager_name, manager_phone, webmim_address_id, where_text FROM point "
                          "ORDER BY id"):
        if r[0] in test:
            continue
        phone = ""        # the manager's name and phone are a person's data: not sent to the site until the owner says so (2026-12-07)
        out.append({"id": r[0], "name": r[1], "address": r[2] or "", "hours": r[3] or "", "mapUrl": r[4] or "", "managerName": "",
                    "managerPhone": phone, "pickup": bool((r[7] or "").strip()), "whereText": r[8] or "",
                    "site": {"slug": "", "visible": True, "lat": None, "lng": None, "phone": phone, "posts": 0, "slotMinutes": 60, "services": []},
                    "updatedAt": ""})
    return out
