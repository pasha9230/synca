"""«Пункты выдачи» (ТЗ 91, 95): the office's ledger of what each point is owed — the fee of the issued orders, the bonuses, the KPI premiums
(point_payouts, one count with the report) — and «Рассчитан», by the order or for a whole point, «Закрыть расчёт по дату». Who sees the
money (the section «analytics» needs the right «money»); «Рассчитан» writes, so it is of the section «orders» with the right «money» (the
owner and the partner).

The page (the owner 2026-12-01): the summary by point on top (owed, «к начислению», paid in the period, the last payment and closing), one
filter form (the period, the point, the status), the tabs «К выплате» (the items, the actions on the checked ones), «К начислению» (the
chains without their end), «История расчётов» (each press of «Рассчитан», the closings), «Корректировки», «Аналитика точек»."""
from __future__ import annotations

from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request

from .. import order_report, point_payouts
from .common import author, get_conn, login_required
from .routes_orders import local_iso

PAGE = "/points/payouts"
TABS = {"due": "К выплате", "waiting": "К начислению", "history": "История расчётов", "adjust": "Корректировки"}
# «Статус» of the tab «К выплате» (`pay`, the old links keep working): what is owed — all of it or by its status —, the paid, all
PAYS = {"active": "Все к выплате", "unpaid": "Не рассчитан", "extra": "Доплата", "over": "Переплата / к удержанию", "paid": "Рассчитано",
        "all": "Все"}


def _period(args, today: str) -> tuple:
    def day(name, default):
        try:
            return date.fromisoformat(str(args.get(name, "")).strip()[:10]).isoformat()
        except ValueError:
            return default
    start, end = day("from", point_payouts.LEDGER_FROM), day("to", today)
    return (end, start) if start > end else (start, end)


def _back(start: str, end: str, point: str, pay: str, tab: str = "") -> str:
    from urllib.parse import urlencode
    query = {"from": start, "to": end, "p": point, "pay": pay}
    if tab in TABS and tab != "due":
        query["tab"] = tab
    return PAGE + "?" + urlencode(query)


def _cards(conn, ids, cards: dict) -> None:
    """Order → {label, client}; an order deleted after its tyres came (the owner 2026-11-28): «заказ удалён»."""
    more = sorted(set(ids) - set(cards))
    for chunk in range(0, len(more), 500):
        part = more[chunk:chunk + 500]
        for cid, number, client in conn.execute("SELECT id, webmim_number, client_name FROM order_card WHERE id IN (%s)" % ",".join("?" * len(part)), part):
            cards[cid] = {"label": number or str(cid), "client": client}
    lost = set(more) - set(cards)
    if lost:
        from .. import point_arrival
        for cid, d in point_arrival.deleted(conn).items():
            if cid in lost:
                cards[cid] = {"label": d["label"], "client": d["client"], "deleted": True}


def _shown(found: list, pay: str) -> list:
    if pay == "all":
        return found
    if pay == "paid":
        return [e for e in found if e["paid"]]
    if pay in ("unpaid", "extra", "over"):
        return [e for e in found if e["due"] and e["status"] == pay]
    return [e for e in found if e["due"]]


def register(app) -> None:
    app.jinja_env.globals["source_point_for"] = lambda card_id: order_report.source_point(get_conn(), card_id)

    @app.route(PAGE)
    @login_required
    def points_payouts_page():
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _period(request.args, today)
        names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point ORDER BY name")}
        chosen = request.args.get("p", "").strip()
        point_id = int(chosen) if (chosen.isascii() and chosen.isdigit()) and int(chosen) in names else None
        pay = request.args.get("pay", "") if request.args.get("pay", "") in PAYS else "active"
        tab = request.args.get("tab", "") if request.args.get("tab", "") in TABS else "due"
        report = point_payouts.ledger_report(conn, start, end, today)       # one count for the page, the same as «Рассчитан»
        found = point_payouts.items(conn, start, end, point_id, report)
        waiting = [w for w in order_report.waiting(conn, today, point_id) if w["point_id"] in names]   # «к начислению»: not in the sums
        last_paid = point_payouts.last_paid(conn)
        summary = {}
        for pid in names:
            if point_id is None or pid == point_id:
                summary[pid] = {"point_id": pid, "point": names[pid], "issue": 0.0, "bonus": 0.0, "kpi": 0.0, "adj": 0.0, "total": 0.0,
                                "paid": 0.0, "due": 0.0, "due_items": [], "paid_items": [], "waiting": 0.0, "waiting_pieces": 0,
                                "last_paid": last_paid.get(pid, ""), "closed": point_payouts.last_close(conn, pid)}
        for e in found:
            got = summary[e["point_id"]]
            if e["paid"]:
                got["paid_items"].append("%d|%s" % (e["point_id"], e["item"]))
            for key, value in (("issue", e["issue"]), ("bonus", e["handoff"] + e["oth"]), ("kpi", e["kpi"]), ("adj", e["adj"]),
                               ("total", e["total"]), ("paid", e["paid_sum"]), ("due", e["due"])):
                got[key] = round(got[key] + value, 2)
            if e["due"]:
                got["due_items"].append("%d|%s" % (e["point_id"], e["item"]))
        for w in waiting:
            summary[w["point_id"]]["waiting"] = round(summary[w["point_id"]]["waiting"] + w["expected"], 2)
            summary[w["point_id"]]["waiting_pieces"] += int(w["pieces"] or 0)
        rows_of = [s for s in summary.values() if s["total"] or s["paid"] or s["due"] or s["waiting"] or s["last_paid"] or s["closed"]]
        totals = {k: round(sum(s[k] for s in rows_of), 2) for k in ("issue", "bonus", "kpi", "adj", "total", "paid", "due", "waiting")}
        totals["waiting_pieces"] = sum(s["waiting_pieces"] for s in rows_of)
        shown = _shown(found, pay) if tab == "due" else [e for e in found if e["kind"] == "adj"] if tab == "adjust" else []
        cards: dict = {}
        _cards(conn, {e["order"] for e in shown if e["order"]} | ({w["order"] for w in waiting} if tab == "waiting" else set()), cards)
        history = point_payouts.payments(conn, start, end, point_id) if tab == "history" else []
        closings = point_payouts.closings(conn, point_id) if tab == "history" else []
        close_last = [c for c in point_payouts.closings(conn, point_id) if not c["cancelled_at"]][:1]
        return render_template("points_payouts.html", start=start, end=end, today=today, names=names, point_id=point_id, pay=pay, pays=PAYS,
                               tab=tab, tabs=TABS, waiting=waiting, waiting_sum=totals["waiting"],
                               summary=sorted(rows_of, key=lambda s: s["point"]), totals=totals, rows=shown, cards=cards,
                               history=history, closings=closings, close_last=close_last[0] if close_last else None,
                               close_day=point_payouts.default_close_day(today),
                               requests=point_payouts.open_requests(conn, today, report), ledger_from=point_payouts.LEDGER_FROM,
                               back=_back(start, end, str(point_id or ""), pay, tab), fix_parts=order_report.FIX_PARTS,
                               filtered=start != point_payouts.LEDGER_FROM or end != today or point_id is not None or pay != "active")

    def _done():
        return redirect(_back(*_period(request.form, local_iso()[:10]), request.form.get("p", ""), request.form.get("pay", "active"),
                              request.form.get("tab", "")))

    @app.route(PAGE + "/close")
    @login_required
    def points_payouts_close_page():
        """«Закрыть расчёт по дату (обнулить)»: the window — point by point what will be marked «Рассчитан» (the items, the sum), what
        stays («К начислению», owed after the day); nothing is written until «Подтвердить» (POST)."""
        conn = get_conn()
        today = local_iso()[:10]
        chosen = request.args.get("p", "").strip()
        point_id = int(chosen) if (chosen.isascii() and chosen.isdigit()) else None
        upto = request.args.get("upto", "") or point_payouts.default_close_day(today)
        try:
            found = point_payouts.close_preview(conn, upto, point_id, today)
        except point_payouts.PayoutError as err:
            flash(str(err))
            return redirect(PAGE)
        return render_template("points_payouts_close.html", found=found, today=today, back=PAGE)

    @app.route(PAGE + "/close", methods=["POST"])
    @login_required
    def points_payouts_close():
        """«Подтвердить» of the window: the sums of each point (`expect_<point>`) the person saw; the server counts again, another sum
        refuses it all and shows the window again."""
        conn = get_conn()
        chosen = request.form.get("p", "").strip()
        point_id = int(chosen) if (chosen.isascii() and chosen.isdigit()) else None
        upto = request.form.get("upto", "")
        expect = None
        if request.form.get("confirm") == "1":
            expect = {}
            for key in request.form:
                if key.startswith("expect_"):
                    pid = key[len("expect_"):]
                    try:
                        if not (pid.isascii() and pid.isdigit()):
                            raise ValueError
                        expect[int(pid)] = float(request.form.get(key, ""))
                    except ValueError:
                        abort(400)
        try:
            done = point_payouts.close_period(conn, upto, point_id, local_iso(), author(), expect, today=local_iso()[:10])
            conn.commit()
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err))
            from urllib.parse import urlencode
            return redirect(PAGE + "/close?" + urlencode({"upto": upto, "p": chosen}))
        flash("Расчёт закрыт по %s: «Рассчитан» %d поз. на %s. Текущий период с %s." % (
            point_payouts.ru_day(done["upto"]), done["count"], point_payouts._money(done["amount"]),
            point_payouts.ru_day(point_payouts._next_day(done["upto"]))))
        return redirect(PAGE + "?tab=history" + ("&p=%d" % point_id if point_id else ""))

    @app.route(PAGE + "/close/<int:close_id>/cancel", methods=["POST"])
    @login_required
    def points_payouts_close_cancel(close_id):
        """«Отменить закрытие»: only the payments of this closing are cancelled."""
        conn = get_conn()
        try:
            done = point_payouts.cancel_close(conn, close_id, local_iso(), author())
            conn.commit()
            flash("Закрытие отменено: %d поз. на %s снова к выплате." % (done["count"], point_payouts._money(done["amount"])))
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err))
        return _done()

    @app.route(PAGE + "/analytics")
    @login_required
    def points_analytics_page():
        """«Пункты выдачи → Аналитика точек» (the owner 2026-11-26): per point and in all, for the period — order → arrived, arrived → the
        end at the point (median, mean), the shares of not bought / cancelled / returned, the hand-outs, the arrivals, the clients handed over
        (point_metrics). Section «analytics» (the money right): the owner and the partner; no purchase nor price in it."""
        from .. import point_metrics
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _period({"from": request.args.get("from") or (date.fromisoformat(today) - timedelta(days=29)).isoformat(),
                              "to": request.args.get("to", "")}, today)
        names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point ORDER BY name")}
        chosen = request.args.get("p", "").strip()
        point_id = int(chosen) if (chosen.isascii() and chosen.isdigit()) and int(chosen) in names else None
        found = point_metrics.report(conn, start, end, point_id)
        return render_template("points_analytics.html", start=start, end=end, names=names, point_id=point_id, rows=found["rows"],
                               total=found["total"], outcome_names=point_metrics.OUTCOME_NAMES)

    @app.route(PAGE + "/settle", methods=["POST"])
    @login_required
    def points_payouts_settle():
        """«Рассчитан» of the chosen items («<point>|<item>») of the period: the sums are counted again on the server; «Рассчитан (всё)»
        sends the sum the person confirmed (`expect`): another sum now is refused and shown again."""
        conn = get_conn()
        start, end = _period(request.form, local_iso()[:10])
        chosen = []
        for text in request.form.getlist("item"):
            point, _, item = text.partition("|")
            if not (point.isascii() and point.isdigit()) or not item:
                abort(400)
            chosen.append((int(point), item))
        expect = request.form.get("expect", "").strip()
        try:
            done = point_payouts.settle(conn, chosen, start, end, local_iso(), author(), expect=float(expect) if expect else None,
                                        today=local_iso()[:10])
            conn.commit()
            flash("Рассчитано: %d поз. на %s." % (done["count"], point_payouts._money(done["amount"])))
        except ValueError as err:
            conn.rollback()
            flash(str(err) if isinstance(err, point_payouts.PayoutError) else "Сумма подтверждения неверна.")
        return _done()

    @app.route(PAGE + "/unsettle", methods=["POST"])
    @login_required
    def points_payouts_unsettle():
        """«Отменить расчёт» of one item (the owner 2026-11-25): it is owed again."""
        conn = get_conn()
        point, _, item = request.form.get("item", "").partition("|")
        if not (point.isascii() and point.isdigit()) or not item:
            abort(400)
        try:
            amount = point_payouts.unsettle(conn, int(point), item, local_iso(), author())
            conn.commit()
            flash("Расчёт отменён: %s снова к выплате." % point_payouts._money(amount))
        except point_payouts.PayoutError as err:
            flash(str(err))
        return _done()

    @app.route(PAGE + "/bulk", methods=["POST"])
    @login_required
    def points_payouts_bulk():
        """The office's operations on the chosen items (a row, the rows checked, a whole point; the owner 2026-11-25), every article:
        «Вернуть в долг» (unsettle), «Отменить начисление» (0 with a reason), «Изменить сумму» (an article, the sum, a reason), «Вернуть по
        расчёту» (the sums set are taken back). «Рассчитан» is /settle."""
        conn = get_conn()
        chosen = []
        for text in request.form.getlist("item"):
            point, _, item = text.partition("|")
            if not (point.isascii() and point.isdigit()) or not item:
                abort(400)
            chosen.append((int(point), item))
        action, now = request.form.get("action", ""), local_iso()
        period = _period(request.form, now[:10])
        from ..amounts import parse_amount
        try:
            if not chosen:
                raise point_payouts.PayoutError("Отметьте позиции.")
            if action == "unsettle":
                done = point_payouts.unsettle_many(conn, chosen, now, author())
                text = "Возвращено в долг: %d поз. на %s." % (done["count"], point_payouts._money(done["amount"]))
            elif action == "cancel":
                done = point_payouts.fix_items(conn, chosen, "all", 0, request.form.get("reason", ""), now, author(), *period, today=now[:10])
                text = "Начисление отменено: %d поз." % done
            elif action == "fix":
                try:
                    amount = parse_amount(request.form.get("amount", ""))
                except ValueError:
                    raise point_payouts.PayoutError("Сумма: нужно число.")
                done = point_payouts.fix_items(conn, chosen, request.form.get("part", ""), amount, request.form.get("reason", ""), now, author(),
                                               *period, today=now[:10])
                text = "Сумма изменена: %d поз." % done
            elif action == "unfix":
                done = point_payouts.unfix_items(conn, chosen, now, author())
                text = "Снова по расчёту: %d поз." % done
            else:
                abort(400)
            conn.commit()
            flash(text)
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err))
        return _done()

    @app.route(PAGE + "/adjust", methods=["POST"])
    @login_required
    def points_payouts_adjust():
        """«Корректировка» (the owner 2026-11-25): ± to what a point is paid, with a reason; the counted sums stay."""
        conn = get_conn()
        today = local_iso()[:10]
        from ..amounts import parse_amount
        typed = request.form.get("amount", "").strip()
        counted = request.form.get("pieces", "").strip()                  # «по ручному подсчёту»: tyres × the rate
        try:
            amount = parse_amount(typed) if typed or not counted else None
            pieces = None
            if counted:
                if not (counted.isascii() and counted.isdigit()):              # «²» and the like are digits for str.isdigit
                    raise point_payouts.PayoutError("Количество по ручному подсчёту: целое число шин.")
                pieces = int(counted)
            day = _period({"from": request.form.get("day", ""), "to": today}, today)[0]
            point_payouts.adjust(conn, int(request.form.get("point_id", "0") or 0), amount, request.form.get("reason", ""), day,
                                 local_iso(), author(), pieces=pieces)
            conn.commit()
            flash("Корректировка записана.")
        except ValueError as err:
            flash(str(err) if isinstance(err, point_payouts.PayoutError) else "Корректировка: нужно число.")
        return _done()

    @app.route(PAGE + "/request/<int:request_id>/close", methods=["POST"])
    @login_required
    def points_payouts_request_close(request_id):
        """The office closes a request of a point (the cash checked)."""
        conn = get_conn()
        if point_payouts.close_request(conn, request_id, local_iso(), author()):
            conn.commit()
            flash("Запрос точки закрыт.")
        return _done()
