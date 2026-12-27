"""«B2B → Компании» (b2b_groups.py, the owner 2026-12-25): the office's list of the companies with their points, the card of a company
(the points with their money and the sums, the people, the journal), and the client's own «Мои точки» (the owner of a company) and the
choice of the point he works as. Section «users» as the rest of «B2B»: the owner changes, the partner looks."""
from __future__ import annotations

from flask import abort, flash, make_response, redirect, render_template, request, session

from .. import b2b_clients as b2b, b2b_export, b2b_groups as groups, users
from . import export_view
from .common import author, can_post, current_user, get_conn, now_iso
from .routes_b2b_clients import section_values
from .common import audit_text


def _month() -> str:
    from .routes_orders import local_iso
    return local_iso()[:7]


def _items(conn, q: str = "") -> list:
    """The companies of the list (the search: the company, its people, its points by the name, the login, the phone, the address)."""
    needle = " ".join(str(q or "").split()).casefold()
    out, month = [], _month()
    for comp in groups.companies(conn):
        pts = groups.points(conn, comp["id"])
        people = groups.members(conn, comp["id"])
        if needle:
            hay = " ".join([comp["name"], comp["legal_name"], comp["inn"]] + [p["name"] + " " + p["login"] + " " + p["address"] + " " + p["phone"] for p in pts]
                           + [m["name"] + " " + m["login"] for m in people]).casefold()
            if needle not in hay:
                continue
        out.append({"company": comp, "points": pts, "members": people, "money": groups.money(conn, [p["login"] for p in pts], month)})
    return out


def _company_or_404(conn, company_id) -> dict:
    comp = groups.company(conn, company_id)
    if comp is None or comp["removed_at"]:
        abort(404)
    return comp


def _error(err) -> None:
    flash(str(err), "field:" + err.field if getattr(err, "field", "") else "error")


def register(app) -> None:
    # ---- the office -------------------------------------------------------------------------------------------------------------

    @app.route("/b2b/companies")
    def b2b_companies_page():
        conn = get_conn()
        q = (request.args.get("q") or "").strip()[:80]
        return render_template("b2b_companies.html", items=_items(conn, q), q=q, statuses=b2b.STATUSES, removed=groups.removed_companies(conn),
                               xport=export_view.window(b2b_export.COMPANIES, "/b2b/companies/export"), **section_values(conn, "companies"))

    @app.route("/b2b/companies/export")
    def b2b_companies_export():
        conn = get_conn()
        items = _items(conn, (request.args.get("q") or "").strip()[:80])
        try:
            return export_view.send(b2b_export.COMPANIES, lambda fields: b2b_export.company_rows(items))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect("/b2b/companies")

    @app.route("/b2b/companies/new")
    def b2b_company_new_page():
        if not can_post("b2b_company_create"):       # «Партнёр» only looks: no form it may not send (test_buttons_by_rights)
            return redirect("/b2b/companies")
        conn = get_conn()
        return render_template("b2b_company_new.html", form={}, **section_values(conn, "companies"))

    @app.route("/b2b/companies/new", methods=["POST"])
    def b2b_company_create():
        conn = get_conn()
        try:
            cid = groups.create_company(conn, request.form, now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return render_template("b2b_company_new.html", form=request.form, error_field=err.field, **section_values(conn, "companies")), 400
        flash("Компания создана: добавьте её точки и пользователей.", "ok")
        return redirect("/b2b/company/%d" % cid)

    def card(conn, comp, status=200, form=None, error_field="", member_form=None, made=None):
        pts = groups.points(conn, comp["id"])
        people = groups.members(conn, comp["id"])
        editing = groups.member(conn, request.args.get("member", "")) if can_post("b2b_member_save") else None
        if editing and editing["company_id"] != comp["id"]:
            editing = None
        of = groups.companies_of(conn)
        free = [c for c in b2b.list_clients(conn) if of.get(c["login"]) != comp["id"]]       # «Перенести в компанию»: the others
        names = {p["login"]: p["name"] for p in pts}
        journal = [dict(j, text=audit_text(j)) for j in groups.journal(conn, comp["id"])]
        body = render_template("b2b_company.html", comp=comp, points=pts, people=people, money=groups.money(conn, [p["login"] for p in pts], _month()),
                               form=form or comp, error_field=error_field, member_form=member_form or editing or {}, editing=editing,
                               free=free, free_company={c["login"]: of.get(c["login"]) for c in free}, companies={c["id"]: c["name"] for c in groups.companies(conn)},
                               names=names, kinds=groups.KINDS, kind_hints=groups.KIND_HINTS, jobs=groups.JOBS, statuses=b2b.STATUSES,
                               journal=journal, made=made, user_names={u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)},
                               **section_values(conn, "companies"))
        response = make_response(body, status)
        if made:
            response.headers["Cache-Control"] = "no-store"          # a password made here is shown once: never kept by a cache
        return response

    @app.route("/b2b/company/<int:company_id>")
    def b2b_company_page(company_id):
        conn = get_conn()
        return card(conn, _company_or_404(conn, company_id))

    @app.route("/b2b/company/<int:company_id>", methods=["POST"])
    def b2b_company_save(company_id):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        try:
            changed = groups.save_company(conn, comp["id"], request.form, now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return card(conn, comp, 400, request.form, err.field)
        flash("Компания сохранена." if changed else "Изменений нет.", "ok" if changed else "info")
        return redirect("/b2b/company/%d" % comp["id"])

    @app.route("/b2b/company/<int:company_id>/remove", methods=["POST"])
    def b2b_company_remove(company_id):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        try:
            groups.remove_company(conn, comp["id"], now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return redirect("/b2b/company/%d" % comp["id"])
        flash("Компания «%s» удалена." % comp["name"], "ok")
        return redirect("/b2b/companies")

    @app.route("/b2b/company/<int:company_id>/restore", methods=["POST"])
    def b2b_company_restore(company_id):
        """«Вернуть» a removed company («Удалённые компании» of the list)."""
        conn = get_conn()
        try:
            groups.restore_company(conn, company_id, now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return redirect("/b2b/companies#removed")
        flash("Компания возвращена.", "ok")
        return redirect("/b2b/company/%d" % company_id)

    @app.route("/b2b/company/<int:company_id>/join", methods=["POST"])
    def b2b_company_join(company_id):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        try:
            changed = groups.join(conn, request.form.get("point", ""), comp["id"], now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return redirect("/b2b/company/%d#points" % comp["id"])
        flash("Точка добавлена в компанию: её деньги, уровень и заказы остались прежними." if changed else "Точка уже в этой компании.", "ok" if changed else "info")
        return redirect("/b2b/company/%d#points" % comp["id"])

    @app.route("/b2b/company/<int:company_id>/leave", methods=["POST"])
    def b2b_company_leave(company_id):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        login = users.normalize(request.form.get("point", ""))
        if groups.company_of(conn, login) != comp["id"]:
            abort(404)
        try:
            groups.leave(conn, login, now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return redirect("/b2b/company/%d#points" % comp["id"])
        flash("Точка убрана из компании и работает как отдельный клиент.", "ok")
        return redirect("/b2b/company/%d#points" % comp["id"])

    @app.route("/b2b/company/<int:company_id>/members", methods=["POST"])
    def b2b_member_add(company_id):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        try:
            made = groups.add_member(conn, comp["id"], request.form, now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return card(conn, comp, 400, member_form=request.form)
        if made["password"]:
            return card(conn, comp, made=made)
        flash("Пользователь %s добавлен." % made["login"], "ok")
        return redirect("/b2b/company/%d#people" % comp["id"])

    @app.route("/b2b/company/<int:company_id>/members/<login>", methods=["POST"])
    def b2b_member_save(company_id, login):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        try:
            changed = groups.save_member(conn, comp["id"], login, request.form, now_iso(), author())
        except groups.GroupError as err:
            _error(err)
            return redirect("/b2b/company/%d?member=%s#people" % (comp["id"], users.normalize(login)))
        flash("Пользователь сохранён." if changed else "Изменений нет.", "ok" if changed else "info")
        return redirect("/b2b/company/%d#people" % comp["id"])

    @app.route("/b2b/company/<int:company_id>/members/<login>/active", methods=["POST"])
    def b2b_member_active(company_id, login):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        on = request.form.get("on") == "1"
        try:
            groups.set_member_active(conn, comp["id"], login, on, now_iso(), author())
        except (groups.GroupError, users.UserError) as err:
            _error(err)
            return redirect("/b2b/company/%d#people" % comp["id"])
        flash("Вход возвращён." if on else "Пользователь отключён: войти не сможет, его данные сохранены.", "ok")
        return redirect("/b2b/company/%d#people" % comp["id"])

    @app.route("/b2b/company/<int:company_id>/members/<login>/remove", methods=["POST"])
    def b2b_member_remove(company_id, login):
        """«Удалить» a person: out of the list, the login closed; 30 days «Пользователи → Удалённые → Восстановить»."""
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        try:
            groups.remove_member(conn, comp["id"], login, now_iso(), author())
        except (groups.GroupError, users.UserError) as err:
            _error(err)
            return redirect("/b2b/company/%d#people" % comp["id"])
        flash("Пользователь удалён: вход закрыт. Вернуть можно 30 дней — «Пользователи → Удалённые → Восстановить».", "ok")
        return redirect("/b2b/company/%d#people" % comp["id"])

    @app.route("/b2b/company/<int:company_id>/members/<login>/password", methods=["POST"])
    def b2b_member_password(company_id, login):
        conn = get_conn()
        comp = _company_or_404(conn, company_id)
        try:
            password = groups.new_password(conn, comp["id"], login, now_iso(), author())
        except (groups.GroupError, users.UserError) as err:
            _error(err)
            return redirect("/b2b/company/%d#people" % comp["id"])
        return card(conn, comp, made={"login": users.normalize(login), "password": password, "again": True})

    # ---- the client's panel: the owner of a company ------------------------------------------------------------------------------

    def _owner_group():
        group = current_user().get("b2b_group")
        if not group or group["kind"] != "owner":
            abort(403)
        return group

    @app.route("/shop/company")
    def shop_company_page():
        group = _owner_group()
        conn = get_conn()
        pts = [p for p in groups.points(conn, group["company_id"]) if p["login"] in {x["login"] for x in group["points"]}]
        from .routes_shop import _page
        return _page("shop_company.html", conn, group["point"], group=group, points=pts, money=groups.money(conn, [p["login"] for p in pts], _month()))

    @app.route("/shop/point", methods=["POST"])
    def shop_point_switch():
        group = _owner_group()
        chosen = users.normalize(request.form.get("point", ""))
        if chosen not in {p["login"] for p in group["points"]}:
            abort(403)
        session[groups.SESSION_KEY] = chosen
        name = next(p["name"] for p in group["points"] if p["login"] == chosen)
        flash("Вы работаете за точку «%s»: каталог, корзина и заказы — этой точки." % name, "ok")
        back = str(request.form.get("back") or "/shop")
        return redirect(back if back.startswith("/shop") and "//" not in back and "\\" not in back else "/shop")
