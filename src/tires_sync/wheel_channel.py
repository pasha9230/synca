"""The discs of a channel (the owner 2026-12-24: «Диски — во всех каналах; при включении можно отбирать необходимые бренды и размеры»).

One switch per channel — «Диски» of «Категории товаров» / of the channel's «Разделы поставщика» (categories.channel_cell, the blocks
«sections» / «cat_on» of channel_off) — and, when on, the brands and diameters the channel does not carry: the blocks «wheel_brands»
(brand keys, webmim.brand_key) and «wheel_radii» (diameters as the unload has them, «16»). Nothing saved: every disc of the section.

«Публиковать» of «Общие настройки → Диски» (the brand's tick, the disc's own «+ в фид» / «− снять с фида») acts in every channel (the
owner 2026-12-25), as in the Avito feed: wheel_channel.published.

The price of a disc is the one of every channel: wheel_pricing.price_for («Общие настройки → Диски»: the brand's % by diameter, the disc's
own price first). A brand with no % (and no own price) has no price: it never goes — the channel's page says «нужна наценка». Nothing here
changes a price.

Who reads it: wheel_runtime (the Avito accounts' feeds), b2b_wheels (the client's panel), channel_feed (the files of the added channels),
the site's API GET /wheels."""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Set, Tuple

BRANDS = "wheel_brands"
RADII = "wheel_radii"


def norm_diameter(text) -> str:
    """«16» of «16», «16.0», «R16», « 16 » ("" when there is none)."""
    text = str(text or "").strip().upper().lstrip("R").strip().replace(",", ".")
    if text.endswith(".0"):
        text = text[:-2]
    return text


def diameter_of(wheel) -> str:
    return norm_diameter(getattr(wheel, "diameter", ""))


def filters(off: Dict[str, Set[str]]) -> Tuple[Set[str], Set[str]]:
    return set(off.get(BRANDS, ()) or ()), set(off.get(RADII, ()) or ())


def passes(off: Dict[str, Set[str]], wheel=None, *, brand: str = "", diameter: str = "") -> bool:
    """Whether the channel's choice of brands and diameters lets this disc go (a disc, or its brand and diameter as the ad has them)."""
    from .webmim import brand_key
    brands, radii = filters(off)
    if not brands and not radii:
        return True
    if wheel is not None:
        brand, diameter = wheel.brand, wheel.diameter
    return brand_key(" ".join((brand or "").split())) not in brands and norm_diameter(diameter) not in radii


def digest_part(off: Dict[str, Set[str]]) -> Optional[dict]:
    """The choice for the wheel manifest's digest (wheel_runtime._config_digest); None when nothing is chosen (the digest of before)."""
    brands, radii = filters(off)
    if not brands and not radii:
        return None
    return {"brands": sorted(brands), "radii": sorted(radii)}


def is_on(conn, channel: str, off: Optional[Dict[str, Set[str]]] = None) -> bool:
    """«Диски» on in this channel and taken at WebMIM (step 1 of «Категории товаров»)."""
    from . import categories, channels
    try:
        off = channels.offs(conn, channel) if off is None else off
        return bool(categories.channel_cell(off, channel, "wheels")) and categories.supplier_on(conn, "wheels", 1)
    except Exception:                                    # noqa: BLE001 - a base before the tables: no discs, as before
        return False


def published(raw: dict, disc) -> bool:
    """«Публиковать» of «Общие настройки → Диски» (the owner 2026-12-25: «если проставил как надо — действует во всех каналах»): the
    brand's tick, or the disc's own «+ в фид»; the disc's «− снять с фида» always wins. The very rule of the Avito feed (wheel_feed)."""
    from .webmim import brand_key
    mode = (raw.get("overrides") or {}).get("1:w-" + str(disc.goods_id))
    if mode == "off":
        return False
    return mode == "on" or ((raw.get("wheel_pricing") or {}).get(brand_key(disc.brand or "")) or {}).get("enabled") is True


def priced(conn, discs: Iterable, off: Dict[str, Set[str]], least: int) -> List[tuple]:
    """[(disc, price)] of the discs this channel carries by its choice and «Публиковать», from `least` pieces, with our price (no price:
    left out)."""
    from .settings_store import get_active
    from .wheel_pricing import price_for
    raw = get_active(conn)[1]
    rules, own = raw.get("wheel_pricing") or {}, raw.get("price_overrides") or {}
    out = []
    for disc in discs:
        if int(disc.stock) < max(1, int(least or 0)) or not passes(off, disc) or not published(raw, disc):
            continue
        try:
            price = price_for(disc, rules, own)
        except Exception:                                # noqa: BLE001 - a bad rule: the disc does not go
            price = None
        if price is None or price <= 0:
            continue
        out.append((disc, int(price)))
    return out


def for_channel(conn, channel: str, unload_path, least: int, off: Optional[Dict[str, Set[str]]] = None) -> List[tuple]:
    """[(disc, price)] of a channel with no Avito feed (the site, an added channel): nothing when «Диски» is off there."""
    from . import b2b_wheels, channels
    off = channels.offs(conn, channel) if off is None else off
    if not is_on(conn, channel, off):
        return []
    return priced(conn, b2b_wheels.fresh(conn, unload_path).values(), off, least)


def as_json(disc, price: int) -> dict:
    """A disc of the site's API: our key «w-<id>» (as the client's panel), the sizes, the price; never the purchase or a supplier link."""
    from .wheel_runtime import RIM_TYPES
    return {"id": "w-" + disc.goods_id, "brand": " ".join((disc.brand or "").split()), "model": " ".join((disc.model or "").split()),
            "title": " ".join((disc.name or "").split())[:500], "diameter": diameter_of(disc), "width": str(disc.width or ""),
            "holes": str(disc.holes or ""), "pcd": str(disc.pcd or ""), "offset": str(disc.offset or ""), "dia": str(disc.center_bore or ""),
            "rimType": RIM_TYPES.get(disc.wheel_type, ""), "color": str(disc.color or ""),
            "offer": {"id": "w-" + disc.goods_id, "price": int(price), "price4": int(price) * 4, "totalQty": int(disc.stock), "available": True}}


def brand_rows(conn, discs: Iterable, off: Dict[str, Set[str]]) -> Tuple[List[dict], List[dict]]:
    """The choice of the channel's page: ([{key, label, count, on, priced}] of the brands, [{value, count, on}] of the diameters) of the
    discs in the unload now. `priced`: the brand has our % or own prices — without it its discs never go («нужна наценка»)."""
    from .settings_store import get_active
    from .webmim import brand_key
    raw = get_active(conn)[1]
    rules = raw.get("wheel_pricing") or {}
    own = {k[4:] for k in (raw.get("price_overrides") or {}) if k.startswith("1:w-")}
    brands_off, radii_off = filters(off)
    brands: Dict[str, dict] = {}
    radii: Dict[str, int] = {}
    for disc in discs:
        label = " ".join((disc.brand or "").split())
        if not label:
            continue
        key = brand_key(label)
        row = brands.setdefault(key, {"key": key, "label": label, "count": 0, "on": key not in brands_off, "priced": key in rules})
        row["count"] += 1
        if disc.goods_id in own:
            row["priced"] = True
        d = diameter_of(disc)
        if d:
            radii[d] = radii.get(d, 0) + 1
    for key in brands_off - set(brands):                 # a brand switched off that the unload no longer has: still shown, can come back
        brands[key] = {"key": key, "label": key, "count": 0, "on": False, "priced": key in rules}
    for value in radii_off - set(radii):
        radii[value] = 0

    def num(v):
        try:
            return (0, float(v))
        except ValueError:
            return (1, 0.0)
    return (sorted(brands.values(), key=lambda r: r["label"].casefold()),
            [{"value": v, "count": radii[v], "on": v not in radii_off} for v in sorted(radii, key=lambda v: (num(v), v))])


def least_of(conn, channel: str, settings=None) -> int:
    """From how many pieces a disc goes to this channel: an Avito account — its feed's minimum; the site — its «Минимальный остаток»;
    the client's panel — «Показывать от N шт.»; an added channel — as its file (channel_feed.least)."""
    from . import channels, connections
    from .settings_store import active_settings
    settings = active_settings(conn) if settings is None else settings
    account = channels.account_of(channel)
    if account is not None:
        return max(1, int(connections.effective_settings(conn, account, settings).min_stock or 0))
    if channel == channels.SITE:
        from . import site_api
        return site_api.min_stock(conn)
    if channel == channels.B2B:
        from . import shop_stock
        return max(1, int(shop_stock.rules(conn)["min_show"]))
    from . import channel_feed
    row = channels.get_extra(conn, channels.extra_of(channel))
    return channel_feed.least(conn, row, settings) if row else 1


def mirrored(conn, account_id: int) -> bool:
    """An Avito account whose feed is someone else's file carried over (feed_mode «mirror»): no disc is ever added to it."""
    from . import connections
    row = connections.get_account(conn, account_id)
    return bool(row) and row.get("feed_mode") == "mirror"


def count(conn, channel: str, off: Dict[str, Set[str]], unload_path, settings=None) -> Optional[int]:
    """How many discs this channel carries with the blocks `off` (for «было → станет»; None: no fresh unload of discs to count by): every
    channel needs the brand's «Публиковать» (or the disc's own «вкл»), an Avito account also its addresses of discs («Общие настройки → Диски»);
    the exact number of ads is the feed cycle's (one ad per disc, duplicates and discs without a photo left out)."""
    from . import b2b_wheels, channels
    if not is_on(conn, channel, off):
        return 0
    discs = b2b_wheels.fresh(conn, unload_path)
    if not discs:
        return None
    got = priced(conn, discs.values(), off, least_of(conn, channel, settings))
    account = channels.account_of(channel)
    if account is None:
        return len(got)
    if mirrored(conn, account):
        return 0
    from .settings_store import get_active
    raw = get_active(conn)[1]
    if not (raw.get("wheel_accounts") or {}).get(str(account)):
        return 0
    return len(got)
