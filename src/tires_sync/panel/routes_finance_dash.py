"""«Аналитика → Дашборд» (the owner 2026-11-30; finance_dash.py): the main figures, the weekly chart, the tops, the slices and the signals.
The owner and the partner only, as the rest of «Финансы»: the page is in «analytics» (the money right), the thresholds are saved in
«orders» with the money right; each view checks the role itself as well."""
from __future__ import annotations

from urllib.parse import urlencode

from flask import abort, current_app, flash, g, redirect, render_template, request

from .. import dash_export, finance, finance_dash, finance_dash_more, finance_dash_plan
from . import export_view
from ..users import person_name
from .common import NEEDS, SECTION_OF, author, current_user, get_conn, login_required, shows
from .routes_finance import ROLES, _who
from .routes_orders import local_iso

PAGE = "/dashboard"
# «Дашборд → План» (the owner 2026-12-08): seen as the page; saved with the money right, and the route lets only the administrator (owner)
SECTION_OF.update(finance_dash_plan_page="analytics", finance_dash_plan_save="orders")
NEEDS.update(finance_dash_plan_save="money")


def _owner() -> bool:
    try:
        return current_user()["role"] in ROLES
    except Exception:                                    # no one signed in: nothing of the money
        return False


def finance_brief(start, end):
    """For the other pages of «Аналитика» (the owner and the partner only, else None): finance_dash.brief of the days, once a request."""
    if not _owner() or not start or not end:
        return None
    cache = g.setdefault("finance_brief", {})
    key = (str(start)[:10], str(end)[:10])
    if key not in cache:
        cache[key] = finance_dash.brief(get_conn(), *key)
    return cache[key]


def orders_terms(start, end):
    if not _owner() or not start or not end:
        return None
    return finance_dash.orders_terms(get_conn(), str(start)[:10], str(end)[:10])


def register(app) -> None:
    app.jinja_env.globals.update(finance_brief=finance_brief, orders_terms=orders_terms)

    def _data(conn, args):
        chosen = {k: args.get(k, "").strip()[:120] for k in finance_dash.SLICES if args.get(k, "").strip()}
        found = finance_dash.dashboard(conn, args.get("p", "").strip(), local_iso()[:10], args.get("from", ""), args.get("to", ""), chosen,
                                       visual=True, compare_to=args.get("cmp", ""))
        return finance_dash_more.without_sums(found, shows("profit"), shows("bonus"))

    @app.route(PAGE + "/export")
    @login_required
    def finance_dash_export():
        """«Выгрузить» of a table under a chart (`tb`, dash_export.KEYS) for the period and the slice of the page."""
        _who()
        key = request.args.get("tb", "")
        if key not in dash_export.KEYS:
            abort(404)
        if key == "waterfall" and not shows("profit"):
            abort(403)
        charts = _data(get_conn(), request.args)["charts"]
        try:
            return export_view.send(dash_export.spec_of(key, charts), lambda fields: dash_export.rows_of(key, charts))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect(PAGE)

    @app.route(PAGE)
    @login_required
    def finance_dash_page():
        _who()
        conn = get_conn()
        args = request.args
        data = _data(conn, args)
        today = local_iso()[:10]
        data["more"] = {"headline": finance_dash_more.headline(data), "actions": finance_dash_more.actions(conn, data, today),
                        "flow": finance_dash_more.money_flow(conn, data), "matrix": finance_dash_more.matrix(data)}
        main = current_app.config["AUTHOR"]
        names = {login: (person_name(conn, login, main) if login != finance_dash.NO_MANAGER else login)
                 for login in data["options"]["manager"]}
        return render_template("finance_dash.html", d=data, can_plan=_admin(), slices=finance_dash.SLICES, periods=finance_dash.PERIODS, names=names,
                               compares=finance_dash.COMPARE,
                               setting_names=finance_dash.SETTING_NAMES, keep=urlencode({k: v for k, v in args.items() if v}),
                               xport={key: export_view.window(dash_export.spec_of(key, data["charts"]), PAGE + "/export",
                                                              [(k, v) for k, v in args.items(multi=True) if v and k != "tb"] + [("tb", key)])
                                      for key in dash_export.KEYS})

    @app.route(PAGE + "/settings", methods=["POST"])
    @login_required
    def finance_dash_settings():
        _who()
        conn = get_conn()
        try:
            finance_dash.save_signal_settings(conn, request.form, local_iso(), author())
            flash("Пороги сигналов сохранены.")
        except finance.FinanceError as err:
            flash(str(err))
        back = request.form.get("back", "")
        return redirect(PAGE + ("?" + back if back and not back.startswith(("/", "\\")) and "//" not in back else ""))


    @app.route(PAGE + "/plan")
    @login_required
    def finance_dash_plan_page():
        """«Дашборд → План»: the plans by month and the journal; the administrator changes, the partner only sees (the owner 2026-12-08)."""
        _who()
        conn = get_conn()
        today = local_iso()[:10]
        month = request.args.get("m", "").strip()
        if not finance_dash_plan.MONTH.match(month):
            month = today[:7]
        all_plans = finance_dash_plan.plans(conn)
        targets, journal, progress = finance_dash_plan.TARGETS, finance_dash_plan.journal(conn), _progress(conn, month, today)
        if not shows("profit"):                               # the plan of the net profit and its fact: hidden with the profit
            targets = tuple(t for t in targets if t[0] != "net")
            journal = [dict(e, text=finance_dash_plan.without_net(e["text"])) for e in journal]
            rows = [r for r in progress["rows"] if r["key"] != "net"] if progress else []
            progress = dict(progress, rows=rows) if rows else None
        return render_template("finance_dash_plan.html", month=month, plan=all_plans.get(month, {}), plans=all_plans,
                               targets=targets, month_name=finance_dash_plan.month_name,
                               journal=journal, can_plan=_admin(), progress=progress)

    @app.route(PAGE + "/plan", methods=["POST"])
    @login_required
    def finance_dash_plan_save():
        _who()
        if not _admin():
            abort(403)
        month = request.form.get("month", "").strip()
        try:
            finance_dash_plan.save_plan(get_conn(), month, request.form, local_iso(), author())
            flash("План на %s сохранён." % finance_dash_plan.month_name(month).lower())
        except finance.FinanceError as err:
            flash(str(err))
        return redirect(PAGE + "/plan" + ("?m=" + month if finance_dash_plan.MONTH.match(month) else ""))


def _progress(conn, month: str, today: str):
    """The progress of the month opened on «План» (the dashboard's own: finance_dash.plan_progress over the days of that month)."""
    first, last, _days = finance_dash_plan.month_days(month)
    if first > today:
        return None
    to = min(last, today)
    return finance_dash.plan_progress(conn, finance_dash.facts(conn, first, to), first, to, today)


def _admin() -> bool:
    """The plan is the administrator's (owner) only; the partner sees it."""
    try:
        return current_user()["role"] == "owner"
    except Exception:
        return False
