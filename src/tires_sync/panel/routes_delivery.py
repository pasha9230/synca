"""«Доставки» of the office and the panel of a driver (delivery.py; the owner 2026-12-17, the mockup 5, step 1).

The office (/deliveries, section «Заказы»): «Нужно отвезти» → «В рейс водителю» on a day, the runs of the day with ↑ ↓ and «Убрать из
рейса», the alerts with «Разобрался». The driver (/driver, the role «driver» only — common.DRIVER_PAGES): «Сегодня», a stop, «Мои деньги».
Every row and stop the driver opens or presses is his own (delivery.stop_of), else 404. A press of the driver carries a one-time token
(delivery.claim): a double tap does nothing twice. The moves of an order are the point's own (routes_mypoint.act): «Доставил» on a point is
its «Приехал», on a client's address its «Выдал»."""
from __future__ import annotations

import secrets
from datetime import date, timedelta

from flask import abort, current_app, flash, redirect, render_template, request, session

from .. import delivery, orders
from .common import author, can, current_user, get_conn, login_required
from .routes_orders import local_iso, local_now


def _today() -> str:
    return local_now().date().isoformat()


def _token() -> str:
    return secrets.token_hex(12)


def register(app) -> None:
    def roomy_body():
        """The photo of a receipt is bigger than the panel's limit of a form; set before the form is read (check_csrf)."""
        if request.method == "POST" and request.path == "/driver/expense" and session.get("user"):
            from .. import finance_ledger
            request.max_content_length = finance_ledger.BODY_MAX
            request.max_form_memory_size = finance_ledger.BODY_MAX
    app.before_request_funcs.setdefault(None, []).insert(0, roomy_body)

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
                               cars=delivery.in_car(conn), oth_points=delivery.oth_points(conn),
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

    @app.route("/deliveries/<int:delivery_id>/drop", methods=["POST"])
    @login_required
    def deliveries_drop(delivery_id):
        """«Оставил на ОТХ точки» for a driver (a rest in his car): the office marks it when he could not."""
        conn = get_conn()
        r = delivery.row(conn, delivery_id) or abort(404)
        try:
            delivery.drop_to_oth(conn, delivery_id, request.form.get("point"), local_iso(), author())
            flash("Остаток на ОТХ точки: дальше по правилам ОТХ.", "ok")
        except delivery.DeliveryError as err:
            flash(str(err), "error")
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
        from .. import order_arrive, order_partial
        lines = {}
        for r in stop["rows"]:
            if r["status"] in delivery.OPEN and not r.get("deleted"):
                card = orders.get_card(conn, r["order_id"])
                if stop["kind"] == "client" or order_arrive.why_not(conn, card) is None:
                    lines[r["id"]] = order_partial.held(card)
        return render_template("driver_stop.html", stop=stop, total=total, token=_token(), tab="today", ways=delivery.WAYS, lines=lines,
                               oth_points=delivery.oth_points(conn))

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
        chosen = {int(i) for i in request.form.getlist("row") if str(i).isdigit()}
        if "pick" in request.form and not chosen:
            flash("Отметьте галочками заказы, которые выгрузили.", "error")
            return _stop_back(delivery_id)
        for r in stop["rows"]:
            if r["status"] not in delivery.OPEN or r.get("deleted") or (chosen and r["id"] not in chosen):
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
                                            local_iso(), author(), current_app.config["AUTHOR"], source=request.form.get("source") or "orders")
                conn.commit()
                flash("Забрали %s ₽: деньги у вас на руках, пока офис не отметит «Сдал в кассу»." % delivery._rub(sum(p for _, p in parts)), "ok")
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
                               collect=delivery.summary(conn, _me(), today)["collect"], token=_token(),
                               taken=delivery.collected(conn, _me())[-30:][::-1], ways=delivery.WAYS, tab="money",
                               articles=delivery.EXPENSE_ARTICLES, sources=delivery.EXPENSE_SOURCES,
                               spent=delivery.expenses(conn, _me())[-30:][::-1])

    @app.route("/driver/stop/<int:delivery_id>/partial-issue", methods=["POST"])
    @login_required
    def driver_partial_issue(delivery_id):
        """«Выдал часть» of one order at a client's address: the pieces taken, the rest «в машине» or «на ОТХ точки»."""
        conn = get_conn()
        stop = _stop(delivery_id)
        if not _claimed():
            return _stop_back(delivery_id)
        row_id = request.form.get("row", "")
        r = next((x for x in stop["rows"] if str(x["id"]) == row_id), None)
        if r is None:
            abort(404)
        from .. import finance_recipients, order_partial
        held = order_partial.held(orders.get_card(conn, r["order_id"]))
        given = {line["item_id"]: request.form.get("qty_%d" % line["item_id"], "") for line in held}
        try:
            rest = delivery.partial_issue(conn, _me(), stop, r["id"], given, request.form.get("dest", ""), request.form.get("point"), local_iso(),
                                          author(), names=finance_recipients.label_fn(conn, current_app.config["AUTHOR"]))
            flash("Выдано частично: остаток — заказ №%d%s." % (rest, ", он во вкладке «В машине»" if request.form.get("dest") == "car" else
                                                              " на ОТХ точки"), "ok")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return _stop_back(delivery_id)

    @app.route("/driver/stop/<int:delivery_id>/partial-unload", methods=["POST"])
    @login_required
    def driver_partial_unload(delivery_id):
        """«Выгрузил часть» of one order at a point: the point's «Получил частично» by the driver; the rest stays in his car."""
        conn = get_conn()
        stop = _stop(delivery_id)
        if not _claimed():
            return _stop_back(delivery_id)
        r = next((x for x in stop["rows"] if str(x["id"]) == request.form.get("row", "")), None)
        if r is None or r.get("deleted"):
            abort(404)
        from .. import finance_recipients, order_partial
        held = order_partial.held(orders.get_card(conn, r["order_id"]))
        try:
            rest = delivery.partial_unload(conn, _me(), stop, r["id"], {i["item_id"]: request.form.get("qty_%d" % i["item_id"], "") for i in held},
                                           local_iso(), author(), names=finance_recipients.label_fn(conn, current_app.config["AUTHOR"]))
            flash("Отмечено. Остаток — заказ №%d, он у вас в машине." % rest, "ok")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return _stop_back(delivery_id)

    @app.route("/driver/car")
    @login_required
    def driver_car_page():
        conn = get_conn()
        return render_template("driver_car.html", rows=delivery.in_car(conn, _me()), oth_points=delivery.oth_points(conn), token=_token(),
                               tab="car")

    @app.route("/driver/car/<int:delivery_id>/drop", methods=["POST"])
    @login_required
    def driver_car_drop(delivery_id):
        conn = get_conn()
        r = delivery.row(conn, delivery_id)
        if r is None or r["driver"] != _me():
            abort(404)
        if _claimed():
            try:
                delivery.drop_to_oth(conn, delivery_id, request.form.get("point"), local_iso(), author(), driver=_me())
                flash("Отмечено: шины на ОТХ точки.", "ok")
            except delivery.DeliveryError as err:
                flash(str(err), "error")
        return redirect("/driver/car")

    @app.route("/driver/expense", methods=["POST"])
    @login_required
    def driver_expense_add():
        """«Расход рейса»: the sum, the article, the photo of the receipt (optional), from the money collected or his own."""
        from .. import finance_ledger
        conn = get_conn()
        if not _claimed():
            return redirect("/driver/money")
        file_id = None
        try:
            got = request.files.get("photo")
            if got is not None and got.filename:
                data = got.read(finance_ledger.FILE_MAX + 1)
                if len(data) > finance_ledger.FILE_MAX:
                    raise delivery.DeliveryError("Фото чека: не больше 5 МБ.")
                try:
                    file_id = finance_ledger.save_file(conn, got.filename, data, local_iso(), author())
                except finance_ledger.FinanceError as err:
                    raise delivery.DeliveryError(str(err)) from None
            delivery.add_expense(conn, _me(), request.form.get("article", ""), request.form.get("amount", ""), request.form.get("source", ""),
                                 request.form.get("comment", ""), _today(), local_iso(), author(), current_app.config["AUTHOR"], file_id=file_id)
            conn.commit()
            flash("Расход записан.", "ok")
        except delivery.DeliveryError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/driver/money")
