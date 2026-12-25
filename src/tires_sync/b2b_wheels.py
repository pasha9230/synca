"""Диски в панели клиента (B2B) — the owner 2026-12-17: «Каналы продаж → Категории товаров», the cell «Диски × Панель клиента (B2B)».

Off by default (categories.default_in): nothing of the client's panel changes until the owner ticks it (and «Диски» is on at WebMIM, step 1
of the same page). On — the client's catalog gets the tab «Диски»: the discs of today's fresh WebMIM unload of discs (types=2, the same
file the Avito feed of the main account is built of; an unload older than wheel_runtime.WHEEL_MAX_AGE shows none — never a stale stock).

The price of a disc for the client (the owner 2026-12-17, «как у шин, со скидкой уровня»): our Avito price of the disc (wheel_pricing.price_for:
«Общие настройки → Диски», the main account's own price of the disc first) × (1 − the discount of the client's level), up to tens — the one
function of the tyres (b2b_program.program_price), never below the purchase and the level's guard (b2b_program floor_of; «Условия расчёта»
have no discs: the guard counts from the purchase alone). The level acts as for the tyres: the program «B2B → Программы» is on and the client
«Продаёт»; otherwise no discount — the Avito price, never below the purchase. The price never depends on the Avito feed (the owner
2026-12-18: «не привязывайся к авито выкладке»): priced by our conditions alone (the brand's % of «Общие настройки → Диски», the disc's own
price first); a brand with no % of ours (and no own price) has no price and is not shown. Which discs are shown is «Публиковать» of the
same page (the owner 2026-12-25: «действует во всех каналах»): a brand not ticked, or a disc taken off by hand, is not shown. The client's own brands of its card (client_brands, #314) act by
the brand's name: «Скрыть» hides the discs of the brand. Shown from «Показывать от N шт.» as the tyres, the stock
as a word. The client never sees the purchase, the supplier's code or its goods id: a disc is «w-<id>» in the cart (the office's own key of discs), the order
keeps WebMIM's id (ordered in WebMIM as any position), the page gets opaque keys."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, List, Optional

PREFIX = "w-"                       # a disc in the cart: «w-<WebMIM id>» (the office's key of discs, routes_catalog); the order keeps WebMIM's id
PAGE = 50
QTY_DEFAULT = 4
MAX_TEXT = 40
SORTS = ("brand", "size", "price")


def is_wheel(goods_id) -> bool:
    return str(goods_id or "").startswith(PREFIX)


def on(conn) -> bool:
    """The tab «Диски» of the client's panel: the cell «Диски × Панель клиента (B2B)» AND «Диски» taken at WebMIM (step 1)."""
    from . import categories, channels
    try:
        cell = categories.channel_cell(channels.offs(conn, channels.B2B), channels.B2B, "wheels")
    except Exception:                                    # noqa: BLE001 - a base before the tables: the tab is off, as before
        return False
    return bool(cell) and categories.supplier_on(conn, "wheels", 1)


_cache: dict = {}                   # the last unload read: (path, its size and time, the meta's stamp, the territory) → {id: Wheel}


def fresh(conn, unload_path) -> Dict[str, object]:
    """{WebMIM id: Wheel} of today's fresh unload of discs ({} when it is missing, broken or old). The file is parsed once per version
    (wheel_runtime._snapshot); every call checks its age anew (a cached unload grown old shows nothing)."""
    import json
    from datetime import datetime, timedelta
    from . import connections
    from .fetcher import wheel_snapshot_path
    from .settings_store import active_settings
    from .wheel_runtime import WHEEL_MAX_AGE, _snapshot
    try:
        territory = connections.supplier_territory(conn, 1, active_settings(conn))
        path = wheel_snapshot_path(Path(unload_path))
        stamp = json.loads(path.with_name(path.name + ".meta.json").read_text(encoding="utf-8"))["fetched_at"]
        age = datetime.utcnow() - datetime.fromisoformat(stamp)
        if age < -timedelta(minutes=5) or age > WHEEL_MAX_AGE:
            return {}
        st = path.stat()
        key = (str(path), st.st_size, st.st_mtime_ns, stamp, territory)
        if key not in _cache:
            got = _snapshot(path, territory)
            _cache.clear()
            _cache[key] = dict(got.offers) if got is not None else {}
        return dict(_cache[key])
    except Exception:                                    # noqa: BLE001 - no discs rather than a broken page
        return {}


@dataclass(frozen=True)
class Offer:
    """What the cart (shop_cart.put / place) reads of a position: its id on our side and its stock; the disc itself stays server-side."""
    goods_id: str
    stock: int
    disc: object


@dataclass(frozen=True)
class Item:
    """A disc the client may buy (the like of client_catalog.Visible): `offer` stays server-side, only `row` goes to the page."""
    offer: Offer
    price: int
    brand: str                       # the bare key of the brand
    brand_label: str
    rec: Optional[int] = None        # the program prices it: our Avito price (the recommended one); None — no level acts
    guarded: bool = False
    tier: str = ""
    warehouse: int = 1
    wheel: bool = True

    @property
    def order_goods_id(self) -> str:
        """The disc's id in the order: WebMIM's own (digits), so «Оформить в WebMIM» and the checks of the office's order take it as any
        position of WebMIM; «w-» stays the key of the cart only."""
        return self.offer.disc.goods_id


def _up_to_tens(value: Decimal) -> int:
    from decimal import ROUND_CEILING
    return int((value / Decimal(10)).to_integral_value(rounding=ROUND_CEILING)) * 10


def price_of(rec, mim, level: Optional[float], guard_pct: float):
    """(the client's price, the guard acted) of one disc or None: `rec` our Avito price, `mim` the purchase. A level (the program prices
    the client): b2b_program.program_price with no «Условия расчёта» (the guard from the purchase). No level: the Avito price, never below
    the purchase (below it: not shown)."""
    from . import b2b_program
    try:
        mim = float(mim)
    except (TypeError, ValueError):
        return None
    if not rec or int(rec) <= 0 or not math.isfinite(mim) or mim <= 0:
        return None
    if level is not None:
        return b2b_program.program_price(int(rec), mim, float(level), 0.0, float(guard_pct))
    if int(rec) < _up_to_tens(Decimal(str(mim))):
        return None
    return int(rec), False


def visible(conn, login: str, discs, today: str) -> List[Item]:
    """Every disc the client may see (before the filters), with its price. The one place that decides it: the page, the cart, the order."""
    from . import b2b_program, shop_stock
    from .client_brands import flags as client_flags
    from .panel.client_catalog import bare_brand
    from .settings_store import get_active
    from .webmim import brand_key
    from .wheel_pricing import price_for
    if not login or not discs or not on(conn):
        return []
    raw = get_active(conn)[1]
    rules, own = raw.get("wheel_pricing") or {}, raw.get("price_overrides") or {}
    flags = client_flags(conn, login)
    program = b2b_program.pricer(conn, login, today)
    from . import channels, wheel_channel
    chan_off = channels.offs(conn, channels.B2B)        # the channel's brands / diameters of discs (2026-12-24; none chosen: every one)
    least = max(1, shop_stock.rules(conn)["min_show"])
    out = []
    for disc in discs:
        label = " ".join((disc.brand or "").split())
        key = brand_key(label) if label else ""
        brand = bare_brand(key)
        if not brand or int(disc.stock) < least or not wheel_channel.passes(chan_off, disc):
            continue
        if flags.get(brand, "") == "off" or not wheel_channel.published(raw, disc):   # this client's «Скрыть»; «Публиковать» of
            continue                                       # «Общие настройки → Диски» acts in every channel (the owner 2026-12-25)
        try:
            rec = price_for(disc, rules, own)
        except Exception:                                  # noqa: BLE001 - a bad rule: the disc is not sold
            rec = None
        got = price_of(rec, disc.price, program.pct if program is not None else None, program.guard_pct if program is not None else 0.0)
        if got is None:
            continue
        out.append(Item(Offer(PREFIX + disc.goods_id, int(disc.stock), disc), int(got[0]), brand, label,
                        int(rec) if program is not None else None, bool(got[1]), program.tier if program is not None else ""))
    return out


# ---- the words of a disc ------------------------------------------------------------------------------------------------------------

def _num(value) -> str:
    """«114,3» → «114.3», «16.0» → «16»; "" for nothing sound."""
    try:
        text = str(value or "").strip().replace(",", ".")
        if not text or len(text) > 12:
            return ""
        n = Decimal(text)
        if not n.is_finite():
            return ""
        out = format(n.normalize(), "f")
        return out.rstrip("0").rstrip(".") if "." in out else out
    except (InvalidOperation, ValueError):
        return ""


def pcd(disc) -> str:
    holes, p = _num(disc.holes), _num(disc.pcd)
    return "%sx%s" % (holes, p) if holes and p else ""


def size(disc) -> str:
    """«6.5x16 5x114.3 ET40 DIA66.1»: what a buyer of discs reads."""
    parts = []
    if _num(disc.width) and _num(disc.diameter):
        parts.append("%sx%s" % (_num(disc.width), _num(disc.diameter)))
    elif _num(disc.diameter):
        parts.append("R" + _num(disc.diameter))
    if pcd(disc):
        parts.append(pcd(disc))
    if _num(disc.offset):
        parts.append("ET" + _num(disc.offset))
    if _num(disc.center_bore):
        parts.append("DIA" + _num(disc.center_bore))
    return " ".join(parts)


def _model(disc) -> str:
    """The model without the supplier's code in it."""
    model = " ".join((disc.model or "").split())
    if disc.code and model:
        model = " ".join(re.sub(re.escape(disc.code), " ", model, flags=re.I).split())
    return model


def name(item: Item) -> str:
    """The name of a disc for the client and the order: «Диск Brand Model 6.5x16 5x114.3 ET40 DIA66.1 black» (never the code)."""
    d = item.offer.disc
    color = " ".join((d.color or "").split())
    if d.code and color:
        color = " ".join(re.sub(re.escape(d.code), " ", color, flags=re.I).split())
    return " ".join(("Диск %s %s %s %s" % (item.brand_label, _model(d), size(d), color)).split())[:200]


TYPES = {"Лит.": "литой", "Штамп.": "штампованный", "Кован.": "кованый"}


def row(item: Item, photo: Optional[str], rules: Optional[dict] = None, qty: int = QTY_DEFAULT) -> dict:
    """The only thing the page gets of a disc: no goods id, no code, no purchase; the stock as a word (as a tyre's)."""
    from . import shop_cart, shop_stock
    d = item.offer.disc
    return {"brand": item.brand_label, "model": _model(d), "name": name(item), "size": size(d), "diameter": _num(d.diameter),
            "width": _num(d.width), "pcd": pcd(d), "offset": _num(d.offset), "bore": _num(d.center_bore),
            "kind": TYPES.get((d.wheel_type or "").strip(), ""), "color": " ".join((d.color or "").split()),
            "stock": shop_stock.word(item.offer.stock, rules or shop_stock.DEFAULTS), "price": item.price, "photo": photo,
            "season": "", "studs": False, "warehouse": "Склад 1", "qty": min(qty, shop_cart.MAX_QTY), "qty_max": shop_cart.MAX_QTY,
            "rec": item.rec, "gain": (item.rec - item.price) if item.rec else None}


def item_args(item: Item, qty: int) -> dict:
    """orders.add_item of a disc of the cart: the client's price, the purchase for the unit economy; no brand key and no «Условия
    расчёта» of the tyres (a disc's brand never takes a tyre's bonus), no fee of Avito."""
    d = item.offer.disc
    try:
        diameter = int(float(_num(d.diameter) or 0))
    except ValueError:
        diameter = 0
    return dict(goods_id=item.order_goods_id, code=str(d.code or ""), name=name(item), brand_key="", season="all", diameter=diameter,
                territory=str(d.territory or ""), qty=qty, sale_unit=item.price, supplier_price=float(d.price), terms={}, fee_pct=0, promo_pct=0)


# ---- the filters --------------------------------------------------------------------------------------------------------------------

FILTERS = (("d", "Диаметр", "diameter"), ("w", "Ширина", "width"), ("pcd", "PCD (сверловка)", "pcd"), ("et", "Вылет ET", "offset"),
           ("dia", "ЦО (DIA)", "bore"))


def _sort_number(text: str):
    try:
        return (0, float(text))
    except ValueError:
        return (1, text)


def options(rows: List[dict]) -> dict:
    """The values of each filter the client's discs have, and the brands."""
    out = {key: sorted({r[attr] for r in rows if r[attr]}, key=lambda v: _sort_number(v.split("x")[-1] if key == "pcd" else v))
           for key, _label, attr in FILTERS}
    out["b"] = sorted({r["brand"] for r in rows if r["brand"]}, key=str.casefold)
    return out


def chosen(args) -> dict:
    out = {key: str(args.get(key, "") or "").strip()[:MAX_TEXT] for key, _l, _a in FILTERS}
    out["b"] = str(args.get("b", "") or "").strip()[:MAX_TEXT]
    out["q"] = " ".join(str(args.get("q", "") or "").split())[:MAX_TEXT]
    sort = str(args.get("o", "") or "")
    out["o"] = sort if sort in SORTS else "price"
    return out


def apply(pairs, f: dict):
    """[(item, row)] that pass the filters `f`, sorted."""
    norm = lambda v: _num(v) if v and "x" not in v else v.replace(",", ".")
    terms = f["q"].casefold().replace(",", ".").split()
    out = []
    for item, r in pairs:
        if any(f[key] and norm(f[key]) != r[attr] for key, _l, attr in FILTERS):
            continue
        if f["b"] and f["b"].casefold() != r["brand"].casefold():
            continue
        if terms and not all(t in r["name"].casefold() for t in terms):
            continue
        out.append((item, r))
    if f["o"] == "brand":
        out.sort(key=lambda p: (p[1]["brand"].casefold(), p[1]["price"]))
    elif f["o"] == "size":
        out.sort(key=lambda p: (_sort_number(p[1]["diameter"]), _sort_number(p[1]["width"]), p[1]["price"]))
    else:
        out.sort(key=lambda p: (p[1]["price"], p[1]["brand"].casefold()))
    return out
