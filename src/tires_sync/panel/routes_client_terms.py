"""The conditions of the clients in «Пользователи» (the owner, plan client-role §8 builds 3-4; since 2026-10-31 a client's own % of a brand,
kept as a shift from ours: client_terms): the list of the clients, a client's brands; the owner's preview of a client's catalog.
Section «users»: changing is the owner's (EDIT), the partner looks. The conditions are written by client_terms; how they act is client_catalog's (not changed here)."""
from __future__ import annotations

from flask import abort, flash, make_response, redirect, render_template, request

from .. import client_brands as cb, client_terms as ct, store, users
from ..catalog import resolve_brand
from . import client_catalog as cc, routes_shop
from .common import SUMS_PAGES, author, get_conn, now_iso
from .data import load_reference

# a client's own % sits on ours: with the client's price it gives the purchase back (2026-12-27) — the tab «Условия» (list and card, its
# «Бренды клиента» and both saves) is closed to who may not see the purchase, its links too (routes_b2b_clients: the tabs)
SUMS_PAGES.update({name: "purchase" for name in ("users_clients_page", "users_client_page", "users_client_save", "client_brands_save")})


def brand_choices(app, conn, *known) -> list:
    """[(bare key, label)] of the brands of today's loads of both warehouses and of the conditions already written (never lost from the
    form), by the label."""
    ref, brand_map = load_reference(app.config["REFERENCE_PATH"]), store.load_brand_map(conn)
    labels = {}
    for offer in routes_shop._offers(app, conn).offers.values():
        key = cc.bare_brand(offer.brand_key)
        if key and key not in labels:
            labels[key] = resolve_brand(offer.brand_key, ref, brand_map) or (offer.brand_raw or "").strip() or key.upper()
    for keys in known:
        for key in keys:
            labels.setdefault(key, key.upper())
    return sorted(labels.items(), key=lambda kv: (kv[1].casefold(), kv[0]))


def _fmt(value) -> str:
    return "" if value is None else "%g" % value


def rows_of(choices, ours: dict, data: dict, typed=None, prefix: str = "") -> list:
    """The brands of a form (client_terms): per diameter the field (its mode and what it shows), our % now beside it and the client's %
    by every one of ours. `typed`: a refused form comes back with what was typed (the fields only)."""
    sent = {}
    if typed:
        for i, key in enumerate(typed.getlist(prefix + "bk")[:ct.MAX_BRANDS]):
            sent[key] = {d: (typed.get("%s%s_%d" % (prefix, d[0], i), "")[:12], typed.get("%sm%s_%d" % (prefix, d[0], i), ""))
                         for d, _label in ct.DIAMETERS}
    out = []
    for key, label in choices:
        mine, row = ours.get(key, []), data.get(key, ct.EMPTY)
        cells = {}
        for diameter, _dlabel in ct.DIAMETERS:
            mode, our = ct.mode_of(mine, diameter)
            absolute = row[1] if diameter == "small" else row[3]
            cells[diameter] = {
                "mode": mode, "mark": ct.mark(row, diameter, mine),
                # a refused form gives back what was typed — but a field drawn another way (our % changed since) shows what is saved
                "value": sent[key][diameter][0] if key in sent and sent[key][diameter][1] in ("", ct.mark(row, diameter, mine))
                else ct.field_value(row, diameter, mine),
                "absolute": absolute and mode != "abs",                      # kept absolute: we had no % then, we have one now
                "totals": [{"label": o["label"], "our": o[diameter], "client": ct.client_pct(row, diameter, o[diameter])} for o in mine],
                "own": ct.client_pct(row, diameter, None)}
        out.append({"key": key, "label": label, "ours": mine, "cells": cells, "set": key in data})
    return out


def parse_form(form, prefix: str = "") -> dict:
    """{bare key: Row} of a sent form, read against our % now (client_terms.parse_rows)."""
    return ct.parse_rows(form, prefix, ct.active_ours(get_conn()))


def _client_or_404(conn, login: str) -> str:
    login = users.normalize(login)
    if not users.exists(conn, login) or users.get_role(conn, login)["role"] != "client":
        abort(404)
    return login


def register(app) -> None:
    """Since 2026-12-07 the conditions are «B2B → Условия» (every client's at a glance) and the tab «Условия» of a client's card
    (routes_b2b_clients); the old addresses lead there."""
    @app.route("/b2b/terms")
    def users_clients_page():
        from .. import b2b_clients
        from .routes_b2b_clients import section_values
        conn = get_conn()
        clients = b2b_clients.list_clients(conn)
        for c in clients:
            c.update(terms=ct.rows(conn, c["login"]), wh=ct.warehouses_text(ct.warehouses(conn, c["login"])))
        return render_template("users_clients.html", clients=clients, describe=ct.describe, **section_values(conn, "terms"))

    def client_page(conn, login, status=200, typed=None, wanted=None, terms=None, checking=False):
        """The tab «Условия»: one table brand × show × conditions (the owner 2026-12-20). `typed`: the form as it was sent; `checking`: with
        «было → станет» of `wanted` (the choices) and `terms` (the conditions), and «Сохранить» that sends the same form."""
        from .routes_b2b_clients import card_values
        own, ours = ct.rows(conn, login), ct.active_ours(conn)
        choices = brand_choices(app, conn, own, cb.flags(conn, login))
        rows = rows_of(choices, ours, own, typed)
        brands = cb.rows(conn, login, choices, wanted, terms)
        from .routes_users import _typed_wh
        have_wh = ct.warehouses(conn, login)
        wh = _typed_wh(typed, "", have_wh)
        changed = [b for b in brands if b["changed"]] if checking else []
        wh_changed = checking and tuple(wh) != tuple(have_wh)
        resend = [("wh_sent", "1")] + [("wh", n) for n in wh] if wh_changed else []
        # «Сохранить» sends only what «было → станет» lists: what another administrator saved meanwhile is not written over
        touched = {b["key"] for b in changed if b["terms"] != b["new_terms"]}
        for i, key in enumerate(typed.getlist("bk") if typed and touched else ()):
            if cc.bare_brand(key) in touched:
                n = sum(1 for name, _v in resend if name == "bk")
                resend.append(("bk", key))
                resend += [("%s_%d" % (f, n), typed.get("%s_%d" % (f, i), "")) for f in ("ms", "ml", "s", "l") if "%s_%d" % (f, i) in typed]
        return render_template("users_client.html", rows=rows, typed=typed, wh=wh, brands=brands, brand_shows={b["key"]: b for b in brands},
                               brand_states=cb.STATES, checking=checking, brand_changes=changed,
                               wh_change=(ct.warehouses_text(have_wh), ct.warehouses_text(wh)) if wh_changed else None,
                               resend=resend + [(cb.FIELD + b["key"], b["new"]) for b in changed if b["new"] != b["flag"]],
                               **card_values(conn, login, "terms")), status

    @app.route("/b2b/c/<login>/brands", methods=["POST"])
    def client_brands_save(login):
        """«Бренды клиента» (client_brands, the owner 2026-12-17): «Проверить» shows «было → станет», «Сохранить» writes. This client only."""
        conn = get_conn()
        login = _client_or_404(conn, login)
        try:
            wanted = cb.parse(request.form)
        except cb.BrandError as err:
            flash(str(err), "error")
            return client_page(conn, login, 400)
        if request.form.get("step") != "save":
            return client_page(conn, login, wanted=wanted, checking=True)
        try:
            changes = cb.save(conn, login, wanted, now_iso(), author())
        except cb.BrandError as err:
            flash(str(err), "error")
            return client_page(conn, login, 400)
        flash("Бренды клиента сохранены: изменено %d. Другие клиенты и каналы не менялись." % len(changes) if changes else "Изменений нет.",
              "ok" if changes else "info")
        return redirect("/b2b/c/%s/terms#brands" % login)

    @app.route("/b2b/c/<login>/terms")
    def users_client_page(login):
        conn = get_conn()
        return client_page(conn, _client_or_404(conn, login))

    @app.route("/b2b/c/<login>/terms", methods=["POST"])
    def users_client_save(login):
        conn = get_conn()
        login = _client_or_404(conn, login)
        wanted = None
        try:
            wanted = cb.parse(request.form)                    # the choices «Показывать» of the same table (none sent: none changed)
            data = parse_form(request.form)
            shown = ct.parse_warehouses(request.form)          # all read first, written in one transaction: a refusal changes nothing
            keys = {cc.bare_brand(k) for k in request.form.getlist("bk")}
            data = dict({k: ct.EMPTY for k in keys if k}, **data)                               # an emptied brand: as ours
            if request.form.get("step") == "check":            # «Проверить (было → станет)»: nothing is written
                ct.check_rows({k: v for k, v in data.items() if v != ct.EMPTY}, ct.active_ours(conn))
                return client_page(conn, login, typed=request.form, wanted=wanted, terms=data, checking=True)
            if shown is not None:
                ct.set_warehouses(conn, login, shown, now_iso(), author(), commit=False)
            ct.save_rows(conn, login, data, now_iso(), author(), commit=False)
            cb.save(conn, login, wanted, now_iso(), author())
            conn.commit()
        except (ct.TermsError, cb.BrandError) as err:
            conn.rollback()
            field = getattr(err, "field", "")
            flash(str(err), "field:" + field if field else "error")
            return client_page(conn, login, 400, request.form, wanted)
        flash("Условия клиента %s сохранены." % login, "ok")
        return redirect("/b2b/c/%s/terms" % login)

    @app.route("/b2b/c/<login>/preview")
    def users_client_preview(login):
        """«Каталог глазами клиента»: the very rows of the client's /shop (client_catalog with the client's conditions), without photos."""
        conn = get_conn()
        login = _client_or_404(conn, login)
        page = routes_shop.catalog(app, conn, login, "/b2b/c/%s/preview" % login, photos=False, new=routes_shop.ui_new())
        response = make_response(render_template("users_client_preview.html", login=login, info=users.get_role(conn, login), **page))
        response.headers["Cache-Control"] = "private, no-store"
        return response

    # the old addresses (bookmarks, links in messages): the same page at its new place; a POST keeps its body (307)
    @app.route("/client-terms")
    def client_terms_old_list():
        return redirect("/b2b/terms", 301)

    @app.route("/client-terms/c/<login>", methods=["GET", "POST"])
    def client_terms_old_card(login):
        return redirect("/b2b/c/%s/terms" % users.normalize(login), 307 if request.method == "POST" else 301)

    @app.route("/client-terms/c/<login>/preview")
    def client_terms_old_preview(login):
        query = request.query_string.decode("utf-8", "replace")
        return redirect("/b2b/c/%s/preview" % users.normalize(login) + ("?" + query if query else ""), 301)
