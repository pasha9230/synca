"""«Диски» of the client's panel (/shop/wheels; b2b_wheels, the owner 2026-12-17): the discs of the client with its price, the filters by
the diameter, the width, the PCD, the offset, the centre bore and the brand, «В корзину» into the same cart as the tyres. Forms and links
only, no script (the strict CSP of /shop). The tab off («Категории товаров → Диски × Панель клиента»): 404, the page does not exist."""
from __future__ import annotations

import hmac
import re
from urllib.parse import urlencode

from flask import Response, abort, flash, redirect, request

from .. import b2b_wheels, shop_cart, shop_stock
from . import client_catalog as cc
from .common import current_user, get_conn, now, safe_path
from .routes_img import KINDS, cache_dir
from .routes_shop import _page, _wheels

TOKEN = re.compile(r"^[0-9a-f]{32}$")


def _photo_file(app, item):
    """The disc's picture as the Avito feed keeps it (our cache of the main account), or None: never fetched from here."""
    folder = cache_dir(app)
    gid = item.offer.disc.goods_id
    if not re.fullmatch(r"[0-9]{1,40}", gid or ""):
        return None
    for kind in KINDS:
        path = folder / ("w-%s.%s" % (gid, kind))
        if path.is_file():
            return path
    return None


def _by_token(app, items, token: str):
    if not TOKEN.match(str(token or "")):
        return None
    for item in items:
        if hmac.compare_digest(cc.photo_token(app.secret_key, item.offer.goods_id), token):
            return item
    return None


def register(app) -> None:
    @app.route("/shop/wheels")
    def shop_wheels_page():
        conn, login = get_conn(), current_user()["login"]
        if not b2b_wheels.on(conn):
            abort(404)
        items = _wheels(app, conn, login)
        sr = shop_stock.rules(conn)
        have = shop_cart.cart(conn, login)
        pairs = []
        for item in items:
            key = cc.photo_token(app.secret_key, item.offer.goods_id)
            photo = "/shop/wheels/photo/%s" % key if _photo_file(app, item) else None
            pairs.append((item, dict(b2b_wheels.row(item, photo, rules=sr), key=key, in_cart=have.get(item.offer.goods_id, 0))))
        f = b2b_wheels.chosen(request.args)
        found = b2b_wheels.apply(pairs, f)
        pages = max(1, -(-len(found) // b2b_wheels.PAGE))
        try:
            page = min(max(1, int(request.args.get("p", "1"))), pages)
        except ValueError:
            page = 1
        here = [(k, v) for k, v in f.items() if v and not (k == "o" and v == "price")]
        pager = {n: "/shop/wheels?" + urlencode(here + [("p", n)]) for n in range(1, pages + 1)} if pages > 1 else {}
        return _page("shop_wheels.html", conn, login, rows=[r for _i, r in found[(page - 1) * b2b_wheels.PAGE: page * b2b_wheels.PAGE]],
                     total=len(found), empty=not items, f=f, options=b2b_wheels.options([r for _i, r in pairs]), filters=b2b_wheels.FILTERS,
                     page=page, pages=pages, pager=pager, active=bool(here), wheels_tab=True, program=any(i.rec for i in items))

    @app.route("/shop/wheels/cart/add", methods=["POST"])
    def shop_wheels_cart_add():
        conn, login = get_conn(), current_user()["login"]
        from .. import b2b_methods
        if not b2b_methods.may_order(conn, login):          # «Заказывает у нас» off: «Свяжитесь с менеджером» (routes_shop)
            return redirect("/shop/cart")
        back = safe_path(request.form.get("next", "")) if str(request.form.get("next", "")).startswith("/shop/wheels") else ""
        item = _by_token(app, _wheels(app, conn, login), request.form.get("key", ""))
        if item is None:
            flash("Этого диска уже нет в наличии.", "error")
            return redirect(back or "/shop/wheels")
        try:
            qty = shop_cart.put(conn, login, item, request.form.get("qty", "1"), now().isoformat(timespec="seconds"), add=True)
            flash("В корзине: %d шт. %s." % (qty, b2b_wheels.name(item)), "ok")
        except shop_cart.CartError as err:
            flash(str(err), "error")
        return redirect(back or "/shop/wheels")

    @app.route("/shop/wheels/photo/<token>")
    def shop_wheels_photo(token):
        conn = get_conn()
        item = _by_token(app, _wheels(app, conn, current_user()["login"]), token)        # only a disc of the client's own set
        path = _photo_file(app, item) if item is not None else None
        if path is None:
            abort(404)
        response = Response(path.read_bytes(), mimetype=KINDS.get(path.suffix.lstrip("."), "image/jpeg"))   # no ETag: no id in it
        response.headers["Cache-Control"] = "private, max-age=86400"
        return response
