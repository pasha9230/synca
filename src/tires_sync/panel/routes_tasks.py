"""«Задачи» of the panel (the owner 2026-10-31; tasks.py): the page with «Мне», «Поставил я», «Все» (the office only), the filters «Кому»,
«Срок», «Тип»; «Новая задача» with or without an order; «Выполнено» with what came of it and «Отменить»; the sub-section «Выполненные» (?view=done, the
owner 2026-11-04: the same rights and filters, with pages); the block «Задачи» of an order,
a chat and a client card (the same form). Section «Заказы»: to look — «смотреть», to set or close — «менять» (so never the observer nor the
client). A manager of a point is checked here, on the server, not by the buttons only: it sees and closes only the tasks set to itself,
and sets a task only to itself, of an order of its own point or of none (never a chat nor a client)."""
from __future__ import annotations

from flask import abort, flash, jsonify, redirect, render_template, request

from .. import order_call, order_notify, tasks, users
from .common import author, can, current_user, get_conn, hide_purchase, login_required, own_point, safe_path
from .routes_alerts import may_take
from .routes_design import office_page, point_page
from .routes_orders import local_iso

TABS = {"mine": "Мне", "by_me": "Поставил я", "all": "Все"}
POINT_OFFICE = "Офис"                                     # who set or did a point's task, to the point, when the office person has no name
DUES = {"": "Все сроки", "overdue": "Просроченные", "today": "До конца сегодня", "week": "До конца недели"}


def _back(default: str = "/tasks") -> str:
    return safe_path(str(request.form.get("back") or "").strip()[:300]) or default


def is_point() -> bool:
    return own_point() is not None


def may_set() -> bool:
    """Who sets and closes tasks: «менять» in «Заказы» (the office and a point; never the observer nor the client)."""
    return can("orders", "edit")


def _owner(conn) -> str:
    return order_notify.get_owner_login(conn)


def _main(app) -> str:
    return app.config.get("AUTHOR", "")


def _int(name):
    try:
        return int(request.form.get(name) or 0) or None
    except ValueError:
        return None


def _card_point(conn, order_id):
    row = conn.execute("SELECT point_id FROM order_card WHERE id = ?", (order_id,)).fetchone()
    try:
        return int(row[0]) if row and str(row[0] or "").strip() else None
    except ValueError:
        return None


def _mine_as_point(conn, to_set: bool = False) -> list:
    """Whose tasks the person sees and sets as a point: the point manager its own login; the owner or the partner working as a point the
    managers of that point (tasks.listing as_point; the lead 2026-11-02) — to set one (`to_set`), the active ones only."""
    user = current_user()
    if user["as_point"] is None:
        return [user["login"]]
    return tasks.point_managers(conn, user["as_point"], active_only=to_set)


def _filters(conn, args) -> tuple:
    """«Мне / Поставил я / Все», «Кому», «Срок», «Тип» of the page (and of «ко всем по фильтру» of its ticks), each checked."""
    tab = args.get("tab", "mine")
    if tab not in TABS or (tab == "all" and not may_take()):
        tab = "mine"
    to = str(args.get("to", ""))[:40] if not is_point() else ""
    due = args.get("due", "")
    due = due if due in DUES else ""
    kind = args.get("kind", "")
    kind = kind if tasks.known_kind(conn, kind) else ""
    return tab, to, due, kind


def _open_rows(conn, me: str, tab: str, to: str, due: str, kind: str) -> list:
    return tasks.listing(conn, tab=tab, login=me, owner_login=_owner(conn), now=local_iso(), point=is_point(), to=to, due=due, kind=kind,
                         as_point=current_user()["as_point"])


def refusal(conn, task: dict) -> str:
    """Why this person may not close (or extend) the task, else "": one rule for a press on a row and for the ticks (2026-12-16)."""
    if is_point() and task["assignee"] not in _mine_as_point(conn):     # a point closes only its own (as a point: its managers'):
        return "чужая задача"                                           # another's is refused, never even looked at
    from .. import order_autosend
    if is_point() and order_autosend.is_task(task):                  # «Автосообщение клиенту не ушло»: the office's, even if given to a point
        return "задача офиса"
    if not is_point() and not may_take():
        return "нет прав"
    return ""


BULK_MAX = 500                                     # rows at most by one press of the ticks (2026-12-16)
BULK_HOW = {"done": "Выполнено", "cancel": "Отменить", "extend": "Продлить на 2 рабочих дня"}


def _ids(values) -> list:
    found = []
    for value in values:
        try:
            i = int(value)
        except (TypeError, ValueError):
            continue
        if i > 0 and i not in found:
            found.append(i)
    return found


def tally(done: int, skipped: dict) -> str:
    """«Применено N, пропущено M (причина: K; …)» of a press of the ticks."""
    text = "Применено: %d." % done
    if skipped:
        text += " Пропущено: %d (%s)." % (sum(skipped.values()), "; ".join("%s — %d" % (why, n) for why, n in skipped.items()))
    return text


def register(app) -> None:
    def tasks_for(client_id=None, order_id=None, chat_row=None) -> list:
        """The open tasks of the place for the one who looks: a point only its own; late ones known, the names of the assignees."""
        conn, now = get_conn(), local_iso()
        found = tasks.of_place(conn, client_id=client_id, order_id=order_id, chat_row=chat_row,
                               only=_mine_as_point(conn) if is_point() else None)
        for t in found:
            t["late"] = t["due_at"] < now[:16]
            t["assignee_name"] = users.person_name(conn, t["assignee"], _main(app))
        return hide_purchase(found)

    def task_people() -> list:
        conn = get_conn()
        if is_point():
            group = "Точка" if current_user()["as_point"] is not None else "Себе"
            return [{"login": login, "name": users.person_name(conn, login), "group": group} for login in _mine_as_point(conn, to_set=True)]
        return tasks.assignees(conn, _owner(conn), _main(app))

    def task_default(order_id=None, chat_row=None) -> str:
        conn = get_conn()
        me = current_user()["login"]
        if is_point():
            return next(iter(_mine_as_point(conn, to_set=True)), "")
        return tasks.default_assignee(conn, _owner(conn), me, order_id, chat_row)

    def task_kinds(with_hidden: bool = False) -> dict:
        """«Что сделать» of the form (the built-in kinds and the own ones of «Виды задач», hidden ones left out) and the filter «Тип»
        (`with_hidden`: the tasks of a hidden kind are still found)."""
        return tasks.kind_choices(get_conn(), with_hidden)

    app.jinja_env.globals.update(tasks_for=tasks_for, may_task=may_set, task_people=task_people, task_default=task_default,
                                 task_kinds=task_kinds)

    @app.route("/tasks/feed")
    @login_required
    def tasks_feed():
        """For notify.js of the office: the person's own open important tasks (office_notify) — at most 2 rings a working day, or quiet, as
        «Настройки → Уведомления → Мои уведомления» say. A ring taken is kept (task_sound)."""
        from .. import office_notify
        from .routes_team import feed_items, unread_total
        who, conn = current_user()["login"], get_conn()
        items = office_notify.calls(conn, who, local_iso()) + feed_items(conn, who)      # + the new messages of «Сообщения» (№82)
        from .routes_messenger import feed_office
        items += feed_office(conn, who)                                                  # + the points and the B2B clients (2026-12-17)
        from . import nav_hot
        items += nav_hot.feed_items(conn, who)                                           # + the clients handed over (2026-12-24)
        return jsonify({"who": who, "items": items, "team": unread_total(), "hot": nav_hot.counts(), "hot_sec": nav_hot.sections(),
                        "sound": office_notify.hot_sound(conn, who)})

    @app.route("/tasks")
    @login_required
    def tasks_page():
        conn, me = get_conn(), current_user()["login"]
        me = order_notify.task_login(conn, me, _main(app))       # the shared password: the owner's tasks (2026-12-05)
        point = is_point()
        office = may_take()
        tab, to, due, kind = _filters(conn, request.args)
        view = "done" if request.args.get("view") == "done" else ""
        done = None
        if view:
            due = ""                                      # «Срок» says nothing of a done task
            done = tasks.done_listing(conn, tab=tab, login=me, owner_login=_owner(conn), point=point, to=to, kind=kind,
                                      as_point=current_user()["as_point"], page=request.args.get("page", 1, type=int))
            rows = done["rows"]
        else:
            rows = _open_rows(conn, me, tab, to, due, kind)
            from .. import inquiry
            from .. import order_oth
            for t in rows:                                # whom to call: the name and the phone, as the reminder had them
                t["who"], t["phone"] = inquiry._who_called(conn, t)
                t["extend"] = order_oth.can_extend(conn, t)     # «Продлить на 2 рабочих дня» of the task of the return
        from .. import site_api                           # a request «Перезвоните мне» of the site: its card in the row (2026-12-07)
        site = site_api.callbacks_of_tasks(conn, [t["id"] for t in rows]) if not point else {}
        for t in rows:
            t["site"] = site.get(t["id"])
        hide_purchase(rows)
        if done:                                          # «Выполненные» show the note when there is no title
            hide_purchase(rows, "brief")
        names = {}
        own = set(tasks.point_managers(conn, own_point())) if point else set()
        for t in rows:
            for login in (t["assignee"], t["created_by"], t["done_by"]):
                if login not in names:
                    names[login] = users.person_name(conn, login, _main(app))
                    if point and login and login not in own and names[login] == login:
                        names[login] = POINT_OFFICE        # a point never sees an office login (the owner 2026-11-05)
        tabs = {k: v for k, v in TABS.items() if office or k != "all"}
        return render_template(office_page(point_page("tasks.html")), rows=rows, names=names, tab=tab, tabs=tabs, to=to, due=due, kind=kind, dues=DUES,
                               people=task_people(), point=point, view=view, done=done)

    @app.route("/tasks/new", methods=["POST"])
    @login_required
    def task_new():
        if not may_set():
            abort(403)
        conn, me = get_conn(), current_user()["login"]
        f = request.form
        order_id, chat_row, client_id = _int("order_id"), _int("chat_row"), _int("client_id")
        assignee = f.get("assignee", "").strip()
        if is_point():                                   # the point: to itself only (as a point: to its managers), of an order of its
            mine = _mine_as_point(conn, to_set=True)     # own point or of none
            if chat_row or client_id or (assignee and assignee not in mine):
                abort(403)
            if order_id and _card_point(conn, order_id) != own_point():
                abort(403)
            if not mine:
                flash("У точки нет менеджера в панели: задачу поставить некому.", "error")
                return redirect(_back())
            assignee, allowed = assignee or mine[0], set(mine)
        else:
            if not may_take():
                abort(403)
            allowed = {p["login"] for p in tasks.assignees(conn, _owner(conn), _main(app))}
            role = users.get_role(conn, assignee) if assignee else None
            if role and role["role"] == "point":          # a point's manager (the lead's review): an order of its own point or none — never
                if chat_row or client_id or (order_id and _card_point(conn, order_id) != role["point_id"]):   # a chat nor a client
                    flash("Менеджеру точки можно поставить задачу только по заказу его точки или без заказа.", "error")
                    return redirect(_back())
        due = "%sT%s" % (str(f.get("date") or "").strip(), str(f.get("time") or "").strip())
        try:
            tasks.add(conn, kind=f.get("kind", "callback"), title=f.get("title", ""), due_at=due, note=f.get("note", ""), now=local_iso(),
                      author=me, assignee=assignee or None, owner_login=_owner(conn), client_id=client_id, order_id=order_id,
                      chat_row=chat_row, allowed=allowed, journal_author=author())
            flash("Задача поставлена.", "info")
        except tasks.TaskError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect(_back())

    @app.route("/tasks/<int:task_id>/<how>", methods=["POST"])
    @login_required
    def task_close(task_id, how):
        if how not in ("done", "cancel", "extend"):
            abort(404)
        if not may_set():
            abort(403)
        conn, me = get_conn(), current_user()["login"]
        try:
            task = tasks.get(conn, task_id)
        except tasks.TaskError:
            abort(404)
        if refusal(conn, task):
            abort(403)
        try:
            if how == "extend":                                            # «Продлить на 2 рабочих дня»: the task of the return (2026-11-07)
                from .. import order_oth
                due = order_oth.extend_task(conn, task_id, local_iso(), author())
                flash("Задача продлена до %s.%s %s." % (due[8:10], due[5:7], due[11:16]), "info")
            else:
                tasks.close(conn, task_id, how, local_iso(), me, request.form.get("result", ""), journal_author=author())
                flash("Задача выполнена." if how == "done" else "Задача отменена.", "info")
        except tasks.TaskError as err:
            flash(str(err), "error")
        except ValueError as err:                                          # order_oth.OthError
            flash(str(err), "error")
        return redirect(_back())

    @app.route("/tasks/bulk", methods=["POST"])
    @login_required
    def tasks_bulk():
        """The ticks of «Задачи» (the owner 2026-12-16): «Выполнено», «Отменить», «Продлить на 2 рабочих дня» of the ticked tasks, or of all
        the open tasks of the filter (`scope` = "filter": the tab, «Кому», «Срок», «Тип» of the page, read again now). Each task as a press on
        its own row: the same rights (refusal), the same close (tasks.close / order_oth.extend_task), its journal line marked «(массово)»;
        a task that may not be pressed is left with its reason. At most BULK_MAX at a time; «Отменить» asks first (the field `confirm`)."""
        if not may_set():
            abort(403)
        conn, me = get_conn(), current_user()["login"]
        f = request.form
        how = f.get("how", "")
        if how not in BULK_HOW:
            flash("Выберите действие.", "error")
            return redirect(_back())
        if f.get("scope") == "filter":
            tab, to, due, kind = _filters(conn, f)
            ids = [t["id"] for t in _open_rows(conn, order_notify.task_login(conn, me, _main(app)), tab, to, due, kind)]
            rest = max(0, len(ids) - BULK_MAX)
            ids = ids[:BULK_MAX]
        else:
            ids, rest = _ids(f.getlist("ids")), 0
            if len(ids) > BULK_MAX:
                flash("За один раз — не больше %d задач, выбрано %d." % (BULK_MAX, len(ids)), "error")
                return redirect(_back())
        if not ids:
            flash("Не выбрано ни одной задачи.", "error")
            return redirect(_back())
        if how == "cancel" and f.get("confirm") != "yes":            # without the script: the page asks once more, with the number
            return render_template("tasks_bulk_confirm.html", ids=ids, how=how, label=BULK_HOW[how], n=len(ids), back=_back(),
                                   result=f.get("result", ""))
        from .. import order_oth
        now, result, done, skipped = local_iso(), f.get("result", ""), 0, {}
        for task_id in ids:
            try:
                task = tasks.get(conn, task_id)
            except tasks.TaskError:
                skipped["задачи уже нет"] = skipped.get("задачи уже нет", 0) + 1
                continue
            why = refusal(conn, task)
            if not why and (task["done_at"] or task["cancelled_at"]):
                why = "уже закрыта"
            if not why and how == "extend" and not order_oth.can_extend(conn, task):
                why = "продлить нельзя (это не задача возврата или шины уже у водителя)"
            if why:
                skipped[why] = skipped.get(why, 0) + 1
                continue
            try:
                if how == "extend":
                    order_oth.extend_task(conn, task_id, now, author(), mass=True)
                else:
                    tasks.close(conn, task_id, how, now, me, result, journal_author=author(), mass=True)
                done += 1
            except (tasks.TaskError, ValueError) as err:                 # order_oth.OthError is a ValueError
                conn.rollback()
                skipped[str(err).rstrip(".")] = skipped.get(str(err).rstrip("."), 0) + 1
        text = tally(done, skipped)
        if rest:
            text += " Ещё %d по фильтру — нажмите ещё раз (за один раз не больше %d)." % (rest, BULK_MAX)
        flash(text, "info" if done else "error")
        return redirect(_back())
