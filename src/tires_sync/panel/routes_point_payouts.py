"""«Выплаты точкам» (ТЗ 91, 95): the office's ledger of what each point is owed — the fee of the issued orders, the bonuses, the KPI premiums
(point_payouts, one count with the report) — and «Рассчитан», by the order or for a whole point, «Закрыть расчёт по дату». Who sees the
money (the section «analytics» needs the right «money»); «Рассчитан» writes, so it is of the section «orders» with the right «money» (the
owner and the partner).

The page (the owner 2026-12-01): the summary by point on top (owed, «к начислению», paid in the period, the last payment and closing), one
filter form (the period, the point, the status), the tabs «К выплате» (the items, the actions on the checked ones), «К начислению» (the
chains without their end), «История расчётов» (each press of «Рассчитан», the closings), «Корректировки», «Аналитика точек»."""
from __future__ import annotations

from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request

from .. import form_once, order_report, point_cash, point_payouts
from .common import author, get_conn, login_required, once_answer
from .routes_orders import local_iso

PAGE = "/points/payouts"
TABS = {"due": "К выплате", "waiting": "К начислению", "history": "История расчётов", "adjust": "Корректировки", "cash": "Снятия с кассы"}
# «Статус» of the tab «К выплате» (`pay`, the old links keep working): what is owed — all of it or by its status —, the paid, all
PAYS = {"active": "Все к выплате", "unpaid": "Не рассчитан", "extra": "Доплата", "over": "Переплата / к удержанию", "paid": "Рассчитано",
        "all": "Все"}


def _period(args, today: str, default_from: str = point_payouts.LEDGER_FROM) -> tuple:
    def day(name, default):
        try:
            return date.fromisoformat(str(args.get(name, "")).strip()[:10]).isoformat()
        except ValueError:
            return default
    start, end = day("from", default_from), day("to", today)
    return (end, start) if start > end else (start, end)


def _back(start: str, end: str, point: str, pay: str, tab: str = "", cs: str = "") -> str:
    from urllib.parse import urlencode
    query = {"from": start, "to": end, "p": point, "pay": pay}
    if tab in TABS and tab != "due":
        query["tab"] = tab
    if tab == "cash" and cs in point_cash.STATES and cs != "all":
        query["cs"] = cs
    return PAGE + "?" + urlencode(query)


def _close_points(src):
    """The points of a closing: none («Все точки»), one (an int) or several checked (a list; «Полностью рассчитать выбранные точки»)."""
    ids = sorted({int(p) for p in src.getlist("p") if p.strip().isascii() and p.strip().isdigit()})
    if not ids:
        return None
    return ids[0] if len(ids) == 1 else ids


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


ADJUST_FIELDS = ("mode", "how", "amount", "pieces", "day", "period_from", "period_to", "reason_kind", "reason")


def _adjust_fields(src) -> dict:
    """The fields of the form «Корректировка» as typed (the window and «Изменить» keep them): the points checked (`points`; one `point_id`
    of the old form too) and ADJUST_FIELDS."""
    out = {k: str(src.get(k, "") or "").strip() for k in ADJUST_FIELDS}
    out["points"] = [p.strip() for p in src.getlist("points") if p.strip()] or ([src.get("point_id", "").strip()] if src.get("point_id", "").strip() else [])
    return out


def _adjust_query(fields: dict) -> str:
    from urllib.parse import urlencode
    pairs = [("points", p) for p in fields.get("points", [])] + [(k, fields.get(k) or "") for k in ADJUST_FIELDS if fields.get(k)]
    return urlencode(pairs)


def _adjust_input(fields: dict) -> dict:
    """The form's fields → adjust_plan's: the points, «Начислить»/«Удержать» (the old form: «−» before the sum is «Удержать»), a sum OR the
    tyres (the choice «how»; the old form: the tyres if typed), the day, the reason (adjust_reason). PayoutError for the person."""
    from ..amounts import parse_amount
    points = []
    for p in fields["points"]:
        if not (p.isascii() and p.isdigit()):
            raise point_payouts.PayoutError("Точка выбрана неверно.")
        points.append(int(p))
    typed, counted, mode = fields["amount"], fields["pieces"], fields["mode"]
    how = fields["how"] if fields["how"] in ("sum", "count") else ("count" if counted else "sum")
    amount = pieces = None
    if how == "count":
        if not (counted.isascii() and counted.isdigit()):                      # «²» and the like are digits for str.isdigit
            raise point_payouts.PayoutError("Количество шин: целое число.")
        pieces = int(counted)
    elif typed:
        try:
            amount = parse_amount(typed)
        except ValueError:
            raise point_payouts.PayoutError("Сумма: нужно число.")
        if mode not in point_payouts.MODES:
            mode = "hold" if amount < 0 else "add"
        elif amount < 0:
            raise point_payouts.PayoutError("Сумма без минуса: удержание — переключатель «Удержать».")
        amount = abs(amount)
    if mode not in point_payouts.MODES:
        mode = "add"
    day = fields["day"] or local_iso()[:10]
    reason = point_payouts.adjust_reason(fields["reason_kind"], fields["reason"], (fields["period_from"], fields["period_to"]))
    return {"points": points, "mode": mode, "amount": amount, "pieces": pieces, "day": day, "reason": reason}


def register(app) -> None:
    app.jinja_env.globals["source_point_for"] = lambda card_id: order_report.source_point(get_conn(), card_id)

    def _base(conn):
        """The page's reading of the address: the point, the period, «Статус», the tab and the items of the period (one count)."""
        today = local_iso()[:10]
        names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point ORDER BY name")}
        chosen = request.args.get("p", "").strip()
        point_id = int(chosen) if (chosen.isascii() and chosen.isdigit()) and int(chosen) in names else None
        default_from = point_payouts.period_from(conn, point_id)      # the current period (after «Закрыть расчёт по дату»), the owner 2026-12-05
        start, end = _period(request.args, today, default_from)
        pay = request.args.get("pay", "") if request.args.get("pay", "") in PAYS else "active"
        tab = request.args.get("tab", "") if request.args.get("tab", "") in TABS else "due"
        report = point_payouts.ledger_report(conn, start, end, today)       # one count for the page, the same as «Рассчитан»
        found = point_payouts.items(conn, start, end, point_id, report)
        return today, names, point_id, default_from, start, end, pay, tab, report, found

    EXPORTS = ("due", "waiting", "adjust", "cash", "history")

    def _xport(tab, start, end, point_id, pay, cs):
        """The window «Выгрузить» of the tab shown: its period, point and filter go along."""
        if tab not in EXPORTS:
            return None
        from .. import analytics_export, payouts_export as px
        from . import export_view
        spec = {"due": px.ITEMS, "waiting": analytics_export.WAITING, "adjust": px.ADJUST, "cash": px.CASH, "history": px.HISTORY}[tab]
        pairs = [("tab", tab), ("from", start), ("to", end)] + ([("p", point_id)] if point_id else []) + [("pay", pay)] + ([("cs", cs)] if tab == "cash" else [])
        return export_view.window(spec, PAGE + "/export", pairs)

    @app.route(PAGE + "/export")
    @login_required
    def points_payouts_export():
        """«Выгрузить» (export_any, the owner 2026-12-10): the rows of a tab (`tab`: due, waiting, adjust, cash, history) as the page lists them."""
        from .. import analytics_export, payouts_export as px
        from . import export_view
        conn = get_conn()
        today, names, point_id, default_from, start, end, pay, tab, report, found = _base(conn)
        if tab not in EXPORTS:
            abort(404)
        try:
            if tab == "due":
                shown, cards = _shown(found, pay), {}
                _cards(conn, {e["order"] for e in shown if e["order"]}, cards)
                return export_view.send(px.ITEMS, lambda fields: px.item_rows(shown, cards))
            if tab == "waiting":                                          # as the page: the chains with no end yet, of the points listed
                waiting, cards = [w for w in order_report.waiting(conn, today, point_id) if w["point_id"] in names], {}
                _cards(conn, {w["order"] for w in waiting}, cards)
                return export_view.send(analytics_export.WAITING, lambda fields: analytics_export.waiting_rows(waiting, names, cards))
            if tab == "adjust":
                shown = [e for e in found if e["kind"] == "adj"]
                return export_view.send(px.ADJUST, lambda fields: px.adjust_rows(shown, point_payouts.CANCELLED))
            if tab == "cash":
                cs = request.args.get("cs", "") if request.args.get("cs", "") in point_cash.STATES else "all"
                rows = point_cash.listing(conn, start, end, point_id, cs)
                return export_view.send(px.CASH, lambda fields: px.cash_rows(rows))
            rows = point_payouts.payments(conn, start, end, point_id)
            return export_view.send(px.HISTORY, lambda fields: px.history_rows(rows))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect(PAGE)

    @app.route(PAGE)
    @login_required
    def points_payouts_page():
        conn = get_conn()
        today, names, point_id, default_from, start, end, pay, tab, report, found = _base(conn)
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
        for pid, got in summary.items():               # «Рассчитан (всё)»: «Сняли с кассы» only against what is owed (net_cash)
            mine = [e for e in found if e["point_id"] == pid and e["due"]]
            got["pay"] = round(sum(e["due"] for e in point_payouts.net_cash(mine)), 2)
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
        cs = request.args.get("cs", "") if request.args.get("cs", "") in point_cash.STATES else "all"
        cash = point_cash.listing(conn, start, end, point_id, cs) if tab == "cash" else []
        cash_waiting = sum(point_cash.waiting_count(conn).values())
        close_last = [c for c in point_payouts.closings(conn, point_id) if not c["cancelled_at"]][:1]
        return render_template("points_payouts.html", start=start, end=end, today=today, names=names, point_id=point_id, pay=pay, pays=PAYS,
                               tab=tab, tabs=TABS, waiting=waiting, waiting_sum=totals["waiting"],
                               summary=sorted(rows_of, key=lambda s: s["point"]), totals=totals, rows=shown, cards=cards,
                               history=history, closings=closings, close_last=close_last[0] if close_last else None,
                               close_day=point_payouts.default_close_day(today),
                               requests=point_payouts.open_requests(conn, today, report), ledger_from=point_payouts.LEDGER_FROM,
                               back=_back(start, end, str(point_id or ""), pay, tab), fix_parts=order_report.FIX_PARTS,
                               adj=_adjust_fields(request.args), rates=point_payouts.rates_on(conn, today) if tab == "adjust" else {},
                               reasons=point_payouts.REASONS, cancelled_word=point_payouts.CANCELLED,
                               cash=cash, cs=cs, cash_states=point_cash.STATES, cash_waiting=cash_waiting,
                               cash_sum=round(sum(c["amount"] for c in cash if c["state"] != "off"), 2),
                               filtered=start != default_from or end != today or point_id is not None or pay != "active" or cs != "all",
                               xport=_xport(tab, start, end, point_id, pay, cs))

    def _done():
        return redirect(_back(*_period(request.form, local_iso()[:10]), request.form.get("p", ""), request.form.get("pay", "active"),
                              request.form.get("tab", ""), request.form.get("cs", "")))

    @app.route(PAGE + "/close")
    @login_required
    def points_payouts_close_page():
        """«Закрыть расчёт по дату (обнулить)»: the window — point by point what will be marked «Рассчитан» (the items, the sum), what
        stays («К начислению», owed after the day); nothing is written until «Подтвердить» (POST)."""
        conn = get_conn()
        today = local_iso()[:10]
        point_id = _close_points(request.args)
        full = request.args.get("full") == "1"
        if full and not point_id:
            flash("Отметьте точки, которые рассчитать полностью.")
            return redirect(PAGE)
        upto = today if full else request.args.get("upto", "") or point_payouts.default_close_day(today)
        try:
            found = point_payouts.close_preview(conn, upto, point_id, today)
        except point_payouts.PayoutError as err:
            flash(str(err))
            return redirect(PAGE)
        return render_template("points_payouts_close.html", found=found, today=today, back=PAGE, full=full)

    @app.route(PAGE + "/close", methods=["POST"])
    @login_required
    def points_payouts_close():
        """«Подтвердить» of the window: the sums of each point (`expect_<point>`) the person saw; the server counts again, another sum
        refuses it all and shows the window again."""
        conn = get_conn()
        point_id = _close_points(request.form)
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
            ids = point_id if isinstance(point_id, list) else [point_id] if point_id else []
            return redirect(PAGE + "/close?" + urlencode([("upto", upto)] + [("p", str(i)) for i in ids]))
        flash("Расчёт закрыт по %s: «Рассчитан» %d поз. на %s. Текущий период с %s." % (
            point_payouts.ru_day(done["upto"]), done["count"], point_payouts._money(done["amount"]),
            point_payouts.ru_day(point_payouts._next_day(done["upto"]))))
        return redirect(PAGE + "?tab=history" + ("&p=%d" % point_id if isinstance(point_id, int) else ""))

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

    def _metrics(conn):
        from .. import point_metrics
        today = local_iso()[:10]
        start, end = _period({"from": request.args.get("from") or (date.fromisoformat(today) - timedelta(days=29)).isoformat(),
                              "to": request.args.get("to", "")}, today)
        names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point ORDER BY name")}
        chosen = request.args.get("p", "").strip()
        point_id = int(chosen) if (chosen.isascii() and chosen.isdigit()) and int(chosen) in names else None
        return start, end, names, point_id, point_metrics.report(conn, start, end, point_id)

    @app.route(PAGE + "/analytics/export")
    @login_required
    def points_analytics_export():
        """«Выгрузить» of «Аналитика точек» (export_any, 2026-12-16): the rows of the page (and «Все точки» when no point is chosen)."""
        from .. import analytics_export
        from . import export_view
        start, end, names, point_id, found = _metrics(get_conn())
        rows = found["rows"] + ([found["total"]] if not point_id and found["rows"] else [])
        try:
            return export_view.send(analytics_export.POINT_STATS, lambda fields: analytics_export.point_stats_rows(rows))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect(PAGE + "/analytics")

    @app.route(PAGE + "/analytics")
    @login_required
    def points_analytics_page():
        """«Выплаты точкам → Аналитика точек» (the owner 2026-11-26): per point and in all, for the period — order → arrived, arrived → the
        end at the point (median, mean), the shares of not bought / cancelled / returned, the hand-outs, the arrivals, the clients handed over
        (point_metrics). Section «analytics» (the money right): the owner and the partner; no purchase nor price in it."""
        from .. import analytics_export, point_metrics
        from . import export_view
        conn = get_conn()
        start, end, names, point_id, found = _metrics(conn)
        return render_template("points_analytics.html", start=start, end=end, names=names, point_id=point_id, rows=found["rows"],
                               total=found["total"], outcome_names=point_metrics.OUTCOME_NAMES,
                               xport=export_view.window(analytics_export.POINT_STATS, PAGE + "/analytics/export",
                                                        [("from", start), ("to", end)] + ([("p", point_id)] if point_id else [])),
                               cash_waiting=sum(point_cash.waiting_count(conn).values()))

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
        """«Записать» of the window «было → станет» (the owner 2026-12-01): the corrections of the points checked; the sums the person saw
        (`expect_<point>`) are counted again on the server — another sum refuses it all and shows the window again. Sent without the
        window («confirm» missing): nothing is written, the window opens."""
        conn = get_conn()
        today = local_iso()[:10]
        fields = _adjust_fields(request.form)
        if request.form.get("confirm") != "1":
            return redirect(PAGE + "/adjust/preview?" + _adjust_query(fields))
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
            plan_in = _adjust_input(fields)
            done = point_payouts.adjust_many(conn, plan_in["points"], plan_in["mode"], plan_in["amount"], plan_in["pieces"], plan_in["day"],
                                             plan_in["reason"], local_iso(), author(), expect, today=today,
                                             once=form_once.of(request.form))
            conn.commit()
        except form_once.Repeated as err:
            once_answer(err)
            return redirect(PAGE + "?tab=adjust")
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err))
            return redirect(PAGE + "/adjust/preview?" + _adjust_query(fields))
        flash("Корректировка записана: %d %s, всего %s." % (done["count"], "точка" if done["count"] == 1 else "точки" if done["count"] < 5 else "точек",
                                                            point_payouts._money(done["total"])))
        return redirect(PAGE + "?tab=adjust")

    @app.route(PAGE + "/adjust/preview")
    @login_required
    def points_payouts_adjust_preview():
        """The window «было → станет» of a correction: point by point the sum, what the office owes the point now and after; nothing is
        written until «Записать» (POST /adjust). A closed period of «Раздел прибыли»: the button «Отнести к следующему периоду»."""
        conn = get_conn()
        today = local_iso()[:10]
        fields = _adjust_fields(request.args)
        plan, error, next_day = None, "", None
        try:
            plan_in = _adjust_input(fields)
            plan = point_payouts.adjust_plan(conn, plan_in["points"], plan_in["mode"], plan_in["amount"], plan_in["pieces"], plan_in["day"],
                                             plan_in["reason"], today)
        except point_payouts.ClosedPeriod as err:
            error, next_day = str(err), err.next_day
        except point_payouts.PayoutError as err:
            error = str(err)
        moved = _adjust_query(dict(fields, day=next_day)) if next_day else ""
        return render_template("points_payouts_adjust.html", plan=plan, error=error, next_day=next_day, moved=moved, fields=fields,
                               back=PAGE + "?tab=adjust&" + _adjust_query(fields))

    def _adjust_change(action):
        conn = get_conn()
        chosen = []
        for text in request.form.getlist("item"):
            point, _, item = text.partition("|")
            if not (point.isascii() and point.isdigit()) or not item:
                abort(400)
            chosen.append((int(point), item))
        try:
            if action == "cancel":
                done = point_payouts.cancel_adjust(conn, chosen, request.form.get("reason", ""), local_iso(), author())
                text = "Корректировка отменена: %d шт." % done
            else:
                done = point_payouts.restore_adjust(conn, chosen, local_iso(), author())
                text = "Корректировка снова действует: %d шт." % done
            conn.commit()
            flash(text)
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err))
        return _done()

    @app.route(PAGE + "/adjust/cancel", methods=["POST"])
    @login_required
    def points_payouts_adjust_cancel():
        """«Отменить корректировку» of the checked ones: the sum becomes 0 with a reason (kept, «Вернуть корректировку» takes it back)."""
        return _adjust_change("cancel")

    @app.route(PAGE + "/adjust/restore", methods=["POST"])
    @login_required
    def points_payouts_adjust_restore():
        """«Вернуть корректировку»: a cancelled correction counts again with its own sum."""
        return _adjust_change("restore")

    @app.route(PAGE + "/cash/confirm", methods=["POST"])
    @login_required
    def points_payouts_cash_confirm():
        """«Подтверждено офисом» of the checked withdrawals of the points («Сняли с кассы»): a mark only."""
        conn = get_conn()
        ids = [int(i) for i in request.form.getlist("cash") if i.isascii() and i.isdigit()]
        try:
            done = point_cash.confirm(conn, ids, local_iso(), author())
            conn.commit()
            flash("Подтверждено офисом: %d шт." % done)
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err))
        return _done()

    @app.route(PAGE + "/cash/<int:cash_id>/cancel", methods=["POST"])
    @login_required
    def points_payouts_cash_cancel(cash_id):
        """«Отменить снятие» with a reason: the sum is owed to the point again."""
        conn = get_conn()
        try:
            amount = point_cash.cancel(conn, cash_id, request.form.get("reason", ""), local_iso(), author())
            conn.commit()
            flash("Снятие отменено: %s снова к выплате точке." % point_payouts._money(amount))
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err))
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
