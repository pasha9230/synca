"""«Календарь» (the owner 2026-12-01; due_calendar.py): the month, the week or the day of every date the panel keeps, and the lists
«Сегодня» / «Просрочено». Only reads: a new event is a task of «Задачи» (the same form, its own checks in routes_tasks). Section «Заказы»
(«смотреть»); a point sees its own (common.POINT_PAGES), the money as «Выплаты точкам» / «Финансы»."""
from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from flask import render_template, request

from .. import connections, due_calendar as cal, order_notify, order_points, tasks, users
from .common import can, current_user, get_conn, has_right, hide_purchase, login_required, own_point
from .routes_alerts import may_take
from .routes_design import point_page
from .routes_orders import local_iso

VIEWS = {"month": "Месяц", "week": "Неделя", "day": "День"}
MONTHS = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
FINANCE_ROLES = ("owner", "partner")              # routes_finance.ROLES


def scope(conn) -> cal.Scope:
    user = current_user()
    money = can("analytics") and has_right("money")
    return cal.Scope(login=user["login"], owner_login=order_notify.get_owner_login(conn), point=own_point(), as_point=user["as_point"],
                     office=may_take(), money=money, finance=money and user["role"] in FINANCE_ROLES)


def _int(name):
    value = str(request.args.get(name, "")).strip()
    return int(value) if value.isdigit() else None


def _day(text: str, today: str) -> str:
    try:
        return date.fromisoformat(str(text or "")[:10]).isoformat()
    except ValueError:
        return today


def register(app) -> None:
    @app.route("/calendar")
    @login_required
    def calendar_page():
        conn, now = get_conn(), local_iso()
        today = now[:10]
        sc = scope(conn)
        point = sc.point is not None
        view = request.args.get("view", "month")
        view = view if view in VIEWS else "month"
        day = _day(request.args.get("day", ""), today)
        allowed = sc.types()
        chosen = [t for t in request.args.getlist("t") if t in allowed]
        f = cal.Filters(types=chosen, person="" if point else str(request.args.get("who", ""))[:40],
                        point=None if point else _int("point"), account=None if point else _int("account"))
        start, end = cal.span(view, day)
        found = cal.events(conn, start, end, now, sc, f)
        days = cal.by_day(found, start, end)
        today_list = [e for e in found if e["day"] == today] if start <= today <= end else \
            cal.events(conn, today, today, now, sc, f)
        late = cal.overdue(conn, now, sc, f)
        for shown in (found, today_list, late):
            hide_purchase(shown)
        people, points, accounts = [], [], []
        if not point:
            people = [{"login": p["login"], "name": p["name"]} for p in tasks.assignees(conn, sc.owner_login, app.config.get("AUTHOR", ""))]
            points = order_points.list_points(conn)
            accounts = [{"id": a["id"], "name": a["name"]} for a in connections.list_accounts(conn)]
        names = {}
        if not point:
            for e in found + late + today_list:
                if e["person"] and e["person"] not in names:
                    names[e["person"]] = users.person_name(conn, e["person"], app.config.get("AUTHOR", ""))
        keep = {"view": view, "day": day, "who": f.person, "point": f.point or "", "account": f.account or ""}
        query = [(k, v) for k, v in keep.items() if v] + [("t", t) for t in chosen]

        def link(**changed) -> str:
            data = dict(keep, **changed)
            return "/calendar?" + urlencode([(k, v) for k, v in data.items() if v] + [("t", t) for t in chosen])

        d = date.fromisoformat(day)
        if view == "month":
            heading = "%s %d" % (MONTHS[d.month - 1], d.year)
        elif view == "week":
            heading = "%s.%s – %s.%s.%s" % (start[8:10], start[5:7], end[8:10], end[5:7], end[:4])
        else:
            heading = "%s, %s.%s.%s" % (WEEKDAYS[d.weekday()], day[8:10], day[5:7], day[:4])
        return render_template(point_page("calendar.html"), view=view, views=VIEWS, day=day, today=today, start=start, end=end,
                               days=days, weekdays=WEEKDAYS, heading=heading, month=d.month, today_list=today_list, late=late,
                               types={k: cal.TYPES[k] for k in allowed}, chosen=chosen, f=f, people=people, points=points,
                               accounts=accounts, names=names, point=point, link=link, back="/calendar?" + urlencode(query),
                               prev=link(day=cal.step(view, day, -1)), next=link(day=cal.step(view, day, 1)), now=now[:16])
