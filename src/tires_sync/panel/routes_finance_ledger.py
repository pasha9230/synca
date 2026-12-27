"""«Финансы → Журнал операций» and «ДДС» (the owner 2026-11-30; finance_ledger.py), the export of the split of any period. The owner and the
partner only, as the rest of «Финансы» (routes_finance): the pages in «analytics», the posts in «orders» with the money right, every view
checks the role itself. A receipt (a file) rides with the form of a row and is kept in the base."""
from __future__ import annotations

from urllib.parse import quote, urlencode

from flask import Response, abort, flash, redirect, render_template, request

from .. import finance, finance_dds, finance_ledger as fl, finance_split as fs, form_once
from . import export_view
from .common import SUMS_PAGES, author, get_conn, login_required, once_answer, shows
from .routes_finance import _names, _period, _who, recipients_view
from .routes_orders import local_iso

PAGE, DDS = "/finance/ledger", "/finance/dds"
DDS_NOW = "/finance/money/dds"                       # the page lives inside «Деньги» since 2026-12-15 (routes_money)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILTERS = ("from", "to", "k", "a", "w", "acc", "o")


SUMS_PAGES["finance_split_export"] = "profit"        # the act's book of any period: nothing but the split of the profit


def _entries(conn, start: str, end: str) -> list:
    rows = fl.entries(conn, start, end)
    return rows if shows("purchase") else fl.without_purchase(rows)


def _filters(args) -> dict:
    return {"kind": args.get("k", "") if args.get("k", "") in fl.KINDS else "", "article": " ".join(args.get("a", "").split())[:60],
            "wallet": args.get("w", "").strip()[:40], "account": args.get("acc", "").strip()[:60], "order": args.get("o", "").strip()[:12]}


def _back(page: str, form) -> str:
    keep = {k: form.get(k, "") for k in FILTERS + ("g", "v") if form.get(k, "")}
    return page + ("?" + urlencode(keep) if keep else "")


def _again(form, src: str, row_id: str) -> str:
    """Back to the page after a refusal; the row being changed stays open, the form of a new one too (add=1: folded on a phone)."""
    back = _back(PAGE, form)
    return back + ("&" if "?" in back else "?") + ("edit=%s:%s" % (src, row_id) if row_id.isdigit() else "add=1")


def _row(form, file_id=None) -> dict:
    row = {"day": form.get("day"), "amount": form.get("amount"), "kind": form.get("kind"), "article": form.get("article"),
           "from": form.get("w_from", ""), "to": form.get("w_to", ""), "account": form.get("account", ""), "order": form.get("order", ""),
           "comment": form.get("comment", "")}
    if file_id is not None:
        row["file_id"] = file_id
    elif form.get("drop_file"):
        row["file_id"] = None
    return row


def _dds_period(args, today: str) -> tuple:
    """The period chosen, else this month (on the 1st: the last month, finance_dds.default_period)."""
    if not (args.get("from") or args.get("to")):
        return finance_dds.default_period(today)
    return _period(args, today)


def _xlsx(data: bytes, name: str) -> Response:
    return Response(data, mimetype=XLSX, headers={"Content-Disposition": "attachment; filename=%s" % name})


def register(app) -> None:
    @app.route(PAGE)
    @login_required
    def finance_ledger_page():
        _who()
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _period(request.args, today)
        filters = _filters(request.args)
        finance_dds.refresh(conn, local_iso())                       # the rows the panel counts, as the sales are now
        conn.commit()
        rows = fl.filtered(_entries(conn, start, end), **filters)
        edit, history = None, []
        wanted = request.args.get("edit", "") or request.args.get("history", "")
        if ":" in wanted:
            src, _, row_id = wanted.partition(":")
            found = next((r for r in _entries(conn, "2000-01-01", "2100-01-01") if r["src"] == src and str(r["id"]) == row_id), None)
            if found is None:
                flash("Такой записи нет (или она удалена).")
            elif request.args.get("edit"):
                edit = found
            else:
                history = fl.history(conn, src, int(row_id)) if row_id.isdigit() else []
                edit = None
        data = fs.settings(conn)
        totals = {k: round(sum(r["amount"] for r in rows if r["kind"] == k), 2) for k in fl.KINDS}
        return render_template("finance_ledger.html", xport=export_view.window(fl.journal_spec(), PAGE + "/export.xlsx"), tab="ledger", start=start, end=end, today=today, rows=rows, f=filters, totals=totals,
                               wallets=fl.wallets(conn), kinds=fl.KINDS, articles=fl.articles(conn), data=data, edit=edit, add=request.args.get("add") == "1",
                               history=history, history_of=wanted if history or request.args.get("history") else "", names=_names(conn),
                               split_label=fs.split_label, columns=fl.BULK_COLUMNS, bulk=request.args.get("bulk", ""))

    @app.route(PAGE, methods=["POST"])
    @login_required
    def finance_ledger_save():
        _who()
        conn = get_conn()
        form = request.form
        src, row_id = form.get("src", ""), form.get("id", "").strip()
        try:
            form_once.take(conn, form_once.of(form, request.files.values()), local_iso())
            file_id = None
            upload = request.files.get("file")
            if upload and upload.filename:
                data = upload.read(fl.FILE_MAX + 1)
                file_id = fl.save_file(conn, upload.filename, data, local_iso(), author())
            if row_id:
                if not row_id.isdigit():
                    abort(400)
                changed = fl.update(conn, src, int(row_id), _row(form, file_id), local_iso(), author())
                text = "Запись изменена (история — в журнале записи)." if changed else "Изменений нет."
            else:
                fl.add(conn, _row(form, file_id), local_iso(), author())
                text = "Операция записана."
            conn.commit()
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            return redirect(_again(form, src, row_id) if err.changed else _back(PAGE, form))
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
            return redirect(_again(form, src, row_id))
        flash(text)
        return redirect(_back(PAGE, form))

    @app.route(PAGE + "/bulk", methods=["POST"])
    @login_required
    def finance_ledger_bulk():
        _who()
        conn = get_conn()
        try:
            form_once.take(conn, form_once.of(request.form), local_iso())
            count = fl.add_bulk(conn, fl.parse_bulk(conn, request.form.get("rows", "")), local_iso(), author())
            conn.commit()
            text = "Записано строк: %d." % count
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            back = _back(PAGE, request.form)
            return redirect(back + ("&" if "?" in back else "?") + "bulk=1" if err.changed else back)
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
            back = _back(PAGE, request.form)
            return redirect(back + ("&" if "?" in back else "?") + "bulk=1")
        flash(text)
        return redirect(_back(PAGE, request.form))

    @app.route(PAGE + "/delete", methods=["POST"])
    @login_required
    def finance_ledger_delete():
        _who()
        conn = get_conn()
        row_id = request.form.get("id", "")
        if not row_id.isdigit():
            abort(400)
        try:
            fl.delete(conn, request.form.get("src", ""), int(row_id), local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
        else:
            flash("Запись удалена (видна в журнале изменений).")
        return redirect(_back(PAGE, request.form))

    @app.route(PAGE + "/file/<int:file_id>")
    @login_required
    def finance_ledger_file(file_id):
        _who()
        found = fl.get_file(get_conn(), file_id)
        if found is None:
            abort(404)
        return Response(found["data"], mimetype=found["mime"], headers={
            "Content-Disposition": "inline; filename*=UTF-8''%s" % quote(found["name"]),
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})

    @app.route(PAGE + "/export.xlsx")
    @login_required
    def finance_ledger_export():
        _who()
        conn = get_conn()
        start, end = _period(request.args, local_iso()[:10])
        rows = fl.filtered(_entries(conn, start, end), **_filters(request.args))
        try:                                                          # «Выгрузить» (export_any, 2026-12-10): the fields chosen, the old file by default
            return export_view.send(fl.journal_spec(), lambda fields: fl.journal_rows(rows), "zhurnal_%s_%s" % (start, end),
                                    caption="Журнал операций %s–%s" % (fl._ru_day(start), fl._ru_day(end)), dated=False)
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect(PAGE)

    @app.route(DDS)
    @login_required
    def finance_dds_page():
        _who()
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _dds_period(request.args, today)
        group = request.args.get("g", "week")
        view = request.args.get("v", "") if request.args.get("v", "") in ("report", "opens") else "summary"
        result = fl.dds(conn, start, end, group, local_iso())
        conn.commit()                                                 # the rows the panel counts (finance_dds.refresh)
        payments = [p for p in fl.point_payments(conn, end) if p["day"] >= start]
        money_end = result["total"]["end"]
        expected = finance_dds.expected(conn, today, money_end, result["supplier"]["end"]) if view == "summary" else None
        return render_template("finance_dds.html", tab="dds", start=start, end=end, today=today, r=result, wallets=fl.wallets(conn),
                               opens=fl.list_open(conn), wallet_label=lambda k: fl.wallet_label(conn, k), payments=payments,
                               ledger=fl.settings(conn), names=_names(conn), view=view, cfg=finance_dds.settings(conn),
                               expected=expected, checks=finance_dds.checks(conn, result, today), b2b_due=_b2b_due(conn) if view == "summary" else None,
                               events=[e for e in finance.list_events(conn) if e["kind"] in (("ledger", "recipient") if view == "opens" else ("ledger",))][:30],
                               **(recipients_view(conn) if view == "opens" else {}))

    def _b2b_due(conn):
        """«Долг B2B-клиентов» of «Ожидается» (the owner 2026-12-10): the sold orders of the B2B clients not paid in full — a line for
        reference with a link to «Ждут оплаты»; never in a sum of ДДС (a B2B payment comes into ДДС the day it is marked)."""
        from .. import b2b_money
        rows = b2b_money.waiting(conn)
        return {"count": len(rows), "sum": round(sum(r["due"] for r in rows), 2)}

    @app.route(DDS + "/open", methods=["POST"])
    @login_required
    def finance_dds_open():
        _who()
        conn = get_conn()
        form = request.form
        try:
            form_once.take(conn, form_once.of(form), local_iso())
            fl.add_open(conn, form.get("wallet"), form.get("day"), form.get("amount"), form.get("comment"), local_iso(), author())
            conn.commit()
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
        else:
            flash("Остаток записан.")
        return redirect(_back(DDS_NOW, form))

    @app.route(DDS + "/open/<int:row_id>/delete", methods=["POST"])
    @login_required
    def finance_dds_open_delete(row_id):
        _who()
        conn = get_conn()
        try:
            fl.delete_open(conn, row_id, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
        else:
            flash("Остаток удалён (виден в журнале).")
        return redirect(_back(DDS_NOW, request.form))

    @app.route(DDS + "/settings", methods=["POST"])
    @login_required
    def finance_dds_settings():
        _who()
        conn = get_conn()
        form = request.form
        try:
            if form.get("pay_key"):
                fl.set_point_wallet(conn, form.get("pay_key"), form.get("wallet"), local_iso(), author())
            elif form.get("auto"):
                finance_dds.save_settings(conn, form, local_iso(), author())
            else:
                fl.save_settings(conn, form.get("wallet"), local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
        else:
            flash("Сохранено.")
        return redirect(_back(DDS_NOW, form))

    @app.route(DDS + "/export.xlsx")
    @login_required
    def finance_dds_export():
        _who()
        conn = get_conn()
        start, end = _dds_period(request.args, local_iso()[:10])
        result = fl.dds(conn, start, end, request.args.get("g", "week"), local_iso())
        conn.commit()
        return _xlsx(fl.dds_xlsx(result, shows("purchase"), shows("profit")), "dds_%s_%s.xlsx" % (start, end))

    @app.route("/finance/split/export.xlsx")
    @login_required
    def finance_split_export():
        """The split of any period (open or closed) as the act's book (finance_split.act_xlsx)."""
        _who()
        conn = get_conn()
        start, end = _period(request.args, local_iso()[:10])
        same = next((p for p in fs.periods(conn) if p["start"] == start and p["end"] == end), None)
        if same:                         # the very days of a closed period: its act as it was closed, never a count anew «не закрыт»
            return redirect("/finance/split/period/%d/act.xlsx" % same["id"])
        try:
            result = fs.compute(conn, start, end)
        except finance.FinanceError as err:
            flash(str(err))
            return redirect("/finance/split?from=%s&to=%s" % (start, end))
        return _xlsx(fs.act_xlsx(result, "Раздел прибыли %s–%s (период не закрыт)" % (finance._ru_day(start), finance._ru_day(end))), "razdel-pribyli_%s_%s.xlsx" % (start, end))
