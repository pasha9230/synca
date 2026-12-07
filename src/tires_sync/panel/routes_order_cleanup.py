"""«Убрать пустые карточки из «Нового заказа»»: the preview with the rule, then one button. See order_cleanup."""
from __future__ import annotations

import sqlite3

from flask import abort, flash, redirect, render_template, request

from .. import km_mark, order_cleanup
from ..orders import OrderError
from .common import author, get_conn, has_right, login_required
from .routes_orders import local_iso, local_now

SHOWN = 100


def register(app) -> None:
    @app.route("/orders/cleanup")
    @login_required
    def orders_cleanup_page():
        plan = order_cleanup.preview(get_conn(), local_iso())
        return render_template("orders_cleanup.html", plan=plan, shown=plan["remove"][:SHOWN], reasons=order_cleanup.REASONS,
                               fresh_days=order_cleanup.FRESH_DAYS)

    @app.route("/orders/cleanup", methods=["POST"])
    @login_required
    def orders_cleanup_run():
        text = request.form.get("expected", "").strip()
        if not text:
            flash("Откройте страницу ещё раз и проверьте список.")
            return redirect("/orders/cleanup")
        try:
            done = order_cleanup.run(get_conn(), app.config["DB_PATH"], local_iso(), author(), text)
        except OrderError as err:
            flash(str(err))
            return redirect("/orders/cleanup")
        flash("Убрано карточек: %d%s%s. Перед этим снята копия базы %s. Вернуть любую можно в «Удалённых», чаты на месте." % (
            done["removed"], " (%d изменили по ходу, они остались)" % done["skipped"] if done["skipped"] else "",
            "; база была занята, %d не убраны, нажмите ещё раз" % done["left"] if done["left"] else "", done["backup"]))
        return redirect("/deleted?k=order")

    @app.route("/orders/empty/delete", methods=["POST"])
    @login_required
    def orders_empty_delete():
        """«Удалить пустые заказы» of «Ещё» in «Заказы» (the owner 2026-11-26): the right to delete an order (NEEDS «delete»); the confirmation
        counted the list whose sign comes here, so a second press or a list changed meanwhile removes nothing (order_cleanup.delete_empty)."""
        expected = request.form.get("expected", "").strip()
        back = "/orders?v=list" if request.form.get("v") == "list" else "/orders"
        if not expected:
            flash("Откройте «Заказы» ещё раз и нажмите «Удалить пустые заказы».")
            return redirect(back)
        try:
            done = order_cleanup.delete_empty(get_conn(), local_iso(), author(), expected)
        except OrderError as err:
            flash(str(err))
            return redirect(back)
        flash("Удалено пустых заказов: %d%s%s. Вернуть любой можно в «Удалённых»." % (
            done["removed"], " (%d заполнили по ходу, они остались)" % done["skipped"] if done["skipped"] else "",
            "; база была занята, %d не удалены, нажмите ещё раз" % done["left"] if done["left"] else ""))
        return redirect(back)

    @app.route("/orders/km-mark", methods=["GET", "POST"])
    @login_required
    def orders_km_mark_page():
        """«Отметить списание КМ» (km_mark): GET — the field for the numbers; POST — «было → станет» of the numbers pasted, nothing saved."""
        if not has_right("supplier"):
            abort(403)
        text = request.form.get("numbers", "") if request.method == "POST" else ""
        plan = None
        if request.method == "POST":
            try:
                plan = km_mark.preview(get_conn(), text)
            except OrderError as err:
                flash(str(err))
        return render_template("orders_km_mark.html", text=text, plan=plan)

    @app.route("/orders/km-mark/confirm", methods=["POST"])
    @login_required
    def orders_km_mark_run():
        """«Подтвердить»: the orders of the preview get today's date where the mark is still empty (km_mark.apply)."""
        ids = [int(v) for v in request.form.getlist("order") if v.isascii() and v.isdigit()]
        conn = get_conn()
        try:
            done = km_mark.apply(conn, ids, local_now().date().isoformat(), local_iso(), author())
        except OrderError as err:
            flash(str(err))
            return redirect("/orders/km-mark")
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не отмечено. Вставьте номера и нажмите ещё раз.")
            return redirect("/orders/km-mark")
        flash("Списание кодов маркировки отмечено, заказов: %d%s. В Google-таблице «Списание» отметится при ближайшей отправке строк этих заказов." % (
            done["marked"], "".join("; %s: %d" % (name, done[k]) for k, name in (("kept", "уже были отмечены (дата не менялась)"),
                                                                              ("unsold", "шины не проданы, не отмечены")) if done[k])), "ok")
        return redirect("/orders/km?tab=queue" if request.form.get("back") == "km" else "/orders")
