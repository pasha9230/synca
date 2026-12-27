"""The users of the panel (the owner only): the list, the roles, «on/off», one-time invitations; a person's own password; the invitation page."""
from __future__ import annotations

from flask import abort, flash, redirect, render_template, request, session

from .. import b2b_groups, b2b_methods, client_terms, login_policy, order_points as points, roles, store, users, users_admin
from .common import author, can_post, current_user, drop_session, drop_stale_session, end_as_point, get_conn, login_blocked, login_failed, now_iso, role_names, session_valid, shows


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


TABS = (("staff", "Сотрудники"), ("points", "Точки"), ("clients", "Клиенты B2B"), ("drivers", "Водители"), ("invites", "Приглашения"),
        ("deleted", "Удалённые"))
KIND_OF = {"staff": "staff", "points": "point", "clients": "client", "drivers": "driver"}
CARD_TABS = (("profile", "Профиль"), ("rights", "Права"), ("journal", "Журнал"), ("logins", "Входы"))


def _back():
    """Back where the form was sent from: the card of a person or the list (only an address of «Пользователи»)."""
    target = str(request.form.get("next") or "")
    return redirect(target if target.startswith("/users") and "//" not in target and "\\" not in target else "/users")


def _forget_stale() -> None:
    """An open page (an invitation, a new password) never draws the menu and the counters of a session that is over."""
    if session.get("user") and not session_valid():
        drop_stale_session()


def register(app) -> None:
    def _point(value):
        try:
            return int(value) if str(value or "").strip() else None
        except ValueError:
            return None

    def users_view(conn, status=200, typed=None):
        """«Пользователи» (the mockup 2, 2026-12-17): the tabs, the filters, the table; `typed`: a refused invitation of a client comes back
        with the corrections typed (routes_client_terms.rows_of) on the tab «Приглашения»."""
        from .routes_client_terms import brand_choices, rows_of
        now = now_iso()
        everyone = users_admin.people(conn, now)
        tab = "invites" if typed else request.args.get("tab", "staff")
        tab = tab if tab in dict(TABS) else "staff"
        alive = [u for u in everyone if not u["deleted_at"]]
        gone = [u for u in everyone if u["deleted_at"] and users_admin.restore_until(u["deleted_at"]) >= now]
        invites = users.list_invites(conn, now)
        counts = {"staff": sum(u["kind"] == "staff" for u in alive), "points": sum(u["kind"] == "point" for u in alive),
                  "clients": sum(u["kind"] == "client" for u in alive), "drivers": sum(u["kind"] == "driver" for u in alive), "invites": len(invites), "deleted": len(gone)}
        f = {"role": request.args.get("role", ""), "status": request.args.get("status", ""), "q": (request.args.get("q") or "").strip()[:60]}
        rows = gone if tab == "deleted" else [u for u in alive if u["kind"] == KIND_OF.get(tab)]
        if f["role"]:
            rows = [u for u in rows if u["role_key"] == f["role"]]
        if f["status"] == "active":
            rows = [u for u in rows if u["active"]]
        elif f["status"] == "off":
            rows = [u for u in rows if not u["active"]]
        elif f["status"] == "idle":
            rows = [u for u in rows if u["active"] and u["idle"]]
        if f["q"]:
            q = f["q"].lower()
            rows = [u for u in rows if q in u["login"] or q in (u["display_name"] or "").lower()]
        rows.sort(key=lambda u: (not u["active"], u["display_name"].lower() or u["login"]))
        return render_template("users.html", users_list=rows, tab=tab, tabs=TABS, counts=counts, f=f, filtered=any(f.values()),
                               summary={"active": sum(u["active"] for u in alive), "off": sum(not u["active"] for u in alive), "invites": len(invites)},
                               now=now, restore_until=users_admin.restore_until, invites=invites,
                               points={p["id"]: p["name"] for p in points.list_points(conn)}, roles=roles.choices(conn),
                               builtin_roles=role_names(), sections=users.SECTIONS,
                               rights=users.RIGHTS, matrix=users.MATRIX, link=session.pop("invite_link", None) if not typed else None,
                               invite_rows=rows_of(brand_choices(app, conn), client_terms.active_ours(conn), {}, typed, "c_") if tab == "invites" and shows("purchase") else [],
                               invite_typed=bool(typed), invite_form=typed, b2b_choices=b2b_groups.invite_choices(conn) if tab == "invites" else [],
                               b2b_ways=b2b_methods.METHODS, invite_words=lambda text: b2b_groups.invite_words(conn, text), invite_wh=_typed_wh(typed, "c_", client_terms.WAREHOUSES_DEFAULT), describe=client_terms.describe, wh_text=client_terms.warehouses_text, shop_resp=_shop_resp(conn),
                               main_name=users.main_name(conn), main_login=app.config["AUTHOR"], sheet_labels=_sheet_labels(conn), unsigned=users.UNSIGNED,
                               resets=users.list_login_resets(conn, now), reset_link=session.pop("reset_link", None) if not typed else None), status

    @app.route("/users")
    def users_page():
        return users_view(get_conn())

    def _shop_resp(conn):
        """«Ответственный за заказы клиентов»: the owner's choice, who gets them now, the staff to choose from."""
        from .. import shop_cart
        staff = [u for u in users.list_users(conn) if u["active"] and u["role"] not in ("client", "point", "driver")]
        staff = [u for u in staff if not users_admin.deleted_at(conn, u["login"])]
        return {"chosen": shop_cart.responsible_setting(conn), "backup": shop_cart.backup_setting(conn), "now": shop_cart.responsible(conn), "staff": staff}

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
        return _back()

    @app.route("/users/main-name", methods=["POST"])
    def users_main_name():
        """«Имя основного входа»: how the owner's shared login is shown (the journal, the history, the responsible); the owner only."""
        users.set_main_name(get_conn(), request.form.get("name", ""), now_iso(), author())
        flash("Имя основного входа сохранено.", "ok")
        return _back()

    @app.route("/users/shop-responsible", methods=["POST"])
    def users_shop_responsible():
        from .. import shop_cart
        try:
            shop_cart.set_responsible(get_conn(), request.form.get("login", ""), now_iso(), author())
            flash("Ответственный за заказы клиентов сохранён.", "ok")
        except shop_cart.CartError as err:
            flash(str(err), "error")
        return _back()

    @app.route("/users/invite", methods=["POST"])
    def users_invite():
        from .routes_client_terms import parse_form
        conn = get_conn()
        role, f = request.form.get("role", ""), request.form
        try:
            terms = client_terms.invite_terms(parse_form(f, "c_") if shows("purchase") else {},       # no own % without the purchase
                                              client_terms.parse_warehouses(f, "c_")) if role == "client" else ""
            setup = b2b_groups.invite_setup(conn, f, now_iso(), author()) if role == "client" else ""     # company, point, ways of work
            token = users.create_invite(conn, role, _point(f.get("point_id")), f.get("display_name", ""), now_iso(), author(), terms, setup)
        except (client_terms.TermsError, b2b_groups.GroupError) as err:     # the form comes back with what was typed, the message under its field
            flash(str(err), "field:" + err.field if err.field else "error")
            return users_view(conn, 400, f)
        except users.UserError as err:
            flash(str(err))
            return _back()
        session["invite_link"] = request.host_url.rstrip("/") + "/invite/" + token          # shown once on the next page, never kept
        return _back()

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
        return _back()

    @app.route("/users/<login>/active", methods=["POST"])
    def users_active(login):
        on = request.form.get("active") == "1"
        if on and users_admin.deleted_at(get_conn(), login):        # a deleted one comes back by «Восстановить» only
            flash("Пользователь удалён: сначала «Восстановить» во вкладке «Удалённые».")
            return _back()
        try:
            users.set_active(get_conn(), login, on, now_iso(), author())
            flash("Пользователь включён." if on else "Пользователь выключен: войти он больше не может, история осталась.")
        except users.UserError as err:
            flash(str(err))
        return _back()

    @app.route("/users/invites/<int:invite_id>/revoke", methods=["POST"])
    def users_invite_revoke(invite_id):
        try:
            users.revoke_invite(get_conn(), invite_id, now_iso(), author())
            flash("Приглашение отозвано.", "ok")
        except users.UserError as err:
            flash(str(err))
        return _back()

    @app.route("/users/<login>/reset", methods=["POST"])
    def users_login_reset(login):
        """«Сбросить вход»: a one-time link for the user to set a new password and, if wanted, a new login (shown once, sent by nobody)."""
        try:
            token = users.create_login_reset(get_conn(), login, now_iso(), author(), app.config["AUTHOR"])
        except users.UserError as err:
            flash(str(err))
            return _back()
        session["reset_link"] = {"login": users.normalize(login), "url": request.host_url.rstrip("/") + "/reset/" + token}
        return _back()

    @app.route("/users/resets/<int:reset_id>/revoke", methods=["POST"])
    def users_login_reset_revoke(reset_id):
        try:
            users.revoke_login_reset(get_conn(), reset_id, now_iso(), author())
            flash("Сброс входа отозван.", "ok")
        except users.UserError as err:
            flash(str(err))
        return _back()

    @app.route("/users/shop-responsible/backup", methods=["POST"])
    def users_shop_backup():
        """«Запасной, если ответственный выключен или удалён» (2026-12-17)."""
        from .. import shop_cart
        try:
            shop_cart.set_backup(get_conn(), request.form.get("login", ""), now_iso(), author())
            flash("Запасной ответственный сохранён.", "ok")
        except shop_cart.CartError as err:
            flash(str(err), "error")
        return _back()

    @app.route("/users/u/<login>")
    def users_card(login):
        """The card of a person: the profile, the rights, the journal of actions, the sign-ins and the sessions, «Удалить»."""
        conn = get_conn()
        login = users.normalize(login)
        if not users.exists(conn, login):
            abort(404)
        now = now_iso()
        person = next(u for u in users_admin.people(conn, now) if u["login"] == login)
        tab = request.args.get("tab", "profile")
        tab = tab if tab in dict(CARD_TABS) else "profile"
        work = users_admin.open_work(conn, login)
        return render_template("users_card.html", u=person, tab=tab, card_tabs=CARD_TABS, work=work, heirs=users_admin.heirs(conn, login),
                               defaults=users_admin.default_roles(conn, login), defaults_heir=users_admin.default_heir(conn, login),
                               sessions=users_admin.sessions(conn, login, now), logins=users_admin.logins(conn, login, 50), log_days=users_admin.LOG_DAYS,
                               actions=users_admin.actions(conn, login, 60 if tab == "journal" else 5), now=now,
                               restore_until=users_admin.restore_until, roles=roles.choices(conn),
                               points={p["id"]: p["name"] for p in points.list_points(conn)}, sheet_labels=_sheet_labels(conn),
                               unsigned=users.UNSIGNED, me=users.normalize(current_user()["login"]),
                               last_owner=person["role"] == "owner" and users_admin._active_owners(conn) == [login],
                               shop_resp=_shop_resp(conn), reset_link=session.pop("reset_link", None))

    @app.route("/users/<login>/delete", methods=["POST"])
    def users_delete(login):
        """«Удалить»: the open work to the person chosen, then out of the list (30 days «Восстановить»)."""
        conn = get_conn()
        try:
            from .routes_orders import local_iso
            handed = users_admin.delete(conn, login, request.form.get("heir", ""), now_iso(), author(), local_iso(),
                                        defaults_heir=request.form.get("defaults_heir", ""))
        except users_admin.AdminError as err:
            flash(str(err), "error")
            return redirect("/users/u/%s?tab=profile" % users.normalize(login))
        flash("Пользователь удалён из списка: вход закрыт. Передано: заказов %(orders)d, задач %(tasks)d, чатов %(chats)d, "
              "обязанностей ответственного по умолчанию %(defaults)d. Вернуть можно 30 дней во вкладке «Удалённые»." % handed, "ok")
        back = request.form.get("next", "")
        return redirect(back if back in ("/b2b", "/b2b/debtors") else "/users")    # «Удалить клиента» of the B2B card comes back to «B2B»

    @app.route("/users/<login>/restore", methods=["POST"])
    def users_restore(login):
        try:
            users_admin.restore(get_conn(), login, now_iso(), author())
            flash("Пользователь восстановлен и пока выключен: откройте его и нажмите «Включить».", "ok")
        except users_admin.AdminError as err:
            flash(str(err), "error")
        return redirect("/users?tab=deleted")

    @app.route("/users/sessions/<sid>/end", methods=["POST"])
    def users_session_end(sid):
        """«Завершить» one session of a person."""
        try:
            users_admin.end_session(get_conn(), sid, now_iso(), author())
            flash("Сессия завершена: на том устройстве нужно войти заново.", "ok")
        except users_admin.AdminError as err:
            flash(str(err), "error")
        return _back()

    @app.route("/users/<login>/sessions/end", methods=["POST"])
    def users_sessions_end(login):
        """«Завершить все сессии» of a person (the counter: the sessions made before the journal too)."""
        conn = get_conn()
        if users.normalize(login) != app.config["AUTHOR"] and not users.exists(conn, login):
            abort(404)
        users_admin.end_all(conn, login, now_iso(), author(), app.config["AUTHOR"])
        if users.normalize(login) == users.normalize(current_user()["login"]):
            session["epoch"] = store.get_session_epoch(conn, None if login == app.config["AUTHOR"] else users.normalize(login))
        flash("Все сессии завершены.", "ok")
        return _back()

    @app.route("/users/security")
    def users_security():
        """«Безопасность и входы»: every sign-in (and the wrong passwords), the open sessions of everybody."""
        conn = get_conn()
        only_failed = request.args.get("failed") == "1"
        now = now_iso()
        names = {u["login"]: u["display_name"] for u in users.list_users(conn)}
        open_rows = conn.execute("SELECT login FROM panel_session WHERE ended = '' GROUP BY login ORDER BY MAX(seen) DESC LIMIT 200").fetchall()
        return render_template("users_security.html", logins=users_admin.logins(conn, None, 200, only_failed), only_failed=only_failed, log_days=users_admin.LOG_DAYS,
                               sessions=[dict(s, login=r[0]) for r in open_rows for s in users_admin.sessions(conn, r[0], now)],
                               names=names, main_login=app.config["AUTHOR"], main_name=users.main_name(conn),
                               policy=login_policy.get(conn, app.config), fields=login_policy.FIELDS, changes=login_policy.history(conn))

    @app.route("/users/security/save", methods=["POST"])
    def users_security_save():
        """«Сколько держать вход открытым» and «Неверные пароли» of «Безопасность и входы»: `group` (login_policy.GROUPS)."""
        try:
            changed = login_policy.save(get_conn(), request.form.get("group", ""), request.form, now_iso(), author(), app.config)
            flash("Сохранено." if changed else "Изменений нет: настройки уже такие.", "ok")
        except login_policy.PolicyError as err:
            flash(str(err), "error")
        return redirect("/users/security?failed=1" if request.form.get("failed") == "1" else "/users/security")

    @app.route("/reset/<token>", methods=["GET", "POST"])
    def login_reset_page(token):
        """Open: the person sets a new password and, if wanted, a new login from the one-time link. A wrong token sent in its form counts
        as a failed login, like an invitation."""
        conn = get_conn()
        _forget_stale()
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
        _forget_stale()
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
        login = current_user()["real_login"]          # one's own: a person of a B2B company works as its point (b2b_groups), never its password
        back = "/shop/profile#password" if current_user()["role"] == "client" else "/account/password"    # the client: its «Профиль»
        if login == app.config["AUTHOR"]:
            flash("Общий пароль администратора меняется на сервере (panel.env), не здесь.")
            return redirect(back)
        if request.form.get("new", "") != request.form.get("new2", ""):
            flash("Новые пароли не совпали.", "field:new2")
            return redirect(back)
        conn = get_conn()
        if login_blocked(conn, login, inside=True):                                # a stolen session never guesses the current password
            flash("Слишком много попыток. Подождите и повторите.", "field:old")
            return redirect(back)
        try:
            users.change_own_password(conn, login, request.form.get("old", ""), request.form.get("new", ""), now_iso())
        except users.UserError as err:
            wrong = isinstance(err, users.WrongPassword)
            if wrong:
                login_failed(conn, login)
            flash(str(err), {"login": "error", "password": "field:new"}.get(_user_field(str(err)), "field:old" if wrong else "error"))
            return redirect(back)
        session["epoch"] = store.get_session_epoch(conn, login)          # this session stays, the others end
        end_as_point(login, "password")                               # «Работать как точка» ends with a new password
        flash("Пароль сменён. Остальные открытые входы закрыты.", "ok")
        return redirect("/shop/profile" if current_user()["role"] == "client" else "/")
