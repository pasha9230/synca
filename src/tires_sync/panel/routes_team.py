"""«Организация → Сообщения» (team_chat.py, ТЗ №82, the owner 2026-12-04): the inner chats of the team. Section «team»: «смотреть» reads
one's own chats, «менять» writes, opens a personal chat; groups and their members, mutes, the channel — the right «team» (team_chat.is_admin).
A point opens it from its own menu, with its own chats only. Every check is here, on the server (team_chat), not by the buttons only:
a chat one is not a member of answers 404, as a chat that is not there."""
from __future__ import annotations

from urllib.parse import quote

from flask import Response, abort, current_app, flash, jsonify, redirect, render_template, request

from .. import team_chat as tc, users
from .common import can, current_user, get_conn, login_required, once, own_point, role_names
from .routes_orders import local_iso


def _main() -> str:
    return current_app.config.get("AUTHOR", "")


def _me() -> str:
    return current_user()["login"]


def _chat_or_404(conn, chat_id) -> dict:
    row = tc.chat(conn, chat_id)
    if row is None or row["kind"] not in ("direct", "group") or not tc.is_member(conn, row, _me(), _main()):
        abort(404)                                       # the dialogs of the points live in «Чаты → Точки» (routes_messenger) since 2026-12-17
    return row


def _wants_json() -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def _fail(err, chat_id=None):
    if _wants_json():
        return jsonify({"ok": False, "error": str(err)}), 400
    flash(str(err), "error")
    return redirect("/team/%d" % chat_id if chat_id else "/team")


def rows_of(conn, msgs, me: str) -> list:
    main = _main()
    return [dict(m, html=tc.render(conn, m["body"]), who=users.person_name(conn, m["author"], main), mine=m["author"] == me) for m in msgs]


def unread_total() -> int:
    """The counter of the menu (base.html): the unread messages of the person's chats."""
    try:
        if not can("team"):
            return 0
        me = _me()                                       # once per request (common.once): the menu and the phone's bar
        return once(("team_unread", me), lambda: tc.unread_total(get_conn(), me, _main()))
    except Exception:                                    # the menu never breaks a page
        return 0


def feed_items(conn, login: str) -> list:
    """The items notify.js rings for (the office's /tasks/feed and the point's /my-point/feed): the new messages of the person's chats."""
    if not can("team"):
        return []
    return tc.feed_items(conn, login, _main(), local_iso())


def register(app) -> None:
    app.jinja_env.globals["team_unread"] = unread_total

    def _page(chat_id=None):
        conn, me, main, now = get_conn(), _me(), _main(), local_iso()
        tc.ensure_point_chats(conn, now)
        chats = tc.visible(conn, me, main)
        counts = tc.unread(conn, me, main, chats)
        listed = [dict(c, name=tc.title_of(conn, c, me, main), unread=counts.get(c["id"], 0)) for c in chats]
        opened = None
        if chat_id is not None:
            row = _chat_or_404(conn, chat_id)
            before = request.args.get("before", 0, type=int)
            msgs = tc.messages(conn, row["id"], before=max(before, 0))
            older = bool(msgs) and conn.execute("SELECT 1 FROM team_message WHERE chat_id = ? AND id < ?", (row["id"], msgs[0]["id"])).fetchone()
            if not before:
                tc.mark_read(conn, row["id"], me)
                for item in listed:
                    if item["id"] == row["id"]:
                        item["unread"] = 0
            member_logins = tc.members(conn, row, main)
            manage = tc.may_manage(conn, row, me, main)
            opened = dict(row, name=tc.title_of(conn, row, me, main), rows=rows_of(conn, msgs, me), older=msgs[0]["id"] if older else 0,
                          last=msgs[-1]["id"] if msgs else 0, before=before,
                          write=can("team", "edit") and tc.can_write(conn, row, me, main, now),
                          muted=tc.muted_until(conn, row["id"], me, now), admin=tc.is_admin(conn, me, main), manage=manage,
                          members=[{"login": l, "name": users.person_name(conn, l, main), "muted": tc.muted_until(conn, row["id"], l, now),
                                    "admin": tc.is_admin(conn, l, main)} for l in member_logins],
                          journal=tc.journal(conn, row["id"], main) if manage else [])
        everyone = [p for p in tc.people(conn, main) if p["login"] != me]
        points = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
        return render_template("team.html", chats=listed, opened=opened, people=everyone, points=points, roles_names=role_names(),
                               may_group=can("team", "edit") and tc.is_admin(conn, me, main), may_write=can("team", "edit"),
                               point=own_point() is not None, mute_hours=tc.MUTE_HOURS, forever=tc.FOREVER)

    @app.route("/team")
    @login_required
    def team_page():
        return _page()

    @app.route("/team/<int:chat_id>")
    @login_required
    def team_chat_page(chat_id):
        row = tc.chat(get_conn(), chat_id)
        if row is not None and row["kind"] == "point":          # «Администраторы ↔ точка» lives in «Чаты → Точки» since 2026-12-17
            return redirect("/my-point/messenger" if own_point() is not None else "/chats/m/%d" % row["id"])
        return _page(chat_id)

    @app.route("/team/<int:chat_id>/messages")
    @login_required
    def team_messages(chat_id):
        """For team.js (read-only but the read mark): the messages after `after`, the counters of the person's chats."""
        conn, me, main = get_conn(), _me(), _main()
        row = _chat_or_404(conn, chat_id)
        msgs = tc.messages(conn, row["id"], after=max(request.args.get("after", 0, type=int), 0))
        if msgs and request.args.get("seen") == "1":
            tc.mark_read(conn, row["id"], me)
        html = render_template("_team_messages.html", rows=rows_of(conn, msgs, me))
        counts = tc.unread(conn, me, main)
        return jsonify({"html": html, "last": msgs[-1]["id"] if msgs else 0, "unread": {str(k): v for k, v in counts.items()},
                        "total": sum(counts.values())})

    @app.route("/team/direct", methods=["POST"])
    @login_required
    def team_direct():
        conn = get_conn()
        other = str(request.form.get("login", ""))[:80]
        try:
            chat_id = tc.open_direct(conn, _me(), other, _main(), local_iso())
        except tc.TeamError as err:
            return _fail(err)
        return redirect("/team/%d" % chat_id)

    @app.route("/team/group", methods=["POST"])
    @login_required
    def team_group_new():
        try:
            chat_id = tc.create_group(get_conn(), request.form.get("title", ""), request.form.getlist("members"),
                                      request.form.get("admins_only") == "1", _me(), _main(), local_iso())
        except tc.TeamError as err:
            return _fail(err)
        flash("Группа создана.", "ok")
        return redirect("/team/%d" % chat_id)

    @app.route("/team/<int:chat_id>/send", methods=["POST"])
    @login_required
    def team_send(chat_id):
        conn = get_conn()
        _chat_or_404(conn, chat_id)
        upload = request.files.get("file")
        data = upload.read(tc.FILE_MAX + 1) if upload and upload.filename else b""
        try:
            msg_id = tc.send(conn, chat_id, _me(), request.form.get("body", ""), _main(), local_iso(),
                             filename=upload.filename if upload else "", data=data)
        except tc.TeamError as err:
            return _fail(err, chat_id)
        if _wants_json():
            return jsonify({"ok": True, "id": msg_id})
        return redirect("/team/%d#m%d" % (chat_id, msg_id))

    @app.route("/team/<int:chat_id>/members/add", methods=["POST"])
    @login_required
    def team_member_add(chat_id):
        _chat_or_404(get_conn(), chat_id)
        try:
            n = tc.add_members(get_conn(), chat_id, request.form.getlist("members"), _me(), _main(), local_iso())
        except tc.TeamError as err:
            return _fail(err, chat_id)
        flash("Добавлено: %d." % n if n else "Все выбранные уже в чате.", "ok")
        return redirect("/team/%d" % chat_id)

    @app.route("/team/<int:chat_id>/members/remove", methods=["POST"])
    @login_required
    def team_member_remove(chat_id):
        _chat_or_404(get_conn(), chat_id)
        login = str(request.form.get("login", ""))[:80]
        try:
            tc.remove_member(get_conn(), chat_id, login, _me(), _main(), local_iso())
        except tc.TeamError as err:
            return _fail(err, chat_id)
        if login == _me():
            flash("Вы вышли из группы.", "ok")
            return redirect("/team")
        flash("Удалён(а) из чата.", "ok")
        return redirect("/team/%d" % chat_id)

    @app.route("/team/<int:chat_id>/mute", methods=["POST"])
    @login_required
    def team_mute(chat_id):
        _chat_or_404(get_conn(), chat_id)
        try:
            until = tc.mute(get_conn(), chat_id, str(request.form.get("login", ""))[:80], request.form.get("hours", ""), _me(), _main(), local_iso())
        except tc.TeamError as err:
            return _fail(err, chat_id)
        flash("Запрет писать снят." if not until else "Писать нельзя: %s." % ("навсегда" if until == tc.FOREVER else "до " + until[:16].replace("T", " ")), "ok")
        return redirect("/team/%d" % chat_id)

    @app.route("/team/<int:chat_id>/settings", methods=["POST"])
    @login_required
    def team_settings(chat_id):
        _chat_or_404(get_conn(), chat_id)
        try:
            tc.save_settings(get_conn(), chat_id, request.form.get("title", ""), request.form.get("admins_only") == "1", _me(), _main(), local_iso())
        except tc.TeamError as err:
            return _fail(err, chat_id)
        flash("Сохранено.", "ok")
        return redirect("/team/%d" % chat_id)

    @app.route("/team/file/<int:file_id>")
    @login_required
    def team_file(file_id):
        conn = get_conn()
        found = tc.file_of(conn, file_id)
        if found is None:
            abort(404)
        _chat_or_404(conn, found["chat_id"])
        return Response(found["data"], mimetype=found["mime"], headers={
            "Content-Disposition": "inline; filename*=UTF-8''%s" % quote(found["name"]),
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "private, no-store"})
