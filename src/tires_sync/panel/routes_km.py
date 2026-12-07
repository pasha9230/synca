"""«Заказы → Списание КМ» (km_queue, the owner 2026-12-07): «Обзор», «К списанию», «Не реализовано». The owner, the partner and the
operator look (NEEDS: «supplier» or «oth_return»); the owner and the partner mark and take out of the queue («supplier»). A point never."""
from __future__ import annotations

import sqlite3

from flask import abort, flash, redirect, render_template, request

from .. import km_mark, km_queue, order_points as points_store
from ..orders import OrderError
from .common import author, get_conn, has_right, login_required
from .routes_orders import local_iso, local_now

LOOK = ("supplier", "oth_return")                     # the owner, the partner, the operator (NEEDS checks only a POST)
TABS = {"overview": "Обзор", "queue": "К списанию", "unreal": "Не реализовано"}


def _int(value):
    value = str(value or "").strip()
    return int(value) if value.isascii() and value.isdigit() else None


def _filters():
    code = request.args.get("st", "")
    return {"point_id": _int(request.args.get("p")), "code": code if code in km_queue.WON else "", "old": request.args.get("old") == "1",
            "query": request.args.get("q", "").strip()[:60]}


def register(app) -> None:
    @app.route("/orders/km")
    @login_required
    def orders_km_page():
        if not has_right(LOOK):
            abort(403)
        conn = get_conn()
        today = local_now().date()
        tab = request.args.get("tab", "overview")
        tab = tab if tab in TABS else "overview"
        rows = km_queue.queue(conn, today)
        unreal = km_queue.unrealized(conn, today)
        f = _filters()
        shown = km_queue.filtered(rows, **f)
        kind = request.args.get("u", "")
        unreal_shown = [r for r in unreal if r["kind"] == kind] if kind in km_queue.UNREAL else unreal
        return render_template("orders_km.html", tab=tab, tabs=TABS, rows=rows, shown=shown, f=f, total=km_queue.total_bonus(shown),
                               unreal=unreal, unreal_shown=unreal_shown, kind=kind if kind in km_queue.UNREAL else "",
                               counts=km_queue.unreal_counts(unreal), view=km_queue.overview(rows, unreal), bonus_text=km_queue.bonus_text,
                               points=points_store.list_points(conn), skipped=km_queue.skipped(conn), old_days=km_queue.OLD_DAYS)

    @app.route("/orders/km/export")
    @login_required
    def orders_km_export():
        if not has_right(LOOK):
            abort(403)
        try:
            data = km_queue.export(km_queue.filtered(km_queue.queue(get_conn(), local_now().date()), **_filters()))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl.")
            return redirect("/orders/km?tab=queue")
        resp = app.response_class(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp.headers["Content-Disposition"] = 'attachment; filename="km-%s.xlsx"' % local_now().date().isoformat()
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/orders/km/mark", methods=["POST"])
    @login_required
    def orders_km_mark_ids():
        """«Отметить списание» of the ticked orders: the same «было → станет» as the numbers pasted; nothing saved until «Подтвердить»."""
        ids = [i for i in (_int(v) for v in request.form.getlist("order")) if i]
        if not ids:
            flash("Отметьте галочками заказы.")
            return redirect("/orders/km?tab=queue")
        return render_template("orders_km_mark.html", text="", plan=km_mark.preview_ids(get_conn(), ids), back="/orders/km?tab=queue")

    @app.route("/orders/km/skip", methods=["POST"])
    @login_required
    def orders_km_skip():
        ids = [i for i in (_int(v) for v in request.form.getlist("order")) if i]
        conn = get_conn()
        try:
            done = km_queue.skip(conn, ids, request.form.get("reason", ""), local_iso(), author())
        except OrderError as err:
            flash(str(err))
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            flash("Убрано из очереди: %d. Причина записана в журнал заказа." % done, "ok")
        return redirect("/orders/km?tab=queue")

    @app.route("/orders/km/unskip/<int:card_id>", methods=["POST"])
    @login_required
    def orders_km_unskip(card_id):
        if km_queue.unskip(get_conn(), card_id, local_iso(), author()):
            flash("Заказ №%d снова в очереди «К списанию»." % card_id, "ok")
        return redirect("/orders/km?tab=queue")
