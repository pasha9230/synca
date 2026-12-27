"""«Чаты → Точки / Клиенты B2B» and the window of a point and of a B2B client (messenger.py, макет 4, the owner 2026-12-17).

The office (section «Чаты», never a point nor a client): /chats/points, /chats/clients, /chats/all — the dialogs; /chats/m/<id> — one open.
A point (its own point only, «Работать как точка» too): /my-point/messenger. A client (its own only): /shop/messenger. The icon at the bottom
right of their panels opens the window (the owner 2026-12-17), «Развернуть» — the page of the dialog. A point: messenger.js (no reload, a
look every few seconds); without JS the link opens the page itself. A client: the window needs no script (its strict CSP), so the icon is
a link «?chat=1» of the same page, drawn by the server with the window open (the read marks then), its form sends and comes back there.
The owner 2026-12-18: the client's new messages come by themselves with a sound — the same messenger.js, the only script of those pages,
let in by a nonce of the answer (nonce(); the catalog also has its own shop_catalog.js since 2026-12-26 and works without JS).
A dialog that is not one's own answers 404, as one that is not there."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from flask import Response, abort, current_app, flash, jsonify, redirect, render_template, request

from .. import messenger as ms, users
from .common import _back_here, can, current_user, get_conn, login_required, once, own_point
from .routes_orders import local_iso

TABS = (("avito", "Авито", "/chats"), ("bot", "Бот", "/chats/bot"), ("point", "Точки", "/chats/points"), ("client", "Клиенты B2B", "/chats/clients"),
        ("all", "Все", "/chats/all"))
EVERY = 5                                           # seconds between the looks of messenger.js


def _office() -> bool:
    return current_user()["role"] not in ("point", "client") and can("chats")


def _wants_json() -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def _upload():
    upload = request.files.get("file")
    data = upload.read(ms.FILE_MAX + 1) if upload and upload.filename else b""
    return (upload.filename if upload else ""), data


def _file_response(found: dict) -> Response:
    return Response(found["data"], mimetype=found["mime"], headers={
        "Content-Disposition": "inline; filename*=UTF-8''%s" % quote(found["name"]),
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "private, no-store"})


# ---- the side of the point and of the client ---------------------------------------------------------------------------------------------

def _their_chat():
    """(the dialog, the viewer «point» / «client», the base address) of the person signed in; (None, …) — not a point nor a client."""
    user, conn, now = current_user(), get_conn(), local_iso()
    if user["role"] == "client":
        return ms.client_chat(conn, user["login"], now), "client", "/shop/messenger"
    if user["role"] == "point":
        return ms.point_chat(conn, own_point(), now), "point", "/my-point/messenger"
    return None, "", ""


def _read(conn, row: dict, me: str) -> None:
    """The messages are read by the person signed in. Working as a client («Работать как …», 2026-12-20) reads nothing for the client: the
    digit and «прочитано» stay the client's own."""
    if current_user().get("acting") != "client":
        ms.mark_read(conn, row, me)


def _here_without_chat() -> list:
    """The filters of the catalog only (client_catalog.PARAMS): no other parameter of the address is ever written back into the page."""
    from .client_catalog import PARAMS
    return [(k, v) for k, v in request.args.items(multi=True) if k in PARAMS]


def _back_of(value: str) -> str:
    """The page of the client the window's form came from (a path of /shop only, never another host); '' — none."""
    value = str(value or "").strip()
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or not (parts.path == "/shop" or parts.path.startswith("/shop/")) or "\\" in value or value.startswith("//"):
        return ""
    if parts.path.startswith("/shop/messenger"):
        return ""
    from .client_catalog import PARAMS
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k in PARAMS]
    return parts.path + "?" + urlencode(pairs + [("chat", "1")]) + "#mg-chat"


def dock():
    """The icon of the window (base.html, shop_base.html): None — no window for this person (the office, a B2B client's own point).
    A client with «?chat=1»: the window drawn open by the server (no script on the client's pages), its messages read."""
    try:
        row, viewer, base = _their_chat()
        if row is None:
            return None
        conn, me = get_conn(), current_user()["login"]
        found = {"base": base, "viewer": viewer, "quick": ms.QUICK[viewer], "every": EVERY, "window": None}
        if viewer == "client":
            pairs = _here_without_chat()
            here = request.path + ("?" + urlencode(pairs) if pairs else "")
            found.update(open=request.path + "?" + urlencode(pairs + [("chat", "1")]) + "#mg-chat", close=here)
            if request.args.get("chat") == "1" and not request.path.startswith(base):
                msgs = ms.messages(conn, row["id"], limit=30)
                _read(conn, row, me)
                found["window"] = {"rows": ms.view_rows(conn, row, msgs, viewer, me), "last": msgs[-1]["id"] if msgs else 0, "back": here}
        found["unread"] = ms.unread_for(conn, row, me, "office", local_iso())
        return found
    except Exception:                                   # the menu never breaks a page
        return None


def nonce() -> str:
    """The nonce of this answer for the one <script> of the chat on a client's page (the CSP of the client's pages lets in only it)."""
    from flask import g
    if not getattr(g, "msgr_nonce", ""):
        g.msgr_nonce = secrets.token_urlsafe(18)
    return g.msgr_nonce


def urgent() -> dict:
    """The line of the window: the hours of the answers and the phone for the urgent (messenger.urgent)."""
    try:
        return ms.urgent(get_conn())
    except Exception:
        return {"from": ms.WORK_FROM, "to": ms.WORK_TO, "phone": "", "href": ""}


def office_counts() -> dict:
    """The digits of the tabs of «Чаты» and of the menu."""
    try:
        if not _office():
            return {}
        login = current_user()["login"]                 # once per request (common.once): the menu, the phone's bar, the tabs of «Чаты»
        return once(("msgr_counts", login), lambda: ms.office_counts(get_conn(), login, local_iso()))
    except Exception:
        return {}


def feed_office(conn, login: str) -> list:
    if not _office():
        return []
    return [{k: v for k, v in i.items() if k not in ("id", "at")} for i in ms.feed_office(conn, login, local_iso())]


def feed_point(conn, login: str) -> list:
    if current_user()["role"] != "point":
        return []
    row = ms.point_chat(conn, own_point(), local_iso())
    return [{k: v for k, v in i.items() if k != "at"} for i in ms.feed_them(conn, row, login, local_iso(), "/my-point/messenger")]


def bell_items(conn) -> list:
    """The rows of the bell (/alerts/feed): the unread dialogs (the office) or the office's message (a point)."""
    login, now = current_user()["login"], local_iso()
    short_dt = current_app.jinja_env.filters["short_dt"]
    if _office():
        found = ms.feed_office(conn, login, now)
    elif current_user()["role"] == "point":
        found = ms.feed_them(conn, ms.point_chat(conn, own_point(), now), login, now, "/my-point/messenger")
    else:
        found = []
    return [{"id": i["key"], "order_id": "", "level": "yellow", "client": "", "title": i["title"], "text": i["text"], "action": "Ответить в чате",
             "details": "", "more": 0, "at": short_dt(i["at"]), "href": i["href"]} for i in found]


def _their_page(template: str):
    row, viewer, base = _their_chat()
    if row is None:
        abort(404)
    conn, me = get_conn(), current_user()["login"]
    msgs = ms.messages(conn, row["id"])
    _read(conn, row, me)
    return render_template(template, rows=ms.view_rows(conn, row, msgs, viewer, me), last=msgs[-1]["id"] if msgs else 0, base=base,
                           quick=ms.QUICK[viewer], viewer=viewer, every=EVERY)


def _their_messages():
    row, viewer, base = _their_chat()
    if row is None:
        abort(404)
    conn, me = get_conn(), current_user()["login"]
    msgs = ms.messages(conn, row["id"], after=max(request.args.get("after", 0, type=int), 0))
    if request.args.get("seen") == "1":
        _read(conn, row, me)
    html = render_template("_msgr_messages.html", rows=ms.view_rows(conn, row, msgs, viewer, me), file_base=base + "/file")
    return jsonify({"html": html, "last": msgs[-1]["id"] if msgs else 0, "unread": ms.unread_for(conn, row, me, "office", local_iso())})


def _their_send():
    row, viewer, base = _their_chat()
    if row is None:
        abort(404)
    if current_user().get("acting") == "client":        # never in the client's words: the office would read it as the client's message and wait
        abort(403)                                  # for an answer (check_access refused it already: common.ACTING_CLOSED)
    name, data = _upload()
    body = request.form.get("quick") or request.form.get("body", "")
    try:
        msg_id = ms.send(get_conn(), row, current_user()["login"], "them", body, local_iso(), filename=name, data=data,
                         order=request.form.get("order", ""))
    except ms.MessengerError as err:
        if _wants_json():
            return jsonify({"ok": False, "error": str(err)}), 400
        flash(str(err), "error")
        return redirect(base)
    if _wants_json():
        return jsonify({"ok": True, "id": msg_id})
    back = _back_of(request.form.get("back", "")) if viewer == "client" else ""
    return redirect(back or "%s#m%d" % (base, msg_id))


def _their_file(file_id):
    row, viewer, base = _their_chat()
    found = ms.file_of(get_conn(), file_id)
    if row is None or found is None or found["chat_id"] != row["id"]:
        abort(404)
    return _file_response(found)


# ---- the office ------------------------------------------------------------------------------------------------------------------------

def _office_chat(chat_id) -> dict:
    if not _office():
        abort(403)
    conn = get_conn()
    row = ms.chat(conn, chat_id)
    if row is None or not ms.alive(conn, row):
        abort(404)
    return row


def _recent_orders(conn, row: dict) -> list:
    """«Заказы» beside the dialog: the other side's newest orders (no prices)."""
    if row["kind"] == "point":
        ids = [r[0] for r in conn.execute("SELECT id FROM order_card WHERE point_id = ? ORDER BY id DESC LIMIT 5", (row["point_id"],))]
    else:
        ids = [r[0] for r in conn.execute("SELECT order_id FROM shop_order WHERE login = ? ORDER BY order_id DESC LIMIT 5", (row["client_login"],))]
    return [v for v in (ms.order_view(conn, i, "office") for i in ids) if v]


def _office_page(tab: str, chat_id=None):
    if not _office():
        abort(403)
    conn, me, now = get_conn(), current_user()["login"], local_iso()
    show, q = request.args.get("show", ""), request.args.get("q", "")[:60]
    opened = None
    if chat_id is not None:
        row = _office_chat(chat_id)
        tab = tab if tab == "all" else row["kind"]
        msgs = ms.messages(conn, row["id"])
        ms.mark_read(conn, row, me)
        from .. import tasks
        from ..order_notify import get_owner_login
        resp = ms.responsible_of(conn, row)
        opened = dict(row, name=ms.name_of(conn, row), rows=ms.view_rows(conn, row, msgs, "office", me), last=msgs[-1]["id"] if msgs else 0,
                      responsible_now=resp, default_name=users.person_name(conn, resp, "") or "администратор", people=len(ms.their_logins(conn, row)), orders=_recent_orders(conn, row),
                      staff=[(login, users.person_name(conn, login, "")) for login in sorted(tasks.office(conn, get_owner_login(conn))) if login],
                      methods=ms.methods_of(conn, row["client_login"]) if row["kind"] == "client" else [],
                      write=can("chats", "edit"))
    rows = ms.office_list(conn, me, now, tab, show, q)
    return render_template("chats_msgr.html", rows=rows, tab=tab, show=show, q=q, opened=opened, quick=ms.QUICK["office"], every=EVERY,
                           counts=ms.office_counts(conn, me, now), msgr_settings=_settings_view(conn))


def _settings_view(conn) -> dict:
    """«Настройки чата»: the hours, the phone (and the one used when it is empty), Telegram; who of the office has Telegram bound."""
    from .. import b2b_clients, messenger_tg
    found = dict(ms.settings(conn), fallback=b2b_clients.support_phone(conn)["phone"], edit=current_user()["role"] == "owner")
    bound, unbound = messenger_tg.bound_people(conn)
    found.update(bound=[users.person_name(conn, x, "") or x for x in bound], unbound=[users.person_name(conn, x, "") or x for x in unbound])
    return found


def register(app) -> None:
    app.jinja_env.globals.update(msgr_dock=dock, msgr_counts=office_counts, msgr_tabs=TABS, msgr_urgent=urgent,
                                 msgr_nonce=nonce)

    @app.route("/chats/points")
    @login_required
    def msgr_points():
        return _office_page("point")

    @app.route("/chats/clients")
    @login_required
    def msgr_clients():
        return _office_page("client")

    @app.route("/chats/all")
    @login_required
    def msgr_all():
        return _office_page("all")

    @app.route("/chats/m/<int:chat_id>")
    @login_required
    def msgr_chat(chat_id):
        return _office_page(request.args.get("tab", ""), chat_id)

    @app.route("/chats/m/<int:chat_id>/messages")
    @login_required
    def msgr_messages(chat_id):
        row = _office_chat(chat_id)
        conn, me = get_conn(), current_user()["login"]
        msgs = ms.messages(conn, row["id"], after=max(request.args.get("after", 0, type=int), 0))
        if request.args.get("seen") == "1":
            ms.mark_read(conn, row, me)
        html = render_template("_msgr_messages.html", rows=ms.view_rows(conn, row, msgs, "office", me), file_base="/chats/m/file")
        return jsonify({"html": html, "last": msgs[-1]["id"] if msgs else 0, "seen": ms.their_seen(conn, row),
                        "counts": ms.office_counts(conn, me, local_iso())})

    @app.route("/chats/m/<int:chat_id>/send", methods=["POST"])
    @login_required
    def msgr_send(chat_id):
        row = _office_chat(chat_id)
        name, data = _upload()
        body = request.form.get("quick") or request.form.get("body", "")
        try:
            msg_id = ms.send(get_conn(), row, current_user()["login"], "office", body, local_iso(), filename=name, data=data,
                             order=request.form.get("order", ""))
        except ms.MessengerError as err:
            if _wants_json():
                return jsonify({"ok": False, "error": str(err)}), 400
            flash(str(err), "error")
            return redirect("/chats/m/%d" % chat_id)
        if _wants_json():
            return jsonify({"ok": True, "id": msg_id})
        return redirect("/chats/m/%d#m%d" % (chat_id, msg_id))

    @app.route("/chats/m/<int:chat_id>/responsible", methods=["POST"])
    @login_required
    def msgr_responsible(chat_id):
        row = _office_chat(chat_id)
        try:
            ms.set_responsible(get_conn(), row, request.form.get("login", ""), current_user()["login"], local_iso())
        except ms.MessengerError as err:
            flash(str(err), "error")
            return redirect("/chats/m/%d" % chat_id)
        flash("Ответственный сохранён.", "ok")
        return redirect("/chats/m/%d" % chat_id)

    @app.route("/chats/m/<int:chat_id>/task", methods=["POST"])
    @login_required
    def msgr_task(chat_id):
        """«Создать задачу из сообщения»: to the dialog's responsible (or oneself), in two hours, the message as its note."""
        row = _office_chat(chat_id)
        conn, me, now = get_conn(), current_user()["login"], local_iso()
        from .. import tasks
        from ..order_notify import get_owner_login
        msg = conn.execute("SELECT body, order_id FROM team_message WHERE id = ? AND chat_id = ?", (request.form.get("msg", 0, type=int), row["id"])).fetchone()
        note = (msg[0] if msg else "") or ""
        due = (datetime.fromisoformat(now[:19]) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
        try:
            tasks.add(conn, kind="other", title="Чат: %s" % ms.name_of(conn, row), due_at=due, note=note.replace("\n", " ")[:200], now=now,
                      author=me, assignee=ms.responsible_of(conn, row) or me, owner_login=get_owner_login(conn),
                      order_id=msg[1] if msg and msg[1] else None)
        except tasks.TaskError as err:
            flash(str(err), "error")
            return redirect("/chats/m/%d" % chat_id)
        flash("Задача поставлена: %s." % users.person_name(conn, ms.responsible_of(conn, row) or me, ""), "ok")
        return redirect("/chats/m/%d" % chat_id)

    @app.route("/chats/settings", methods=["POST"])
    @login_required
    def msgr_settings_save():
        """«Настройки чата»: the administrator only (the journal: connection_config «messenger»)."""
        if not _office() or current_user()["role"] != "owner":
            abort(403)
        f = request.form
        try:
            ms.save_settings(get_conn(), f.get("from", ""), f.get("to", ""), f.get("phone", ""), f.get("tg") == "1", local_iso(), current_user()["login"])
        except ms.MessengerError as err:
            flash(str(err), "error")
            back = _back_here()                     # a page of this panel only (never another site's address in the Referer, audit 2026-12-23)
            return redirect(back if back.split("?")[0] in ("/chats/points", "/chats/clients", "/chats/all") else "/chats/points")
        flash("Настройки чата сохранены.", "ok")
        return redirect("/chats/points")

    @app.route("/chats/m/file/<int:file_id>")
    @login_required
    def msgr_file(file_id):
        if not _office():
            abort(403)
        found = ms.file_of(get_conn(), file_id)
        if found is None:
            abort(404)
        return _file_response(found)

    # the point
    @app.route("/my-point/messenger")
    @login_required
    def mypoint_msgr():
        return _their_page("msgr_point.html")

    @app.route("/my-point/messenger/messages")
    @login_required
    def mypoint_msgr_messages():
        return _their_messages()

    @app.route("/my-point/messenger/send", methods=["POST"])
    @login_required
    def mypoint_msgr_send():
        return _their_send()

    @app.route("/my-point/messenger/file/<int:file_id>")
    @login_required
    def mypoint_msgr_file(file_id):
        return _their_file(file_id)

    # the B2B client
    @app.route("/shop/messenger")
    @login_required
    def shop_msgr():
        return _their_page("msgr_shop.html")

    @app.route("/shop/messenger/messages")
    @login_required
    def shop_msgr_messages():
        return _their_messages()

    @app.route("/shop/messenger/send", methods=["POST"])
    @login_required
    def shop_msgr_send():
        return _their_send()

    @app.route("/shop/messenger/file/<int:file_id>")
    @login_required
    def shop_msgr_file(file_id):
        return _their_file(file_id)
