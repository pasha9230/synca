"""«Изменения цен → Массовая правка цен» и «Выгрузка» (price_tools, the owner 2026-12-10). Who: as «Распродажа» — the right «money»;
a change of the prices needs «менять» of the catalog too (common.NEEDS / SECTION_OF)."""
from __future__ import annotations

import re

from flask import Response, abort, flash, redirect, render_template, request

from .. import connections, price_tools, staging
from ..config import settings_from_dict
from . import export_view
from .common import author, can_post, get_conn, has_right, sees, login_required, now, now_iso
from .routes_main import context

BULK, EXPORT = "/prices/bulk", "/prices/export"
SHOWN = 200


def _filters(args) -> dict:
    d = str(args.get("d") or "").strip()
    season = args.get("s") if args.get("s") in price_tools.SEASONS else ""
    return {"q": str(args.get("q") or "")[:60], "brand": str(args.get("brand") or "")[:40], "season": season,
            "diameter": int(d) if d.isdigit() and len(d) <= 2 else None}


def _today() -> str:
    from datetime import timedelta
    return (now() + timedelta(hours=3)).date().isoformat()


def _until(value) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) or value < _today():
        raise ValueError("«До даты»: дата не раньше сегодняшней.")
    return value


def register(app) -> None:
    def _page(**kw):
        conn, settings, parsed, _ref = context(app)
        f = _filters(request.args)
        found = price_tools.filtered(parsed.offers, f["q"], f["brand"], f["season"], f["diameter"]) if any(f.values()) else []
        return render_template("prices_bulk.html", tab="bulk", f=f, found=found[:SHOWN], total=len(found), limit=1000,
                               all_ids=[o.goods_id for o in found[:1000]],             # every position of the filter goes to the press
                               accounts=connections.list_feed_accounts(conn), back=request.full_path.rstrip("?"),
                               **dict(dict(lines=None, bad=[], text="", until_day="", until_stock=False), **kw))

    @app.route(BULK)
    @login_required
    def prices_bulk_page():
        if not sees("purchase"):
            abort(403)
        return _page()

    def _build(form, text):
        conn, _settings, parsed, _ref = context(app)
        rows, bad = price_tools.parse_prices(text)
        if not rows:
            raise ValueError("Не нашёл ни одной строки «код — цена».")
        if staging.summary(conn)["stale"]:
            raise ValueError("Рабочий черновик устарел: отмените его и повторите.")
        general = settings_from_dict(staging.effective_raw(conn), enforce_pct_limit=False)
        return conn, price_tools.preview(conn, general, price_tools.match_codes(rows, parsed.offers), parsed.offers), bad

    def _text(form):
        upload = request.files.get("file")
        if upload is not None and upload.filename:
            from .. import supplier_sale
            data = upload.read(supplier_sale.FILE_MAX + 1)
            if len(data) > supplier_sale.FILE_MAX:
                raise ValueError("Файл больше 5 МБ.")
            return supplier_sale.file_text(data, upload.filename)
        return form.get("text", "")

    @app.route(BULK + "/preview", methods=["POST"])
    @login_required
    def prices_bulk_preview():
        form = request.form
        try:
            until_day, until_stock = _until(form.get("until_day")), form.get("until_stock") == "1"
            text = _text(form)
            _conn, lines, bad = _build(form, text)
        except ValueError as err:
            flash(str(err))
            return redirect(BULK)
        return _page(lines=lines, bad=bad, text=text, until_day=until_day, until_stock=until_stock,
                     plan=price_tools.fingerprint(lines, until_day, until_stock), can_apply=can_post("prices_bulk_apply"))

    @app.route(BULK + "/apply", methods=["POST"])
    @login_required
    def prices_bulk_apply():
        form = request.form
        try:
            until_day, until_stock = _until(form.get("until_day")), form.get("until_stock") == "1"
            conn, lines, _bad = _build(form, form.get("text", ""))
            if price_tools.fingerprint(lines, until_day, until_stock) != form.get("plan", ""):
                raise ValueError("Цены изменились после просмотра «было → станет»: посмотрите ещё раз.")
            below = max([x["below"] for x in lines] or [0])
            if below and form.get("below_ok") != "1":
                raise ValueError("Цена ниже закупки на %s ₽ — уверены? Отметьте «Да, ниже закупки»." % "{:,}".format(below).replace(",", " "))
            price_tools.apply(conn, lines, until_day, until_stock, now_iso(), author())
        except ValueError as err:
            flash(str(err))
            return redirect(BULK)
        flash("Цены применены: позиций %d. Уйдут на Авито со следующим циклом." % len({x["goods"] for x in lines if x["goods"]}), "ok")
        return redirect(BULK)

    @app.route(EXPORT)
    @login_required
    def prices_export_page():
        if not sees("purchase"):
            abort(403)
        conn, settings, parsed, _ref = context(app)
        cols = price_tools.columns(conn, settings)
        spec = price_tools.export_spec(cols)
        f = _filters(request.args)
        args = request.args
        if args.get("fmt") in ("xlsx", "csv") and not args.get("xf"):    # an address of before (?fmt=…&c=…): the same file, in the fields' order
            from werkzeug.datastructures import MultiDict
            asked = set(args.getlist("c") or price_tools.DEFAULT)              # an old address without fields: DEFAULT, as before
            order = [k for k, _l, _f in cols if k in asked]
            args = MultiDict([(k, v) for k, v in args.items(multi=True) if k not in ("c", "fmt")] + [("xf", args["fmt"])] + [("xc", k) for k in order])
        if not args.get("xf"):
            # the filters are the page's own inputs of the window's form (form="xport-prices"): nothing carried twice
            return render_template("prices_export.html", tab="export", f=f, xport=export_view.window(spec, EXPORT, []))
        offers = price_tools.filtered(parsed.offers, f["q"], f["brand"], f["season"], f["diameter"])
        try:
            return export_view.send(spec, lambda fields: price_tools.export_rows(cols, offers, [x.key for x in fields]), "prices", dated=False, args=args)
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect(EXPORT)
