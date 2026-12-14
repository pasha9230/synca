"""«Изменения цен → Распродажа» (supplier_sale, the owner 2026-12-10): the list of MIM as a file (.xlsx, .csv/.tsv) or a pasted text →
«было → станет» → «Применить». Who: the owner (the right «money» and «менять» of the catalog: common.NEEDS / SECTION_OF); the partner
with «money» sees the sales."""
from __future__ import annotations

import re

from flask import abort, flash, redirect, render_template, request

from .. import km_files, staging, supplier_sale
from ..config import settings_from_dict
from .common import author, can_post, get_conn, has_right, sees, login_required, now, now_iso
from .routes_main import context

PAGE = "/prices/sale"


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
    if value > _today():                              # the prices are set at «Применить»: a sale starts today or before
        raise ValueError("«Распродажа с» не может быть позже сегодняшнего дня: цены ставятся сразу при «Применить».")
    from .. import finance
    closed = finance.closed_text(get_conn(), value, "распродажа", _today())
    if closed:                                        # a closed period never changes
        raise ValueError(closed)
    return value


def _until(value) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("«До даты»: дата ДД.ММ.ГГГГ.")
    if value < _today():
        raise ValueError("«До даты» уже прошла.")
    return value


def km_files_brands_text(conn) -> str:
    from .. import km_auto
    return km_auto.brands_text(conn)


def _today() -> str:
    from datetime import timedelta
    return (now() + timedelta(hours=3)).date().isoformat()        # the Moscow day


def register(app) -> None:
    def _text(form):
        """The list: a file chosen now (kept as text in the form for «Пересчитать» / «Применить»), else the text."""
        upload = request.files.get("file")
        if upload is not None and upload.filename:
            data = upload.read(supplier_sale.FILE_MAX + 1)
            if len(data) > supplier_sale.FILE_MAX:
                raise ValueError("Файл больше %d МБ." % (supplier_sale.FILE_MAX // 1_000_000))
            return supplier_sale.file_text(data, upload.filename)
        return form.get("text", "")

    def _build(form, text):
        conn, _settings, parsed, _ref = context(app)
        rows, bad = supplier_sale.parse(text)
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
        if not sees("purchase"):
            abort(403)
        conn = get_conn()
        return render_template("supplier_sale.html", lines=None, bad=[], text="", valid_from=_today(), past=[], until_day="", until_stock=True,
                               sales=supplier_sale.list_sales(conn), mode_names=supplier_sale.MODE_NAMES, tab="sale",
                               brands=km_files_brands_text(conn))

    @app.route(PAGE + "/preview", methods=["POST"])
    @login_required
    def supplier_sale_preview():
        form = request.form
        try:
            valid_from, until_day = _day(form.get("valid_from")), _until(form.get("until_day"))
            if until_day and until_day < valid_from:
                raise ValueError("«До даты» раньше «Распродажа с»: распродажа ни разу не подействует.")
            text = _text(form)
            conn, lines, bad = _build(form, text)
        except ValueError as err:
            flash(str(err))
            return redirect(PAGE)
        until_stock = form.get("until_stock") == "1"
        return render_template("supplier_sale.html", lines=lines, bad=bad, text=text, valid_from=valid_from, until_day=until_day,
                               until_stock=until_stock, past=_past(conn, lines, valid_from), tab="sale", brands=km_files_brands_text(conn),
                               sales=supplier_sale.list_sales(conn), mode_names=supplier_sale.MODE_NAMES,
                               plan=supplier_sale.fingerprint(lines, valid_from, until_day, until_stock), can_apply=can_post("supplier_sale_apply"))

    @app.route(PAGE + "/apply", methods=["POST"])
    @login_required
    def supplier_sale_apply():
        form = request.form
        try:
            valid_from, until_day = _day(form.get("valid_from")), _until(form.get("until_day"))
            if until_day and until_day < valid_from:
                raise ValueError("«До даты» раньше «Распродажа с»: распродажа ни разу не подействует.")
            until_stock = form.get("until_stock") == "1"
            if not until_day and not until_stock:
                raise ValueError("Укажите окончание распродажи: дату и/или «пока есть текущий остаток».")
            conn, lines, _bad = _build(form, form.get("text", ""))
            if supplier_sale.fingerprint(lines, valid_from, until_day, until_stock) != form.get("plan", ""):
                raise ValueError("Цены изменились после просмотра «было → станет» (новая выгрузка или другая вкладка): посмотрите ещё раз.")
            if _past(conn, lines, valid_from) and form.get("past_ok") != "1":
                raise ValueError("«Распродажа с» в прошлом меняет закупку уже сделанных заказов: отметьте «Да, пересчитать закупку этих заказов».")
            done = supplier_sale.apply(conn, lines, valid_from, now_iso(), author(), until_day=until_day, until_stock=until_stock)
        except ValueError as err:
            flash(str(err))
            return redirect(PAGE)
        flash("Распродажа записана: позиций %d, своих цен %d. Цены уйдут на Авито со следующим циклом." % (done["sales"], done["prices"]), "ok")
        return redirect(PAGE)

    @app.route(PAGE + "/brands", methods=["POST"])
    @login_required
    def supplier_sale_brands():
        """«Написания брендов» (Кумхо = Kumho): one list for «Распродажа» and «Списание КМ» (km_auto.save_brands)."""
        from .. import km_auto
        try:
            km_auto.save_brands(get_conn(), request.form.get("brands", ""), now_iso(), author())
        except km_auto.AutoError as err:
            flash(str(err))
            return redirect(PAGE)
        flash("Написания брендов сохранены.", "ok")
        return redirect(PAGE)
