"""«Закрыть заказы разом»: pick the cards and the stage, see what moves and what does not, confirm. See order_bulk."""
from __future__ import annotations

import logging
import sqlite3

from flask import abort, flash, redirect, render_template, request

from .. import order_bulk, order_channel, orders, oth_sale, store, trash
from ..orders import OrderError
from .common import author, current_user, get_conn, has_right, login_required, safe_path
from .routes_design import office_new
from .routes_orders import _int, check_responsible, local_iso

log = logging.getLogger(__name__)
PANEL_LIMIT = 200                                     # the side panel of «Список»: at most this many orders a press (the lead 2026-11-04)


def _ids(values) -> list:
    out = []
    for value in values:
        for part in str(value).split(","):
            number = _int(part)
            if number:
                out.append(number)
    return out


def _back():
    """Back to «Список» with its filters (the form's `back`, a path of «Заказы» only)."""
    target = safe_path(request.form.get("back", ""))
    return redirect(target if target.startswith("/orders") else "/orders?v=list")


def _picked():
    """The selected orders of the side panel: the new view only (the old one has no panel; the lead 2026-11-04), PANEL_LIMIT at most."""
    if not office_new():
        abort(403)
    ids = sorted(set(_ids(request.form.getlist("id"))))
    if len(ids) > PANEL_LIMIT:
        flash("Разом — не больше %d заказов: выбрано %d." % (PANEL_LIMIT, len(ids)), "error")
        return None
    return ids


def _each(ids, change) -> tuple:
    """`change(card)` for every picked order still there (deleted meanwhile: skipped): (done, [refusals «№N: why»], stopped). The base busy too
    long: stop, what is done stays done (as order_bulk.run)."""
    done, refused = 0, []
    for card_id in ids:
        try:
            try:
                card = orders.get_card(get_conn(), card_id)
            except OrderError:
                continue
            done += 1 if change(card) else 0
        except OrderError as err:
            refused.append("№%d: %s" % (card_id, err))
        except sqlite3.Error:
            get_conn().rollback()
            log.exception("bulk action stopped at order %s", card_id)
            return done, refused, True
    return done, refused, False


def _said(what: str, done: int, refused: list, stopped: bool) -> None:
    flash("%s: %d." % (what, done), "ok" if done else "info")
    if stopped:
        flash("База была занята: остальные заказы не изменены. Откройте список и повторите.", "error")
    if refused:
        flash("Не изменены (%d): %s" % (len(refused), "; ".join(refused[:10]) + (" …" if len(refused) > 10 else "")), "error")


def register(app) -> None:
    # the side panel of «Список» in «Новый вид» (lane port-office-orders, the prototype's variant 3): the tag, the responsible and «Удалить» of
    # the selected orders — each order exactly as its own card does it (orders.update_card, check_responsible, trash.delete_order);
    # «Перевести на этап» is «Закрыть разом»'s check above, «Excel» is /orders/export.xlsx?ids=
    @app.route("/orders/bulk/tag", methods=["POST"])
    @login_required
    def orders_bulk_tag():
        ids, tag, on = _picked(), " ".join(request.form.get("tag", "").split()), request.form.get("mode") != "off"
        if ids is None:
            return _back()
        if not ids or not tag:
            flash("Отметьте заказы и впишите тег.", "error")
            return _back()
        if "," in tag:                                                   # a comma would make two tags of it (orders.tag_list)
            flash("Тег без запятой: один тег за раз.", "error")
            return _back()

        def change(card):
            tags = [t for t in card["tags"] if t != tag] + ([tag] if on else [])
            if tags == card["tags"]:
                return False
            return bool(orders.update_card(get_conn(), card["id"], {"tags": ",".join(tags)}, local_iso(), author()))
        done, refused, stopped = _each(ids, change)
        _said(("Поставлен тег «%s»" if on else "Снят тег «%s»") % tag, done, refused, stopped)
        return _back()

    @app.route("/orders/bulk/responsible", methods=["POST"])
    @login_required
    def orders_bulk_responsible():
        ids, login = _picked(), request.form.get("responsible", "").strip()
        if ids is None:
            return _back()
        if not ids or not login:
            flash("Отметьте заказы и выберите ответственного.", "error")
            return _back()

        def change(card):
            if card["responsible"] == login:
                return False
            check_responsible(app, get_conn(), login, card["responsible"])
            return bool(orders.update_card(get_conn(), card["id"], {"responsible": login}, local_iso(), author()))
        done, refused, stopped = _each(ids, change)
        _said("Ответственный сменён", done, refused, stopped)
        return _back()

    @app.route("/orders/bulk/channel", methods=["POST"])
    @login_required
    def orders_bulk_channel():
        """«Канал продажи» of the selected orders (2026-12-04): each as its card does it (order_channel.set_channel: its journal, a sale
        in a closed period refuses that order)."""
        ids, wanted = _picked(), request.form.get("channel", "")
        if ids is None:
            return _back()
        if not ids or wanted == "":
            flash("Отметьте заказы и выберите канал.", "error")
            return _back()
        done, refused, stopped = _each(ids, lambda card: order_channel.set_channel(get_conn(), card["id"], wanted, local_iso(), author()))
        _said("Канал продажи указан", done, refused, stopped)
        return _back()

    @app.route("/orders/bulk/pipeline", methods=["POST"])
    @login_required
    def orders_bulk_pipeline():
        """«Перенести в воронку» of the selected orders (2026-12-04: the old orders of the clients' catalog into «B2B» — «Фильтры» →
        «Откуда» → select all): each as its card does it (orders.move_to_pipeline: the stage of the same role, money unchanged)."""
        ids, target = _picked(), _int(request.form.get("f"))
        if ids is None:
            return _back()
        if not ids or not target:
            flash("Отметьте заказы и выберите воронку.", "error")
            return _back()

        def change(card):
            if card["stage"]["pipeline_id"] == target:
                return False
            orders.move_to_pipeline(get_conn(), card["id"], target, local_iso(), author())
            return True
        done, refused, stopped = _each(ids, change)
        _said("Перенесено в воронку", done, refused, stopped)
        return _back()

    @app.route("/orders/bulk/delete", methods=["POST"])
    @login_required
    def orders_bulk_delete():
        """«Удалить» of the side panel: first the list of the numbers to confirm, then each order to «Удалённые» as its own card does
        (trash.delete_order: the order's own record in the audit, restorable), and one record of the whole press (the lead 2026-11-04)."""
        if not has_right("bulk"):                                        # check_access asked «delete» (NEEDS); many at once: «bulk» too
            flash("Удалять разом может тот, у кого есть право массовых действий.", "error")
            return _back()
        ids = _picked()
        if ids is None:
            return _back()
        if not ids:
            flash("Отметьте заказы.", "error")
            return _back()
        conn = get_conn()
        if request.form.get("confirmed") != "1":
            cards = []
            for card_id in ids:
                try:
                    cards.append(orders.get_card(conn, card_id))
                except OrderError:
                    continue
            came = {c["id"]: trash.arrived_text(trash.arrived_info(conn, c["id"])) for c in cards}     # the owner 2026-11-28: always warned
            return render_template("office2/orders_bulk_delete.html", cards=cards, back=safe_path(request.form.get("back", "")) or "/orders?v=list",
                                   came={k: v for k, v in came.items() if v}, only_admin=trash.ARRIVED_ONLY_ADMIN,
                                   admin=(current_user().get("role") or "") in trash.ADMINS)
        deleted = []

        def change(card):
            trash.delete_order(conn, card["id"], local_iso(), author(), only_if=lambda c, _card: oth_sale.why_not_delete(c, card["id"]),
                               role=current_user().get("role") or "")
            deleted.append(card["id"])
            return True
        done, refused, stopped = _each(ids, change)
        if deleted or refused or stopped:                                # the same press again on orders already gone: nothing to record
            try:
                store.write_audit(conn, local_iso(), author(), "orders_bulk_delete",
                                  dict({"orders": deleted, "refused": len(refused)}, **({"stopped": True} if stopped else {})))
            except sqlite3.Error:                                        # each order has its own record of order_delete
                conn.rollback()
                log.exception("the record of a bulk delete is not written")
        _said("Удалено в «Удалённые» (вернуть можно там)", done, refused, stopped)
        return _back()

    @app.route("/orders/bulk")
    @login_required
    def orders_bulk_page():
        conn = get_conn()
        everything = request.args.get("from") == "all"                       # only «Новый заказ» unless all are asked for on purpose
        from_stage = None if everything else (_int(request.args.get("from")) or orders._first_stage(conn)["id"])
        cards = order_bulk.open_cards(conn, from_stage)
        targets = order_bulk.targets(conn)
        to = _int(request.args.get("to")) or next((s["id"] for s in targets if s["code"] == "cancel"), None)
        return render_template("orders_bulk.html", cards=cards[:order_bulk.LIMIT], more=max(len(cards) - order_bulk.LIMIT, 0),
                               stages=[s for s in orders.list_stages(conn) if s["kind"] == "open"], from_stage=from_stage, targets=targets, to=to, runs=order_bulk.runs(conn),
                               reason=request.args.get("reason") or order_bulk.DEFAULT_REASON)

    @app.route("/orders/bulk/check", methods=["POST"])
    @login_required
    def orders_bulk_check():
        conn = get_conn()
        ids, to, reason = _ids(request.form.getlist("id")), _int(request.form.get("to")), request.form.get("reason", "").strip()[:200]
        if not ids or not to:
            flash("Отметьте карточки и выберите этап.")
            return redirect("/orders/bulk")
        try:
            plan = order_bulk.check(conn, ids, to, reason)
        except OrderError as err:
            flash(str(err))
            return redirect("/orders/bulk")
        return render_template("orders_bulk_check.html", plan=plan, reason=reason, ids=",".join(str(c["id"]) for c in plan["ok"]))

    @app.route("/orders/bulk/run", methods=["POST"])
    @login_required
    def orders_bulk_run():
        conn = get_conn()
        ids, to = _ids([request.form.get("ids", "")]), _int(request.form.get("to"))
        try:
            done = order_bulk.run(conn, app.config["DB_PATH"], ids, to, request.form.get("reason", ""), request.form.get("expected", ""),
                                  local_iso(), author())
        except OrderError as err:
            flash(str(err))
            return redirect("/orders/bulk")
        flash("Переведено в «%s»: %d%s%s. Перед этим снята копия базы %s." % (
            done["stage"], done["moved"], " (%d изменили по ходу, они остались)" % done["skipped"] if done["skipped"] else "",
            "; база была занята, %d не переведены, повторите" % done["left"] if done["left"] else "", done["backup"]))
        return redirect("/orders?v=list")

    @app.route("/orders/bulk/undo/<int:audit_id>")
    @login_required
    def orders_bulk_undo_page(audit_id):
        try:
            plan = order_bulk.undo_check(get_conn(), audit_id)
        except OrderError as err:
            flash(str(err))
            return redirect("/orders/bulk")
        return render_template("orders_bulk_undo.html", plan=plan)

    @app.route("/orders/bulk/undo/<int:audit_id>", methods=["POST"])
    @login_required
    def orders_bulk_undo_run(audit_id):
        try:
            done = order_bulk.undo(get_conn(), app.config["DB_PATH"], audit_id, _ids(request.form.getlist("id")), local_iso(), author())
        except OrderError as err:
            flash(str(err))
            return redirect("/orders/bulk/undo/%d" % audit_id)
        flash("Возвращено на прежние этапы: %d%s%s. Перед этим снята копия базы %s." % (
            done["back"], " (%d не вернулись: их меняли по ходу)" % done["skipped"] if done["skipped"] else "",
            "; база была занята, %d не возвращены, повторите" % done["left"] if done["left"] else "", done["backup"]))
        return redirect("/orders?v=list")
