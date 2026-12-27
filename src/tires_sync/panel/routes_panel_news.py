"""«Команда → Новости для панелей» (panel_news.py, the owner 2026-12-27).

The office (/team/news…): the function «panel_news» of «Роли и права» — asked in every handler here, for a look too, not by the menu only;
never a point, a client or a driver, nor «Работать как …». A news goes out in two steps: the form, then the page «Проверьте» with the look
on a phone and on a computer and the names; only its button writes (form_once: a double press is one news).

The panels (/panel-news…): who is signed in opens and closes one's own news only — any other number answers 404. The office «Работать
как …» sees what that person sees, and leaves no mark: the marks are of the login signed in, as itself. The author is never sent there."""
from __future__ import annotations

import hashlib
import logging
import sqlite3
from datetime import timedelta

from flask import abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for

from .. import b2b_methods, export_any, form_once, order_points, panel_news as pn, users
from . import export_view
from .common import author, current_user, get_conn, has_right, local_today, login_required, once, once_answer, once_field
from .routes_orders import local_iso

log = logging.getLogger(__name__)
PANELS = ("point", "client", "driver")
DEFAULT_DAYS = 7
BUSY = "База была занята, ничего не изменено. Нажмите ещё раз."
FIELDS = ("title", "subtitle", "body", "date_from", "date_to", "again", "ver")
DONE = {"stop": "Снято", "resume": "Возвращено", "extend": "Продлено", "delete": "Удалено"}
SEEN_WORDS = {"none": "не видели", "seen": "увидели, не закрыли", "closed": "закрыли"}

LIST_X = export_any.Spec("panel_news", "Новости для панелей", (
    export_any.Field("title", "Заголовок", width=40), export_any.Field("subtitle", "Подзаголовок", width=40), export_any.Field("body", "Текст", width=60),
    export_any.Field("status", "Состояние"), export_any.Field("date_from", "Действует с", width=12), export_any.Field("date_to", "По", width=12),
    export_any.Field("to", "Кому", width=40), export_any.Field("total", "Получателей", width=12), export_any.Field("seen", "Увидели", width=10),
    export_any.Field("closed", "Закрыли", width=10), export_any.Field("by", "Кто отправил", export_any.OFFICE, 22),
    export_any.Field("at", "Когда отправлена", width=18)), filename="panel-news")
REPORT_X = export_any.Spec("panel_news_seen", "Кто увидел новость", (
    export_any.Field("name", "Имя", width=30), export_any.Field("where", "Где", width=40), export_any.Field("state", "Состояние", width=20),
    export_any.Field("seen_at", "Увидел", width=18), export_any.Field("closed_at", "Закрыл", width=18)), filename="panel-news-seen")


def may_send() -> bool:
    """The tab «Новости для панелей» and all of its pages."""
    user = current_user()
    return bool(user["login"]) and user["role"] not in PANELS and not user["acting"] and has_right(pn.RIGHT)


def _need() -> None:
    if not may_send():
        abort(403)


def _who(conn, login: str) -> str:
    return users.person_name(conn, login, current_app.config.get("AUTHOR", ""))


def _today() -> str:
    return local_today().isoformat()


# ---- the panels ------------------------------------------------------------------------------------------------------------------------------

def _persons(conn) -> tuple:
    """(whose news to show, the login to mark): of the person signed in; «Работать как …» — of whom one works as, nobody to mark."""
    user = current_user()
    if user["role"] not in PANELS:
        return [], ""
    if user["as_point"] is not None:                        # the point, not a person: what any of its managers gets
        point = user["as_point"]
        group = "b2b" if point in b2b_methods.point_ids(conn) else "points"
        nobody = {"login": "", "name": "", "group": group, "place": "", "company_id": 0, "company": "", "point_id": point}
        return [p for p in pn.audience(conn) if p["point_id"] == point] or [nobody], ""
    if user["acting"]:
        return pn.audience(conn, user["login"]), ""
    login = session.get("user") or ""                       # a person of a B2B company: one's own login, not its point's
    return pn.audience(conn, login), login


def mine() -> dict:
    """{"rows", "fresh", "marks", "key"}: the news of the panel now, once per request. A failure never breaks a page."""
    def compute():
        nothing = {"rows": [], "fresh": 0, "marks": False, "key": ""}
        try:
            if not session.get("user") or current_user()["role"] not in PANELS:
                return nothing
            conn, today = get_conn(), _today()
            if not pn.any_now(conn, today):
                return nothing
            persons, login = _persons(conn)
            rows = pn.for_people(conn, persons, today, login)
            who = "%s|%s" % (session["user"], login or ",".join([current_user()["acting"]] + [p["login"] for p in persons]))
            return {"rows": rows, "fresh": sum(1 for r in rows if r["fresh"]) if login else 0, "marks": bool(login),
                    "key": hashlib.sha256(who.encode("utf-8")).hexdigest()[:12]}         # whose memory of the tab it is: no login in the page
        except Exception:
            log.exception("panel news failed")
            return nothing
    return once(("panel_news_mine",), compute)


def bell_items() -> list:
    """The rows of the bell of a point (/alerts/feed): every news that lasts, the closed ones too."""
    return [{"id": "news-%d" % r["id"], "news": r["id"], "order_id": None, "level": "yellow" if r["fresh"] else "green", "client": "", "title": r["title"],
             "text": r["subtitle"] or " ".join(r["body"].split())[:160], "action": "", "details": "Новость", "more": 0,
             "at": "по %s.%s" % (r["date_to"][8:10], r["date_to"][5:7]), "href": "/panel-news#n-%d" % r["id"]} for r in mine()["rows"]]


def register(app) -> None:
    app.jinja_env.globals.update(panel_news_mine=mine, may_panel_news=may_send)

    @app.route("/panel-news")
    @login_required
    def panel_news_page():
        if current_user()["role"] not in PANELS:
            return redirect("/team/news" if may_send() else "/")
        frame = {"client": "shop_base.html", "driver": "driver_base.html"}.get(current_user()["role"], "base.html")
        return render_template("panel_news_mine.html", frame=frame, mine=mine(), tab="")

    def _mark(news_id: int, closed: bool):
        conn = get_conn()
        if current_user()["role"] not in PANELS:
            abort(404)
        persons, login = _persons(conn)
        if not any(r["id"] == news_id for r in pn.for_people(conn, persons, _today())):
            abort(404)                                      # not one's own, not there, not today
        row = pn.get(conn, news_id)
        if login and row:                                   # «Работать как …»: looked at, nothing written
            try:
                pn.mark(conn, row, login, request.form.get("round"), closed, local_iso())
            except sqlite3.OperationalError:                # the base is busy: the page asks again at the next opening
                conn.rollback()
                return jsonify({"ok": False}), 503
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify({"ok": True})
        return redirect("/panel-news")

    @app.route("/panel-news/<int:news_id>/seen", methods=["POST"])
    @login_required
    def panel_news_seen(news_id):
        return _mark(news_id, False)

    @app.route("/panel-news/<int:news_id>/close", methods=["POST"])
    @login_required
    def panel_news_close(news_id):
        return _mark(news_id, True)

    # ---- the office --------------------------------------------------------------------------------------------------------------------------

    def _or_404(conn, news_id) -> dict:
        row = pn.get(conn, news_id)
        if row is None:
            abort(404)
        return row

    def _tab() -> str:
        got = request.values.get("tab", "")
        return got if got in pn.TABS else "active"

    def _form(conn, values: dict, to: set, news_id=0, error="", field="", code=200):
        people = pn.audience(conn)
        kept = pn.targets_of(conn, [news_id])[news_id] if news_id else []
        away = [{"value": pn.target_value(t), "name": pn.label(conn, [t], people)} for t in pn.away(to, people, kept)]
        page = render_template("panel_news_form.html", v=values, to=to, away=away, news_id=news_id, error=error, bad=field, groups=pn.tree(conn, people),
                               total=len(people), pn=pn, today=_today())
        return page, code

    @app.route("/team/news")
    @login_required
    def team_news_page():
        _need()
        rows, tab = pn.listing(get_conn(), _today()), _tab()
        counts = {k: sum(1 for r in rows if r["tab"] == k) for k in pn.TABS}
        return render_template("panel_news.html", rows=[r for r in rows if r["tab"] == tab], tab=tab, tabs=pn.TABS, counts=counts, status=pn.STATUS,
                               today=_today(), xport=export_view.window(LIST_X, "/team/news/export"))

    @app.route("/team/news/export")
    @login_required
    def team_news_export():
        _need()
        conn, tab = get_conn(), _tab()
        dt = app.jinja_env.filters["dt"]
        rows = [r for r in pn.listing(conn, _today()) if r["tab"] == tab]
        try:
            return export_view.send(LIST_X, lambda fields: [dict(r, status=pn.STATUS[r["status"]], by=_who(conn, r["created_by"]),
                                                                 at=dt(r["created_at"])) for r in rows], name="panel-news-" + tab)
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.", "error")
            return redirect("/team/news?tab=" + tab)

    @app.route("/team/news/new")
    @login_required
    def team_news_new():
        _need()
        conn, day = get_conn(), local_today()
        values = {"title": "", "subtitle": "", "body": "", "date_from": day.isoformat(), "date_to": (day + timedelta(days=DEFAULT_DAYS)).isoformat()}
        to, copy = set(), request.args.get("copy", type=int)
        if copy:                                            # «Повторить»: the words and the people of that news, new days
            row = _or_404(conn, copy)
            values.update({k: row[k] for k in ("title", "subtitle", "body")})
            to = {pn.target_value(t) for t in pn.targets_of(conn, [copy])[copy]}
        return _form(conn, values, to)

    @app.route("/team/news/<int:news_id>/edit")
    @login_required
    def team_news_edit(news_id):
        _need()
        conn = get_conn()
        row = _or_404(conn, news_id)
        return _form(conn, dict(row, ver=row["updated_at"]), {pn.target_value(t) for t in pn.targets_of(conn, [news_id])[news_id]}, news_id)

    def _checked(conn, news_id: int, people: list):
        """(the news of the form, None) or (None, the form again with what is wrong)."""
        old = _or_404(conn, news_id) if news_id else None
        try:
            return pn.clean(request.form, people, _today(), old, pn.targets_of(conn, [news_id])[news_id] if news_id else ()), None
        except pn.NewsError as err:
            return None, _form(conn, {k: request.form.get(k, "") for k in FIELDS}, set(request.form.getlist("to")), news_id, str(err), err.field, 400)

    def _names_mark(got: list) -> str:
        """The number and the very people shown on «Проверьте»: another list is shown again before it is written."""
        return "%d-%s" % (len(got), hashlib.sha256("|".join(sorted(p["login"] for p in got)).encode("utf-8")).hexdigest()[:16])

    def _hidden_why(row, date_to: str) -> str:
        """Why nobody sees the news even when it is saved: "stopped", "past", "" — it is seen."""
        return "stopped" if row and row["stopped_at"] else "past" if date_to < _today() else ""

    def _check_page(conn, news_id, data, people, moved=False):
        got = pn.who(data["targets"], people)
        away = pn.away([pn.target_value(t) for t in data["targets"]], people, data["targets"])
        groups = [(title, [p for p in got if p["group"] == key]) for key, title in pn.GROUPS.items() if key != "all"]
        return render_template("panel_news_check.html", d=data, news_id=news_id, people=got, groups=[g for g in groups if g[1]], moved=moved,
                               whom=pn.label(conn, data["targets"], people, 6), to=[pn.target_value(t) for t in data["targets"]],
                               open_groups=any(t[0] != "login" for t in data["targets"]), later=data["date_from"] > _today(), once=once_field(),
                               names=_names_mark(got), away=pn.label(conn, away, people, 6) if away else "",
                               why=_hidden_why(pn.get(conn, news_id) if news_id else None, data["date_to"]))

    @app.route("/team/news/check", methods=["POST"])
    @login_required
    def team_news_check():
        _need()
        conn, news_id = get_conn(), request.form.get("news_id", 0, type=int)
        if request.form.get("how") == "back":               # «Вернуться к правке»: what was typed, nothing written
            if news_id:
                _or_404(conn, news_id)
            return _form(conn, {k: request.form.get(k, "") for k in FIELDS}, set(request.form.getlist("to")), news_id)
        people = pn.audience(conn)
        data, again = _checked(conn, news_id, people)
        return again or _check_page(conn, news_id, data, people)

    @app.route("/team/news/save", methods=["POST"])
    @login_required
    def team_news_save():
        """The one place that sends. The people must be the ones shown on «Проверьте»: when they changed, the page is shown again."""
        _need()
        conn, news_id = get_conn(), request.form.get("news_id", 0, type=int)
        people = pn.audience(conn)
        data, again = _checked(conn, news_id, people)
        if again:
            return again
        key = form_once.of(request.form)
        got = pn.who(data["targets"], people)
        n = len(got)
        if request.form.get("people") != _names_mark(got):
            return _check_page(conn, news_id, data, people, moved=True)
        try:
            if news_id:
                changed = pn.save(conn, news_id, data, people, local_iso(), author(), key)
                why = _hidden_why(pn.get(conn, news_id), data["date_to"])
                tail = {"stopped": " Она снята, её никто не видит: чтобы показать, нажмите «Вернуть».",
                        "past": " Её срок закончился, никто её не видит."}.get(why, " Её снова увидят все получатели." if data["again"] else "")
                flash("Новость сохранена." + tail if changed else "Изменений нет.", "info" if why and changed else "ok")
            else:
                news_id = pn.create(conn, data, people, local_iso(), author(), key)
                flash("Новость запланирована: появится %s.%s, получателей сейчас %d." % (data["date_from"][8:10], data["date_from"][5:7], n)
                      if data["date_from"] > _today() else "Новость отправлена. Получателей: %d. Увидят, когда откроют панель." % n, "ok")
        except form_once.Repeated as err:
            once_answer(err)
            return redirect("/team/news")
        except pn.NewsError as err:
            flash(str(err), "error")
            return redirect("/team/news")
        except sqlite3.OperationalError:
            conn.rollback()
            flash(BUSY, "error")
            return redirect("/team/news")
        return redirect(url_for("team_news_card", news_id=news_id))

    @app.route("/team/news/<int:news_id>")
    @login_required
    def team_news_card(news_id):
        _need()
        conn = get_conn()
        row = _or_404(conn, news_id)
        rows = pn.report(conn, row)
        counts = {k: sum(1 for r in rows if r["state"] == k and not r["gone"]) for k in SEEN_WORDS}
        flt = request.args.get("s", "")
        flt = flt if flt in SEEN_WORDS else ""
        return render_template("panel_news_card.html", n=row, status=pn.status_of(row, _today()), words=pn.STATUS, today=_today(),
                               rows=[r for r in rows if not flt or (r["state"] == flt and not r["gone"])], counts=counts, seen_words=SEEN_WORDS, flt=flt,
                               total=sum(counts.values()), whom=pn.label(conn, pn.targets_of(conn, [news_id])[news_id], pn.audience(conn), 6),
                               by=_who(conn, row["created_by"]), upd=_who(conn, row["updated_by"]) if row["updated_by"] else "",
                               xport=export_view.window(REPORT_X, "/team/news/%d/export" % news_id))

    @app.route("/team/news/<int:news_id>/export")
    @login_required
    def team_news_report_export(news_id):
        _need()
        conn = get_conn()
        row, dt, flt = _or_404(conn, news_id), app.jinja_env.filters["dt"], request.args.get("s", "")
        words = {"none": "не видел", "seen": "увидел", "closed": "закрыл"}
        rows = [dict(r, state=words[r["state"]] + (" (уже не получатель)" if r["gone"] else ""), seen_at=dt(r["seen_at"]) if r["seen_at"] else "",
                     closed_at=dt(r["closed_at"]) if r["closed_at"] else "") for r in pn.report(conn, row) if flt not in SEEN_WORDS or (r["state"] == flt and not r["gone"])]
        try:
            return export_view.send(REPORT_X, lambda fields: rows, name="panel-news-%d" % news_id)
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.", "error")
            return redirect("/team/news/%d" % news_id)

    @app.route("/team/news/bulk", methods=["POST"])
    @login_required
    def team_news_bulk():
        """«Снять», «Вернуть», «Продлить до», «Удалить»: the ticks of the list and the buttons of one news (card=its number)."""
        from .routes_tasks import tally
        _need()
        conn, how, card = get_conn(), request.form.get("how", ""), request.form.get("card", 0, type=int)
        back = "/team/news/%d" % card if card and how != "delete" else "/team/news?tab=" + _tab()
        try:
            done, left = pn.bulk(conn, request.form.getlist("ids"), how, local_iso(), author(), request.form.get("date_to", ""))
        except pn.NewsError as err:
            flash(str(err), "error")
        except sqlite3.OperationalError:
            conn.rollback()
            flash(BUSY, "error")
        else:
            text = "%s. %s" % (DONE[how], tally(done, left)) if done else tally(done, left)
            if how == "extend" and done and any((pn.get(conn, i) or {}).get("stopped_at") for i in request.form.getlist("ids") if i.isdecimal()):
                text += " Снятые новости по-прежнему не показываются: чтобы показать, нажмите «Вернуть»."
            flash(text, "ok" if done else "info")
        return redirect(back)
