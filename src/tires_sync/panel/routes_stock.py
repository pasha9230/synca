"""«Товар и фид → Остатки по местам» (stock_places, the owner 2026-12-02): where every tyre lies — the supplier, ОТХ of a point, on the way,
at a point for an order and, with «Модуль: Свой склад» on, the own warehouse. Only reads, but for the moves of the own warehouse (owner:
«Товар и фид» to change). «Настройки → Модули» holds the switch (the owner: «Настройка» to change). «Где лежит» of the cards: stock_where."""
from __future__ import annotations

from urllib.parse import urlencode

from flask import abort, flash, redirect, render_template, request

from .. import order_points, stock_export, stock_places as sp
from . import export_view
from .common import author, can, can_post, current_user, get_conn, login_required, now_iso

PAGE = 200


def _int(name):
    value = str(request.args.get(name, "")).strip()
    return int(value) if value.isdigit() else None


def stock_where(goods_ids, order_id=None):
    """«Где лежит» of a card: {goods_id: rows} or None for those without «Товар и фид» (a point never)."""
    if not can("catalog") or current_user()["role"] == "point":
        return None
    found = sp.where(get_conn(), [g for g in goods_ids or () if g])
    for places in found.values():
        for r in places:
            r["this"] = order_id is not None and r["order_id"] == order_id
    return found


def register(app) -> None:
    app.jinja_env.globals["stock_where"] = stock_where
    app.jinja_env.globals["stock_own_on"] = lambda: sp.own_on(get_conn())

    def _found(conn):
        own = sp.own_on(conn)
        kinds = {k: v for k, v in sp.KINDS.items() if k != "own" or own}
        kind = request.args.get("kind", "")
        f = sp.Filters(kind=kind if kind in kinds else "", point=_int("point"), brand=str(request.args.get("brand", ""))[:40],
                       size=str(request.args.get("size", ""))[:20], season=request.args.get("season", "") if request.args.get("season") in sp.SEASONS else "",
                       query=str(request.args.get("q", ""))[:80])
        found = sp.narrow(sp.rows(conn, kinds=[f.kind] if f.kind else None), f)
        return own, kinds, f, found

    @app.route("/stock/export")
    @login_required
    def stock_export_file():
        """«Выгрузить» (export_any, the owner 2026-12-10): every row of the filters, all the pages."""
        conn = get_conn()
        found = _found(conn)[3]
        try:
            return export_view.send(stock_export.SPEC, lambda fields: stock_export.rows(found))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect("/stock")

    @app.route("/stock")
    @login_required
    def stock_page():
        conn = get_conn()
        own, kinds, f, found = _found(conn)
        page = max(_int("page") or 1, 1)
        shown = found[(page - 1) * PAGE:page * PAGE]
        keep = [(k, v) for k, v in (("kind", f.kind), ("point", f.point or ""), ("brand", f.brand), ("size", f.size), ("season", f.season),
                                     ("q", f.query)) if v]
        link = lambda p: "/stock?" + urlencode(keep + [("page", p)])                   # noqa: E731
        return render_template("stock.html", xport=export_view.window(stock_export.SPEC, "/stock/export", [(k, v) for k, v in keep]), rows=shown, total=len(found), totals=sp.totals(found), f=f, kinds=kinds, seasons=sp.SEASONS,
                               points=order_points.list_points(conn), page=page, pages=max((len(found) + PAGE - 1) // PAGE, 1), link=link,
                               own=own, places=sp.list_places(conn) if own else [], moves=sp.moves(conn, 30) if own else [],
                               move_kinds=sp.MOVE_KINDS, can_move=own and can_post("stock_own_move"))

    def _back():
        return redirect("/stock?kind=own#own")

    @app.route("/stock/own/place", methods=["POST"])
    @login_required
    def stock_own_place():
        conn = get_conn()
        if not sp.own_on(conn):
            abort(404)
        try:
            sp.add_place(conn, request.form.get("name"), now_iso(), author())
            flash("Склад добавлен.", "ok")
        except sp.StockError as err:
            flash(str(err), "error")
        return _back()

    @app.route("/stock/own/move", methods=["POST"])
    @login_required
    def stock_own_move():
        conn = get_conn()
        if not sp.own_on(conn):
            abort(404)
        form = request.form
        try:
            delta = sp.move(conn, form.get("kind", ""), form.get("place"), form.get("goods"), form.get("qty"), now_iso(), author(),
                            to_place_id=form.get("to_place"), note=form.get("note", ""))
            flash("%s: %+d шт." % (sp.MOVE_KINDS[form.get("kind")], delta), "ok")
        except sp.StockError as err:
            flash(str(err), "error")
        return _back()

    @app.route("/settings/modules", methods=["GET", "POST"])
    @login_required
    def settings_modules_page():
        conn = get_conn()
        if request.method == "POST":
            if not can("setup", "edit"):
                abort(403)
            if sp.set_own_on(conn, request.form.get("own") == "1", now_iso(), author()):
                flash("«Свой склад» %s." % ("включён" if sp.own_on(conn) else "выключен"), "ok")
            return redirect("/settings/modules?tab=stock")
        from . import modules_hub
        rows = modules_hub.items(conn)
        return render_template("settings_modules.html", own=sp.own_on(conn), can_edit=can("setup", "edit"), tabs=modules_hub.tabs(rows),
                               active=modules_hub.tab_slug(request.args.get("tab")), total=len(rows))

    @app.route("/settings/modules/switch", methods=["POST"])
    @login_required
    def settings_modules_switch():
        """A switch of «Модули» (modules_hub): the same setting as on its own page, by its own function; the right of its own form."""
        from . import modules_hub
        from .routes_orders import local_iso
        conn = get_conn()
        key = str(request.form.get("key") or "")
        row = modules_hub.find(modules_hub.items(conn), key)
        if row is None:
            abort(404)
        if not row["may"] or row["kind"] != "switch":
            abort(403)
        on = request.form.get("on") == "1"
        try:
            text = modules_hub.switch(conn, key, on, now_iso(), local_iso(), author())
            conn.commit()
            flash(text, "ok")
        except modules_hub.HubError as err:
            conn.rollback()
            flash(str(err), "error")
        anchor = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "-_") else "-" for ch in key)
        return redirect("/settings/modules?tab=%s#m-%s" % (row["tab"], anchor))      # back to the tab of the switch
