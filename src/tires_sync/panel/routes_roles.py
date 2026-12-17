"""«Настройки → Роли и права» (the owner 2026-12-01, roles.py): the roles of the panel, an own role made by copying, its ticks by section
(«смотреть» / «менять», the levels the code already has) and the rights apart, a person's own ticks over the role, the journal of the
rights. The built-in owner only (common.SECTION_OF «users» and the check below): nobody else changes who may do what."""
from __future__ import annotations

from flask import abort, flash, redirect, render_template, request

from .. import roles, users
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


def register(app) -> None:
    @app.route("/settings/roles")
    def settings_roles_page():
        _owner_only()
        conn = get_conn()
        return render_template("settings_roles.html", tab="roles", roles_list=roles.list_roles(conn), sections=users.SECTIONS,
                               rights=users.RIGHTS, bases=roles.BASES, people=users.list_users(conn), journal=roles.journal(conn, 100),
                               choices=roles.choices(conn), levels=roles.LEVEL_NAMES, columns=roles.columns(conn), rows=roles.rows(), kind_of=roles.kind_of)

    @app.route("/settings/roles/table", methods=["POST"])
    def settings_roles_table():
        """«Сохранить всё» of the table «роль × функция»: every column sent (`m` = its key) — the sections' levels and the ticks."""
        _owner_only()
        conn = get_conn()
        changed, errors = 0, []
        for key in request.form.getlist("m"):
            sections = {s: request.form.get("m.%s.s.%s" % (key, s)) for s in users.SECTIONS if request.form.get("m.%s.s.%s" % (key, s)) is not None}
            on = [k for k in roles.KEYS if request.form.get("m.%s.r.%s" % (key, k)) == "1"]
            try:
                if roles.set_role(conn, key, sections, on, now_iso(), author()):
                    changed += 1
            except users.UserError as err:
                errors.append(str(err))
        conn.commit()
        for text in errors:
            flash(text, "error")
        flash(("Сохранено: изменены права ролей — %d. Действует сразу, изменения — в журнале ниже." % changed) if changed else "Изменений нет.", "ok")
        return redirect("/settings/roles#table")

    @app.route("/settings/roles/table/like", methods=["POST"])
    def settings_roles_like():
        """«Как у роли …» of one column."""
        _owner_only()
        conn = get_conn()
        try:
            changed = roles.copy_like(conn, request.form.get("key", ""), request.form.get("source", ""), now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return redirect("/settings/roles#table")
        conn.commit()
        flash("Права скопированы." if changed else "Права уже такие же.", "ok")
        return redirect("/settings/roles#table")

    @app.route("/settings/roles/table/reset", methods=["POST"])
    def settings_roles_reset():
        """«Как в системе»: a built-in role back to the rights of the code."""
        _owner_only()
        conn = get_conn()
        try:
            roles.reset_builtin(conn, request.form.get("key", ""), now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return redirect("/settings/roles#table")
        conn.commit()
        flash("Права роли — как в системе.", "ok")
        return redirect("/settings/roles#table")

    @app.route("/settings/roles/new", methods=["POST"])
    def settings_role_create():
        _owner_only()
        try:
            role_id = roles.create(get_conn(), request.form.get("name", ""), request.form.get("copy_from", ""), now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return redirect("/settings/roles")
        flash("Роль создана: права скопированы, поправьте галочки и сохраните.", "ok")
        return redirect("/settings/roles/%d" % role_id)

    @app.route("/settings/roles/<int:role_id>")
    def settings_role_page(role_id):
        _owner_only()
        conn = get_conn()
        role = roles.role_row(conn, role_id)
        if role is None or role["removed"]:
            abort(404)
        people = [u for u in users.list_users(conn) if u["role_id"] == role["id"]]
        return render_template("settings_role.html", tab="roles", role=role, sections=users.SECTIONS, shown=_sections_of(role["base"]),
                               rights=users.RIGHTS, roles_names=users.ROLES, people=people, levels=roles.LEVEL_NAMES,
                               owner_only=roles.OWNER_ONLY_RIGHTS)

    @app.route("/settings/roles/<int:role_id>", methods=["POST"])
    def settings_role_save(role_id):
        _owner_only()
        conn = get_conn()
        role = roles.role_row(conn, role_id)
        if role is None or role["removed"]:
            abort(404)
        sections = {s: _level(request.form.get("s_" + s)) or 0 for s in _sections_of(role["base"])}
        rights = [r for r in users.RIGHTS if request.form.get("r_" + r) == "1"]
        try:
            changed = roles.save(conn, role_id, request.form.get("name", ""), sections, rights, now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return redirect("/settings/roles/%d" % role_id)
        flash("Роль сохранена: права людей с этой ролью изменились сразу." if changed else "Изменений нет.", "ok")
        return redirect("/settings/roles/%d" % role_id)

    @app.route("/settings/roles/<int:role_id>/remove", methods=["POST"])
    def settings_role_remove(role_id):
        _owner_only()
        try:
            roles.remove(get_conn(), role_id, now_iso(), author())
        except users.UserError as err:
            flash(str(err), "error")
            return redirect("/settings/roles/%d" % role_id)
        flash("Роль удалена.", "ok")
        return redirect("/settings/roles")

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
                               sections=users.SECTIONS, shown=_sections_of(info["role"]), rights=roles.LABELS, levels=roles.LEVEL_NAMES,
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
