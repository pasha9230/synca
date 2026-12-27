"""«Аналитика → Финансы → Расчёт по файлу» (the owner 2026-11-30, ТЗ п.6; finance_file.py). The owner and the partner only, as the rest
of «Финансы» (routes_finance): the pages in «analytics», the posts in «orders» with the money right, every view checks the role itself.

The file is read in the request and never kept: its rows go back to the page in a hidden field (without the phone), the person ticks them
and counts; only «Сохранить расчёт» writes — a snapshot (finance_file_calc). Nothing is written to the orders nor to the Google table."""
from __future__ import annotations

from flask import abort, flash, redirect, render_template, request

from .. import finance_file as ff, form_once
from .common import SUMS_PAGES, author, get_conn, login_required, once_answer
from .routes_finance import _names, _who
from .routes_orders import local_iso

PAGE = "/finance/file"
# the calculator of the split by a file: its result is the profit
SUMS_PAGES.update({"finance_file_" + name: "profit" for name in ("page", "upload", "calc", "save", "open", "delete")})
BODY_MAX = 16 * 1024 * 1024       # an export of the table and the rows sent back with the page (the panel's 2 MB is for small uploads)


def _form_rows():
    return ff.rows_from_form(request.form.get("rows", ""))


def _inputs(rows):
    """The choice of the form: the rows ticked in the period, the costs typed, «учесть расходы»."""
    start, end = ff.period(request.form.get("from"), request.form.get("to"))
    chosen = request.form.getlist("pick")
    extra = ff.extra_costs(request.form.getlist("extra_article"), request.form.getlist("extra_amount"))
    return start, end, chosen, extra, request.form.get("with_expenses") == "1"


def _page(**ctx):
    conn = get_conn()
    ctx.setdefault("rows", [])
    ctx.setdefault("chosen", {r["i"] for r in ctx["rows"]})
    ctx.setdefault("result", None)
    ctx.setdefault("extra", [])
    ctx.setdefault("with_expenses", False)
    ctx.setdefault("start", "")
    ctx.setdefault("end", "")
    ctx.setdefault("sheet", "")
    ctx.setdefault("missing", [])
    ctx.setdefault("title", "")
    return render_template("finance_file.html", tab="file", saved=ff.list_saved(conn), names=_names(conn), states=ff.STATES,
                           rows_data=ff.rows_json([{k: v for k, v in r.items() if k not in ("state", "state_name", "problems")}
                                                   for r in ctx["rows"]]), **ctx)


def register(app) -> None:
    @app.route(PAGE)
    @login_required
    def finance_file_page():
        _who()
        return _page()

    @app.route(PAGE + "/upload", methods=["POST"])
    @login_required
    def finance_file_upload():
        _who()
        upload = request.files.get("file")
        data = upload.read(BODY_MAX + 1) if upload else b""
        if not data:
            flash("Выберите файл .xlsx — выгрузку таблицы «Заказы».")
            return redirect(PAGE)
        try:
            got = ff.read_xlsx(data)
        except ff.FileError as err:
            flash(str(err))
            return redirect(PAGE)
        if not got["rows"]:
            flash("На листе «%s» нет строк с позициями." % got["sheet"])
            return redirect(PAGE)
        return _page(rows=ff.preview(get_conn(), got["rows"]), sheet=got["sheet"], missing=got["missing"],
                     title=(upload.filename or "")[:60])

    @app.route(PAGE + "/calc", methods=["POST"])
    @login_required
    def finance_file_calc():
        _who()
        conn = get_conn()
        try:
            rows = _form_rows()
            start, end, chosen, extra, with_expenses = _inputs(rows)
        except ff.FileError as err:
            flash(str(err))
            return redirect(PAGE)
        picked = ff.pick(rows, chosen, start, end)
        shown = ff.preview(conn, rows)
        ctx = dict(rows=shown, chosen={int(c) for c in chosen if str(c).isdigit()}, start=start, end=end, extra=extra,
                   with_expenses=with_expenses, sheet=request.form.get("sheet", "")[:60], title=request.form.get("title", "")[:ff.MAX_TITLE])
        if not picked:
            flash("Не выбрано ни одной строки в периоде.")
            return _page(**ctx)
        return _page(result=ff.calculate(conn, picked, start, end, extra, with_expenses), **ctx)

    @app.route(PAGE + "/save", methods=["POST"])
    @login_required
    def finance_file_save():
        _who()
        conn = get_conn()
        try:
            once = form_once.of(request.form)
            form_once.check(conn, once)                          # a repeat: nothing to count
            rows = _form_rows()
            start, end, chosen, extra, with_expenses = _inputs(rows)
            picked = ff.pick(rows, chosen, start, end)
            result = ff.calculate(conn, picked, start, end, extra, with_expenses) if picked else None
            form_once.take(conn, once, local_iso())              # the write lock from here: the long count is over
            calc_id = ff.save(conn, request.form.get("title"), picked, result or {}, extra, with_expenses, local_iso(), author())
            conn.commit()
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            return redirect(PAGE)
        except ff.FileError as err:
            conn.rollback()
            flash(str(err))
            return redirect(PAGE)
        flash("Расчёт сохранён. В заказы и в Google-таблицу ничего не записано.")
        return redirect("%s/%d" % (PAGE, calc_id))

    @app.route(PAGE + "/<int:calc_id>")
    @login_required
    def finance_file_open(calc_id):
        _who()
        conn = get_conn()
        try:
            saved = ff.get_saved(conn, calc_id)
        except ff.FileError:
            abort(404)
        return render_template("finance_file.html", tab="file", opened=saved, result=saved["result"], saved=ff.list_saved(conn),
                               names=_names(conn), states=ff.STATES, rows=ff.preview(conn, [ff.clean_row(r) for r in saved["rows"]]))

    @app.route(PAGE + "/<int:calc_id>/delete", methods=["POST"])
    @login_required
    def finance_file_delete(calc_id):
        _who()
        conn = get_conn()
        try:
            ff.delete_saved(conn, calc_id, local_iso(), author())
            conn.commit()
        except ff.FileError as err:
            conn.rollback()
            flash(str(err))
            return redirect(PAGE)
        flash("Расчёт удалён из списка.")
        return redirect(PAGE)
