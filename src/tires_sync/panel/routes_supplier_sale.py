"""«Товар и фид → Распродажа поставщика» (supplier_sale, the owner 2026-12-10): paste the list of MIM → «было → станет» → «Применить».
Who: the owner (the right «money» and «менять» of the catalog: common.NEEDS / SECTION_OF); the partner with «money» looks."""
from __future__ import annotations

import re

from flask import abort, flash, redirect, render_template, request

from .. import km_files, staging, supplier_sale
from ..config import settings_from_dict
from .common import author, can_post, get_conn, has_right, login_required, now, now_iso
from .routes_main import context

PAGE = "/catalog/supplier-sale"


def _choices(form) -> dict:
    out = {}
    for key, value in form.items():
        found = re.fullmatch(r"(goods|mode|price)_(\d+)", key)
        if not found or not value:
            continue
        line = int(found.group(2))
        if found.group(1) == "price":
            text = value.replace(" ", "").replace(" ", "")
            if not re.fullmatch(r"\d{1,7}", text) or not 0 < int(text) <= 1_000_000:
                raise ValueError("Строка %d: цена — целое число рублей от 1 до 1 000 000." % line)
            value = int(text)
        out.setdefault(line, {})[found.group(1)] = value
    return out


def _day(value: str) -> str:
    value = str(value or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("«Распродажа с»: дата ДД.ММ.ГГГГ.")
    from .. import finance
    closed = finance.closed_text(get_conn(), value, "распродажа", _today())
    if closed:                                        # a closed period never changes
        raise ValueError(closed)
    return value


def _today() -> str:
    from datetime import timedelta
    return (now() + timedelta(hours=3)).date().isoformat()        # the Moscow day


def register(app) -> None:
    def _build(form):
        conn, _settings, parsed, _ref = context(app)
        rows, bad = supplier_sale.parse(form.get("text", ""))
        if not rows:
            raise ValueError("Не нашёл ни одной строки: вставьте список как в письме MIM (название, скидка %, цена, цена распродажи).")
        matched = supplier_sale.match(rows, parsed.offers, km_files.brand_map(conn))
        if staging.summary(conn)["stale"]:
            raise ValueError("Рабочий черновик устарел: отмените его и повторите.")
        general = settings_from_dict(staging.effective_raw(conn), enforce_pct_limit=False)
        lines = supplier_sale.preview(conn, general, matched, parsed.offers, _choices(form))
        return conn, lines, bad

    def _past(conn, lines, valid_from):
        return supplier_sale.affected_orders(conn, [x["goods"] for x in lines if x["goods"] and not x["needs"]], valid_from, _today())

    @app.route(PAGE)
    @login_required
    def supplier_sale_page():
        if not has_right("money"):
            abort(403)
        return render_template("supplier_sale.html", lines=None, bad=[], text="", valid_from=_today(), past=[],
                               sales=supplier_sale.list_sales(get_conn()), mode_names=supplier_sale.MODE_NAMES)

    @app.route(PAGE + "/preview", methods=["POST"])
    @login_required
    def supplier_sale_preview():
        form = request.form
        try:
            valid_from = _day(form.get("valid_from"))
            conn, lines, bad = _build(form)
        except ValueError as err:
            flash(str(err))
            return redirect(PAGE)
        return render_template("supplier_sale.html", lines=lines, bad=bad, text=form.get("text", ""), valid_from=valid_from,
                               past=_past(conn, lines, valid_from),
                               sales=supplier_sale.list_sales(conn), mode_names=supplier_sale.MODE_NAMES,
                               plan=supplier_sale.fingerprint(lines, valid_from), can_apply=can_post("supplier_sale_apply"))

    @app.route(PAGE + "/apply", methods=["POST"])
    @login_required
    def supplier_sale_apply():
        form = request.form
        try:
            valid_from = _day(form.get("valid_from"))
            conn, lines, _bad = _build(form)
            if supplier_sale.fingerprint(lines, valid_from) != form.get("plan", ""):
                raise ValueError("Цены изменились после просмотра «было → станет» (новая выгрузка или другая вкладка): посмотрите ещё раз.")
            if _past(conn, lines, valid_from) and form.get("past_ok") != "1":
                raise ValueError("«Распродажа с» в прошлом меняет закупку уже сделанных заказов: отметьте «Да, пересчитать закупку этих заказов».")
            done = supplier_sale.apply(conn, lines, valid_from, now_iso(), author())
        except ValueError as err:
            flash(str(err))
            return redirect(PAGE)
        flash("Распродажа записана: позиций %d, своих цен %d (до конца остатка поставщика). Цены уйдут на Авито со следующим циклом."
              % (done["sales"], done["prices"]), "ok")
        return redirect(PAGE)
