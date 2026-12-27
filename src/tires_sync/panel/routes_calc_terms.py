"""«Настройки → Условия расчёта» (the owner 2026-11-30, calc_terms.py): the owner and the partner add and look. The page is in «analytics»
(the money right: the owner and the partner), the write in «orders» with the money right (the partner changes nothing in «analytics»),
and each view checks the role itself. A save adds a version; nothing is changed nor deleted."""
from __future__ import annotations

from flask import abort, current_app, flash, redirect, render_template, request

from .. import calc_terms, connections, terms_recount
from .common import SUMS_PAGES, author, current_user, get_conn, local_today, login_required, now_iso
from .routes_orders import local_iso
from . import service

# the supplier's bonus and ЕЖ of every brand; the recount shows the profit «было → станет»
SUMS_PAGES.update({"settings_calc_terms_" + name: "bonus" for name in ("page", "general", "general_undo", "add")})
SUMS_PAGES.update({"settings_calc_terms_" + name: "profit" for name in ("recount_page", "recount", "recount_undo_page", "recount_undo")})


def _who() -> None:
    if current_user()["role"] not in calc_terms.EDITORS:
        abort(403)


def _owner() -> None:
    if current_user()["role"] != "owner":
        abort(403)


def brand_choices(conn, unload_path) -> list:
    """The brands of «Бренды и наценки» (every supplier), plus the ones that already have terms: [{"value", "label"}]."""
    suppliers = connections.list_suppliers(conn)
    multi = len(suppliers) > 1
    found = {}
    for sp in suppliers:
        try:
            rows = service.pricing_table(conn, sp["id"], unload_path, None)
        except Exception:                # an unload that does not read: the page still opens with the brands of the terms
            rows = []
        for r in rows:
            label = calc_terms_label(r["brand"])
            found.setdefault(r["brand"], label + (" · %s" % sp["name"] if multi else ""))
    for t in calc_terms.list_terms(conn):
        found.setdefault(t["brand_key"], calc_terms_label(t["brand_key"]))
    return sorted(({"value": k, "label": v} for k, v in found.items()), key=lambda b: b["label"].casefold())


def calc_terms_label(key: str) -> str:
    import re
    return re.sub(r"^S\d+:", "", key or "")


def register(app):
    @app.route("/settings/calc-terms")
    @login_required
    def settings_calc_terms_page():
        _who()
        conn = get_conn()
        today = local_today().isoformat()
        query = request.args.get("q", "")[:60]
        terms = calc_terms.list_terms(conn, with_replaced=True)
        return render_template("settings_calc_terms.html", groups=calc_terms.grouped(terms, today, query), count=len(terms), query=query,
                               brands=brand_choices(conn, current_app.config["UNLOAD_PATH"]), seasons=calc_terms.SEASONS,
                               radii=calc_terms.RADII, default_from=calc_terms.next_month_start(today), today=today,
                               brand=request.args.get("brand", ""), is_owner=current_user()["role"] == "owner",
                               missing=calc_terms.without_terms(conn, today), missing_days=calc_terms.MISSING_DAYS,
                               general=calc_terms.general_ezh(conn, today))

    # «ЕЖ для всех товаров» (the owner 2026-12-24): the owner only; a version with «Действует с», the history, «Отменить»; the journal
    @app.route("/settings/calc-terms/general", methods=["POST"])
    @login_required
    def settings_calc_terms_general():
        _owner()
        try:
            got = calc_terms.add_general_ezh(get_conn(), request.form.get("pct", ""), request.form.get("valid_from", ""), now_iso(), author())
            flash("ЕЖ для всех товаров: %s %% с %s. Записанные продажи не изменились (пересчёт — «Пересчитать продажи»)."
                  % (got["pct"], got["from"]), "ok")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/settings/calc-terms#calc-terms-general")

    @app.route("/settings/calc-terms/general/<int:version_id>/undo", methods=["POST"])
    @login_required
    def settings_calc_terms_general_undo(version_id):
        _owner()
        try:
            calc_terms.undo_general_ezh(get_conn(), version_id, now_iso(), author())
            flash("Изменение ЕЖ отменено: снова действует прежнее значение.", "ok")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/settings/calc-terms#calc-terms-general")

    # «Пересчитать продажи с 01.12» (terms_recount, the owner 2026-12-03): the owner only; the preview reads only, the write needs the
    # token of the very list shown

    @app.route("/settings/calc-terms/recount")
    @login_required
    def settings_calc_terms_recount_page():
        _owner()
        conn = get_conn()
        return render_template("settings_calc_terms_recount.html", found=terms_recount.plan(conn), recounts=terms_recount.recounts(conn))

    @app.route("/settings/calc-terms/recount", methods=["POST"])
    @login_required
    def settings_calc_terms_recount():
        _owner()
        if request.form.get("confirm") != "1":
            flash("Пересчёт не подтверждён: ничего не записано.", "error")
            return redirect("/settings/calc-terms/recount")
        try:
            done = terms_recount.apply(get_conn(), request.form.get("token", ""), local_iso(), author())
            flash("Пересчитано продаж: %d, прибыль изменилась на %s ₽. Запись в журнале." % (done["changed"], done["diff"]), "ok")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/settings/calc-terms/recount")

    # «Отменить пересчёт» (terms_recount.undo_plan / undo_apply, 2026-12-25): the owner only; the preview reads only, the write needs the
    # token of the very list shown; a recount is undone once
    @app.route("/settings/calc-terms/recount/<int:audit_id>/undo")
    @login_required
    def settings_calc_terms_recount_undo_page(audit_id):
        _owner()
        try:
            found = terms_recount.undo_plan(get_conn(), audit_id)
        except ValueError as err:
            flash(str(err), "error")
            return redirect("/settings/calc-terms/recount")
        return render_template("settings_calc_terms_recount_undo.html", found=found)

    @app.route("/settings/calc-terms/recount/<int:audit_id>/undo", methods=["POST"])
    @login_required
    def settings_calc_terms_recount_undo(audit_id):
        _owner()
        if request.form.get("confirm") != "1":
            flash("Отмена не подтверждена: ничего не записано.", "error")
            return redirect("/settings/calc-terms/recount/%d/undo" % audit_id)
        try:
            done = terms_recount.undo_apply(get_conn(), audit_id, request.form.get("token", ""), local_iso(), author())
            flash("Пересчёт отменён: продаж %d вернулись к прежней прибыли (изменение %s ₽), пропущено %d. Запись в журнале."
                  % (done["changed"], done["diff"], done["skipped"]), "ok")
        except ValueError as err:
            flash(str(err), "error")
            return redirect("/settings/calc-terms/recount/%d/undo" % audit_id)
        return redirect("/settings/calc-terms/recount")

    @app.route("/settings/calc-terms/add", methods=["POST"])
    @login_required
    def settings_calc_terms_add():
        _who()
        conn = get_conn()
        form = request.form
        keys = [b["value"] for b in brand_choices(conn, current_app.config["UNLOAD_PATH"])]
        try:
            calc_terms.add_term(conn, {k: form.get(k, "") for k in ("brand_key", "season", "radius", "supplier_pct", "our_pct", "valid_from")},
                                now_iso(), author(), keys)
            flash("Условие сохранено. Прежние условия остались в истории.", "ok")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/settings/calc-terms")
