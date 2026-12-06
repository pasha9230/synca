"""«Продажи → Переданные точками» (the owner 2026-12-05): every client a point handed over (chat, call, form, VK: chat_handover), with its
point, source, client, what they want, when, the outcome and who works it; «Взять клиента» (the first press wins), «Создать заказ» and «Нет
предложений». The office only: the administrators and the operators (the section «Чаты» and «менять» in «Заказы»), never a point."""
from __future__ import annotations

from flask import abort, flash, redirect, render_template, request

from .. import chat_handover, users
from .common import author, can, current_user, get_conn, login_required, own_point, safe_path
from .routes_orders import local_iso


def may_work() -> bool:
    """Who sees the list and acts on it: the office with «менять» in «Заказы» (owner, partner, chats; an own role by its rights)."""
    return own_point() is None and current_user()["as_point"] is None and can("chats") and can("orders", "edit")


def _back(default: str = "/handovers") -> str:
    return safe_path(str(request.form.get("back") or "").strip()[:300]) or default


def register(app) -> None:
    @app.route("/handovers")
    @login_required
    def handovers_page():
        if not may_work():
            abort(403)
        conn = get_conn()
        tab = request.args.get("tab", "new")
        tab = tab if tab in chat_handover.TABS else "new"
        kind = request.args.get("k", "")
        kind = kind if kind in chat_handover.KINDS else ""
        point = request.args.get("p", "")
        point_id = int(point) if point.isdigit() else None
        rows = chat_handover.listing(conn, tab, point_id, kind)
        names = {}
        for r in rows:
            for login in (r["taken_by"], r["outcome_by"]):
                if login and login not in names:
                    names[login] = users.person_name(conn, login, app.config["AUTHOR"])
        from .. import order_points
        return render_template("handovers.html", rows=rows, tab=tab, tabs=chat_handover.TABS, counts=chat_handover.counts(conn), kind=kind,
                               kinds=chat_handover.KINDS, point_id=point_id, points=order_points.list_points(conn), names=names)

    def _act(handover_id, what):
        if not may_work():
            abort(403)
        conn = get_conn()
        if chat_handover.get(conn, handover_id) is None:
            abort(404)
        return conn

    @app.route("/handovers/<int:handover_id>/take", methods=["POST"])
    @login_required
    def handover_take(handover_id):
        conn = _act(handover_id, "take")
        try:
            before = chat_handover.take_id(conn, handover_id, author(), local_iso())
        except chat_handover.HandoverError as err:
            flash(str(err))
            return redirect(_back())
        if before is None:
            flash("Клиент взят в работу: передача №%d ваша." % handover_id, "ok")
        else:
            flash("Клиента уже взял %s." % users.person_name(conn, before, app.config["AUTHOR"]) if before else "Клиента уже взяли.")
        return redirect(_back())

    @app.route("/handovers/<int:handover_id>/order", methods=["POST"])
    @login_required
    def handover_order(handover_id):
        conn = _act(handover_id, "order")
        try:
            card_id = chat_handover.make_order(conn, handover_id, author(), local_iso())
        except chat_handover.HandoverError as err:
            flash(str(err))
            return redirect(_back())
        flash("Заказ №%d создан из передачи №%d: «Передано точкой»." % (card_id, handover_id), "ok")
        return redirect("/orders/%d" % card_id)

    @app.route("/handovers/<int:handover_id>/nothing", methods=["POST"])
    @login_required
    def handover_nothing(handover_id):
        conn = _act(handover_id, "nothing")
        try:
            chat_handover.nothing(conn, handover_id, author(), local_iso())
        except chat_handover.HandoverError as err:
            flash(str(err))
            return redirect(_back())
        flash("Передача №%d закрыта: «Проверили, нечего предложить». Точка это увидит." % handover_id, "ok")
        return redirect(_back())
