"""«Уведомления»: the open order alerts of the current panel user and «Разобрался» on red ones."""
from __future__ import annotations

import logging
import re

from flask import abort, current_app, flash, jsonify, redirect, render_template, request, session

from .. import alert_view, order_alerts, order_engine, order_manager as mgr, order_oth, order_reserve as reserve, orders, store
from .common import AS_POINT_ROLES, author, can, current_user, get_conn, login_required, own_point, own_prefixes, point_account
from .routes_orders import from_panel, local_iso, point_no_webmim

log = logging.getLogger(__name__)


def grouped(conn, login: str) -> list:
    """The rows of the page, newest first: `order_alerts.page_rows` (one source with the bell, its counter and the dots by the order numbers),
    at the panel's local time, so that old green alerts are left out. Without the chats, the stages and «Резерв: товар на точке»
    (order_alerts.bell_row, the owner 2026-11-05; the dots too, 2026-11-06). The office: only red and yellow, one row per order
    (order_alerts.by_order, п. 31 of the audit, 2026-11-08); the point keeps its own list (order_alerts.point_row, the owner 2026-11-07)."""
    rows = [r for r in _grouped(conn, login) if order_alerts.bell_row(r)]
    return order_alerts.by_order(rows) if _office() else rows


def _office() -> bool:
    """The office's view of «Уведомления» (not a manager of a point, not «Работать как точка»)."""
    return own_point() is None and current_user()["as_point"] is None


def members(row: dict) -> list:
    """The records of a row: those of a group row of one order (order_alerts.by_order), else the row itself."""
    return row.get("rows") or [row]


def _grouped(conn, login: str) -> list:
    now = local_iso()
    point, user = own_point(), current_user()
    own_prefix = own_prefixes(conn, login) if user["real_role"] in AS_POINT_ROLES else ""      # «<name> за точку «», «… за клиента «»
    rows = order_alerts.page_rows(conn, login, now, staff=False if user["as_point"] is not None else None, own_prefix=own_prefix)
    if point is None:
        if user["as_point"] is None:                              # «Водитель не забрал» (G): the owner's, the partner's, the operators'
            from .. import oth_point_return
            from .. import delivery                                   # «Доставки»: not delivered, «Частично», «Не отдали» (2026-12-17)
            rows = sorted(oth_point_return.office_rows(conn, login) + delivery.office_rows(conn, login, now[:10], delivery_alerts) + rows,
                          key=lambda r: r["at"] or "", reverse=True)
        return rows
    account = point_account()                                     # the manager of a point: the orders of the point, the chats of its account
    ids = {r["order_id"] for r in rows if r["order_id"] is not None}
    marks = ",".join("?" * len(ids))
    ours = {r[0] for r in conn.execute("SELECT id FROM order_card WHERE point_id = ? AND id IN (%s)" % marks, [point] + sorted(ids))} if ids else set()
    quiet = {r[0] for r in conn.execute(                          # an order with a chat of another account: not the client's words (2026-10-22)
        "SELECT DISTINCT order_id FROM avito_chat WHERE order_id IN (%s) AND (? IS NULL OR account_id != ?)" % marks,
        sorted(ids) + [account, account])} if ids else set()
    chats_of = {r[0] for r in conn.execute("SELECT id FROM avito_chat WHERE account_id = ?", (account,))} if account is not None else set()
    foreign = quiet | set(orders.origin_labels(conn, point, ours))     # not the point's own order: the client's texts named only (as in the card)
    rows = [r for r in rows if not is_handoff(r) and not is_return_ask(r) and not is_handoff_cancel(r)
            and not point_no_webmim(r)]                           # nor WebMIM: never the point's (the owner 2026-10-30)   # «Клиент хочет заказать шины…» is for the staff: the point sees it on
                                                                  # «Рабочее место»; «заполните сумму возврата» too: the point has its green row
    rows = [order_engine.for_point(r) if r["order_id"] in foreign else r
            for r in rows if (r["order_id"] in ours and not (r["order_id"] in quiet and orders.client_words(r))
                              if r["order_id"] is not None else r.get("chat_row") in chats_of)]
    rows = [dict(r, text=orders.without_account_names(conn, r.get("text"))) for r in rows]      # never an account's name (2026-10-29)
    rows = [r for r in point_rows(conn, point, now) + rows if order_alerts.point_row(r)]    # only what the point does (the owner 2026-11-07)
    return sorted(rows, key=lambda r: r["at"] or "", reverse=True)


HERE = "/my-point?tab=here"         # an order waiting at the point: its tab by name, the page itself opens on «Едут» (the task of 2026-11-12)


def point_rows(conn, point_id, now: str) -> list:
    """The rows of the bell of the point itself (lane 3; the owner 2026-10-26: a point hears of its news in the panel): the open question
    «Клиент забрал?» of each order there (order_reserve.question_open), until the point answers or its working day ends. Computed, never
    written: the staff and the other points never get them (grouped adds them for the manager of this point only). The id is the key of the
    question in /my-point/feed (its stay at the point), so that notify.js rings for the two once. And «возврат отмечен» (green) of an order
    the point gave back in this stay with no amount yet: it stays «На точке» until the manager fills the amount (and moves it to «Возврат»)."""
    found = []
    today = order_oth.return_day(conn, point_id, now)            # «Сегодня возврат!» (the owner 2026-11-12): one row per date, marked «Важное»
    if today:                                                    # the id is its key of /my-point/feed (the hour of the sound): one ring for the two
        found.append({"id": "return-day-%s-%s" % (today["date"].replace("-", ""), today["sound"]), "order_id": today["ids"][0], "at": today["at"],
                      "author": "", "kind": "return_day", "level": "yellow", "more": 0, "href": "/my-point?tab=return",
                      "title": "%s · %s" % (order_oth.RETURN_DAY_MARK, order_oth.RETURN_DAY_TITLE),
                      "text": "%s Заказы: %s." % (order_oth.RETURN_DAY_BODY, ", ".join("№ %s" % n for n in today["orders"]))})
    for (card_id,) in conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.point_id = ? "
                                   "AND s.code = 'at_point'", (point_id,)):
        card = orders.get_card(conn, card_id)
        back = conn.execute("SELECT id, at FROM order_event WHERE order_id = ? AND kind = 'point' AND text = ? AND at >= ? ORDER BY id DESC LIMIT 1",
                            (card_id, mgr.RETURN_LINE, card["entered_at"] or "")).fetchone()
        if back and not card["return_amount"]:                     # the amount is in: it waits for the move to «Возврат» only (review)
            found.append({"id": "return-%d" % back[0], "order_id": card_id, "at": back[1], "author": "", "kind": "return", "level": "green",
                          "more": 0, "title": "Заказ № %s: возврат отмечен, ждёт суммы от менеджера" % mgr.label(card),
                          "text": "Сумму возврата вносит менеджер, после этого заказ уйдёт с точки.", "href": HERE})
        if not reserve.question_open(conn, card, now):
            continue
        stay = re.sub(r"\D", "", card["entered_at"] or "")
        asked = (store.get_state(conn, reserve.ASK_KEY % (card_id, stay)) or "").split("|", 1)[-1]
        found.append({"id": "question-%d-%s" % (card_id, stay), "order_id": card_id, "at": asked,
                      "author": "", "kind": "question", "level": "yellow", "more": 0, "title": "Клиент забрал заказ № %s?" % mgr.label(card),
                      "text": "Ответьте на «Рабочем месте»: «Выдан» или «На точке».", "href": HERE})
    return found


def delivery_alerts(conn, today: str) -> list:
    """delivery.alerts of the day, once per request (common.once): the bell's rows of the deliveries and the card of «Главная». Read only."""
    from .. import delivery
    from .common import once
    return once(("delivery_alerts", today), lambda: delivery.alerts(conn, today))


def grouped_once(conn, login: str) -> list:
    """`grouped` for the counters (the menu's «Уведомления», the red card of «Главная»): once per request (common.once). Read only."""
    from .common import once
    return once(("alerts_grouped", login), lambda: grouped(conn, login))


def nav_counts(conn, login: str) -> dict:
    """The menu counter: as many as rows on the page; red when one of them is red. A failure here never breaks the menu."""
    try:
        rows = grouped_once(conn, login)
    except Exception:
        log.exception("alerts counter failed")
        return {"alerts": 0, "alerts_red": False}
    return {"alerts": len(rows), "alerts_red": any(r["level"] == "red" for r in rows)}


def with_orders(conn, rows: list) -> list:
    """The rows with their order's number and client (a chat row without an order: its client); rows of vanished orders are dropped."""
    ids = sorted({r["order_id"] for r in rows if r["order_id"] is not None})
    names = {}
    if ids:
        names = {r[0]: {"client": r[1], "number": r[2], "label": str(r[2] or r[0]), "point": r[3] or ""} for r in conn.execute(
            "SELECT c.id, c.client_name, c.webmim_number, p.name FROM order_card c LEFT JOIN point p ON p.id = c.point_id "
            "WHERE c.id IN (%s)" % ",".join("?" * len(ids)), ids)}
        for order_id in orders.unlinked_orders(conn, ids):        # «На ОТХ», «На возврат»: the client is unlinked, no name (the owner 2026-11-09)
            names[order_id]["client"] = ""
    return [dict(r, order=names[r["order_id"]] if r["order_id"] is not None else {"client": r.get("client", ""), "number": "", "label": "",
                                                                                    "point": ""})
            for r in rows if r["order_id"] is None or r["order_id"] in names]


BELL_ROWS = 10


def is_handoff(row: dict) -> bool:
    """A row «Клиент хочет заказать шины…» (order_manager.hand_over): it opens through /alerts/<id>/go and can be taken by hand."""
    return row.get("kind") == "handoff" and str(row.get("text") or "").startswith(mgr.ASK)


def handoff_of(row: dict):
    """The record of a handed-over client among the records of a row (a group of one order), or None."""
    return next((m for m in members(row) if is_handoff(m)), None)


def is_return_ask(row: dict) -> bool:
    """The yellow «заполните сумму возврата» (or «не заполнено — …») of a return the point pressed (order_manager.returned): it asks the
    manager; the point has its green «возврат отмечен, ждёт суммы» (point_rows) instead (the owner 2026-10-27)."""
    text = str(row.get("text") or "")
    return row.get("kind") == "point" and text.startswith((mgr.RETURN_HEAD, order_oth.SIGNED_HEAD))


def is_handoff_cancel(row: dict) -> bool:
    """The yellow «Точка … отменила передачу клиента» (order_manager.cancel_handoff): for the person who would take it, never the point's bell."""
    return row.get("kind") == "handoff" and mgr.CANCELLED_MARK in str(row.get("text") or "")


def may_take() -> bool:
    """Who «берёт в работу» a handed-over client: the people who work the orders (owner, partner, the chats' manager); never a point or
    «Наблюдатель». The same rule in «Заказы» (the card) and «Чаты» (an answer)."""
    return own_point() is None and can("orders", "edit")


def acceptable(rows: list) -> list:
    """The rows «Принять все» takes (the owner 2026-10-27): the records of the order journal only (a numeric id), red, yellow and green.
    Left out, each by its own button: the chat rows («Клиент написал» of a chat without an order, «Срочно ответить»),
    «Входящие», the point's questions (string ids), and the handed-over clients (a press there «берёт в работу»)."""
    return [m for r in rows for m in members(r)
            if isinstance(m["id"], int) and m["order_id"] is not None and not is_handoff(m) and m["level"] in order_alerts.ALERT_LEVELS]


def href(row: dict) -> str:
    if row.get("href"):                                           # «Входящие» knows its own place
        return row["href"]
    if row.get("chat_row"):
        return "/chats/%d" % row["chat_row"]
    handoff = handoff_of(row)
    return "/alerts/%d/go" % handoff["id"] if handoff else "/orders/%d" % row["order_id"]


def accept(conn, login: str, rows_now: list, wanted: set, now: str, who: str) -> set:
    """«Принять» of the records `wanted` that are still rows of the person's page (`rows_now` = grouped now): red = «Разобрался»
    (order_alerts.ack, as a single press; `who` its author), yellow and green = seen up to that record (as opening the order). The rows
    taken, as (order_id, row id): a row counts when a record of it is taken. «Принять все» and the ticks (2026-12-16) alike."""
    accepted, done_rows = {}, set()
    row_of = {id(m): (r.get("order_id"), r["id"]) for r in rows_now for m in members(r)}
    for row in acceptable(rows_now):
        if row["id"] not in wanted:
            continue
        if row["level"] == "red":
            try:
                order_alerts.ack(conn, row["id"], login, now, who)
            except order_alerts.AlertError:
                continue
            done_rows.add(row_of[id(row)])
        else:
            accepted.setdefault(row["order_id"], []).append(row)
    for order_id, taken_rows in accepted.items():
        ids = [r["id"] for r in taken_rows]
        # «seen» is a mark up to a record: an open handed-over client of the order (its button «Взять в работу» is its own) must not fall
        # under it, so the mark stops below the first one (what is above it stays). The point never sees these rows: no block for it.
        blocks = [] if own_point() is not None else [e["id"] for e in order_alerts.open_alerts(conn, login, order_id)
                                                     if is_handoff(e) and e["id"] not in ids]
        top = [i for i in ids if not blocks or i < min(blocks)]
        if top:
            order_alerts.mark_seen(conn, login, order_id, now, max(top))
            done_rows.update(row_of[id(r)] for r in taken_rows if r["id"] in top)
    return done_rows


def row_key(row: dict) -> str:
    """The key of a row of the page for its tick: the order of a group row (one per order), else the row's own id."""
    return "o%d" % row["order_id"] if "rows" in row and row.get("order_id") is not None else "r%s" % row["id"]


def pick_value(row: dict) -> str:
    """The value of a row's tick: its key and the records the page showed (a record come after loading is never taken)."""
    return "%s|%s" % (row_key(row), ",".join(str(m["id"]) for m in members(row) if isinstance(m["id"], int)))


BULK_MAX = 500
SINGLE_ONLY = "только своей кнопкой (вопрос точки, чат или клиент «в работу»)"


def register(app):
    @app.route("/alerts")
    @login_required
    def alerts_page():
        conn = get_conn()
        names = alert_view.people_names(conn)
        rows = [dict(r, href=href(r), handoff=handoff_of(r)) for r in with_orders(conn, grouped(conn, session["user"]))]
        rows = [dict(r, view=alert_view.view(r, names), pick=pick_value(r)) for r in rows]
        take = acceptable(rows)
        shown = sum(1 for r in rows if any(m in take for m in members(r)))             # «Принять N»: the rows of the page, not the records
        return render_template("alerts.html", rows=rows, staff=may_take(), acceptable=take, accept_rows=shown, office=_office(),
                               confirm=bool(take) and request.args.get("accept") == "1")

    @app.route("/alerts/feed")
    @login_required
    def alerts_feed():
        """The bell: the count (as the menu counter) and the latest rows of the page. Read-only."""
        conn = get_conn()
        all_rows = grouped(conn, session["user"])
        short_dt = current_app.jinja_env.filters["short_dt"]
        names = alert_view.people_names(conn)
        items = []
        for r in with_orders(conn, all_rows)[:BELL_ROWS]:
            shown = alert_view.view(dict(r, href=href(r)), names)
            items.append({"id": r["id"], "order_id": r["order_id"], "level": r["level"], "client": r["order"]["client"] or "",
                          "title": shown["title"], "text": shown["text"], "action": shown["action"], "details": shown["details"],
                          "more": shown["more"], "at": short_dt(r["at"]), "href": shown["href"]})
        from .routes_messenger import bell_items                                   # the unread messages of «Чаты → Точки / Клиенты B2B»
        talk = bell_items(conn)
        from . import routes_panel_news                                            # the news of the office: the closed ones stay listed, uncounted
        news = routes_panel_news.bell_items()
        return jsonify({"count": len(all_rows) + len(talk) + routes_panel_news.mine()["fresh"], "red": any(r["level"] == "red" for r in all_rows),
                        "items": news + talk + items})

    def _handoff_event(conn, event_id) -> dict:
        row = conn.execute("SELECT id, order_id, kind, text FROM order_event WHERE id = ?", (event_id,)).fetchone()
        if row is None:
            abort(404)
        return {"id": row[0], "order_id": row[1], "kind": row[2], "text": row[3]}

    @app.route("/alerts/<int:event_id>/go")
    @login_required
    def alerts_go(event_id):
        """The alert of a handed-over client opened: the staff «взяли в работу» (never the point), then the chat it came from, else the order."""
        conn = get_conn()
        event = _handoff_event(conn, event_id)
        if event["order_id"] is None:
            abort(404)
        if own_point() is None and is_handoff(event) and from_panel():          # from another site: the order only, nobody «взял» (хвост З20)
            if may_take():
                mgr.take(conn, event["order_id"], "открыл уведомление", session["user"], local_iso())
            chat_row = mgr.handoff_target(conn, event["order_id"])
            client = mgr.handoff_client(conn, event["order_id"]) if not chat_row and can("clients") else None
            if chat_row or client:                                # the chat, the client of the call (its recording): the alert is seen now
                order_alerts.mark_seen(conn, session["user"], event["order_id"], local_iso(), event["id"])
                conn.commit()
                return redirect("/chats/%d" % chat_row if chat_row else "/clients/%d" % client)
        return redirect("/orders/%d" % event["order_id"])

    @app.route("/alerts/<int:event_id>/take", methods=["POST"])
    @login_required
    def alerts_take(event_id):
        """«Взять в работу» by hand on the alert of a handed-over client (the staff only: the point is not given this button)."""
        conn = get_conn()
        event = _handoff_event(conn, event_id)
        if not may_take() or not is_handoff(event):
            abort(403)
        if mgr.take(conn, event["order_id"], "вручную", session["user"], local_iso()):
            flash("Клиент взят в работу, заказ №%d: точка узнает об этом." % event["order_id"], "ok")
        else:
            flash("Клиент уже в работе (заказ №%d)." % event["order_id"])
        return redirect("/alerts")

    @app.route("/alerts/<int:event_id>/ack", methods=["POST"])
    @login_required
    def alerts_ack(event_id):
        conn = get_conn()
        try:
            order_alerts.ack(conn, event_id, session["user"], local_iso(), author())
            conn.commit()
        except order_alerts.AlertError as err:
            flash(str(err), "error")
        return redirect("/alerts")

    @app.route("/alerts/order/<int:order_id>/ack", methods=["POST"])
    @login_required
    def alerts_order_ack(order_id):
        """«Разобрался» on the row of an order (order_alerts.by_order, п. 31): the red records the page showed (`seen` of its form) that are
        still red records of THIS person's row of the order now, each as a press on it alone (order_alerts.ack); a record that came after
        loading (the review 09.11), another person's or a point's never. Yellow ones stay until the order is opened, as before."""
        conn = get_conn()
        wanted = set()
        for i in request.form.getlist("seen"):
            try:
                wanted.add(int(i))
            except ValueError:
                pass
        now, login, taken = local_iso(), session["user"], 0
        for row in grouped(conn, login):
            if row.get("order_id") != order_id:
                continue
            for member in members(row):
                if member["level"] == "red" and isinstance(member["id"], int) and member["id"] in wanted:
                    try:
                        order_alerts.ack(conn, member["id"], login, now, author())
                        taken += 1
                    except order_alerts.AlertError as err:
                        flash(str(err), "error")
        conn.commit()
        if not taken:
            flash("Красных уведомлений по заказу №%d, которые были на странице, у вас уже нет." % order_id)
        return redirect("/alerts")

    @app.route("/alerts/purchase/<int:alert_id>/ack", methods=["POST"])
    @login_required
    def alerts_purchase_ack(alert_id):
        """«Разобрался» on «Закупка изменилась» (purchase_alert): it and the older ones leave this person's bell."""
        from .. import purchase_alert
        conn = get_conn()
        if not purchase_alert.may_see(conn, session["user"]) or purchase_alert.get(conn, alert_id) is None:
            abort(404)
        purchase_alert.ack(conn, alert_id, session["user"])
        conn.commit()
        return redirect("/alerts")

    @app.route("/alerts/critical/<int:row_id>/ack", methods=["POST"])
    @login_required
    def alerts_critical_ack(row_id):
        """«Разобрался» on «Критичное» or «Оповещение» (critical.py): it and the older ones of its kind leave this person's bell."""
        from .. import critical
        conn = get_conn()
        action = critical.action_of(conn, row_id)
        if action is None or not any(r["ack_href"] == "/alerts/critical/%d/ack" % row_id
                                     for r in critical.bell_rows(conn, session["user"], action=action)):
            abort(404)
        critical.ack(conn, row_id, session["user"])
        conn.commit()
        return redirect("/alerts")

    @app.route("/alerts/accept-all", methods=["POST"])
    @login_required
    def alerts_accept_all():
        """«Принять все» for the current user: of the ids the page showed, those that are still rows of THEIR page now (a record that came
        after loading is not among them, another user's or a point's is never): red = «Разобрался» (order_alerts.ack, as a single press),
        yellow and green = seen up to that record (as opening the order)."""
        conn = get_conn()
        wanted = set()
        for i in request.form.getlist("ids"):
            try:
                wanted.add(int(i))
            except ValueError:
                pass
        now, login = local_iso(), session["user"]
        done_rows = accept(conn, login, grouped(conn, login), wanted, now, author())
        conn.commit()
        flash("Принято уведомлений: %d." % len(done_rows), "ok")         # the rows of the page, as its button counts (п. 31)
        return redirect("/alerts")

    @app.route("/alerts/bulk", methods=["POST"])
    @login_required
    def alerts_bulk():
        """The ticks of «Уведомления» (the owner 2026-12-16): «Принять» (red = «Разобрался», others = seen, as «Принять все» but only the
        ticked rows; «Критичное», «Закупка изменилась» = their own «Разобрался») and «Взять в работу» (the staff; the rows of a handed-over
        client). Each row as a press on it: only the person's own rows of now, only the records the page showed; the rest left with a
        reason. The marks of the ticks carry «(массово)». At most BULK_MAX rows."""
        from .. import critical, purchase_alert
        from .routes_tasks import tally
        conn, login, now = get_conn(), session["user"], local_iso()
        how = request.form.get("how", "")
        if how not in ("accept", "take"):
            flash("Выберите действие.", "error")
            return redirect("/alerts")
        if how == "take" and not may_take():
            abort(403)
        picks = {}
        for value in request.form.getlist("picks"):
            key, _, ids = str(value).partition("|")
            shown = set()
            for i in ids.split(","):
                try:
                    shown.add(int(i))
                except ValueError:
                    pass
            if key:
                picks[key[:40]] = shown
        if not picks:
            flash("Не выбрано ни одного уведомления.", "error")
            return redirect("/alerts")
        if len(picks) > BULK_MAX:
            flash("За один раз — не больше %d уведомлений, выбрано %d." % (BULK_MAX, len(picks)), "error")
            return redirect("/alerts")
        who = author() + " (массово)"
        rows_now = grouped(conn, login)
        index = {row_key(r): r for r in rows_now}
        done, skipped, wanted, asked = 0, {}, set(), []

        def skip(why):
            skipped[why] = skipped.get(why, 0) + 1

        for key, shown in picks.items():
            row = index.get(key)
            if row is None:
                skip("уже нет в уведомлениях")
                continue
            if how == "take":
                handoff = handoff_of(row)
                if handoff is None:
                    skip("это не переданный клиент")
                elif handoff["id"] not in shown:                        # a handoff come after the page was opened: never by the tick
                    skip("пришло после открытия страницы")
                elif mgr.take(conn, handoff["order_id"], "вручную (массово)", login, now):
                    done += 1
                else:
                    skip("клиент уже в работе")
                continue
            ack_href = str(row.get("ack_href") or "")
            if row.get("order_id") is None and row.get("level") == "red" and ack_href.startswith(("/alerts/critical/", "/alerts/purchase/")):
                row_id = int(ack_href.split("/")[3])
                if ack_href.startswith("/alerts/critical/"):
                    critical.ack(conn, row_id, login)
                elif purchase_alert.may_see(conn, login) and purchase_alert.get(conn, row_id) is not None:
                    purchase_alert.ack(conn, row_id, login)
                else:
                    skip("нет прав")
                    continue
                done += 1
                continue
            mine = {m["id"] for m in acceptable([row])} & shown
            if not mine:
                skip(SINGLE_ONLY)
                continue
            wanted |= mine
            asked.append((row.get("order_id"), row["id"]))
        if wanted:
            taken = accept(conn, login, rows_now, wanted, now, who)
            for item in asked:
                if item in taken:
                    done += 1
                else:
                    skip("уже принято")
        conn.commit()
        flash(tally(done, skipped), "ok" if done else "error")
        return redirect("/alerts")
