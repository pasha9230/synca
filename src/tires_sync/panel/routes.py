from __future__ import annotations

import logging
import sqlite3

from flask import redirect, render_template, request, session
from werkzeug.security import check_password_hash

from .. import login_policy, store, users, users_admin
from .common import drop_session, drop_stale_session, epoch_login, get_conn, login_blocked, login_failed, login_passed, now_iso, \
    remember_device, session_valid, shared_mark

BUSY = "Сейчас войти не получилось: панель занята. Повторите через несколько секунд."


def register(app) -> None:
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            conn = get_conn()
            too_many = login_policy.refusal_text(login_policy.get(conn, app.config)["minutes"])
            ip = request.remote_addr or "?"
            typed = request.form.get("login", "").strip().lower()
            if login_blocked(conn, typed or app.config["AUTHOR"]):
                return render_template("login.html", error=too_many), 429
            password = request.form.get("password", "")
            if not typed or typed == app.config["AUTHOR"]:
                # the shared owner password (panel.env)
                who = app.config["AUTHOR"] if check_password_hash(app.config["PASSWORD_HASH"], password) else None
            else:
                who = users.verify(conn, typed, password)
            if who:
                try:                                         # all of the base first: a sign-in is given whole, with its mark, or not at all
                    login_passed(conn)
                    store.write_audit(conn, now_iso(), who, "login", {"ip": ip})
                    epoch = store.get_session_epoch(conn, epoch_login(conn, who))
                    sid = users_admin.signed_in(conn, who, ip, request.headers.get("User-Agent", ""), now_iso())   # «Входы и сессии»
                except sqlite3.Error:                        # a busy base: no session without a mark (nobody could end that one)
                    logging.getLogger(__name__).exception("a sign-in could not be written")     # the cause stays in the log
                    conn.rollback()
                    return render_template("login.html", error=BUSY), 503
                drop_session()
                session.permanent = True
                session["user"] = who
                session["epoch"] = epoch
                if who == app.config["AUTHOR"]:
                    session["pw"] = shared_mark()
                session["sid"] = sid
                # the failures of the address stay: they end with the window, not with one's own login
                return remember_device(redirect("/"), who)
            closed = login_failed(conn, typed or app.config["AUTHOR"])
            store.write_audit(conn, now_iso(), "system", "login_failed", {"login": typed[:40], "ip": ip})     # never the password
            main = app.config["AUTHOR"]                                      # an empty login is the main one
            wrong = users_admin.failed(conn, typed or main, ip, request.headers.get("User-Agent", ""), now_iso(), main)
            users_admin.tell_failed(conn, typed or main, wrong, now_iso(), main)                             # 3 in a row: the bell
            if closed:                                       # over the limit of the login: the same answer whether the password was read or not
                return render_template("login.html", error=too_many), 429
            return render_template("login.html", error="Неверный логин или пароль."), 401
        if session_valid():
            return redirect("/")
        if session.get("user"):
            drop_stale_session()
        days = session.get("idle_out")
        why = login_policy.idle_text(days) if isinstance(days, int) else login_policy.OVER if request.args.get("out") else ""
        return render_template("login.html", error=None, idle=why)

    @app.route("/logout", methods=["POST"])
    def logout():
        if session_valid():              # only a signed-in user ends their own sessions
            conn = get_conn()
            store.bump_session_epoch(conn, epoch_login(conn, session["user"]))
            if session.get("sid"):                                        # its row of «Входы и сессии» ends too
                try:
                    users_admin.end_session(conn, session["sid"], now_iso(), session["user"], audit=False)
                except users_admin.AdminError:
                    pass
            drop_session("logout")
        drop_session()
        return redirect("/login")
