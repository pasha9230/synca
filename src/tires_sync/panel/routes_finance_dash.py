"""«Аналитика → Дашборд» (the owner 2026-11-30; finance_dash.py): the main figures, the weekly chart, the tops, the slices and the signals.
The owner and the partner only, as the rest of «Финансы»: the page is in «analytics» (the money right), the thresholds are saved in
«orders» with the money right; each view checks the role itself as well."""
from __future__ import annotations

from urllib.parse import urlencode

from flask import current_app, flash, g, redirect, render_template, request

from .. import finance, finance_dash
from ..users import person_name
from .common import author, current_user, get_conn, login_required
from .routes_finance import ROLES, _who
from .routes_orders import local_iso

PAGE = "/dashboard"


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

    @app.route(PAGE)
    @login_required
    def finance_dash_page():
        _who()
        conn = get_conn()
        args = request.args
        chosen = {k: args.get(k, "").strip()[:120] for k in finance_dash.SLICES if args.get(k, "").strip()}
        data = finance_dash.dashboard(conn, args.get("p", "").strip(), local_iso()[:10], args.get("from", ""), args.get("to", ""), chosen,
                                      visual=True)
        main = current_app.config["AUTHOR"]
        names = {login: (person_name(conn, login, main) if login != finance_dash.NO_MANAGER else login)
                 for login in data["options"]["manager"]}
        return render_template("finance_dash.html", d=data, slices=finance_dash.SLICES, periods=finance_dash.PERIODS, names=names,
                               setting_names=finance_dash.SETTING_NAMES, keep=urlencode({k: v for k, v in args.items() if v}))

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
