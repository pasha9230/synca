"""«Настройки заказов → Тик-Так» (tiktak.py, the owner 2026-12-08): the list of the own automations with their switch, the constructor
«Когда → Если → Сделать», «Проверить на заказе» (nothing is done) and the journal of the firings. Who holds the function «tiktak_edit» of
«Роли и права» creates, changes, switches and deletes (the owner 2026-12-25: the administrator and the partner by default); the hours of
the letters — the administrator; who only looks sees the page without forms. The built-in texts are listed with their switch (2026-12-25).
A template of «Шаблоны сообщений» may be made right in the constructor (a message action, «Новый шаблон»)."""
from __future__ import annotations

from flask import abort, flash, jsonify, redirect, render_template, request

from .. import message_texts, order_templates as templates, orders, supplier_mail, tasks, tiktak, users as panel_users
from .common import author, can_post, current_user, get_conn, has_right, login_required
from .routes_orders import local_iso

SLOTS = tiktak.MAX_ACTIONS


def _owner() -> bool:
    return current_user()["role"] == "owner"


def _need_owner() -> None:
    if not _owner():
        abort(403)


def _editor() -> bool:
    """Creates, changes, switches and deletes the own automations: the function «tiktak_edit» of «Роли и права» (the owner 2026-12-25:
    the administrator and the partner by default, set per role). check_access asks it too for the forms of functions.FUNCS."""
    return has_right("tiktak_edit")


def _need_editor() -> None:
    if not _editor():
        abort(403)


def _ajax() -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def parse(form) -> dict:
    """The form of the constructor as the raw parts tiktak.save checks (also shown back as typed when it is refused)."""
    hours = str(form.get("t_hours") or "").strip()
    if hours.isdigit() and form.get("t_unit") == "days":
        hours = str(int(hours) * 24)
    trigger = {"kind": form.get("t_kind", ""), "stages": form.getlist("t_stages"), "hours": hours, "field": form.get("t_field", ""),
               "value": form.get("t_value", ""), "days": form.get("t_days", ""), "time": form.get("t_time", ""),
               "weekdays": form.getlist("t_weekdays")}
    if trigger["kind"] == "date":
        trigger["field"] = form.get("t_date_field", "")
        trigger["days"] = str(-int(form.get("t_days") or 0)) if form.get("t_dir") == "before" and str(form.get("t_days") or "").isdigit() else form.get("t_days", "")
    conds = {"pipelines": form.getlist("c_pipelines"), "stages": form.getlist("c_stages"), "channels": form.getlist("c_channels"),
             "points": form.getlist("c_points"), "accounts": form.getlist("c_accounts"), "tag_has": form.get("c_tag_has", ""),
             "tag_not": form.get("c_tag_not", ""), "sum_min": form.get("c_sum_min", ""), "sum_max": form.get("c_sum_max", ""),
             "field": {"key": form.get("c_field_key", ""), "op": form.get("c_field_op", ""), "value": form.get("c_field_value", "")},
             "chat": form.get("c_chat", ""), "phone": form.get("c_phone", ""), "mim": form.get("c_mim", "")}
    actions = []
    for i in range(1, SLOTS + 1):
        p = "a%d_" % i
        kind = form.get(p + "kind", "")
        if not kind:
            continue
        actions.append({"kind": kind, "stage": form.get(p + "stage", ""), "tag": form.get(p + "tag", ""), "task_kind": form.get(p + "task_kind", ""),
                        "title": form.get(p + "title", ""), "to": form.get(p + {"task": "task_to", "staff_message": "staff_to"}.get(kind, "notify_to"), ""),
                        "hours": form.get(p + "hours", ""), "template": form.get(p + ("staff_template" if kind == "staff_message" else "template"), ""), "new_name": form.get(p + "new_name", ""),
                        "new_audience": form.get(p + "new_audience", "client"), "new_body": form.get(p + "new_body", ""),
                        "channel": form.get(p + "channel", ""), "text": form.get(p + "text", ""), "field": form.get(p + "field", ""),
                        "value": form.get(p + "value", ""), "mail": form.get(p + "mail", "")})
    return {"name": form.get("name", ""), "trigger": trigger, "conds": conds, "actions": actions, "hours_from": form.get("hours_from", "10"),
            "hours_to": form.get("hours_to", "20"), "per_order": form.get("per_order", "3"), "per_day": form.get("per_day", "100")}


def _new_templates(conn, actions) -> list:
    """«Новый шаблон» of a message action: made in «Шаблоны сообщений» first (its name may not be one of the texts the system sends itself).
    Returns the ids made (taken back when the automation is refused)."""
    out: list = []
    for action in actions:
        if action["kind"] != "message" or action["template"] != "new":
            continue
        name = " ".join(str(action["new_name"] or "").split())
        if message_texts.taken(name):
            raise tiktak.TikTakError("Имя «%s» занято текстом, который система отправляет сама: назовите шаблон иначе." % name)
        try:
            made = templates.add_template(conn, name, action["new_audience"], action["new_body"])
        except orders.OrderError as err:
            raise tiktak.TikTakError("Новый шаблон: %s" % err)
        action["template"] = str(made)
        out.append(made)
    return out


def _choices(conn) -> dict:
    from .. import custom_fields, order_channel
    staff = [u for u in panel_users.list_users(conn) if u["active"] and u["role"] not in ("client", "point")]
    fields = custom_fields.list_fields(conn, "order", with_hidden=False)
    return {"triggers": tiktak.TRIGGERS, "actions": tiktak.ACTIONS, "pipelines": orders.list_pipelines(conn), "stages": orders.all_stages(conn),
            "channels": order_channel.choices(conn), "points": [{"id": r[0], "name": r[1]} for r in conn.execute("SELECT id, name FROM point ORDER BY name")],
            "accounts": [{"id": r[0], "name": r[1]} for r in conn.execute("SELECT id, name FROM account ORDER BY id")],
            "std_fields": tiktak.STD_FIELDS, "date_fields": tiktak.DATE_FIELDS, "set_fields": tiktak.SET_FIELDS, "cf": fields,
            "cf_dates": [f for f in fields if f["kind"] == "date"], "task_kinds": tasks.kind_choices(conn), "task_to": tiktak.TASK_TO,
            "notify_to": tiktak.NOTIFY_TO, "staff": [{"login": u["login"], "name": panel_users.person_name(conn, u["login"])} for u in staff],
            "templates": templates.list_templates(conn), "audiences": templates.AUDIENCES, "variables": templates.VARIABLES,
            "mails": [(t["key"], t["name"]) for t in supplier_mail.order_listing(conn)], "staff_to": tiktak.STAFF_TO, "no_move": tiktak.NO_MOVE, "slots": SLOTS, "weekday_names": ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")}


def _form_item(item: dict) -> dict:
    """A saved automation as the form shows it (the same shape parse gives)."""
    t = dict(item["trigger"])
    if t.get("kind") == "date":
        t["date_field"], days = t.get("field", ""), int(t.get("days") or 0)
        t["dir"], t["days"] = ("before" if days < 0 else "after"), abs(days)
    if t.get("kind") in ("stale", "no_answer") and int(t.get("hours") or 0) % 24 == 0:
        t["unit"], t["hours"] = "days", int(t["hours"]) // 24
    return dict(item, trigger=t)


def register(app) -> None:
    @app.route("/orders/settings/tiktak")
    @login_required
    def tiktak_page():
        """The own automations and the built-in ones (the texts the panel sends by itself) in one list (the owner 2026-12-25, the mockup of
        2026-12-04): «Все / Свои / Встроенные / Включённые / Выключенные», «Кому», the switch of each and of several («было → станет»)."""
        conn, now = get_conn(), local_iso()
        if _editor():
            tiktak.ensure_presets(conn, now, author())
        own = tiktak.listing(conn)
        for i in own:
            i["when"] = tiktak.trigger_text(conn, i["trigger"])
            i["if"] = tiktak.conds_text(conn, i)
            i["do"] = [tiktak.describe_action(conn, a) for a in i["actions"]]
            i["to"] = tiktak.recipients(conn, i)
        built = tiktak.builtins(conn)
        shown = request.args.get("show", "")
        to = request.args.get("to", "")
        to = to if to in tiktak.TO_KINDS else ""
        items = [] if shown == "builtin" else own
        builtin = [] if shown == "own" else built
        if shown in ("on", "off"):
            items = [i for i in items if i["enabled"] == (shown == "on")]
            builtin = [b for b in builtin if b["enabled"] == (shown == "on")]
        if to:
            items = [i for i in items if to in i["to"]]
            builtin = [b for b in builtin if to in b["to"]]
        counts = {"": len(own) + len(built), "own": len(own), "builtin": len(built),
                  "on": sum(1 for i in own + built if i["enabled"]), "off": sum(1 for i in own + built if not i["enabled"])}
        tab = "journal" if request.args.get("tab") == "journal" else "list"
        status = request.args.get("status", "")
        auto = request.args.get("auto", "")
        order = request.args.get("order", "").strip().lstrip("№")
        journal = tiktak.journal(conn, auto_id=int(auto) if auto.isdigit() else None, status=status,
                                 order_id=int(order) if order.isascii() and order.isdigit() else None) if tab == "journal" else []
        return render_template("orders_tiktak.html", tab="tiktak", view=tab, items=items, builtin=builtin, counts=counts, to_kinds=tiktak.TO_KINDS,
                               f_to=to, stats=tiktak.stats(conn, now), show=shown, journal=journal, all_items=own, statuses=tiktak.STATUS_NAMES,
                               f_status=status, f_auto=auto, f_order=order, edit=_editor(), text_edit=can_post("orders_text_switch"),
                               mail_edit=_owner(), mail_hours=tiktak.mail_hours(conn))

    @app.route("/orders/settings/tiktak/bulk", methods=["POST"])
    @login_required
    def tiktak_bulk():
        """«Включить / Выключить выбранные»: first «было → станет» (nothing changed), then «Подтвердить»; the page after it offers «Вернуть
        как было» (the same form with the changed ones back). Own automations: tiktak_edit (check_access); built-in texts: also the switch
        of «Шаблоны сообщений» (orders_text_switch)."""
        _need_editor()
        conn, f = get_conn(), request.form
        on = f.get("on") == "1"
        texts = f.getlist("text")
        if texts and not can_post("orders_text_switch"):
            abort(403)
        rows = tiktak.bulk_plan(conn, f.getlist("auto"), texts, on)
        if not rows:
            flash("Отметьте галочками автодействия, которые включить или выключить.", "error")
            return redirect("/orders/settings/tiktak")
        if f.get("confirm") != "1":
            return render_template("orders_tiktak_bulk.html", tab="tiktak", rows=rows, on=on, done=None)
        changed = tiktak.bulk_apply(conn, rows, local_iso(), author())
        flash("Готово: %s %d из %d." % ("включено" if on else "выключено", len(changed), len(rows)), "ok")
        return render_template("orders_tiktak_bulk.html", tab="tiktak", rows=rows, on=on, done=changed)

    @app.route("/orders/settings/tiktak/mail-hours", methods=["POST"])
    @login_required
    def tiktak_mail_hours():
        """The hours (Moscow) the letters to the supplier of the automations go; outside them a letter waits for their start."""
        _need_owner()
        conn = get_conn()
        try:
            tiktak.set_mail_hours(conn, request.form.get("from"), request.form.get("to"), local_iso(), author())
            flash("Письма поставщику из автодействий: с %d:00 до %d:00." % tiktak.mail_hours(conn), "ok")
        except tiktak.TikTakError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/orders/settings/tiktak")

    @app.route("/orders/settings/tiktak/new")
    @app.route("/orders/settings/tiktak/<int:auto_id>")
    @login_required
    def tiktak_form(auto_id=None):
        conn = get_conn()
        item, check = None, None
        if auto_id is not None:
            try:
                item = _form_item(tiktak.get(conn, auto_id))
            except tiktak.TikTakError:
                abort(404)
            number = request.args.get("check", "").strip().lstrip("№")
            if number:
                try:
                    if not (number.isascii() and number.isdigit() and len(number) <= 9):
                        raise tiktak.TikTakError("Номер заказа панели — только цифры.")
                    check = tiktak.check_on_order(conn, auto_id, int(number), local_iso())
                except tiktak.TikTakError as err:
                    flash(str(err), "error")
        elif not _editor():
            abort(403)
        return render_template("orders_tiktak_form.html", tab="tiktak", item=item, check=check, edit=_editor(), **_choices(conn))

    @app.route("/orders/settings/tiktak/save", methods=["POST"])
    @login_required
    def tiktak_save():
        _need_editor()
        conn, f = get_conn(), request.form
        auto_id = int(f["id"]) if str(f.get("id") or "").isdigit() else None
        raw = parse(f)
        made: list = []
        try:
            if auto_id is not None:
                tiktak.get(conn, auto_id)
            made = _new_templates(conn, raw["actions"])
            saved = tiktak.save(conn, auto_id, name=raw["name"], trigger=raw["trigger"], conds=raw["conds"], actions=raw["actions"],
                                hours_from=raw["hours_from"], hours_to=raw["hours_to"], per_order=raw["per_order"], per_day=raw["per_day"],
                                now=local_iso(), who=author())
        except tiktak.TikTakError as err:
            conn.rollback()
            for template_id in made:                               # no template left behind by a refused automation
                try:
                    templates.delete_template(conn, template_id)
                except orders.OrderError:
                    conn.rollback()
            for action in raw["actions"]:
                if action["kind"] == "message" and action["template"] in [str(t) for t in made]:
                    action["template"] = "new"
            flash(str(err), "error")
            item = dict(raw, id=auto_id, enabled=bool(auto_id and tiktak.get(conn, auto_id)["enabled"]))
            item["trigger"] = dict(raw["trigger"], date_field=f.get("t_date_field", ""), dir=f.get("t_dir", "after"), unit=f.get("t_unit", "hours"),
                                   hours=f.get("t_hours", ""), days=f.get("t_days", ""))
            return render_template("orders_tiktak_form.html", tab="tiktak", item=item, check=None, edit=True, **_choices(conn)), 400
        flash("Автодействие сохранено." + ("" if auto_id else " Оно выключено: проверьте на заказе и включите."), "ok")
        return redirect("/orders/settings/tiktak/%d" % saved)

    @app.route("/orders/settings/tiktak/<int:auto_id>/switch", methods=["POST"])
    @login_required
    def tiktak_switch(auto_id):
        """Вкл/выкл: by the page's script at once (JSON), without it by the button of the form."""
        _need_editor()
        conn, on = get_conn(), request.form.get("on") == "1"
        try:
            name = tiktak.get(conn, auto_id)["name"]
            tiktak.set_enabled(conn, auto_id, on, local_iso(), author())
        except tiktak.TikTakError as err:
            if _ajax():
                return jsonify(ok=False, error=str(err)), 400
            flash(str(err), "error")
            return redirect("/orders/settings/tiktak")
        if _ajax():
            return jsonify(ok=True, id=auto_id, on=on)
        flash(("Автодействие «%s» включено: срабатывает на то, что произойдёт с этой минуты." if on else "Автодействие «%s» выключено.") % name, "ok")
        back = str(request.form.get("back") or "")
        return redirect(back if back == "/orders/settings/tiktak/%d" % auto_id else "/orders/settings/tiktak")

    @app.route("/orders/settings/tiktak/<int:auto_id>/copy", methods=["POST"])
    @login_required
    def tiktak_copy(auto_id):
        _need_editor()
        try:
            new = tiktak.copy(get_conn(), auto_id, local_iso(), author())
        except tiktak.TikTakError as err:
            flash(str(err), "error")
            return redirect("/orders/settings/tiktak")
        flash("Копия сохранена выключенной.", "ok")
        return redirect("/orders/settings/tiktak/%d" % new)

    @app.route("/orders/settings/tiktak/<int:auto_id>/delete", methods=["POST"])
    @login_required
    def tiktak_delete(auto_id):
        _need_editor()
        try:
            tiktak.delete(get_conn(), auto_id, local_iso(), author())
            flash("Автодействие удалено. Его журнал сохранён.", "ok")
        except tiktak.TikTakError as err:
            flash(str(err), "error")
        return redirect("/orders/settings/tiktak")
