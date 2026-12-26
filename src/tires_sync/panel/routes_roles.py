"""«Настройки → Роли и права» (the owner 2026-12-01, roles.py; the page of 2026-12-26): «Люди» — who has which role, changed right there; the
roles with the people in them; the rights of ONE chosen role by subject (role_words.py) with one «Сохранить»; apart, the comparison of all
the roles (to look at) and the journal of the rights. A person's own ticks over the role are a page of their own. The built-in owner only
(common.SECTION_OF «users» and the check below): nobody else changes who may do what."""
from __future__ import annotations

from flask import abort, flash, redirect, render_template, request

from .. import order_points as points, roles, users, users_admin
from . import role_words
from .common import author, current_user, get_conn, now_iso


def _owner_only() -> None:
    """The built-in «Администратор» (never an own role: no own role is based on it; never working as a point)."""
    user = current_user()
    if user["role"] != "owner" or user["as_point"] is not None:
        abort(403)


def _sections_of(base: str) -> list:
    """The sections a role on this основа is ticked by: not «Свой пароль» (always), «Каталог для клиента» for a client only."""
    return [s for s in users.SECTIONS if s != "self" and (s != "shop" or base == "client") and (s != "driver" or base == "driver")]


def _level(value):
    return int(value) if str(value) in ("0", "1", "2") else None


TABS = (("roles", "Люди и роли"), ("compare", "Сравнить роли"), ("journal", "Журнал прав"))


def _to(key: str = ""):
    """Back to the page, to the role `key` (the page keeps its place itself: the same address)."""
    return redirect("/settings/roles" + ("?role=" + key if key else ""))


def _people(conn) -> list:
    """The rows of «Люди»: everybody not deleted; `fixed`: why the role is not changed here ("" — it is)."""
    me, owners = users.normalize(current_user()["login"]), users_admin._active_owners(conn)
    company = frozenset(r[0] for r in conn.execute("SELECT login FROM b2b_member"))
    out = []
    for u in users.list_users(conn):
        if users_admin.deleted_at(conn, u["login"]):
            continue
        fixed = ""
        if u["login"] == me:
            fixed = "Это вы: свою роль поменять нельзя."
        elif owners == [u["login"]]:
            fixed = "Последний администратор: сначала назначьте другого."
        elif u["login"] in company:
            fixed = "Сотрудник B2B-компании: меняется в «B2B → Компании»."
        out.append(dict(u, name=u["display_name"] or u["login"], fixed=fixed, me=u["login"] == me))
    order = list(roles.choices(conn))
    out.sort(key=lambda u: (not u["active"], order.index(u["role_key"]) if u["role_key"] in order else 99, u["name"].lower()))
    return out


def register(app) -> None:
    @app.route("/settings/roles")
    def settings_roles_page():
        _owner_only()
        conn = get_conn()
        view = request.args.get("tab", "roles")
        view = view if view in dict(TABS) else "roles"
        values = {"tab": "roles", "view": view, "tabs": TABS, "levels": roles.LEVEL_NAMES, "changes": role_words.changes}
        if view == "journal":
            return render_template("settings_roles.html", journal=roles.journal(conn, 100), **values)
        columns = roles.columns(conn)
        if view == "compare":
            return render_template("settings_roles.html", columns=[c for c in columns if not c["hidden"]], groups=role_words.groups(), **values)
        people = _people(conn)
        for c in columns:
            c["names"] = [u["name"] for u in people if u["role_key"] == c["key"]]
            c["deleted"] = c["people"] - len(c["names"])
        shown = [c for c in columns if not c["hidden"]]
        chosen = next((c for c in columns if c["key"] == request.args.get("role")), None) \
            or next((c for c in shown if not c["locked"] and c["names"]), None) or shown[-1]
        key = chosen["key"]
        main = app.config["AUTHOR"]
        return render_template("settings_roles.html", people=people, shown=shown, hidden=[c for c in columns if c["hidden"]], role=chosen,
                               choices=roles.choices(conn), base_of={c["key"]: c["base"] for c in columns},
                               groups=[] if chosen["locked"] else role_words.groups(chosen["base"]), last=roles.last_change(conn, key),
                               targets=roles.move_targets(conn, key), likes=[c for c in shown if c["key"] != key and not c["locked"]
                                                                             and roles.kind_of(c["base"]) == roles.kind_of(chosen["base"])],
                               points={p["id"]: p["name"] for p in points.list_points(conn)},
                               main_login="" if users.exists(conn, main) else main, main_name=users.main_name(conn), stamp=roles.stamp(chosen["perms"]),
                               sample=roles.name_of(conn, chosen["base"]), **values)

    @app.route("/settings/roles/person/<login>", methods=["POST"])
    def settings_roles_person(login):
        """«Люди»: another role for a person (the name stays). `was`: the role the page showed."""
        _owner_only()
        conn, f = get_conn(), request.form
        login, back = users.normalize(login), f.get("back", "")
        if not users.exists(conn, login) or users_admin.deleted_at(conn, login):
            abort(404)
        old = next(u for u in users.list_users(conn) if u["login"] == login)
        try:
            if f.get("was") != old["role_key"]:
                raise users.UserError("Роль этого человека уже изменили: посмотрите ещё раз.")
            if conn.execute("SELECT 1 FROM b2b_member WHERE login = ?", (login,)).fetchone():
                raise users.UserError("Это сотрудник B2B-компании: меняется в «B2B → Компании».")
            point = f.get("point_id", "")
            before = roles.name_of(conn, old["role"], old["role_id"])
            users.set_role(conn, login, f.get("role", ""), int(point) if point.isdigit() else old["point_id"], old["display_name"], now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return _to(back)
        info = users.get_role(conn, login)
        flash("%s: роль «%s» → «%s».%s" % (old["display_name"] or login, before, roles.name_of(conn, info["role"], info["role_id"]),
                                          " Личные права сброшены." if old["own_perms"] and not info["own_perms"] else ""), "ok")
        return _to(back)

    @app.route("/settings/roles/table", methods=["POST"])
    def settings_roles_table():
        """«Сохранить» of the chosen role: every role sent (`m` = its key) — the sections' levels and the ticks."""
        _owner_only()
        conn = get_conn()
        done, last, failed = [], "", False
        for key in request.form.getlist("m"):
            sections = {s: request.form.get("m.%s.s.%s" % (key, s)) for s in users.SECTIONS if request.form.get("m.%s.s.%s" % (key, s)) is not None}
            on = [k for k in roles.KEYS if request.form.get("m.%s.r.%s" % (key, k)) == "1"]
            last = key
            try:
                shown, now_perms = request.form.get("was." + key), roles.role_perms(conn, key)
                if shown and now_perms and shown != roles.stamp(now_perms):
                    raise users.UserError("Права этой роли уже изменили на другой странице. Сейчас показаны новые: проверьте их и сохраните ещё раз.")
                changed = roles.set_role(conn, key, sections, on, now_iso(), author())
            except users.UserError as err:
                flash(str(err), "error")
                last = key if key in roles.choices(conn) else ""
                failed = True
                continue
            if changed:
                done.append("«%s» — %s." % (changed["name"], role_words.changes(changed)))
            refused = [k for k in on if k not in roles.role_perms(conn, key)["rights"]]        # the guards of roles.cap
            if refused:
                flash("Не включилось: %s. Сначала включите право, без которого это не работает (подсказка под названием)."
                      % ", ".join("«%s»" % role_words.title(k) for k in refused), "error")
        if done or not failed:
            flash("Сохранено. " + " ".join(done) if done else "Изменений нет.", "ok")
        return _to(last)

    def _press(key: str, what, text: str, gone: bool = False):
        """One press on the role `key`: `what(conn)`, the message, back to the role (or, when it is gone, to the page)."""
        _owner_only()
        conn = get_conn()
        try:
            changed = what(conn)
        except users.UserError as err:
            flash(str(err), "error")
            return _to(key if key in roles.choices(conn) else "")
        flash("Изменений нет: права уже такие." if changed == {} else text, "ok")
        return _to("" if gone else key)

    @app.route("/settings/roles/table/like", methods=["POST"])
    def settings_roles_like():
        """«Взять права как у роли …»."""
        f = request.form
        return _press(f.get("key", ""), lambda conn: roles.copy_like(conn, f.get("key", ""), f.get("source", ""), now_iso(), author()),
                      "Права взяты у другой роли.")

    @app.route("/settings/roles/table/reset", methods=["POST"])
    def settings_roles_reset():
        """«Как в системе»: a built-in role back to the rights of the code."""
        key = request.form.get("key", "")
        return _press(key, lambda conn: roles.reset_builtin(conn, key, now_iso(), author()), "Права роли — как в системе.")

    @app.route("/settings/roles/undo", methods=["POST"])
    def settings_roles_undo():
        """«Вернуть как было»: the last saved change of the role's rights."""
        key, entry = request.form.get("key", ""), request.form.get("entry", "")
        return _press(key, lambda conn: roles.undo_last(conn, key, int(entry) if entry.isdigit() else 0, now_iso(), author()),
                      "Права роли — как были до последнего изменения.")

    @app.route("/settings/roles/rename", methods=["POST"])
    def settings_roles_rename():
        key = request.form.get("key", "")
        return _press(key, lambda conn: None if roles.rename(conn, key, request.form.get("name", ""), now_iso(), author()) else {},
                      "Роль переименована.")

    @app.route("/settings/roles/hide", methods=["POST"])
    def settings_roles_hide():
        """«Скрыть» a built-in role; its people go to `move_to` first."""
        key = request.form.get("key", "")
        return _press(key, lambda conn: roles.hide_builtin(conn, key, now_iso(), author(), request.form.get("move_to", "")),
                      "Роль скрыта. Вернуть её можно в «Скрытые роли».", gone=True)

    @app.route("/settings/roles/show", methods=["POST"])
    def settings_roles_show():
        key = request.form.get("key", "")
        return _press(key, lambda conn: roles.show_builtin(conn, key, now_iso(), author()), "Роль снова показана.")

    @app.route("/settings/roles/new", methods=["POST"])
    def settings_role_create():
        _owner_only()
        try:
            role_id = roles.create(get_conn(), request.form.get("name", ""), request.form.get("copy_from", ""), now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return _to(request.form.get("copy_from", ""))
        flash("Роль создана. Поправьте права ниже и назначьте её человеку в блоке «Люди».", "ok")
        return _to("r%d" % role_id)

    @app.route("/settings/roles/<int:role_id>")
    def settings_role_page(role_id):
        """The page an own role had before 2026-12-26: the role on the common page."""
        _owner_only()
        return _to("r%d" % role_id)

    @app.route("/settings/roles/<int:role_id>/remove", methods=["POST"])
    def settings_role_remove(role_id):
        return _press("r%d" % role_id, lambda conn: roles.remove(conn, role_id, now_iso(), author(), request.form.get("move_to", "")),
                      "Роль удалена.", gone=True)

    @app.route("/settings/roles/user/<login>")
    def settings_user_perms_page(login):
        _owner_only()
        conn = get_conn()
        if not users.exists(conn, login):
            abort(404)
        info = users.get_role(conn, login)
        person = next(u for u in users.list_users(conn) if u["login"] == users.normalize(login))
        base_info = dict(info, own_perms="")
        return render_template("settings_user_perms.html", tab="roles", person=person, info=info, role_name=roles.name_of(conn, info["role"], info["role_id"]),
                               own=roles.overrides(info["own_perms"]), of_role=roles.effective(conn, base_info), now=roles.effective(conn, info),
                               sections={s: role_words.SECTIONS.get(s, ("", users.SECTIONS[s]))[1] for s in users.SECTIONS}, shown=_sections_of(info["role"]), rights={k: role_words.title(k) for k in roles.LABELS}, levels=roles.LEVEL_NAMES,
                               owner_only=roles.OWNER_ONLY_RIGHTS)

    @app.route("/settings/roles/user/<login>", methods=["POST"])
    def settings_user_perms_save(login):
        _owner_only()
        conn = get_conn()
        if not users.exists(conn, login):
            abort(404)
        base = users.get_role(conn, login)["role"]
        sections = {s: _level(request.form.get("s_" + s)) for s in _sections_of(base)}
        rights = {r: {"1": True, "0": False}.get(request.form.get("r_" + r, "")) for r in roles.KEYS}
        try:
            changed = roles.set_user_perms(conn, login, sections, rights, now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return redirect("/settings/roles/user/%s" % users.normalize(login))
        flash("Личные права сохранены: действуют сразу." if changed else "Изменений нет.", "ok")
        return redirect("/settings/roles/user/%s" % users.normalize(login))
