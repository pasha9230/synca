"""The file of an added channel («Каналы продаж → + Добавить канал», channels.py, the owner 2026-12-08): another site or an own channel
(Дром, Маркет, a B2B price list) reads its positions by a link with its own token.

One common XML for every such channel, with the field names of the Avito feed (Id, Title, Price, Brand, Model, the size, TireType,
Quantity in steps as «Остатки на Авито», Images) — the format of a given marketplace is for later. The positions are those the site's catalog would build
(site_catalog.build: the suppliers' loads, the owner's exclusions, «На ОТХ» stays) with the channel's settings (channels.extra_settings:
its «Что выгружать», its corrections, its own brands); the minimum of the whole stock: the site's «Минимальный остаток» for a site,
the feed's general minimum for an own channel. The purchase price, the points and the phones are never in it.

The discs (2026-12-24, the owner: «Диски во всех каналах»): only when «Диски» is switched on in the channel (off by default) — the discs of
today's fresh WebMIM unload the channel's choice of brands and diameters lets through, priced by «Общие настройки → Диски»
(wheel_channel.for_channel); Id «w-<WebMIM id>», GoodsType «Диски», the Avito field names of a disc, no picture (the supplier's links are
never published). Off: the file is the very same as before."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Dict, Iterable, Tuple
from xml.sax.saxutils import escape, quoteattr

from . import channels, site_catalog

TTL = timedelta(minutes=10)
_cache: Dict[Tuple[str, str], Tuple[datetime, bytes, int]] = {}


def least(conn, row: dict, settings) -> int:
    from . import site_api
    return site_api.min_stock(conn) if row["kind"] in ("site", "bot") else max(int(settings.min_stock or 0), 1)


def build(conn, row: dict, settings, offers: Iterable, ref=None, brand_map=None, day=None, off=None, marks=None, own=None):
    """goods_id → (the tire as the site's catalog has it, inner) for the added channel `row` (channels.get_extra)."""
    channel = channels.extra_key(row["id"])
    eff = channels.extra_settings(conn, channel, settings, day=day, off=off, marks=marks, own=own)
    return site_catalog.build(conn, list(offers), settings, ref, brand_map, (day or channels.moscow_day()), site=eff,
                              least=least(conn, row, settings))


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def quantity(total: int) -> int:
    """The stock the file shows: steps as «Остатки на Авито» (avito_stock.shown, the owner 2026-12-08), never the exact count; less than
    a set of four: 0."""
    from . import avito_stock
    return avito_stock.shown(total, 1, {}) if avito_stock.shown(total, 4, {}) else 0


def _tag(name: str, value) -> str:
    """One field; the control characters a supplier's name may carry would break the whole XML: dropped."""
    return "<%s>%s</%s>" % (name, escape(_CONTROL.sub("", str(value))), name)


def _wheel_ad(disc, price: int) -> str:
    from .wheel_runtime import RIM_TYPES
    return "<Ad>" + "".join((
        _tag("Id", "w-" + disc.goods_id), _tag("Title", " ".join((disc.name or "").split())[:200]), _tag("Price", int(price)),
        _tag("Condition", "Новое"), _tag("GoodsType", "Диски"), _tag("RimBrand", disc.brand), _tag("RimModel", disc.model),
        _tag("RimDiameter", disc.diameter), _tag("RimWidth", disc.width), _tag("RimBolts", disc.holes), _tag("RimBoltsDiameter", disc.pcd),
        _tag("RimOffset", disc.offset), _tag("RimDIA", disc.center_bore), _tag("RimType", RIM_TYPES.get(disc.wheel_type, "")),
        _tag("Quantity", quantity(int(disc.stock))))) + "</Ad>"


def to_xml(items, now: str, wheels=()) -> bytes:
    from .feed import _tire_type
    from .models import Season
    lines = ['<?xml version="1.0" encoding="utf-8"?>', '<Ads formatVersion="3" generated=%s>' % quoteattr(now)]
    for gid in sorted(items):
        tire = items[gid][0]
        lines.append("<Ad>" + "".join((
            _tag("Id", tire["id"]), _tag("Title", tire["title"]), _tag("Price", tire["offer"]["price"]), _tag("Condition", "Новое"),
            _tag("GoodsType", "Шины"), _tag("Brand", tire["brand"]), _tag("Model", tire["model"]),
            _tag("TireSectionWidth", tire["width"]), _tag("TireAspectRatio", tire["profile"]), _tag("RimDiameter", tire["diameter"]),
            _tag("TireType", _tire_type(Season(tire["season"]), bool(tire["studded"]))), _tag("Quantity", quantity(tire["offer"]["totalQty"])),
            ("<Images>%s</Images>" % "".join("<Image url=%s/>" % quoteattr(_CONTROL.sub("", u)) for u in tire["images"])) if tire["images"] else ""))
                     + "</Ad>")
    for disc, price in sorted(wheels, key=lambda dp: dp[0].goods_id):
        lines.append(_wheel_ad(disc, price))
    lines.append("</Ads>")
    return ("\n".join(lines) + "\n").encode("utf-8")


def cached(conn, row: dict, settings, load, wheels=None) -> Tuple[bytes, int]:
    """The file of the channel, built once per TTL (a marketplace may read it often). `load`: () → (offers, ref, brand_map); `wheels`:
    () → [(disc, price)] of the channel (None or nothing: no discs, the file of before)."""
    key = (row["token"], str(store_version(conn)))
    hit = _cache.get(key)
    now = datetime.utcnow()
    if hit and now - hit[0] < TTL:
        return hit[1], hit[2]
    offers, ref, brand_map = load()
    items = build(conn, row, settings, offers, ref, brand_map)
    discs = list(wheels() or ()) if wheels is not None else []
    body = to_xml(items, (now + timedelta(hours=3)).isoformat(timespec="seconds"), discs)
    for old in [k for k in _cache if k[0] == row["token"]]:
        _cache.pop(old, None)
    _cache[key] = (now, body, len(items) + len(discs))
    return body, len(items) + len(discs)


def store_version(conn) -> int:
    """Changes of the channel's settings show at once: the last line of the journal of «Каналы продаж» or of the settings."""
    row = conn.execute("SELECT MAX(id) FROM audit WHERE action IN ('channel_export', 'channel_markup', 'channel_markup_cancel', "
                       "'channel_brand', 'sales_channel', 'product_category')").fetchone()
    active = conn.execute("SELECT version_id FROM settings_active WHERE id = 1").fetchone()
    return hash(((row[0] if row else 0) or 0, active[0] if active else 0))
