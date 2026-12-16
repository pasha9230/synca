"""«Аналитика»: the sales and the profit of a period (only with the money right), the funnel «chat → order → issued» whole and by a slice,
the time on the stages and the orders stuck now. Read only: the figures are those of analytics.py."""
from __future__ import annotations

from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request

from .. import analytics, analytics_export as anl_export, order_report
from . import export_view
from .common import get_conn, has_right, now

SLICE_NAMES = {"": "Целиком", "source": "По источнику", "account": "По аккаунту Авито", "responsible": "По ответственному", "point": "По точке"}


def register(app) -> None:
    def _args():
        local = (now() + timedelta(hours=3)).replace(tzinfo=None)
        today = local.date()
        start, end = request.args.get("from", "").strip()[:10], request.args.get("to", "").strip()[:10]
        try:
            start, end = date.fromisoformat(start).isoformat(), date.fromisoformat(end).isoformat()
            if start > end:
                start, end = end, start
        except ValueError:
            start, end = (today - timedelta(days=29)).isoformat(), today.isoformat()
        by = request.args.get("by", "")
        return local, start, end, (by if by in analytics.SLICES else "")

    @app.route("/analytics/export")
    def analytics_export():
        """«Выгрузить» of a table of the page (`tb`: points, funnel, handed, times) for its period and slice (export_any, 2026-12-16)."""
        key = request.args.get("tb", "")
        if key not in anl_export.ANALYTICS:
            abort(404)
        if key == "points" and not has_right("money"):
            abort(403)                                                    # the page shows it only with the money right
        conn = get_conn()
        local, start, end, by = _args()
        if key == "points":
            make = lambda: anl_export.points_rows(analytics.money(conn, start, end))
        elif key == "funnel":
            make = lambda: anl_export.funnel_rows(analytics.funnel(conn, start, end, by or None), SLICE_NAMES[by])
        elif key == "handed":
            make = lambda: anl_export.handed_rows(analytics.handed_funnel(conn, start, end))
        else:
            make = lambda: anl_export.times_rows(analytics.stage_times(conn, start, end, local.isoformat(timespec="seconds")))
        try:
            return export_view.send(anl_export.ANALYTICS[key], lambda fields: make())
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect("/analytics")

    @app.route("/analytics")
    def analytics_page():
        conn = get_conn()
        local, start, end, by = _args()
        return render_template("analytics.html", start=start, end=end, by=by, slices=SLICE_NAMES,
                               money=analytics.money(conn, start, end) if has_right("money") else None,
                               labels=order_report.share_labels(conn),
                               funnel=analytics.funnel(conn, start, end, by or None),
                               handed=analytics.handed_funnel(conn, start, end),
                               times=analytics.stage_times(conn, start, end, local.isoformat(timespec="seconds")),
                               xport={key: export_view.window(spec, "/analytics/export", [("tb", key), ("from", start), ("to", end), ("by", by)])
                                      for key, spec in anl_export.ANALYTICS.items() if key != "points" or has_right("money")})
