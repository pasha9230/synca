"""«Уведомления точек» and «Сводки» of a point (the owner 2026-11-25; tires_sync.point_notify has the rules).

The point: /my-point/notify switches its own notifications (off: who does it, a name, is required), /my-point/notify/ask counts one ask
«Разрешите уведомления» (notify.js shows it only when the server says yes), /my-point/notify/answer records what the browser answered,
/my-point/notices is «Сводки» (the week, the return today, the office's tasks with «Прочитал» / «Выполнено», the alerts of the point).
Its own point only (own_point); nothing of the purchase or the prices.

The office: /points/notify (section «Заказы»: to look «смотреть», to switch «менять» — never a point, the observer only looks) lists the
points with their state, switches them, and shows the history of the switches and of the points' actions on «Сводки», by point and days."""
from __future__ import annotations

from datetime import date

from flask import abort, current_app, flash, g, jsonify, redirect, render_template, request

from .. import order_points as points, order_report, point_notify as pn, point_summary as ps, tasks, users
from . import income_view
from .common import author, can, current_user, get_conn, has_right, login_required, now_iso, own_point, safe_path
from .routes_design import point_page
from .routes_orders import local_iso

POINT_OFFICE = "Офис"


def _day(value) -> str:
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def _back(default: str) -> str:
    return safe_path(str(request.form.get("back") or "").strip()[:300]) or default


def _real_point() -> bool:
    """A manager of a point signed in as itself (not the owner or the partner working as a point): only it is asked for the browser."""
    user = current_user()
    return user["role"] == "point" and user["as_point"] is None


def notice_marks(point_id=None) -> dict:
    """The marks of the button «Сводки» (point_notify.marks) of `point_id`, the person's own point by default; once per request."""
    pid = own_point() if point_id is None else point_id
    cache = g.setdefault("notice_marks", {})
    if pid not in cache:
        cache[pid] = pn.marks(get_conn(), pid, local_iso()[:10])
    return cache[pid]


SWITCH_ROLES = ("owner", "partner", "chats")      # the owner 2026-11-26: the admin and the operator switch «Другие точки» and «Доход» of the points


def _may_switch_points() -> bool:
    return current_user()["role"] in SWITCH_ROLES and can("orders", "edit")


def _compare(conn, point_id, now: str, issued) -> dict:
    """«Другие точки» of «Сводки»: every point's counts of the last week or this period (?period=week), the names and the numbers only."""
    today = now[:10]
    period = "week" if request.args.get("period") == "week" else "month"
    first = ps.month_start(now)
    start, end = pn.last_week(today) if period == "week" else (first, today)
    found = {}

    def issued_of(pid):
        if pid not in found:
            found[pid] = issued(conn, pid, today)
        return found[pid]
    from .. import b2b_methods
    skip = b2b_methods.point_ids(conn)                     # a B2B client's point is not one of «Другие точки» (2026-12-10)
    rows = ps.compare(conn, [p for p in points.list_points(conn) if p["id"] not in skip], start, end, issued_of, point_id)
    return {"period": period, "cmp_start": start, "cmp_end": end, "cmp_rows": rows, "month_name": ps.month_name(first)}


SETTINGS = "/settings/notify#points-notify"      # «Уведомления точек» live in «Настройки → Уведомления» (the owner 2026-11-26)


def notify_values(conn) -> dict:
    """The block «Уведомления точек» and «Что видят точки» of «Настройки → Уведомления»: every point's state, who may switch what."""
    states = [dict(p, notify=pn.state(conn, p["id"])) for p in points.list_points(conn)]
    return {"states": states, "may_switch": can("orders", "edit"), "compare_on": ps.compare_shown(conn),
            "income_on": order_report.income_shown(conn), "points_switch": _may_switch_points()}


def _old_address() -> str:
    """The old page /points/notify (2026-11-25): its history (?p, ?from, ?to, ?kind) is «Настройки → История → Точки», the rest the block."""
    from urllib.parse import urlencode
    if not any(request.args.get(k) for k in ("from", "to", "kind")) or not can("users"):
        return SETTINGS
    wanted = {"p": request.args.get("p", ""), "from": _day(request.args.get("from")), "to": _day(request.args.get("to")),
              "k": request.args.get("kind", "") if request.args.get("kind", "") in pn.KINDS else ""}
    return "/history/points?" + urlencode({k: v for k, v in wanted.items() if v})


def register(app) -> None:
    app.jinja_env.globals["notice_marks"] = notice_marks
    app.jinja_env.globals["returns_mark"] = pn.RETURNS_MARK

    @app.route("/my-point/notify", methods=["POST"])
    @login_required
    def mypoint_notify():
        """«Выключить» / «Включить» of «Рабочее место»: the point's own notifications; off needs the name of who does it."""
        point_id = own_point()
        if point_id is None:
            abort(403)
        on = request.form.get("on") == "1"
        conn = get_conn()
        try:
            pn.switch(conn, point_id, on, local_iso(), author(), request.form.get("who", ""), request.form.get("reason", ""), by_point=True)
            flash("Уведомления включены." if on else "Уведомления выключены. Включить их снова можно здесь же.", "info")
        except pn.NotifyError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect(_back("/my-point"))

    @app.route("/my-point/notify/tasks", methods=["POST"])
    @login_required
    def mypoint_notify_tasks():
        """The point's own switch of the sound of the office's tasks (task_sound, the owner 2026-11-28): at most 3 rings a working day."""
        point_id = own_point()
        if point_id is None or not _real_point():
            abort(403)
        from .. import task_sound
        on = task_sound.point_put(get_conn(), point_id, request.form.get("on") == "1")
        flash("Звук задач от офиса включён: не чаще 3 раз в день, в рабочее время." if on else "Звук задач от офиса выключен. Задачи видны в «Сводках».", "info")
        return redirect(_back("/my-point"))

    @app.route("/my-point/notify/ask", methods=["POST"])
    @login_required
    def mypoint_notify_ask():
        """notify.js is about to show «Разрешите уведомления»: yes while the point's notifications are on and the person has asks left today."""
        point_id = own_point()
        if point_id is None or not _real_point():
            return jsonify({"ok": False, "left": 0})
        conn = get_conn()
        if not pn.enabled(conn, point_id):
            return jsonify({"ok": False, "left": 0})
        now = local_iso()
        done = pn.ask(conn, current_user()["login"], now)
        return jsonify({"ok": done, "left": pn.asks_left(conn, current_user()["login"], now)})

    @app.route("/my-point/notify/answer", methods=["POST"])
    @login_required
    def mypoint_notify_answer():
        """What the browser answered the ask (granted / denied): one record per person and answer a day."""
        point_id = own_point()
        answer = {"granted": "allowed", "denied": "refused"}.get(request.form.get("permission", ""))
        if point_id is None or not _real_point() or answer is None:
            return jsonify({"ok": False})
        conn, now, who = get_conn(), local_iso(), author()
        if conn.execute("SELECT 1 FROM point_event WHERE point_id = ? AND kind = ? AND author = ? AND at >= ?", (point_id, answer, who, now[:10])).fetchone() is None:
            pn.record(conn, now, point_id, answer, who)
        return jsonify({"ok": True})

    @app.route("/my-point/notices")
    @login_required
    def mypoint_notices():
        """«Сводки»: the last week, the return today, the office's tasks, the state of the notifications and the alerts of the point."""
        from .routes_mypoint import ALERTS_READ, _issued, _point_id
        conn = get_conn()
        point_id = _point_id(conn)
        try:
            point = points.get_point(conn, point_id) if point_id is not None else None
        except points.PointError:
            abort(403)
        now = local_iso()
        today = now[:10]
        compare_on = ps.compare_shown(conn)
        tab = "others" if request.args.get("tab") == "others" and compare_on else "mine"
        values = {"point": point, "choose": own_point() is None, "points": points.list_points(conn) if own_point() is None else [],
                  "user": current_user(), "week": None, "returns": [], "office_tasks": [], "alerts": [], "notify": pn.state(conn, point_id),
                  "can_switch": own_point() is not None, "tab": tab, "compare_on": compare_on, "act": [],
                  "late_days": ps.LATE_DAYS, "moving_hours": ps.MOVING_HOURS, "on_time_days": ps.ON_TIME_DAYS}
        if point is not None and tab == "others":
            return render_template(point_page("mypoint_notices.html"), **values, **_compare(conn, point_id, now, _issued))
        if point is not None:
            start, end = pn.last_week(today)
            first = ps.month_start(now)                                         # the period: from the 1st day 08:00
            issued = _issued(conn, point_id, today)
            week = dict(ps.counts(conn, point_id, start, end, issued), start=start, end=end)
            month = dict(ps.counts(conn, point_id, first, today, issued), start=first, end=today, name=ps.month_name(first))
            show_money = order_report.income_shown(conn) if own_point() is not None else has_right("money")
            kpi = rubles = None
            if show_money or today >= order_report.KPI_FROM:                    # one count of the report: the KPI and the sums
                report = order_report.build(conn, min(start, first[:10]), today)   # the count is by days: the calendar month
                if today >= order_report.KPI_FROM:
                    kpi = income_view._kpi(report, conn, point_id, today[:7], today)
                if show_money:
                    rubles = ps.money(conn, point_id, {"week": (start, end), "month": (first[:10], today)}, report)
            values.update(month=month, kpi=kpi, rubles=rubles, kpi_from=order_report.KPI_FROM, show_money=show_money,
                          act=ps.to_act(conn, point_id, now))
            found = pn.office_tasks(conn, point_id, today)
            own = set(tasks.point_managers(conn, point_id))
            main = current_app.config.get("AUTHOR", "")
            for t in found:
                name = users.person_name(conn, t["created_by"], main)
                t["from"] = POINT_OFFICE if name == t["created_by"] and t["created_by"] not in own else name     # never an office login
                t["late"] = t["due_at"] < now[:16]
            alerts = [n for n in points.notes(conn, point_id, limit=ALERTS_READ) if n["kind"] == "alert"][:points.NOTES_SHOWN] if points.in_panel(point) else []
            if alerts and own_point() is not None:                              # the alerts opened here are seen (as ?notes=1 of «Рабочее место»)
                try:
                    points.mark_seen(conn, point_id, max(n["at"] for n in alerts))
                except Exception:                                                # noqa: BLE001 - a busy base: the page still opens
                    conn.rollback()
            values.update(week=week, returns=pn.returns_today(conn, point_id, today), office_tasks=found, alerts=alerts)
        return render_template(point_page("mypoint_notices.html"), **values)

    @app.route("/my-point/notices/task/<int:task_id>/<how>", methods=["POST"])
    @login_required
    def mypoint_notice_task(task_id, how):
        """«Прочитал» / «Выполнено» of a task of the office on «Сводки»: its own point's only; both are recorded."""
        if how not in ("read", "done"):
            abort(404)
        point_id = own_point()
        if point_id is None:
            abort(403)
        conn, now = get_conn(), local_iso()
        task = pn.office_task(conn, point_id, task_id, now[:10])
        if task is None:                                                        # another point's, the point's own or closed: not here
            abort(404)
        if how == "read":
            if pn.mark_read(conn, point_id, task, now, author()):
                flash("Отмечено: задача прочитана.", "info")
        else:
            try:
                tasks.close(conn, task_id, "done", now, current_user()["login"], request.form.get("result", ""), journal_author=author())
                pn.record(conn, now, point_id, "task_done", author(), text=pn.task_text(task), task_id=task_id)
                flash("Задача выполнена.", "info")
            except tasks.TaskError as err:
                flash(str(err), "error")
        return redirect("/my-point/notices")

    @app.route("/points/notify", methods=["GET", "POST"])
    @login_required
    def points_notify():
        """«Уведомления точек» of the office: «Выключить» / «Включить» and the two switches of «Что видят точки» (POST); the page itself is now
        the block of «Настройки → Уведомления» and the history «Настройки → История → Точки» (GET: the old address leads there)."""
        if own_point() is not None:
            abort(403)
        conn = get_conn()
        what = request.form.get("what") if request.method == "POST" else None
        if what in ("compare", "income"):                                   # the two switches of the points: SWITCH_ROLES
            if not _may_switch_points():
                abort(403)
            on = request.form.get("on") == "1"
            if what == "compare" and ps.set_compare_shown(conn, on, now_iso(), author()):
                flash("Точки видят вкладку «Другие точки» в «Сводках»." if on else "Вкладка «Другие точки» скрыта от точек.", "info")
            if what == "income" and order_report.set_income_shown(conn, on, now_iso(), author()):
                conn.commit()
                flash("Точки видят страницу «Доход»." if on else "Страница «Доход» скрыта от точек.", "info")
            return redirect(SETTINGS)
        if request.method == "POST":
            try:
                point_id = int(request.form.get("p") or 0)
            except ValueError:
                abort(400)
            on = request.form.get("on") == "1"
            try:
                pn.switch(conn, point_id, on, local_iso(), author(), request.form.get("who", "") or users.person_name(conn, current_user()["login"],
                          current_app.config.get("AUTHOR", "")), request.form.get("reason", ""))
                flash("Уведомления точки включены." if on else "Уведомления точки выключены.", "info")
            except pn.NotifyError as err:
                conn.rollback()
                flash(str(err), "error")
            return redirect(_back(SETTINGS))
        return redirect(_old_address())
