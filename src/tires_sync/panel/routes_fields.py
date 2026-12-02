"""«Настройки заказов → Поля и задачи» (the owner 2026-12-02, step 6 of the system map): the own fields of the cards of the orders and the
clients (custom_fields.py) and «Виды задач» (tasks.kind_types). The page and its forms are «Настройка» (the admin changes, the partner
looks); the values of a card are saved as the card is: an order's with «Заказы → менять», a client's with «CRM → менять» (common.SECTION_OF).
A manager of a point neither sees nor saves them (not in POINT_PAGES)."""
from __future__ import annotations

from flask import abort, flash, redirect, render_template, request

from .. import custom_fields, orders, tasks
from .common import author, can, get_conn, login_required, now_iso, own_point
from .routes_orders import local_iso


def _typed(form) -> dict:
    """{field id: what was typed} of the fields the form showed (`fields`: their ids; an unticked yes/no sends nothing: "")."""
    out = {}
    for raw in form.getlist("fields"):
        if str(raw).isdigit():
            out[int(raw)] = form.get("cf_%s" % raw, "")
    return out


def register(app) -> None:
    def custom_card(entity: str, entity_id, pipeline_id=None, stage_id=None) -> list:
        """For the cards: the block «Дополнительные поля» (empty for a point and with no field)."""
        if own_point() is not None:
            return []
        return custom_fields.card(get_conn(), entity, entity_id, pipeline_id, stage_id)

    def custom_filters(entity: str) -> list:
        """For the lists: the fields to filter by (none for a point)."""
        if own_point() is not None:
            return []
        return custom_fields.filter_fields(get_conn(), entity)

    app.jinja_env.globals.update(custom_card=custom_card, custom_filters=custom_filters)

    @app.route("/orders/settings/fields")
    @login_required
    def orders_fields_page():
        conn = get_conn()
        orders.ensure_pipeline(conn, local_iso())
        pipelines = orders.list_pipelines(conn)
        stages = orders.all_stages(conn)
        names = {p["id"]: p["name"] for p in pipelines}
        return render_template("orders_fields.html", tab="fields", fields=custom_fields.list_fields(conn), entities=custom_fields.ENTITIES,
                               kinds=custom_fields.KINDS, pipelines=pipelines, stages=stages, pipeline_names=names,
                               stage_names={s["id"]: s["name"] for s in stages}, task_types=tasks.kind_types(conn), colors=tasks.COLORS,
                               edit=can("setup", "edit"))

    @app.route("/orders/settings/fields/save", methods=["POST"])
    @login_required
    def orders_field_save():
        f, conn = request.form, get_conn()
        field_id = int(f["field_id"]) if str(f.get("field_id") or "").isdigit() else None
        try:
            custom_fields.save_field(conn, field_id, entity=f.get("entity", ""), name=f.get("name", ""), kind=f.get("kind", ""),
                                     options=f.get("options", ""), required=f.get("required") == "1", pipeline_id=f.get("pipeline_id"),
                                     stages=f.getlist("stages"), hidden=f.get("hidden") == "1", now=local_iso(), author=author())
            flash("Поле сохранено.", "info")
        except custom_fields.FieldError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/orders/settings/fields#fields")

    @app.route("/orders/settings/fields/<int:field_id>/shift", methods=["POST"])
    @login_required
    def orders_field_shift(field_id):
        conn = get_conn()
        try:
            custom_fields.shift_field(conn, field_id, 1 if request.form.get("to") == "down" else -1, local_iso(), author())
        except custom_fields.FieldError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/orders/settings/fields#fields")

    @app.route("/orders/settings/task-types/save", methods=["POST"])
    @login_required
    def orders_task_type_save():
        f, conn = request.form, get_conn()
        try:
            tasks.save_type(conn, f.get("key", ""), name=f.get("name", ""), color=f.get("color", ""), default_hours=f.get("default_hours", "0"),
                            hidden=f.get("hidden") == "1", now=local_iso(), author=author())
            flash("Вид задачи сохранён.", "info")
        except tasks.TaskError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/orders/settings/fields#task-types")

    @app.route("/orders/<int:card_id>/fields", methods=["POST"])
    @login_required
    def order_fields_save(card_id):
        conn = get_conn()
        if own_point() is not None:
            abort(403)
        if conn.execute("SELECT 1 FROM order_card WHERE id = ?", (card_id,)).fetchone() is None:
            abort(404)
        try:
            lines = custom_fields.save_values(conn, "order", card_id, _typed(request.form), local_iso(), author())
            flash("Поля сохранены." if lines else "Изменений нет.", "info")
        except custom_fields.FieldError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/orders/%d#custom-fields" % card_id)

    @app.route("/clients/<int:client_id>/fields", methods=["POST"])
    @login_required
    def client_fields_save(client_id):
        conn = get_conn()
        if own_point() is not None:
            abort(403)
        if conn.execute("SELECT 1 FROM client WHERE id = ? AND merged_into IS NULL", (client_id,)).fetchone() is None:
            abort(404)
        try:
            lines = custom_fields.save_values(conn, "client", client_id, _typed(request.form), now_iso(), author())   # the journal is UTC (clients._moscow)
            flash("Поля сохранены." if lines else "Изменений нет.", "info")
        except custom_fields.FieldError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/clients/%d#custom-fields" % client_id)
