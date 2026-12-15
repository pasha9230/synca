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
# the pages that moved inside «Деньги» (2026-12-15): their old addresses send there (GET only — the forms post where they did)
MOVED = {"/finance/dds": PAGE + "/dds", "/finance/card": PAGE + "/card"}


def _back(form) -> str:
    keep = {k: form.get(k, "") for k in ("from", "to", "step") if form.get(k, "")}
    return PAGE + ("?" + urlencode(keep) if keep else "")


def presets(today: str) -> list:
    """The quick periods of the bar: Сегодня, Неделя (from Monday), Месяц, Прошлый месяц."""
    from datetime import date, timedelta
    d = date.fromisoformat(today)
    monday = d - timedelta(days=d.weekday())
    first = d.replace(day=1)
    last_end = first - timedelta(days=1)
    return [("Сегодня", today, today), ("Неделя", monday.isoformat(), today), ("Месяц", first.isoformat(), today),
            ("Прошлый месяц", last_end.replace(day=1).isoformat(), last_end.isoformat())]


def _b2b_clients(conn) -> list:
    """B2B clients with sold orders not paid in full (b2b_money.waiting), one row per client."""
    from .. import b2b_money
    out = {}
    for o in b2b_money.waiting(conn):
        c = out.setdefault(o["login"], {"login": o["login"], "name": o["name"], "due": 0.0, "orders": []})
        c["due"] = round(c["due"] + float(o["due"]), 2)
        c["orders"].append(o)
    return sorted(out.values(), key=lambda c: (-c["due"], c["name"]))


def _split_now(conn, start: str, end: str):
    """«Если делить прибыль сейчас»: the people of «Деление прибыли» for the period (its own logic), None when it cannot be counted."""
    from .. import finance_split
    try:
        found = finance_split.compute(conn, start, end)
        return {"people": found["people"], "problems": found.get("problems") or []}
    except (finance.FinanceError, ValueError):
        return None


def page_data(conn, start: str, end: str, step: str = "week") -> dict:
    from .. import b2b_cash
    main = current_app.config["AUTHOR"]
    k = money_cash.kassa(conn, start, end, local_iso(), main)
    conn.commit()                                                  # the rows the panel counts (finance_dds.refresh)
    debts = money_cash.debtors(conn, end, main, start)
    clients = _b2b_clients(conn)
    partners = [p for p in b2b_cash.due(conn) if abs(p["due"]) >= 0.01 or p["cash"] or p["card"]]
    owed = {"point": round(sum(max(d["owed"], 0.0) for d in debts if d["kind"] == "point"), 2),
            "person": round(sum(max(d["owed"], 0.0) for d in debts if d["kind"] == "person"), 2),
            "b2b": round(sum(c["due"] for c in clients) + sum(max(p["due"], 0.0) for p in partners), 2)}
    split = _split_now(conn, start, end)
    people = split["people"] if split else None
    back = [p for p in (people or []) if p["back"] >= 0.01]
    return {"kassa": k, "debts": debts, "owed": owed, "owed_total": round(sum(owed.values()), 2), "b2b_clients": clients, "b2b_partners": partners,
            "supplier": money_cash.supplier(conn, end), "cfg": money_cash.settings(conn), "points": money_cash.by_points(conn, start, end, step),
            "payouts": money_cash.payouts(conn, k), "people": people, "back": back, "back_total": round(sum(p["back"] for p in back), 2), "split_problems": split["problems"] if split else [],
            "steps": money_cash.STEPS}


def register(app) -> None:
    app.add_url_rule(PAGE + "/dds", endpoint="finance_dds_page")            # «Движение денег (ДДС)» inside «Деньги», the same page
    app.add_url_rule(PAGE + "/card", endpoint="finance_card_page")          # «Получено на карту» inside «Деньги», the same page

    @app.before_request
    def money_moved():
        target = MOVED.get(request.path) if request.method == "GET" else None
        if target:
            query = request.query_string.decode("utf-8", "replace")
            return redirect(target + ("?" + query if query else ""), 302)
        return None

    @app.route(PAGE + "/recipients")
    @login_required
    def finance_money_recipients():
        """«Получатели денег» — the block of «Движение денег → Кошельки»."""
        return redirect(PAGE + "/dds?v=opens#recipients")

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
        step = request.args.get("step", "week")
        data = page_data(conn, start, end, step)
        return render_template("finance_money.html", tab="money", start=start, end=end, today=today, presets=presets(today), **data,
                               can_b2b_paid=can_post("b2b_paid_mark"), can_b2b_cash=can_post("b2b_cash_received"),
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
