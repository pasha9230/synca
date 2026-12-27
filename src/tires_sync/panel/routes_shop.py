"""«Каталог для клиента» (/shop): the pages of a client (a buyer, the owner 2026-10-29), in its own small frame (shop_base.html: no menu,
no search, no bell, no counters, no scripts). The rows are built by client_catalog from a white list of fields; the photos go through
/shop/photo/<our opaque name> (shop_photos), only of a position the client may see. Both answers: `no-store` for the page, a strict CSP
(panel/__init__.security_headers). The cart, the checkout and «Мои заказы» (/shop/cart, /shop/orders; shop_cart.py) are forms and pages of
the server, no script either; a position travels as our opaque token (the one of its photo), never as the goods id."""
from __future__ import annotations

import hmac
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from flask import Response, abort, current_app, flash, g, make_response, redirect, render_template, request

from .. import order_manager, order_points, orders, oth_stock, photo_cache, shop_cart, shop_stock, store, tochki_feed
from ..settings_store import active_settings
from . import client_catalog as cc, export_view, shop_photos
from ..suppliers import supplier_of_id
from .. import connections, users
from .common import author, current_user, get_conn, now, safe_path
from .routes_design import ui_new
from .routes_orders import local_iso
from .data import load_merged, load_reference

TOKEN = re.compile(r"^[0-9a-f]{32}$")
_tokens: dict = {}             # (id of the set of positions, the key) -> (the set, {our photo name: goods id}); one set at a time


def _offers(app, conn):
    """Every position of today's loads of both suppliers, in a feed or not (§13 В8): what the catalog shows before its filters."""
    parsed = load_merged(conn, active_settings(conn), app.config["UNLOAD_PATH"])
    view, _ = tochki_feed.catalog_view(conn, parsed, app.config["UNLOAD_PATH"])
    return view


TOCHKI_MAX_AGE = timedelta(hours=6)           # «Склад 2» older than this is not shown to a client (the owner 2026-10-29)
FUTURE_SLACK = timedelta(minutes=10)           # a load time further ahead than this (a clock gone wrong) counts as unknown
STALE_KEY = "shop_tochki_stale_warned"         # the snapshot already written in the journal as stale: once per snapshot


def tochki_stale(app, conn) -> bool:
    """The 4tochki snapshot is older than TOCHKI_MAX_AGE (or its time is unknown): the hourly cycle refreshes it, in a feed or not
    (cli._load_tochki); an old one means the refresh fails. The first request that sees it writes a warning in the journal."""
    cfg = tochki_feed.config(conn)
    sid = cfg["supplier_id"]
    if not sid or not cfg["on"]:                      # switched off: «Склад 2» shows nothing, its old load is no trouble
        return False
    loaded = tochki_feed.load_snapshot(app.config["UNLOAD_PATH"], sid)
    if loaded is None:
        return False                                  # no snapshot: no position of «Склад 2» at all
    stamp = str(loaded[1].get("fetched_at") or "")
    try:
        fetched = datetime.fromisoformat(stamp)
        if fetched.tzinfo is not None:                # the load writes UTC without a zone; one with a zone is compared in UTC
            fetched = fetched.astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        fetched = None
    if fetched is not None and timedelta(0) - FUTURE_SLACK <= now() - fetched <= TOCHKI_MAX_AGE:      # a time ahead of ours: unknown
        return False
    marked = conn.execute("INSERT INTO app_state VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value "
                          "WHERE value != excluded.value", (STALE_KEY, stamp)).rowcount          # two requests at once: one record
    if marked == 1:
        store.write_audit(conn, now().isoformat(timespec="seconds"), "system", "shop_tochki_stale", {"fetched_at": stamp})
    return True


def _visible(app, conn, offers, login: str):
    sid = tochki_feed.config(conn)["supplier_id"]
    if sid and tochki_stale(app, conn):               # an old snapshot: «Склад 2» is hidden, never sold from stale stock
        offers = [o for o in offers if supplier_of_id(o.goods_id) != sid]
    return cc.visible(conn, login, offers, tochki_feed.config(conn)["supplier_id"],
                      load_reference(app.config["REFERENCE_PATH"]), store.load_brand_map(conn))


def _wheels(app, conn, login: str, ids=None):
    """The discs the client may buy (b2b_wheels; the tab «Диски» off — none). `ids`: only these «w-<id>» of the cart."""
    from .. import b2b_wheels
    if not b2b_wheels.on(conn):
        return []
    discs = b2b_wheels.fresh(conn, app.config["UNLOAD_PATH"]).values()
    if ids is not None:
        wanted = {str(i)[len(b2b_wheels.PREFIX):] for i in ids if b2b_wheels.is_wheel(i)}
        discs = [d for d in discs if d.goods_id in wanted]
    return b2b_wheels.visible(conn, login, list(discs), local_iso()[:10])


def _row_of(item, photo, sr):
    """The row of a position for the page: a tyre's (client_catalog.row) or a disc's (b2b_wheels.row)."""
    if getattr(item, "wheel", False):
        from .. import b2b_wheels
        return b2b_wheels.row(item, photo, rules=sr)
    return cc.row(item, photo, rules=sr)


def _at_points(conn, goods_ids, sr) -> dict:
    """«Есть на точке» of the card (the owner 2026-12-08): goods id → [(our point, a word of the stock)] of the tyres kept on ОТХ at our
    points («Остатки по местам», stock_places); never a number. A failure only leaves the line out."""
    from .. import stock_places
    if not goods_ids:
        return {}
    try:
        names = {p["id"]: p["name"] for p in _points(conn)}
        sums: dict = {}
        for r in stock_places.rows(conn, goods_ids, kinds=["oth"]):
            qty = int(r["sale"] if r.get("sale") is not None else r["qty"])
            if qty > 0 and r.get("point_id") in names:
                key = (r["goods_id"], names[r["point_id"]])
                sums[key] = sums.get(key, 0) + qty
    except Exception:
        current_app.logger.exception("«Есть на точке» of the client's catalog failed")
        return {}
    out: dict = {}
    for (gid, name), qty in sorted(sums.items()):
        out.setdefault(gid, []).append((name, shop_stock.word(qty, sr)))
    return out


def _look(conn, login: str) -> str:
    """The style of the client's cabinet (b2b_look); «classic» when it cannot be read."""
    from .. import b2b_look
    try:
        return b2b_look.look(conn, login)
    except Exception:                                    # noqa: BLE001 - the look never breaks the catalog
        return b2b_look.DEFAULT


def _photos(app, conn):
    return shop_photos.Photos(conn, app.config["PHOTOS_ROOT"], photo_cache.root(app.config["DB_PATH"], app.config.get("IMG_ROOT")),
                              app.config.get("PHOTO_FETCH"))


def _goods_of(view, token: str):
    key = (id(view), current_app.secret_key)
    found = _tokens.get(key)
    if found is None:
        found = (view, {cc.photo_token(current_app.secret_key, gid): gid for gid in view.offers})
        _tokens.clear()
        _tokens[key] = found
    return found[1].get(token)


def catalog(app, conn, login: str, base: str, photos: bool, cart: bool = False, new: bool = False, fview: int = 1) -> dict:
    """What the catalog page of the client `login` shows (the client's own /shop, and the owner's preview «глазами клиента» at `base`):
    the same rows, filters and prices. `photos=False`: no photo links (the owner's preview; /shop/photo is the client's own). `cart`: each
    row gets `key` (the opaque token of «В корзину»), the client's own page only. `new` («Новый вид» of the client): the width, the
    height and the radius by several values, the wider search, the chips of the filters on, the filters folded (`sf=0`). `fview` 2: the
    block of the filters «Вид 2» (the glued lists, the brands, the mixed-width sets: _view2)."""
    if not login:
        raise ValueError("the catalog of nobody")                 # never the person signed in by default
    items = _visible(app, conn, _offers(app, conn).offers.values(), login)
    f = cc.filters_of(request.args, {i.brand for i in items}, wide=new)
    both = cc.both_warehouses(conn, login)             # one warehouse on: no filter and no column «Склад» (the owner 2026-11-10)
    if not both:
        f.warehouse = 0                               # a `wh` of an old link or of the kept filters: not a filter any more
    found = cc.apply(items, f)
    total = len(found)
    pages = max(1, -(-total // cc.PAGE))
    page = min(f.page, pages)
    shots = _photos(app, conn) if photos else None
    sr = shop_stock.rules(conn)
    rows = [cc.row(i, "/shop/photo/%s" % cc.photo_token(app.secret_key, i.offer.goods_id) if shots and shots.ready(i.offer) else None, rules=sr)
            for i in found[(page - 1) * cc.PAGE: page * cc.PAGE]]
    at = _at_points(conn, [i.offer.goods_id for i in found[(page - 1) * cc.PAGE: page * cc.PAGE]], sr)
    from .. import client_prices                                  # «Рекомендованная» and «Ваша цена» (the owner 2026-12-08)
    pricer = client_prices.Pricer(conn, login)
    from .. import brand_info                                     # «Подробнее»: the site's texts of the brand, the two countries (2026-12-09)
    lands = brand_info.Countries(conn)
    rows = [dict(r, at_points=at.get(i.offer.goods_id, []), retail=pricer.retail(i), mine=pricer.mine(i),
                 about=brand_info.texts(i.brand_label or i.brand), countries=lands.line(i))
            for r, i in zip(rows, found[(page - 1) * cc.PAGE: page * cc.PAGE])]
    if cart:
        have = shop_cart.cart(conn, login)
        rows = [dict(r, key=cc.photo_token(app.secret_key, i.offer.goods_id), in_cart=have.get(i.offer.goods_id, 0))
                for r, i in zip(rows, found[(page - 1) * cc.PAGE: page * cc.PAGE])]
    keep = [(k, v) for k, v in request.args.items(multi=True) if k in cc.PARAMS and k not in ("o", "r", "p")]
    sort_links = {}
    for key in cc.SORTS:
        flip = f.sort == key and not f.descending
        sort_links[key] = base + "?" + urlencode(keep + [("o", key)] + ([("r", "1")] if flip else []))
    here = [(k, v) for k, v in request.args.items(multi=True) if k in cc.PARAMS and k != "p"]
    tiles_first = cart and base == "/shop" and _look(conn, login) == "market"     # «Маркет» (⚙ «Вид кабинета»): a shop window, the tiles first
    asked = request.args.get("v")
    view = asked if asked in ("tiles", "table") else ("tiles" if tiles_first else "table")    # «Таблица» / «Плитка» (the prototype), a link, no script
    plain = [(k, v) for k, v in here if k != "v"]
    view_links = {"table": base + "?" + urlencode(plain + [("v", "table")]) if tiles_first else base + ("?" + urlencode(plain) if plain else ""),
                  "tiles": base + "?" + urlencode(plain + [("v", "tiles")])}             # «Список» chosen by the client wins over «Маркет»'s tiles
    shown = sorted({1, pages} | set(range(max(1, page - 4), min(pages, page + 4) + 1)))       # a window of pages, not hundreds
    pager = {n: base + "?" + urlencode(here + [("p", n)]) for n in shown} if pages > 1 else {}
    out = dict(rows=rows, brands=cc.brand_list(items), f=f, total=total, page=page, pages=pages, sort_links=sort_links, pager=pager,
               seasons=cc.SEASONS, empty=not items, base=base, tochki_hidden=tochki_stale(app, conn), cart=cart, view=view, view_links=view_links,
               size={k: " ".join(map(str, v)) for k, v in (("w", f.widths), ("h", f.heights), ("d", f.diameters))},
               size_options=cc.size_values(items), filters_reset=_reset_link(base, here),
               pick=cc.size_pick(base, here, {"w": f.widths, "h": f.heights, "d": f.diameters}, cc.size_values(items)),
               recent=[], hidden=[] if both else ["wh"], columns=cc.columns_of(both), wh_both=both)
    if new:
        out.update(_new_catalog(base, f, here, items))
    out.update(fview=fview, mixed=None)
    if fview == 2:
        out.update(_view2(app, conn, login, base, f, here, items, shots, cart))
    return out


def _view2(app, conn, login: str, base: str, f, here: list, items, shots, cart: bool) -> dict:
    """«Вид 2» of the block of the filters (the owner 2026-11-09…10): the three glued lists of any size, «Производитель», the
    mixed-width sets. With «Подбор разношироких шин» (`mixed=1`) the rows are the sets (a front and a rear tyre of one model, 2 of
    each by default), then the tyres of each axis in no set; no pages."""
    out = dict(pick2=cc.size_pick2(base, here, {"w": f.widths, "h": f.heights, "d": f.diameters}, cc.size_values(items)),
               brand_pick=cc.brand_pick(base, here, items, f.without or f.brands), mixed=None, any_sizes=cc.ANY_SIZES)
    if request.args.get("mixed") != "1":
        return out
    axes = {p: cc.axis_of(request.args, p) for p, _ in cc.AXES}
    out.update(axes=[(p, label, axes[p]) for p, label in cc.AXES], recent=[], rows=[], pager={}, pages=1, page=1)

    def line(i):
        r = cc.row(i, "/shop/photo/%s" % cc.photo_token(app.secret_key, i.offer.goods_id) if shots and shots.ready(i.offer) else None,
                   qty=cc.QTY_AXIS, rules=sr)
        if cart:
            r.update(key=cc.photo_token(app.secret_key, i.offer.goods_id), in_cart=have.get(i.offer.goods_id, 0))
        return r
    have = shop_cart.cart(conn, login) if cart else {}
    sr = shop_stock.rules(conn)
    if not any(v is not None for a in axes.values() for v in a):
        out.update(mixed={"asked": False, "kits": [], "front": [], "rear": [], "more": False, "only_more": False},
                   total=0)
        return out
    sets = cc.mixed_sets(items, f, axes["f"], axes["r"])
    cut = cc.KITS_MAX
    out.update(total=len(sets["kits"][:cut]), mixed={
        "asked": True, "kits": [(line(a), line(b)) for a, b in sets["kits"][:cut]], "front": [line(i) for i in sets["front"][:cut]],
        "rear": [line(i) for i in sets["rear"][:cut]], "more": len(sets["kits"]) > cut,
        "only_more": any(len(sets[k]) > cut for k in ("front", "rear")),
        "front_unset": sets["front_unset"], "rear_unset": sets["rear_unset"]})
    return out


def _reset_link(base: str, here: list) -> str:
    """«Сбросить» of the filters: the view, the sort and the folding stay, every filter goes."""
    reset = [kv for kv in here if kv[0] in ("v", "sf", "o", "r")]
    return base + ("?" + urlencode(reset) if reset else "")


def _new_catalog(base: str, f, here: list, items) -> dict:
    """The parts of the catalog only «Новый вид» draws: the chips of the filters on (each a link without
    it), «Сбросить»."""
    labels = dict(cc.brand_list(items))
    num = lambda v: str(v).strip().upper().lstrip("R")
    of = lambda v, chosen: [t for t in (num(x) for x in re.split(r"[\s,;]+", str(v))) if t.isdigit() and int(t) in chosen]   # «205 215» typed
    acts = {"w": lambda v: of(v, f.widths) and "ширина %s" % " ".join(of(v, f.widths)),
            "h": lambda v: of(v, f.heights) and "профиль %s" % " ".join(of(v, f.heights)),
            "d": lambda v: of(v, f.diameters) and " ".join("R" + t for t in of(v, f.diameters)),
            "s": lambda v: v == f.season and cc.SEASONS[v], "t": lambda v: v == f.studs and {"studded": "Шипы", "friction": "Без шипов"}[v],
            "wh": lambda v: f.warehouse and v == str(f.warehouse) and "Склад %s" % v,
            "b": lambda v: cc.bare_brand(v) in f.brands and labels[cc.bare_brand(v)],
            "xb": lambda v: cc.bare_brand(v) in f.without and "кроме %s" % labels[cc.bare_brand(v)],
            "q": lambda v: v.strip() and "«%s»" % v.strip()[:40], "size": lambda v: v.strip() and v.strip()[:40]}
    chips = []
    for k, v in dict.fromkeys(here):                                             # a value given twice: one chip, its cross drops both
        label = acts[k](v) if k in acts and str(v).strip() else None             # «Все» of a filter sends it empty
        if label:
            rest = [kv for kv in here if kv != (k, v)]
            chips.append((label, base + ("?" + urlencode(rest) if rest else "")))
    return dict(new=True, chips=chips, reset_link=_reset_link(base, here))


def _page(template: str, conn, login: str, **values):
    """A page of the client: the frame shows the cart's count; never kept by a cache. «Новый вид» of the client on for this viewer: the
    page of shop2/ (the old one stays exactly as it was with it off)."""
    if ui_new():
        template = "shop2/" + template
        values.setdefault("orders_count", shop_cart.open_orders(conn, login))      # the digit on «Мои заказы» (the prototype)
    from .. import client_share                                   # the bell of «Заявки покупателей» (2026-12-08)
    values.setdefault("requests_new", client_share.new_count(conn, login))
    response = make_response(render_template(template, cart_count=len(shop_cart.cart(conn, login)), **values))
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _program(conn, login: str):
    """«Ваш уровень» and «Ваша выгода за месяц» of «Продаёт» (b2b_program): only the client's own figures — its price, the recommended
    one (our Avito price), its gain; never the purchase nor our earning. None: the program does not price this client."""
    from .. import b2b_program
    if not b2b_program.sells(conn, login):
        return None
    today = local_iso()[:10]
    month = request.args.get("m", "")
    month = month if b2b_program.month_valid(month) and month <= today[:7] else today[:7]
    return {"progress": b2b_program.progress(conn, login, today), "month": b2b_program.month_orders(conn, login, month),
            "prev": b2b_program.prev_month(month), "next": b2b_program.next_month(month) if month < today[:7] else ""}


def _back_to_catalog() -> str:
    """The catalog page «В корзину» was pressed on (its filters and page), by the Referer of our own host; never written into a page."""
    parts = urlsplit(request.headers.get("Referer", ""))
    if parts.path != "/shop" or (parts.netloc and parts.netloc != request.host):
        return ""
    return safe_path("/shop" + ("?" + parts.query if parts.query else ""))


def _cart_goods(app, conn, login: str, token: str):
    """The goods id of the login's own cart behind the token; None for anything else."""
    if not TOKEN.match(str(token or "")):
        return None
    for gid in shop_cart.cart(conn, login):
        if hmac.compare_digest(cc.photo_token(app.secret_key, gid), token):
            return gid
    return None


def _cart_view(app, conn, login: str) -> dict:
    """The cart as the client may buy it now (the price and the stock of today), the contacts kept and the points to pick up at."""
    view = _offers(app, conn)

    def visible_of(gids):
        offers = [view.offers[g] for g in gids if g in view.offers]
        found = {i.offer.goods_id: i for i in _visible(app, conn, offers, login)}
        if any(str(g).startswith("w-") for g in gids):            # the discs of the tab «Диски» (b2b_wheels, 2026-12-17)
            found.update({i.offer.goods_id: i for i in _wheels(app, conn, login, gids)})
        return found
    lines = shop_cart.lines(conn, login, visible_of)
    sr = shop_stock.rules(conn)
    rows = [{"key": cc.photo_token(app.secret_key, l.goods_id), "qty": l.qty, "ok": l.item is not None,
             "max": shop_cart.MAX_QTY if l.item is not None else 0,      # never the stock (a word only): put says «Доступно N шт.»
             "row": _row_of(l.item, None, sr) if l.item is not None else None,
             "name": shop_cart._client_name(l.item) if l.item is not None else
                     ("Диск больше не продаётся" if str(l.goods_id).startswith("w-") else "Шина больше не продаётся"),
             "sum": l.qty * l.item.price if l.item is not None else 0} for l in lines]
    from .. import b2b_clients                                 # the addresses the office keeps for the client (B2B-клиенты, 2026-12-07)
    return {"lines": lines, "rows": rows, "total": shop_cart.total(lines), "profile": shop_cart.profile(conn, login), "points": _points(conn),
            "error": "", "form": {}, "wh_both": cc.both_warehouses(conn, login), "addresses": b2b_clients.addresses(conn, login, confirmed_only=True),
            "pickup": shop_cart.pickup(conn, login), "need_address": shop_cart.NEED_ADDRESS}


def _cart_bar(app, conn, login: str):
    """«В корзине N шт · сумма» of the catalog: what of the cart can be bought now, at the client's own prices (as «Корзина» counts it);
    None: nothing such. A failure only leaves the line out."""
    try:
        view = _cart_view(app, conn, login) if shop_cart.cart(conn, login) else None
    except Exception:
        current_app.logger.exception("the cart's line of the catalog failed")
        return None
    qty = sum(r["qty"] for r in view["rows"] if r["ok"]) if view else 0
    return {"qty": qty, "total": view["total"]} if qty else None


def _points(conn) -> list:
    """Our points a client picks up at (a point of the tests or of a B2B client never)."""
    from .. import b2b_methods
    tests = oth_stock._test_points(conn) | b2b_methods.point_ids(conn)       # a B2B client's own point is never offered (2026-12-10)
    return [{"id": p["id"], "name": p["name"], "address": p.get("address") or "", "hours": p.get("hours") or ""}
            for p in order_points.list_points(conn) if p["id"] not in tests]


def _pickup_label(value: str, points: list, addresses: list) -> str:
    kind, _sep, ident = value.partition(":")
    for x in (points if kind == "point" else addresses):
        if str(x["id"]) == ident:
            return x["name"] if kind == "point" else (x.get("label") or x["address"])
    return value


def _keep_first_pickup(conn, login: str, value: str, view: dict, stamp: str) -> None:
    """The first order keeps its way as «Пункт выдачи по умолчанию» while none is chosen (the owner 2026-12-08); never takes the order back."""
    try:
        if not shop_cart.pickup(conn, login)["kind"]:
            shop_cart.save_pickup(conn, login, value, _pickup_label(value, view["points"], view["addresses"]), stamp)
    except Exception:
        current_app.logger.exception("the pickup of %s was not kept", login)


def _listed_delivery(conn, login: str, f, phone: str, name: str):
    """The address picked at the checkout from the client's approved ones (`address_id`): the fields of the delivery. No approved address:
    refused — a delivery goes only to an agreed address, a point meanwhile (the owner 2026-12-08). Another's, removed or no such, or none
    picked: refused."""
    from .. import b2b_clients
    aid = str(f.get("address_id", "") or "").strip()
    if not b2b_clients.addresses(conn, login, confirmed_only=True):
        raise shop_cart.CartError(shop_cart.NEED_ADDRESS, "way")
    if not aid:                                               # approved addresses: the delivery goes to one of them (the owner 2026-12-07)
        raise shop_cart.CartError("Выберите адрес доставки из списка. Нужен другой — заявка в «Личном кабинете».", "address_id")
    fields = b2b_clients.delivery_of(conn, login, aid, phone, name)
    if fields is None:
        raise shop_cart.CartError("Этого адреса больше нет: выберите другой.", "address_id")
    return fields


def _b2b_profile(conn, login: str, req_form=None, req_error: str = "", req_field: str = "") -> dict:
    """«Адреса доставки» of «Профиль» («B2B», 2026-12-07): the addresses the office approved, the client's requests with their status and
    the form «Заявка на добавление адреса» (`req_*`: a refused request comes back with what was typed)."""
    from .. import b2b_clients
    return {"b2b_addresses": b2b_clients.addresses(conn, login, confirmed_only=True), "b2b_requests": b2b_clients.requests(conn, login=login, limit=20),
            "req_form": req_form or {}, "req_error": req_error, "req_field": req_field, "addr_limits": b2b_clients.ADDRESS_LIMITS}


def _cabinet(conn, login: str, pickup_error: str = "") -> dict:
    """«Пункт выдачи по умолчанию» of «Личный кабинет» (the owner 2026-12-08): our points, the client's approved addresses, the choice."""
    from .. import b2b_clients, b2b_money, b2b_referral
    may = b2b_referral.may_hand(conn, login)                   # «Передать клиента» of «Передаёт» (2026-12-08): the form and the bonuses
    handed = b2b_referral.listing(conn, login=login, limit=30)
    return {"points": _points(conn), "pickup": shop_cart.pickup(conn, login), "pickup_addresses": b2b_clients.addresses(conn, login, confirmed_only=True),
            "pickup_error": pickup_error, "money": b2b_money.summary(conn, login, local_iso()[:7]),     # «Баланс, лимит, долг» (2026-12-08)
            "referral": {"may": may, "list": handed, "totals": b2b_referral.totals(conn, login)} if may or handed else None,
            "level": _level(conn, login), "kpi": _kpi(conn, login)}


def _kpi(conn, login: str):
    """«Мои программы» (b2b_kpi.cabinet): None when no program acts for the client and it has nothing of its own; a failure hides it."""
    try:
        from .. import b2b_kpi
        return b2b_kpi.cabinet(conn, login, local_iso()[:10])
    except Exception:                                          # noqa: BLE001 - the cabinet never falls for this block
        current_app.logger.exception("shop: the KPI programs")
        return None


def _level(conn, login: str):
    """«Мой уровень» of «Личный кабинет» (the owner 2026-12-09): while the programs are switched on — the level of this month, the orders
    and tyres bought, what is left to the next level; the discount only for a client of «Продаёт» (its prices are the program's)."""
    from .. import b2b_program
    if not b2b_program.enabled(conn):
        return None
    return {"progress": b2b_program.progress(conn, login, local_iso()[:10]), "sells": b2b_program.models(conn, login)["sells"]}


def _cart_new(conn, login: str) -> dict:
    """What the cart of «Новый вид» draws besides the old one's: the kept delivery, and whether this is the client's first order (the
    owner 2026-10-31 п. 26: the steps of the first order are shown on the cart)."""
    first = conn.execute("SELECT 1 FROM shop_order WHERE login = ? LIMIT 1", (login,)).fetchone() is None
    return {"delivery": shop_cart.delivery(conn, login), "first_order": first}


def _after_order(app, conn, card_id: int, name: str, stamp: str) -> None:
    """After the order is saved: the rules of its stage and the message to its manager (Telegram, the path of every alert). A failure here
    never takes the order back; deliver writes in the order's journal what was not sent."""
    try:
        orders._fire_rules(conn, card_id, stamp, ())
    except Exception:
        current_app.logger.exception("the rules of the client's order %s failed", card_id)
    try:
        from . import routes_vk
        _send, _deliver, notify = routes_vk.channel(app, conn, stamp)
        card = orders.get_card(conn, card_id)
        base = (store.get_state(conn, "public_base") or "").rstrip("/")      # never the Host the client's browser sent
        text = shop_cart.message(card, name, sum(i["qty"] * i["sale_unit"] for i in card["items"]), base + "/orders/%d" % card_id if base else "")
        notify(order_manager.staff_card(conn, card), text)
    except Exception:
        current_app.logger.exception("the message about the client's order %s failed", card_id)
        orders.add_event(conn, card_id, stamp, "оповещение", "notify", "Оповещение не отправлено: канал оповещений недоступен")
        conn.commit()
    _tell_office(app, conn, card_id, stamp)


def _tell_office(app, conn, card_id: int, stamp: str) -> None:
    """«Новый B2B-заказ» (the owner 2026-12-07): every active owner / partner / operator with a Telegram chat gets a message, also while only
    the critical go to Telegram (telegram_news: its switch in «Настройки → Уведомления», once per order; no task); the bell row and the tab
    light by themselves while it is not processed. Never raises: the order stays."""
    from .. import telegram_news
    from ..transport import urllib_transport
    telegram_news.tell_new(conn, app.config.get("SECRET_BOX"), stamp, tg_http=app.config.get("TG_HTTP") or urllib_transport, kinds=["b2b_order"])


def _clients_own_look() -> None:
    """«Колонки», «Вид 1 / Вид 2» are the client's own: working as the client changes none of them (user_prefs._not_own), and says so."""
    if current_user().get("acting") == "client":
        flash("Вид таблицы и фильтров — личная настройка клиента: в режиме «Работать как …» она не меняется.", "info")


def _tell_cancel(app, conn, card: dict, name: str, stamp: str) -> None:
    """The client cancelled the order: its manager is told the way of a new order (_after_order); a failure never undoes the cancel."""
    try:
        from . import routes_vk
        _send, _deliver, notify = routes_vk.channel(app, conn, stamp)
        base = (store.get_state(conn, "public_base") or "").rstrip("/")
        notify(order_manager.staff_card(conn, orders.get_card(conn, card["id"])),
               shop_cart.cancel_message(card, name, base + "/orders/%d" % card["id"] if base else "", by=author() if current_user().get("acting") else ""))
    except Exception:
        current_app.logger.exception("the message about the cancel of the client's order %s failed", card["id"])
        orders.add_event(conn, card["id"], stamp, "оповещение", "notify", "Оповещение не отправлено: канал оповещений недоступен")
        conn.commit()


def register(app) -> None:
    @app.route("/shop")
    def shop_page():
        conn, login = get_conn(), current_user()["login"]
        fview = cc.filters_view(conn, login)
        values = catalog(app, conn, login, "/shop", photos=True, cart=True, new=ui_new(), fview=fview)
        g.shop_script = True        # our own files of /static only (the CSP): the quantity and the sum (shop_catalog.js), the rows of «Вид 2»
        values["cart_bar"] = _cart_bar(app, conn, login)
        f = values["f"]                             # «Недавние» and «Колонки» of the client's own page only (never the owner's preview)
        recent = cc.remember_sizes(conn, login, cc.searched_sizes(f.widths, f.heights, f.diameters, f.sizes), now().isoformat(timespec="seconds"))
        here = [(k, v) for k, v in request.args.items(multi=True) if k in cc.PARAMS]
        values.update(recent=[] if values.get("mixed") is not None else cc.recent_links("/shop", here, recent), hidden=cc.hidden_columns(conn, login) + ([] if values["wh_both"] else ["wh"]))
        from .. import shop_export
        here_all = [(k, v) for k, v in request.args.items(multi=True) if k in cc.PARAMS and k != "p"]
        values["xport"] = export_view.window(shop_export.catalog_spec(values.get("wh_both", False)), "/shop/export", here_all)
        from .. import b2b_wheels
        values["wheels_tab"] = b2b_wheels.on(conn)                 # «Шины / Диски» (2026-12-17): off — the page as before
        return _page("shop.html", conn, login, **values)

    @app.route("/shop/export")
    def shop_export_file():
        """«Выгрузить» (export_any, the owner 2026-12-10): the client's catalog under its filters, every page, its own prices only."""
        conn, login = get_conn(), current_user()["login"]
        if current_user()["role"] != "client" or not login:
            abort(403)
        from .. import client_prices, shop_export, shop_stock
        items = _visible(app, conn, _offers(app, conn).offers.values(), login)
        f = cc.filters_of(request.args, {i.brand for i in items}, wide=ui_new())
        both = cc.both_warehouses(conn, login)
        if not both:
            f.warehouse = 0
        found, sr, pricer = cc.apply(items, f), shop_stock.rules(conn), client_prices.Pricer(conn, login)
        rows = [dict(cc.row(i, None, rules=sr), mine=pricer.mine(i)) for i in found]
        try:
            return export_view.send(shop_export.catalog_spec(both), lambda fields: shop_export.catalog_rows(rows))
        except ImportError:
            flash("Выгрузка в Excel недоступна. Выберите формат CSV.")
            return redirect("/shop")

    @app.route("/shop/orders/export")
    def shop_orders_export():
        """«Выгрузить» of «Мои заказы»: the client's own orders."""
        conn, login = get_conn(), current_user()["login"]
        if current_user()["role"] != "client" or not login:
            abort(403)
        from .. import b2b_money, shop_export
        found, pay = shop_cart.my_orders(conn, login), b2b_money.pay_words(conn, login)
        try:
            return export_view.send(shop_export.ORDERS, lambda fields: shop_export.order_rows(found, pay))
        except ImportError:
            flash("Выгрузка в Excel недоступна. Выберите формат CSV.")
            return redirect("/shop/orders")

    @app.route("/shop/filters-view", methods=["POST"])
    def shop_filters_view():
        """«Вид 1 / Вид 2» of the block of the filters: kept for the client (user_pref shop.fview); back to the catalog page it came from."""
        conn, login = get_conn(), current_user()["login"]
        _clients_own_look()
        cc.save_filters_view(conn, login, request.form.get("fv", ""), now().isoformat(timespec="seconds"))
        return redirect(_back_to_catalog() or "/shop")

    @app.route("/shop/columns", methods=["POST"])
    def shop_columns():
        """«Колонки» of the client's table: the columns shown, kept for the client (user_pref); back to the catalog page it came from."""
        conn, login = get_conn(), current_user()["login"]
        _clients_own_look()
        cc.save_columns(conn, login, request.form.getlist("show"), now().isoformat(timespec="seconds"))
        return redirect(_back_to_catalog() or "/shop")

    def _no_orders(conn, login: str) -> bool:
        """«Заказывает у нас» off in the client's card (b2b_methods.may_order): the cart leads to «Свяжитесь с менеджером»."""
        from .. import b2b_methods
        return not b2b_methods.may_order(conn, login)

    def _contact_page(conn, login: str):
        from .. import b2b_clients
        return _page("shop_contact.html", conn, login, contact=b2b_clients.manager_contact(conn, login))

    @app.route("/shop/cart/add", methods=["POST"])
    def shop_cart_add():
        conn, login = get_conn(), current_user()["login"]
        if _no_orders(conn, login):
            return redirect("/shop/cart")
        view = _offers(app, conn)
        gid = _goods_of(view, request.form.get("key", ""))
        found = _visible(app, conn, [view.offers[gid]], login) if gid is not None else []
        back = _back_to_catalog()
        if not found:
            flash("Этой шины уже нет в наличии.", "error")
            return redirect(back or "/shop")
        try:
            qty = shop_cart.put(conn, login, found[0], request.form.get("qty", "1"), now().isoformat(timespec="seconds"), add=True)
            flash("В корзине: %d шт. %s." % (qty, shop_cart._client_name(found[0])), "ok")
        except shop_cart.CartError as err:
            flash(str(err), "error")
        return redirect((back or "/shop") + "#t-" + request.form["key"])          # back at the same tyre, not at the top of the page

    @app.route("/shop/cart")
    def shop_cart_page():
        conn, login = get_conn(), current_user()["login"]
        if _no_orders(conn, login):
            return _contact_page(conn, login)
        return _page("shop_cart.html", conn, login, **_cart_view(app, conn, login), **(_cart_new(conn, login) if ui_new() else {}))

    @app.route("/shop/cart/set", methods=["POST"])
    def shop_cart_set():
        conn, login = get_conn(), current_user()["login"]
        gid = _cart_goods(app, conn, login, request.form.get("key", ""))
        if gid is None:
            abort(404)
        if request.form.get("drop") or request.form.get("qty", "").strip() in ("", "0"):
            shop_cart.drop(conn, login, gid)
            return redirect("/shop/cart")
        view = _offers(app, conn)
        if gid.startswith("w-"):                                 # a disc (b2b_wheels)
            found = _wheels(app, conn, login, [gid])
        else:
            found = _visible(app, conn, [view.offers[gid]], login) if gid in view.offers else []
        if not found:
            flash("Этого диска уже нет в наличии: уберите его из корзины." if gid.startswith("w-") else
                  "Этой шины уже нет в наличии: уберите её из корзины.", "error")
            return redirect("/shop/cart")
        try:
            shop_cart.put(conn, login, found[0], request.form.get("qty", ""), now().isoformat(timespec="seconds"))
        except shop_cart.CartError as err:
            flash(str(err), "error")
        return redirect("/shop/cart")

    @app.route("/shop/checkout", methods=["POST"])
    def shop_checkout():
        conn, login = get_conn(), current_user()["login"]
        if _no_orders(conn, login):
            return redirect("/shop/cart")
        f = request.form
        view = _cart_view(app, conn, login)
        if not view["lines"]:                                    # a second press after the order: it is there, not an error
            flash("Корзина пуста: оформленный заказ — в «Мои заказы».", "info")
            return redirect("/shop/orders")
        if ui_new():
            return _checkout_new(conn, login, f, view)
        try:
            name = users.get_role(conn, login)["display_name"] or login
            point = None
            if f.get("way") == "point":
                point = next((p for p in view["points"] if str(p["id"]) == f.get("point_id", "")), None)
                if point is None:
                    raise shop_cart.CartError("Выберите точку самовывоза.")
            elif f.get("way") != "delivery":
                raise shop_cart.CartError("Выберите: самовывоз с точки или доставка.")
            # a delivery: an agreed address only (the owner 2026-12-08); at a point the kept address stays (or the point's own)
            listed = _listed_delivery(conn, login, f, connections.normalize_phone(f.get("phone", "")), name) if not point else None
            kept = view["profile"]["address"] or (view["addresses"][0]["address"] if view["addresses"] else "")
            if not kept and point:
                kept = point.get("address") or "Самовывоз: %s" % point["name"]
            contacts = shop_cart.clean_contacts(f.get("phone", ""), shop_cart.delivery_address(listed) if listed else kept)
            stamp = local_iso()
            seen = f.get("total", "")
            card_id = shop_cart.place(conn, login, name, view["lines"], contacts, point, f.get("comment", ""), stamp,
                                      expected_total=int(seen) if seen.isdigit() else None,
                                      extra=shop_cart.delivery_note(listed) if listed and not point else "")
        except (shop_cart.CartError, orders.OrderError) as err:
            return _page("shop_cart.html", conn, login, **dict(view, error=str(err), form=f), limit=getattr(err, "info", None)), 400
        _after_order(app, conn, card_id, name, stamp)
        _keep_first_pickup(conn, login, "point:%s" % point["id"] if point else "address:%s" % str(f.get("address_id", "")).strip(), view, stamp)
        flash("Заказ №%d принят, менеджер свяжется с вами." % card_id, "ok")
        return redirect("/shop/orders/%d" % card_id)

    def _checkout_new(conn, login: str, f, view):
        """The checkout of «Новый вид» (the owner 2026-10-31 п. 27, 29): at a point — the phone only (no address); a delivery — the
        city, the street, the house, the recipient and the phone of the recipient (the word for the driver if any), kept for the next
        order. The order itself is made as by the old checkout (shop_cart.place): the same stage, fields, positions and prices."""
        try:
            phone = shop_cart.clean_phone(f.get("phone", ""))
            name = users.get_role(conn, login)["display_name"] or login
            point, extra, address, listed = None, "", view["profile"]["address"], None
            if f.get("way") == "point":
                point = next((p for p in view["points"] if str(p["id"]) == f.get("point_id", "")), None)
                if point is None:
                    raise shop_cart.CartError("Выберите точку самовывоза.", "point_id")
            elif f.get("way") == "delivery":
                listed = _listed_delivery(conn, login, f, phone, name)       # an approved address of the client's list only
                address, extra = shop_cart.delivery_address(listed), shop_cart.delivery_note(listed)
            else:
                raise shop_cart.CartError("Выберите: забрать на точке или доставка.", "way")
            stamp = local_iso()
            seen = f.get("total", "")
            card_id = shop_cart.place(conn, login, name, view["lines"], {"phone": phone, "address": address}, point, f.get("comment", ""),
                                      stamp, expected_total=int(seen) if seen.isdigit() else None, extra=extra)
        except (shop_cart.CartError, orders.OrderError) as err:
            return _page("shop_cart.html", conn, login, **dict(view, error=str(err), form=f), error_field=getattr(err, "field", ""),
                         limit=getattr(err, "info", None), **_cart_new(conn, login)), 400
        _after_order(app, conn, card_id, name, stamp)                   # the order is saved: its rules and its manager first
        _keep_first_pickup(conn, login, "point:%s" % point["id"] if point else "address:%s" % str(f.get("address_id", "")).strip(), view, stamp)
        return redirect("/shop/orders/%d?placed=1" % card_id)              # the page says «Заказ №… принят» itself (no flash twice)

    @app.route("/shop/orders")
    def shop_orders_page():
        conn, login = get_conn(), current_user()["login"]
        from .. import b2b_money
        from .. import shop_export
        return _page("shop_orders.html", conn, login, orders_list=shop_cart.my_orders(conn, login), program=_program(conn, login),
                     xport=export_view.window(shop_export.ORDERS, "/shop/orders/export", []),
                     pay=b2b_money.pay_words(conn, login))                  # «Оплата» of each order (2026-12-08)

    @app.route("/shop/orders/<order_id>")
    def shop_order_page(order_id):
        conn, login = get_conn(), current_user()["login"]
        order = shop_cart.my_order(conn, login, order_id)
        if order is None:
            abort(404)                                          # another client's, not of the catalog, or no such: the same answer
        from .. import b2b_money, b2b_program
        return _page("shop_order.html", conn, login, order=order, pay=b2b_money.order_pay(conn, order["id"]), confirm=request.args.get("cancel") == "1", placed=request.args.get("placed") == "1",
                     program_order=b2b_program.order_view(conn, order["id"]) if b2b_program.sells(conn, login) else None)

    @app.route("/shop/orders/<order_id>/cancel", methods=["POST"])
    def shop_order_cancel(order_id):
        """«Отменить заказ» (the owner 2026-10-31): the client's own order while it is early (shop_cart.cancel); its manager is told the
        way of a new order. Nothing goes to the client here: only what the rules of «Отмена» send anyway."""
        conn, login = get_conn(), current_user()["login"]
        if shop_cart.my_order(conn, login, order_id) is None:
            abort(404)
        if request.form.get("confirm") != "1":
            return redirect("/shop/orders/%s?cancel=1#cancel" % int(order_id))
        stamp = local_iso()
        try:
            card = shop_cart.cancel(conn, login, order_id, stamp)
        except shop_cart.CartError as err:
            flash(str(err), "error")
            return redirect("/shop/orders/%d" % int(order_id))
        _tell_cancel(app, conn, card, users.get_role(conn, login)["display_name"] or login, stamp)
        flash("Заказ №%d отменён." % card["id"], "ok")
        return redirect("/shop/orders/%d" % card["id"])

    @app.route("/shop/profile")
    def shop_profile_page():
        conn, login = get_conn(), current_user()["login"]
        return _page("shop_profile.html", conn, login, **_b2b_profile(conn, login), **_cabinet(conn, login), profile=shop_cart.profile(conn, login),
                     name=users.get_role(conn, login)["display_name"], form={}, error=None, **({"delivery": shop_cart.delivery(conn, login)} if ui_new() else {}))

    def _profile_new(conn, login: str, f):
        """«Профиль» of «Новый вид»: «Контакты» (the name, the phone) and «Адрес доставки» (the fields of the delivery) are two forms
        (`part`); each checks all its fields before it writes any."""
        part = f.get("part", "")
        try:
            stamp = local_iso()
            if part == "contacts":
                shop_cart.clean_phone(f.get("phone", ""))
                if not " ".join(f.get("name", "").split()):
                    raise users.UserError("Название или имя: впишите его.")
                if " ".join(f.get("name", "").split()) != users.get_role(conn, login)["display_name"]:
                    users.set_own_name(conn, login, f.get("name", ""), stamp)
                shop_cart.save_phone(conn, login, f.get("phone", ""), stamp)
            elif part == "delivery":
                shop_cart.save_delivery(conn, login, shop_cart.clean_delivery(f), stamp)
            else:
                abort(400)
        except (shop_cart.CartError, users.UserError) as err:
            return _page("shop_profile.html", conn, login, **_b2b_profile(conn, login), **_cabinet(conn, login), profile=shop_cart.profile(conn, login),
                         name=users.get_role(conn, login)["display_name"], form=f, error=str(err), error_field=getattr(err, "field", ""), part=part,
                         delivery=shop_cart.delivery(conn, login)), 400
        flash("Адрес доставки сохранён." if part == "delivery" else "Контакты сохранены.", "ok")
        return redirect("/shop/profile" + ("#delivery" if part == "delivery" else ""))

    def _profile_pickup(conn, login: str, f):
        """«Пункт выдачи по умолчанию» (the owner 2026-12-08): one of our points or an approved address; the checkout offers it first."""
        from .. import b2b_clients
        points, addresses = _points(conn), b2b_clients.addresses(conn, login, confirmed_only=True)
        try:
            value = shop_cart.pickup_value(f.get("pickup", ""), points, addresses)
        except shop_cart.CartError as err:
            return _page("shop_profile.html", conn, login, **_b2b_profile(conn, login), **_cabinet(conn, login, str(err)), profile=shop_cart.profile(conn, login),
                         name=users.get_role(conn, login)["display_name"], form={}, error=None,
                         **({"delivery": shop_cart.delivery(conn, login)} if ui_new() else {})), 400
        changed = shop_cart.save_pickup(conn, login, value, _pickup_label(value, points, addresses), local_iso())
        flash("Пункт выдачи по умолчанию сохранён: он подставится в новый заказ." if changed else "Изменений нет.", "ok" if changed else "info")
        return redirect("/shop/profile#pickup")

    @app.route("/shop/profile", methods=["POST"])
    def shop_profile_save():
        """«Профиль» (the owner 2026-10-30): the name, the phone and the address of delivery; the password is /account/password's."""
        conn, login = get_conn(), current_user()["login"]
        f = request.form
        if f.get("part") == "pickup":
            return _profile_pickup(conn, login, f)
        if f.get("part") == "referral":                        # «Передать клиента» (b2b_referral): the office takes it in «B2B → Передачи»
            from .. import b2b_referral
            try:
                rid = b2b_referral.add(conn, login, f, now().isoformat(timespec="seconds"))
                flash("Клиент передан (передача №%d): менеджер свяжется с ним." % rid, "ok")
            except b2b_referral.ReferralError as err:
                flash(str(err), "error")
            return redirect("/shop/refer" if f.get("back") == "/shop/refer" else "/shop/profile#referral")
        if ui_new():
            return _profile_new(conn, login, f)
        try:
            stamp = local_iso()
            shop_cart.clean_contacts(f.get("phone", ""), f.get("address", ""))   # all checked first: a refusal changes nothing (the review)
            if not " ".join(f.get("name", "").split()):
                raise users.UserError("Название или имя: впишите его.")
            if " ".join(f.get("name", "").split()) != users.get_role(conn, login)["display_name"]:
                users.set_own_name(conn, login, f.get("name", ""), stamp)
            shop_cart.save_profile(conn, login, f.get("phone", ""), f.get("address", ""), stamp)
        except (shop_cart.CartError, users.UserError) as err:
            return _page("shop_profile.html", conn, login, **_b2b_profile(conn, login), **_cabinet(conn, login), profile=shop_cart.profile(conn, login),
                         name=users.get_role(conn, login)["display_name"], form=f, error=str(err)), 400
        flash("Данные сохранены.", "ok")
        return redirect("/shop/profile")

    @app.route("/shop/address-request", methods=["POST"])
    def shop_address_request():
        """«Заявка на добавление адреса» (the owner 2026-12-07): the office accepts it in «B2B → Заявки» (the address then is offered at
        the checkout) or rejects it with a reason the client reads here."""
        from .. import b2b_clients
        conn, login = get_conn(), current_user()["login"]
        from_cart = request.form.get("back") == "cart"
        try:
            b2b_clients.request_address(conn, login, request.form, local_iso())
        except b2b_clients.ClientError as err:
            if from_cart:                                       # «Согласовать адрес» of the checkout: the cart again, with what was typed
                view = _cart_view(app, conn, login)
                return _page("shop_cart.html", conn, login, **dict(view, error=str(err), form=request.form), error_field=err.field,
                             **(_cart_new(conn, login) if ui_new() else {})), 400
            values = _b2b_profile(conn, login, request.form, str(err), err.field)
            return _page("shop_profile.html", conn, login, **_cabinet(conn, login), profile=shop_cart.profile(conn, login), name=users.get_role(conn, login)["display_name"],
                         form={}, error=None, **values, **({"delivery": shop_cart.delivery(conn, login)} if ui_new() else {})), 400
        if from_cart:
            flash("Адрес отправлен на согласование: статус — в «Личном кабинете». Пока можно заказать на одну из наших точек.", "ok")
            return redirect("/shop/cart")
        flash("Заявка отправлена: менеджер проверит адрес, статус — здесь же.", "ok")
        return redirect("/shop/profile#addresses")

    @app.route("/shop/calc")
    def shop_calc():
        """«Шинный калькулятор» (tirecalc.py, the owner 2026-12-08): a GET form the server counts; our own script counts it on the fly."""
        from .. import tirecalc
        conn, login = get_conn(), current_user()["login"]
        a, b = tirecalc.parse(request.args, "a", tirecalc.DEFAULT_A), tirecalc.parse(request.args, "b", tirecalc.DEFAULT_B)
        g.shop_script = True                        # shop_calc.js: only our own script of /static (the CSP lets only it)
        values = {"c": tirecalc.view(a, b), "note": tirecalc.NOTE, "widths": tirecalc.WIDTHS, "profiles": tirecalc.PROFILES,
                  "diameters": tirecalc.DIAMETERS, "cart_count": len(shop_cart.cart(conn, login))}
        if ui_new():
            values["orders_count"] = shop_cart.open_orders(conn, login)
        response = make_response(render_template("shop_calc.html", **values))     # one page for both views (the frame is the same)
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.route("/shop/photo/<token>")
    def shop_photo(token):
        if not TOKEN.match(token):
            abort(404)
        conn = get_conn()
        view = _offers(app, conn)
        gid = _goods_of(view, token)
        offer = view.offers.get(gid) if gid is not None and hmac.compare_digest(cc.photo_token(app.secret_key, gid), token) else None
        if offer is None or not _visible(app, conn, [offer], current_user()["login"]):              # only a position of the client's own set
            abort(404)
        photos = _photos(app, conn)
        path = photos.path(offer)
        if path is None:
            photos.ready(offer)
            abort(404)
        response = Response(path.read_bytes(), mimetype="image/jpeg")         # a small picture drawn anew; no ETag or Last-Modified
        response.headers["Cache-Control"] = "private, max-age=86400"           # (Werkzeug's ETag of a file hashes its path: the goods id)
        return response
