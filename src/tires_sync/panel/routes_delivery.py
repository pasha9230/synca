"""«Доставки» of the office and the panel of a driver (delivery.py; the owner 2026-12-17, the mockup 5, step 1).

The office (/deliveries, section «Заказы»): «Нужно отвезти» → «В рейс водителю» on a day, the runs of the day with ↑ ↓ and «Убрать из
рейса», the alerts with «Разобрался». The driver (/driver, the role «driver» only — common.DRIVER_PAGES): «Сегодня», a stop, «Мои деньги».
Every row and stop the driver opens or presses is his own (delivery.stop_of), else 404. A press of the driver carries a one-time token
(delivery.claim): a double tap does nothing twice. The moves of an order are the point's own (routes_mypoint.act): «Доставил» on a point is
its «Приехал», on a client's address its «Выдал»."""
from __future__ import annotations

import secrets
from datetime import date, timedelta

from flask import abort, current_app, flash, redirect, render_template, request

from .. import delivery, orders
from .common import author, can, current_user, get_conn, login_required
from .routes_orders import local_iso, local_now


def _today() -> str:
    return local_now().date().isoformat()


def _token() -> str:
    return secrets.token_hex(12)


def register(app) -> None:
    # ---- the office ------------------------------------------------------------------------------------------------------------

    def _office_day() -> str:
        raw = str(request.values.get("day") or "").strip()
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            return _today()

    def _back(day: str):
        return redirect("/deliveries?day=%s" % day)

    @app.route("/deliveries")
    @login_required
    def deliveries_page():
        conn = get_conn()
        day = _office_day()
        today = _today()
        d = date.fromisoformat(day)
        return render_template("deliveries.html", day=day, today=today, prev=(d - timedelta(days=1)).isoformat(),
                               next=(d + timedelta(days=1)).isoformat(), runs=delivery.runs(conn, day),
                               candidates=delivery.candidates(conn, today) if can("orders", "edit") else [],
                               drivers=delivery.drivers(conn), alerts=delivery.alerts(conn, today), statuses=delivery.STATUSES,
                               editing=can("orders", "edit"), day_ru=d.strftime("%d.%m.%Y"))

    @app.route("/deliveries/assign", methods=["POST"])
    @login_required
    def deliveries_assign():
        conn = get_conn()
        day = _office_day()
        try:
            made = delivery.assign(conn, request.form.getlist("order"), request.form.get("driver", ""), day, local_iso(), author(), _today())
            conn.commit()
            flash("В рейс поставлено заказов: %d." % len(made), "ok")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return _back(day)

    @app.route("/deliveries/<int:delivery_id>/shift", methods=["POST"])
    @login_required
    def deliveries_shift(delivery_id):
        conn = get_conn()
        r = delivery.row(conn, delivery_id) or abort(404)
        try:
            delivery.shift(conn, delivery_id, -1 if request.form.get("dir") == "up" else 1)
            conn.commit()
        except delivery.DeliveryError as err:
            flash(str(err), "error")
        return _back(r["day"])

    @app.route("/deliveries/<int:delivery_id>/remove", methods=["POST"])
    @login_required
    def deliveries_remove(delivery_id):
        conn = get_conn()
        r = delivery.row(conn, delivery_id) or abort(404)
        try:
            delivery.remove(conn, delivery_id, local_iso(), author())
            conn.commit()
            flash("Заказ убран из рейса: он снова в «Нужно отвезти».", "ok")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return _back(request.form.get("day") or r["day"])

    @app.route("/deliveries/<int:delivery_id>/seen", methods=["POST"])
    @login_required
    def deliveries_seen(delivery_id):
        conn = get_conn()
        r = delivery.row(conn, delivery_id) or abort(404)
        delivery.seen(conn, delivery_id, local_iso(), author())
        conn.commit()
        return _back(request.form.get("day") or r["day"])

    # ---- the driver -------------------------------------------------------------------------------------------------------------

    def _me() -> str:
        return current_user()["login"]

    def _stop(delivery_id) -> dict:
        stop = delivery.stop_of(get_conn(), _me(), delivery_id)
        if stop is None:
            abort(404)
        return stop

    def _claimed() -> bool:
        conn = get_conn()
        ok = delivery.claim(conn, request.form.get("token", ""), local_iso())
        conn.commit()
        if not ok:
            flash("Эта отметка уже выполнена (или страница устарела): обновите страницу.", "error")
        return ok

    def _driver_day() -> str:
        raw = str(request.values.get("day") or "").strip()
        try:
            day = date.fromisoformat(raw).isoformat()
        except ValueError:
            return _today()
        return day if abs((date.fromisoformat(day) - date.fromisoformat(_today())).days) <= 7 else _today()

    @app.route("/driver")
    @login_required
    def driver_page():
        conn = get_conn()
        day = _driver_day()
        found = delivery.stops(conn, _me(), day)
        return render_template("driver.html", stops=found, sm=delivery.summary(conn, _me(), day), day=day, today=_today(),
                               day_ru=date.fromisoformat(day).strftime("%d.%m"), token=_token(), tab="today",
                               to_pick=[r for s in found for r in s["rows"] if r["status"] == "planned"])

    @app.route("/driver/stop/<int:delivery_id>")
    @login_required
    def driver_stop(delivery_id):
        conn = get_conn()
        stop = _stop(delivery_id)
        total = len(delivery.stops(conn, _me(), delivery.row(conn, delivery_id)["day"]))
        return render_template("driver_stop.html", stop=stop, total=total, token=_token(), tab="today", ways=delivery.WAYS)

    def _stop_back(delivery_id):
        return redirect("/driver/stop/%d" % delivery_id)

    @app.route("/driver/picked", methods=["POST"])
    @login_required
    def driver_picked():
        """«Забрал у поставщика»: the rows chosen (a stop's, or all of the day still «Ждёт»)."""
        conn = get_conn()
        back = str(request.form.get("next") or "/driver")
        back = back if back.startswith("/driver") and "//" not in back else "/driver"
        if not _claimed():
            return redirect(back)
        ids = [int(i) for i in request.form.getlist("row") if str(i).isdigit()]
        mine = [i for i in ids if (delivery.row(conn, i) or {}).get("driver") == _me()]
        try:
            moved = delivery.mark_picked(conn, _me(), mine, local_iso(), author())
            flash("Отмечено «Забрал»: заказов %d." % len(moved) if moved else "Отмечать нечего: всё уже отмечено.", "ok" if moved else "info")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect(back)

    @app.route("/driver/stop/<int:delivery_id>/delivered", methods=["POST"])
    @login_required
    def driver_delivered(delivery_id):
        """«Доставил всё»: each open order of the stop by the point's own action — a point «Приехал» («На точке»), a client's address
        «Выдал» («Выполнено»). A refused order stays open and says why."""
        conn = get_conn()
        stop = _stop(delivery_id)
        if not _claimed():
            return _stop_back(delivery_id)
        from . import routes_vk
        from .routes_mypoint import act
        now = local_iso()
        good, bad = [], []
        for r in stop["rows"]:
            if r["status"] not in delivery.OPEN or r.get("deleted"):
                continue
            try:
                card = orders.get_card(conn, r["order_id"])
                _send, deliver, notify = routes_vk.channel(current_app, conn, now)
                outcome, answer, ok = act(conn, card, "arrived" if stop["kind"] != "client" else "issued", author(), now, deliver, notify)
            except Exception:                                               # noqa: BLE001 - one order must not stop the others
                conn.rollback()
                current_app.logger.exception("«Доставил»: order %s", r["order_id"])
                outcome, answer, ok = "ошибка", "Заказ №%s: не получилось, напишите в офис." % r["label"], False
            if ok:
                delivery.mark_delivered(conn, r["id"], now, author())
                orders.add_event(conn, r["order_id"], now, author(), "field", "Доставка: водитель доставил")
                conn.commit()
                good.append(r["label"])
            else:
                bad.append(answer)
        if good:
            flash("Доставлено: №%s." % ", №".join(good), "ok")
        for text in bad:
            flash(text, "error")
        return _stop_back(delivery_id)

    @app.route("/driver/stop/<int:delivery_id>/partial", methods=["POST"])
    @login_required
    def driver_partial(delivery_id):
        conn = get_conn()
        stop = _stop(delivery_id)
        if not _claimed():
            return _stop_back(delivery_id)
        try:
            delivery.mark_partial(conn, _me(), stop, request.form.get("note", ""), local_iso(), author())
            conn.commit()
            flash("Отмечено: офис увидит и решит, что делать дальше.", "ok")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return _stop_back(delivery_id)

    @app.route("/driver/stop/<int:delivery_id>/money", methods=["POST"])
    @login_required
    def driver_money_take(delivery_id):
        """«Получил деньги»: the sum and the way; «Не отдали» — a mark only."""
        conn = get_conn()
        stop = _stop(delivery_id)
        if not _claimed():
            return _stop_back(delivery_id)
        way = request.form.get("way", "")
        try:
            if way == "none":
                delivery.money_refused(conn, stop, request.form.get("comment", ""), local_iso(), author())
                conn.commit()
                flash("Отмечено: клиент не отдал деньги. Офис увидит.", "ok")
            else:
                parts = delivery.take_money(conn, _me(), stop, request.form.get("amount", ""), way, request.form.get("comment", ""), _today(),
                                            local_iso(), author(), current_app.config["AUTHOR"])
                conn.commit()
                flash("Получено %s ₽: деньги у вас на руках, пока офис не отметит «Сдал в кассу»." % delivery._rub(sum(p for _, p in parts)), "ok")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return _stop_back(delivery_id)

    @app.route("/driver/money")
    @login_required
    def driver_money_page():
        conn = get_conn()
        today = _today()
        return render_template("driver_money.html", hands=delivery.hands(conn, _me(), current_app.config["AUTHOR"]),
                               collect=delivery.summary(conn, _me(), today)["collect"],
                               taken=delivery.collected(conn, _me())[-30:][::-1], ways=delivery.WAYS, tab="money")
