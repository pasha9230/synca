"""«Управление ценами», «Поделиться», «Мои подборки», «Заявки покупателей» of a B2B client and the buyer's page of a link (the owner
2026-12-08; client_prices.py, client_share.py). The client's pages are of its frame (/shop/…, the CSP of /shop); the buyer's page /p/<token>
is public: no login, no cookie, no index, a limit of requests per address, our logo and the client's name, never our prices."""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timedelta
from urllib.parse import quote

from flask import Response, abort, current_app, flash, g, make_response, redirect, render_template, request

from .. import brand_info, client_prices, client_share, origin, shop_cart, shop_stock, store, users
from . import client_catalog as cc
from .common import current_user, get_conn, now
from .routes_orders import local_iso

QTY_DEFAULT = 4
PAGES_A_MINUTE = 60          # the page and its form, per address
PHOTOS_A_MINUTE = 900        # the photos of a page, a limit of their own: 30 positions opened by several people behind one address
MISSES_A_MINUTE = 60         # tokens that name no live link, of the page, the form and the photos together: a guess is never cheaper by a photo
_hits: dict = {}


def allow(kind: str, key: str, limit: int, window: float, clock=time.monotonic) -> bool:
    """A small limit of requests per address (one process): `limit` in `window` seconds."""
    at = clock()
    q = _hits.setdefault((kind, key), deque())
    while q and at - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(at)
    if len(_hits) > 5000:                                     # old addresses never pile up
        for k in [k for k, v in _hits.items() if not v or at - v[-1] > 3600][:2500]:
            _hits.pop(k, None)
    return True


def _full(kind: str, key: str, limit: int, window: float, clock=time.monotonic) -> bool:
    """Is the limit used up already; counts nothing."""
    at = clock()
    return sum(1 for hit in _hits.get((kind, key), ()) if at - hit <= window) >= limit


def _base(conn) -> str:
    return (store.get_state(conn, "public_base") or request.host_url).rstrip("/")


def _link(conn, token: str) -> str:
    return "%s/p/%s" % (_base(conn), token)


def _data(row: dict) -> dict:
    return {k: row.get(k) for k in client_share.DATA_FIELDS}


def register(app) -> None:
    from . import routes_shop as rs

    def _items_of_keys(conn, login: str, keys):
        """The positions the client may see of its opaque keys (the ones of «В корзину»), in their order, without repeats."""
        view = rs._offers(app, conn)
        out, seen = [], set()
        for key in keys:
            gid = rs._goods_of(view, key) if rs.TOKEN.match(key or "") else None
            if gid is None or gid in seen:
                continue
            found = rs._visible(app, conn, [view.offers[gid]], login)
            if found:
                seen.add(gid)
                out.append((key, found[0]))
        return out

    def _lines(conn, login: str, f):
        """The lines of the form «Поделиться»: each tyre with its quantity, the client's final price (by default «Ваша цена»), the price
        of its purchase, the difference per tyre and the sums."""
        pricer = client_prices.Pricer(conn, login)
        lines, errors = [], {}
        for key, item in _items_of_keys(conn, login, f.getlist("k")[:client_share.MAX_ITEMS + 5]):
            row = cc.row(item, None)
            qty_text = str(f.get("qty_" + key, "") or QTY_DEFAULT).strip()
            qty = int(qty_text) if qty_text.isdigit() and 1 <= int(qty_text) <= shop_cart.MAX_QTY else QTY_DEFAULT
            price_text = f.get("price_" + key, "")
            try:
                price = client_prices.clean_price(price_text, "price_" + key) if str(price_text).strip() else pricer.mine(item)
            except client_prices.PriceError as err:
                errors[key], price = str(err), pricer.mine(item)
            lines.append({"key": key, "goods_id": item.offer.goods_id, "row": row, "qty": qty, "price": price, "buy": item.price,
                          "diff": price - item.price, "sum": price * qty, "gain": (price - item.price) * qty, "retail": pricer.retail(item),
                          "data": _data(row)})
        return lines, errors

    @app.route("/shop/share/new", methods=["POST"])
    def shop_share_new():
        """The form of a new set: from the ticks of the catalog (or one tyre of its card), or the same form recounted."""
        conn, login = get_conn(), current_user()["login"]
        lines, errors = _lines(conn, login, request.form)
        if not lines:
            flash("Отметьте шины в каталоге, потом «Поделиться».", "error")
            return redirect(rs._back_to_catalog() or "/shop")
        g.shop_script = True                                    # shop-share.js recounts the sums (the page works without it)
        return rs._page("shop_share_new.html", conn, login, lines=lines, errors=errors, title=request.form.get("title", ""),
                        show_price=request.form.get("show_price", "1") == "1" if "title" in request.form else True,
                        total=sum(l["sum"] for l in lines), gain=sum(l["gain"] for l in lines), limit=client_share.MAX_ITEMS)

    @app.route("/shop/share", methods=["POST"])
    def shop_share_create():
        conn, login = get_conn(), current_user()["login"]
        lines, errors = _lines(conn, login, request.form)
        show_price = request.form.get("show_price") == "1"
        try:
            if errors:
                raise client_share.ShareError(next(iter(errors.values())))
            sid = client_share.create(conn, app.secret_key, login, request.form.get("title", ""), show_price, lines, now())
        except client_share.ShareError as err:
            if not lines:
                flash(str(err), "error")
                return redirect("/shop")
            g.shop_script = True
            return rs._page("shop_share_new.html", conn, login, lines=lines, errors=errors, title=request.form.get("title", ""),
                            show_price=show_price, total=sum(l["sum"] for l in lines), gain=sum(l["gain"] for l in lines),
                            limit=client_share.MAX_ITEMS, error=str(err), error_field=err.field), 400
        store.write_audit(conn, local_iso(), login, "client_share_created", {"login": login, "id": sid, "items": len(lines), "price": show_price})
        conn.commit()
        flash("Подборка готова: ссылка действует %d дня." % client_share.TTL_DAYS, "ok")
        return redirect("/shop/shares#share-%d" % sid)

    @app.route("/shop/shares")
    def shop_shares_page():
        conn, login = get_conn(), current_user()["login"]
        shares = client_share.mine(conn, app.secret_key, login, now())
        for s in shares:
            if s["token"]:
                url = _link(conn, s["token"])
                s.update(url=url, wa="https://wa.me/?text=" + quote("%s %s" % (s["title"], url)),
                         tg="https://t.me/share/url?url=%s&text=%s" % (quote(url, safe=""), quote(s["title"])))
        g.shop_script = True                                    # «Копировать» (shop-share.js); without it the link is selectable
        return rs._page("shop_shares.html", conn, login, shares=shares, phone_shown=client_share.phone_shown(conn, login),
                        phone=shop_cart.profile(conn, login)["phone"], ttl=client_share.TTL_DAYS)

    @app.route("/shop/shares/<int:share_id>/off", methods=["POST"])
    def shop_share_revoke(share_id):
        conn, login = get_conn(), current_user()["login"]
        if client_share.revoke(conn, login, share_id, now()):
            flash("Ссылка отключена: покупатель увидит «Срок ссылки истёк».", "ok")
        return redirect("/shop/shares")

    @app.route("/shop/shares/phone", methods=["POST"])
    def shop_share_phone():
        conn, login = get_conn(), current_user()["login"]
        show = request.form.get("show") == "1"
        client_share.set_phone_shown(conn, login, show, local_iso())
        flash("Телефон %s покупателям на странице подборки." % ("показывается" if show else "не показывается"), "ok")
        return redirect("/shop/shares")

    # ---- «Управление ценами» ----------------------------------------------------------------------------------------------------
    def _hand(conn, login: str) -> list:
        """The hand prices for the page: by our opaque key (the one of «В корзину»), never the goods id."""
        return [{"key": cc.photo_token(app.secret_key, gid), "label": h["label"], "price": h["price"]}
                for gid, h in client_prices.hand_prices(conn, login).items()]

    def _hand_gid(conn, login: str, key: str):
        return next((gid for gid in client_prices.hand_prices(conn, login) if cc.photo_token(app.secret_key, gid) == key), None) if key else None

    @app.route("/shop/prices")
    def shop_prices_page():
        conn, login = get_conn(), current_user()["login"]
        items = rs._visible(app, conn, rs._offers(app, conn).offers.values(), login)
        brands = sorted({(i.brand, i.brand_label) for i in items}, key=lambda b: b[1].lower())
        return rs._page("shop_prices.html", conn, login, rules=client_prices.rules(conn, login), hand=_hand(conn, login),
                        rec_pct=client_prices.rec_pct(conn), brands=brands, seasons=client_prices.SEASONS, form={}, error=None)

    @app.route("/shop/prices", methods=["POST"])
    def shop_prices_save():
        conn, login = get_conn(), current_user()["login"]
        f = request.form
        try:
            what = f.get("what", "")
            if what == "rule":
                changed = client_prices.save_rule(conn, login, f, local_iso())
                flash("Правило сохранено: рекомендованная цена в каталоге пересчитана." if changed else "Изменений нет.", "ok" if changed else "info")
            elif what == "drop":
                client_prices.drop_rule(conn, login, f.get("id"))
                flash("Правило убрано.", "ok")
            elif what == "hand":
                found = _items_of_keys(conn, login, [f.get("key", "")])
                if found:
                    item = found[0][1]
                    got = client_prices.save_hand(conn, login, item.offer.goods_id, f.get("price", ""), shop_cart._client_name(item), local_iso())
                    flash("Рекомендованная цена шины: %s ₽." % format(got, ",").replace(",", " ") if got else "Ручная цена убрана.", "ok")
                elif _hand_gid(conn, login, f.get("key", "")):           # «Убрать» of the list: a tyre no longer sold, the client's own row
                    client_prices.save_hand(conn, login, _hand_gid(conn, login, f.get("key", "")), "", "", local_iso())
                    flash("Ручная цена убрана.", "ok")
                else:
                    flash("Этой шины уже нет в наличии.", "error")
                back = rs.safe_path(f.get("next", "")) if f.get("next") else ""
                return redirect(back or "/shop/prices#hand")
            else:
                abort(400)
        except client_prices.PriceError as err:
            items = rs._visible(app, conn, rs._offers(app, conn).offers.values(), login)
            brands = sorted({(i.brand, i.brand_label) for i in items}, key=lambda b: b[1].lower())
            return rs._page("shop_prices.html", conn, login, rules=client_prices.rules(conn, login), hand=_hand(conn, login),
                            rec_pct=client_prices.rec_pct(conn), brands=brands, seasons=client_prices.SEASONS, form=f, error=str(err),
                            error_field=err.field), 400
        return redirect("/shop/prices")

    # ---- «Заявки покупателей» --------------------------------------------------------------------------------------------------
    @app.route("/shop/requests")
    def shop_requests_page():
        conn, login = get_conn(), current_user()["login"]
        return rs._page("shop_requests.html", conn, login, requests=client_share.requests(conn, login), statuses=client_share.STATUSES)

    @app.route("/shop/requests/<int:request_id>", methods=["POST"])
    def shop_request_status(request_id):
        conn, login = get_conn(), current_user()["login"]
        try:
            if client_share.set_status(conn, login, request_id, request.form.get("status", ""), now()):
                flash("Статус заявки изменён.", "ok")
        except client_share.ShareError as err:
            flash(str(err), "error")
        return redirect("/shop/requests")

    @app.route("/shop/requests/<int:request_id>/order", methods=["POST"])
    def shop_request_order(request_id):
        """«Оформить заказ»: the tyres of the buyer's set go to the client's cart (as many as asked, if there are); the request is «в работе»."""
        conn, login = get_conn(), current_user()["login"]
        from .. import b2b_methods
        if not b2b_methods.may_order(conn, login):          # «Заказывает у нас» off: «Свяжитесь с менеджером» (routes_shop)
            return redirect("/shop/cart")
        req = client_share.request_of(conn, login, request_id)
        if req is None:
            abort(404)
        view = rs._offers(app, conn)
        put, missed = 0, []
        for line in client_share.chosen_lines(conn, req["share_id"], req["items"]):   # the tyres the buyer chose, its quantities
            offer = view.offers.get(line["goods_id"])
            found = rs._visible(app, conn, [offer], login) if offer is not None else []
            if not found:
                missed.append("%s %s" % (line.get("brand") or "", line.get("size") or ""))
                continue
            try:
                shop_cart.put(conn, login, found[0], line["qty"], now().isoformat(timespec="seconds"))
                put += 1
            except shop_cart.CartError as err:
                missed.append("%s %s: %s" % (line.get("brand") or "", line.get("size") or "", err))
        if req["status"] == "new":
            client_share.set_status(conn, login, req["id"], "work", now())
        if missed:
            flash("Не положили: %s." % "; ".join(missed), "error")
        if put:
            flash("Шины подборки в корзине: проверьте и оформите заказ.", "ok")
        return redirect("/shop/cart")

    # ---- the buyer's page (public) ------------------------------------------------------------------------------------------------
    def _buyer(conn, link: dict) -> dict:
        role = users.get_role(conn, link["login"])
        name = (role or {}).get("display_name") or ""
        phone = shop_cart.profile(conn, link["login"])["phone"] if client_share.phone_shown(conn, link["login"]) else ""
        view = rs._offers(app, conn)
        sr = shop_stock.rules(conn)
        rows = []
        for line in client_share.items(conn, link["id"]):
            offer = view.offers.get(line["goods_id"])
            found = rs._visible(app, conn, [offer], link["login"]) if offer is not None else []
            line["gone"] = not found
            line["few"] = shop_stock.share_word(offer.stock, sr) if found else ""
            line["photo"] = "/p/%s/i/%d" % (request.view_args["token"], line["pos"]) if found and rs._photos(app, conn).ready(offer) else None
            if not link["show_price"]:
                line["price"] = None
            line.pop("goods_id", None)
            line.pop("origin", None)                              # the buyer never reads the country (the owner 2026-12-09):
            line["name"] = origin.MADE_IN_CHINA.sub("", line.get("name") or "").strip()   # nor the supplier's mark of it in the name
            line["about"] = brand_info.texts(line.get("brand") or "")
            rows.append(line)
        return {"link": link, "client": name, "phone": phone, "rows": rows, "until": _msk(link["expires_at"])}

    def _limited():
        who = request.remote_addr or "?"
        return _full("p-miss", who, MISSES_A_MINUTE, 60.0) or not allow("p", who, PAGES_A_MINUTE, 60.0)

    def _photo_limited():
        """The photos never eat the limit of the page; an address that guesses tokens is refused here as well, a good token too."""
        who = request.remote_addr or "?"
        return _full("p-miss", who, MISSES_A_MINUTE, 60.0) or not allow("p-photo", who, PHOTOS_A_MINUTE, 60.0)

    def _missed():
        allow("p-miss", request.remote_addr or "?", MISSES_A_MINUTE, 60.0)

    def _gone():
        _missed()
        response = make_response(render_template("share_buyer_gone.html"), 404)
        return response

    @app.route("/p/<token>")
    def buyer_page(token):
        if _limited():
            return Response("Слишком много запросов. Попробуйте через минуту.", 429, mimetype="text/plain")
        conn = get_conn()
        link = client_share.find(conn, token, now())
        if link is None or not link["live"]:
            return _gone()
        client_share.seen(conn, link["id"])
        return render_template("share_buyer.html", **_buyer(conn, link), form={}, error=None, sent=request.args.get("sent") == "1")

    @app.route("/p/<token>/i/<int:pos>")
    def buyer_photo(token, pos):
        if _photo_limited():
            abort(429)
        conn = get_conn()
        link = client_share.find(conn, token, now())
        if link is None or not link["live"]:
            _missed()
            abort(404)
        line = next((l for l in client_share.items(conn, link["id"]) if l["pos"] == pos), None)
        view = rs._offers(app, conn)
        offer = view.offers.get(line["goods_id"]) if line else None
        if offer is None or not rs._visible(app, conn, [offer], link["login"]):
            abort(404)
        path = rs._photos(app, conn).path(offer)
        if path is None:
            abort(404)
        response = Response(path.read_bytes(), mimetype="image/jpeg")
        response.headers["Cache-Control"] = "private, max-age=3600"
        return response

    @app.route("/p/<token>/want", methods=["POST"])
    def buyer_want(token):
        if _limited() or not allow("want", "%s|%s" % (request.remote_addr or "?", token[:64]), 5, 600.0):
            return Response("Слишком много заявок. Попробуйте позже или позвоните продавцу.", 429, mimetype="text/plain")
        conn = get_conn()
        link = client_share.find(conn, token, now())
        if link is None or not link["live"]:
            return _gone()
        if request.form.get("website"):                        # a field people never see: a robot filled it
            return redirect("/p/%s?sent=1" % token)
        try:
            shown = _buyer(conn, link)["rows"]
            client_share.want(conn, link, request.form, now(), allowed={r["pos"] for r in shown if not r["gone"]})
        except client_share.ShareError as err:
            return render_template("share_buyer.html", **_buyer(conn, link), form=request.form, error=str(err), error_field=err.field, sent=False), 400
        return redirect("/p/%s?sent=1" % token)


def _msk(iso: str) -> str:
    try:
        return (datetime.fromisoformat(iso) + timedelta(hours=3)).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return ""
