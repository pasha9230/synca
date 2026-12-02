"""The users of the panel (the owner only): the list, the roles, «on/off», one-time invitations; a person's own password; the invitation page."""
from __future__ import annotations

from flask import flash, redirect, render_template, request, session

from .. import client_terms, order_points as points, roles, store, users
from .common import author, can_post, current_user, drop_session, end_as_point, get_conn, login_blocked, login_failed, now_iso


def _user_field(message: str) -> str:
    """The field a refusal of users.* is about, for the message under it: «login», «password» or ''."""
    if message.startswith(("Логин", "Пользователь «")):
        return "login"
    if message.startswith("Пароль"):
        return "password"
    return ""


def _typed_wh(typed, prefix: str, saved) -> tuple:
    """The switches of the warehouses a form shows: what a refused form had ticked, else `saved`."""
    if typed is not None and typed.get(prefix + "wh_sent"):
        return tuple(n for n, _label in client_terms.WAREHOUSES if str(n) in typed.getlist(prefix + "wh"))
    return tuple(saved)


def register(app) -> None:
    def _point(value):
        try:
            return int(value) if str(value or "").strip() else None
        except ValueError:
            return None

    def users_view(conn, status=200, typed=None):
        """«Пользователи»; `typed`: a refused invitation of a client comes back with the corrections typed (routes_client_terms.rows_of)."""
        from .routes_client_terms import brand_choices, rows_of
        return render_template("users.html", users_list=users.list_users(conn), invites=users.list_invites(conn, now_iso()),
                               points={p["id"]: p["name"] for p in points.list_points(conn)}, roles=roles.choices(conn),
                               builtin_roles=users.ROLES, sections=users.SECTIONS,
                               rights=users.RIGHTS, matrix=users.MATRIX, link=session.pop("invite_link", None) if not typed else None,
                               invite_rows=rows_of(brand_choices(app, conn), client_terms.active_ours(conn), {}, typed, "c_"),
                               invite_typed=bool(typed), invite_form=typed, invite_wh=_typed_wh(typed, "c_", client_terms.WAREHOUSES_DEFAULT), describe=client_terms.describe, wh_text=client_terms.warehouses_text, shop_resp=_shop_resp(conn),
                               main_name=users.main_name(conn), main_login=app.config["AUTHOR"], sheet_labels=_sheet_labels(conn), unsigned=users.UNSIGNED,
                               resets=users.list_login_resets(conn, now_iso()), reset_link=session.pop("reset_link", None) if not typed else None), status

    @app.route("/users")
    def users_page():
        return users_view(get_conn())

    def _shop_resp(conn):
        """«Ответственный за заказы клиентов»: the owner's choice, who gets them now, the staff to choose from."""
        from .. import shop_cart
        staff = [u for u in users.list_users(conn) if u["active"] and u["role"] not in ("client", "point")]
        return {"chosen": shop_cart.responsible_setting(conn), "now": shop_cart.responsible(conn), "staff": staff}

    def _sheet_labels(conn):
        """«Подпись в таблице заказов» of the people: the owner's page only (common: the partner reads «Пользователи», never these names)."""
        if not can_post("users_sheet_label"):
            return {}
        return {login: users.get_sheet_label(conn, login) for login in [app.config["AUTHOR"]] + [u["login"] for u in users.list_users(conn)]}

    @app.route("/users/<login>/sheet-label", methods=["POST"])
    def users_sheet_label(login):
        """«Подпись в таблице заказов» of a person or of the main login; the owner only."""
        try:
            users.set_sheet_label(get_conn(), login, request.form.get("sheet_label", ""), now_iso(), author(), app.config["AUTHOR"])
            flash("Подпись в таблице заказов сохранена: колонка «Аккаунт» обновится у заказов этого человека за последние 45 дней в течение часа, "
                  "у более старых — при следующем изменении заказа.", "ok")
        except users.UserError as err:
            flash(str(err), "error")
        return redirect("/users")

    @app.route("/users/main-name", methods=["POST"])
    def users_main_name():
        """«Имя основного входа»: how the owner's shared login is shown (the journal, the history, the responsible); the owner only."""
        users.set_main_name(get_conn(), request.form.get("name", ""), now_iso(), author())
        flash("Имя основного входа сохранено.", "ok")
        return redirect("/users")

    @app.route("/users/shop-responsible", methods=["POST"])
    def users_shop_responsible():
        from .. import shop_cart
        try:
            shop_cart.set_responsible(get_conn(), request.form.get("login", ""), now_iso(), author())
            flash("Ответственный за заказы клиентов сохранён.", "ok")
        except shop_cart.CartError as err:
            flash(str(err), "error")
        return redirect("/users")

    @app.route("/users/invite", methods=["POST"])
    def users_invite():
        from .routes_client_terms import parse_form
        conn = get_conn()
        role, f = request.form.get("role", ""), request.form
        try:
            terms = client_terms.invite_terms(parse_form(f, "c_"), client_terms.parse_warehouses(f, "c_")) if role == "client" else ""
            token = users.create_invite(conn, role, _point(f.get("point_id")), f.get("display_name", ""), now_iso(), author(), terms)
        except client_terms.TermsError as err:                   # the form comes back with what was typed, the message under its field
            flash(str(err), "field:" + err.field if err.field else "error")
            return users_view(conn, 400, f)
        except users.UserError as err:
            flash(str(err))
            return redirect("/users")
        session["invite_link"] = request.host_url.rstrip("/") + "/invite/" + token          # shown once on the next page, never kept
        return redirect("/users")

    @app.route("/users/<login>/role", methods=["POST"])
    def users_role(login):
        try:
            conn = get_conn()
            had = users.get_role(conn, login).get("own_perms") if users.exists(conn, login) else ""
            users.set_role(conn, login, request.form.get("role", ""), _point(request.form.get("point_id")), request.form.get("display_name", ""),
                           now_iso(), author())
            flash("Роль сохранена." + (" Личные галочки сброшены." if had and not users.get_role(conn, login)["own_perms"] else ""), "ok")
        except users.UserError as err:
            flash(str(err))
        return redirect("/users")

    @app.route("/users/<login>/active", methods=["POST"])
    def users_active(login):
        on = request.form.get("active") == "1"
        try:
            users.set_active(get_conn(), login, on, now_iso(), author())
            flash("Пользователь включён." if on else "Пользователь выключен: войти он больше не может, история осталась.")
        except users.UserError as err:
            flash(str(err))
        return redirect("/users")

    @app.route("/users/invites/<int:invite_id>/revoke", methods=["POST"])
    def users_invite_revoke(invite_id):
        try:
            users.revoke_invite(get_conn(), invite_id, now_iso(), author())
            flash("Приглашение отозвано.", "ok")
        except users.UserError as err:
            flash(str(err))
        return redirect("/users")

    @app.route("/users/<login>/reset", methods=["POST"])
    def users_login_reset(login):
        """«Сбросить вход»: a one-time link for the user to set a new password and, if wanted, a new login (shown once, sent by nobody)."""
        try:
            token = users.create_login_reset(get_conn(), login, now_iso(), author(), app.config["AUTHOR"])
        except users.UserError as err:
            flash(str(err))
            return redirect("/users")
        session["reset_link"] = {"login": users.normalize(login), "url": request.host_url.rstrip("/") + "/reset/" + token}
        return redirect("/users")

    @app.route("/users/resets/<int:reset_id>/revoke", methods=["POST"])
    def users_login_reset_revoke(reset_id):
        try:
            users.revoke_login_reset(get_conn(), reset_id, now_iso(), author())
            flash("Сброс входа отозван.", "ok")
        except users.UserError as err:
            flash(str(err))
        return redirect("/users")

    @app.route("/reset/<token>", methods=["GET", "POST"])
    def login_reset_page(token):
        """Open: the person sets a new password and, if wanted, a new login from the one-time link. A wrong token sent in its form counts
        as a failed login, like an invitation."""
        conn = get_conn()
        if login_blocked(conn):
            return render_template("login_reset.html", reset=None, error="Слишком много попыток. Подождите и повторите."), 429
        reset = users.find_login_reset(conn, token, now_iso())
        if reset is None:
            if request.method == "POST":
                login_failed(conn)
            return render_template("login_reset.html", reset=None, error=users.RESET_BAD), 404
        if request.method == "POST":
            typed = request.form.get("login", "")
            if request.form.get("password", "") != request.form.get("password2", ""):
                return render_template("login_reset.html", reset=reset, error="Пароли не совпали.", error_field="password2", login=typed), 400
            try:
                login = users.use_login_reset(conn, token, typed, request.form.get("password", ""), now_iso(), app.config["AUTHOR"])
            except users.UserError as err:
                return render_template("login_reset.html", reset=reset, error=str(err), error_field=_user_field(str(err)), login=typed), 400
            drop_session("login_reset")                       # «Работать как точка» of this browser ends in the journal too
            flash("Готово: войдите с логином «%s» и новым паролем." % login, "ok")
            return redirect("/login")
        return render_template("login_reset.html", reset=reset, error=None, login="")

    @app.route("/invite/<token>", methods=["GET", "POST"])
    def invite_page(token):
        """Open: the person sets their login and password from the one-time link. A wrong token sent in its form counts as a failed login."""
        conn = get_conn()
        if login_blocked(conn):
            return render_template("invite.html", invite=None, error="Слишком много попыток. Подождите и повторите."), 429
        invite = users.find_invite(conn, token, now_iso())
        if invite is None:
            if request.method == "POST":                      # a sent form; an opened link (<img> of a foreign page) never closes the address
                login_failed(conn)
            return render_template("invite.html", invite=None, error="Ссылка недействительна: она уже использована, отозвана или истекла."), 404
        if request.method == "POST":
            if request.form.get("password", "") != request.form.get("password2", ""):
                return render_template("invite.html", invite=invite, error="Пароли не совпали.", error_field="password2", login=request.form.get("login", "")), 400
            try:
                login = users.accept_invite(conn, token, request.form.get("login", ""), request.form.get("password", ""), now_iso())
            except users.UserError as err:
                return render_template("invite.html", invite=invite, error=str(err), error_field=_user_field(str(err)), login=request.form.get("login", "")), 400
            session.clear()
            flash("Готово: войдите с логином «%s» и своим паролем." % login, "ok")
            return redirect("/login")
        return render_template("invite.html", invite=invite, error=None, login="")

    @app.route("/account/password")
    def account_password_page():
        return render_template("account_password.html", shared=current_user()["login"] == app.config["AUTHOR"])

    @app.route("/account/password", methods=["POST"])
    def account_password():
        login = current_user()["login"]
        back = "/shop/profile#password" if current_user()["role"] == "client" else "/account/password"    # the client: its «Профиль»
        if login == app.config["AUTHOR"]:
            flash("Общий пароль администратора меняется на сервере (panel.env), не здесь.")
            return redirect(back)
        if request.form.get("new", "") != request.form.get("new2", ""):
            flash("Новые пароли не совпали.", "field:new2")
            return redirect(back)
        conn = get_conn()
        if login_blocked(conn):                                       # a stolen session never guesses the current password
            flash("Слишком много попыток. Подождите и повторите.", "field:old")
            return redirect(back)
        try:
            users.change_own_password(conn, login, request.form.get("old", ""), request.form.get("new", ""), now_iso())
        except users.UserError as err:
            wrong = isinstance(err, users.WrongPassword)
            if wrong:
                login_failed(conn)
            flash(str(err), {"login": "error", "password": "field:new"}.get(_user_field(str(err)), "field:old" if wrong else "error"))
            return redirect(back)
        session["epoch"] = store.get_session_epoch(conn, login)          # this session stays, the others end
        end_as_point(login, "password")                               # «Работать как точка» ends with a new password
        flash("Пароль сменён. Остальные открытые входы закрыты.", "ok")
        return redirect("/shop/profile" if current_user()["role"] == "client" else "/")
