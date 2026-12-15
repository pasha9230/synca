"""«Финансы → Деньги» (the owner 2026-12-15; money_cash.py): Касса, who owes it, «Сдал в кассу», the settings of the money. The pages
are in «analytics» (the money right: the owner and the partner); «Сдал в кассу» is the function «cash_handover» of «Роли и права» (the
administrator by default); the settings — the administrator only."""
from __future__ import annotations

from urllib.parse import urlencode

from flask import current_app, flash, redirect, render_template, request

from .. import finance, money_cash
from .common import author, can_post, current_user, get_conn, login_required
from .routes_finance import _period, _who
from .routes_orders import local_iso

PAGE = "/finance/money"


def _back(form) -> str:
    keep = {k: form.get(k, "") for k in ("from", "to") if form.get(k, "")}
    return PAGE + ("?" + urlencode(keep) if keep else "")


def page_data(conn, start: str, end: str) -> dict:
    main = current_app.config["AUTHOR"]
    k = money_cash.kassa(conn, start, end, local_iso(), main)
    conn.commit()                                                  # the rows the panel counts (finance_dds.refresh)
    debts = money_cash.debtors(conn, end, main, start)
    return {"kassa": k, "debts": debts, "owed_total": round(sum(max(d["owed"], 0.0) for d in debts), 2),
            "supplier": money_cash.supplier(conn, end), "cfg": money_cash.settings(conn)}


def register(app) -> None:
    @app.route(PAGE)
    @login_required
    def finance_money_page():
        _who()
        conn = get_conn()
        today = local_iso()[:10]
        if request.args.get("from") or request.args.get("to"):
            start, end = _period(request.args, today)
        else:
            start, end = money_cash.default_period(today)
        data = page_data(conn, start, end)
        return render_template("finance_money.html", tab="money", start=start, end=end, today=today, **data,
                               can_hand=can_post("money_handover_add"), can_settings=current_user()["role"] == "owner"
                               and can_post("money_settings_save"))

    @app.route(PAGE + "/handover", methods=["POST"])
    @login_required
    def money_handover_add():
        _who()
        conn = get_conn()
        form = request.form
        try:
            money_cash.add_handover(conn, form.get("receiver"), form.get("day") or local_iso()[:10], form.get("amount"), form.get("comment"),
                                    local_iso(), author(), local_iso()[:10], current_app.config["AUTHOR"])
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err), "error")
        else:
            flash("Записано: сдал в кассу.", "ok")
        return redirect(_back(form))

    @app.route(PAGE + "/handover/<int:row_id>/cancel", methods=["POST"])
    @login_required
    def money_handover_cancel(row_id):
        _who()
        conn = get_conn()
        try:
            money_cash.cancel_handover(conn, row_id, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err), "error")
        else:
            flash("Отметка «Сдал в кассу» отменена.", "ok")
        return redirect(_back(request.form))

    @app.route(PAGE + "/settings", methods=["POST"])
    @login_required
    def money_settings_save():
        if current_user()["role"] != "owner":                      # the money settings: the administrator only
            from flask import abort
            abort(403)
        conn = get_conn()
        try:
            changed = money_cash.save_settings(conn, request.form, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err), "error")
        else:
            flash("Настройки денег сохранены." if changed else "Ничего не изменилось.", "ok")
        return redirect(_back(request.form))
