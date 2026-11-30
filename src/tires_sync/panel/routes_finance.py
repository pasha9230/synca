"""«Аналитика → Финансы» (the owner 2026-11-30, stage 1; finance.py): «Расходы» and «Получено на карту». The owner and the partner only:
the pages are in «analytics» (the money right), the writes in «orders» with the money right (the partner changes nothing in «analytics»),
as «Пункты выдачи»; every view checks the role itself as well (a manager of chats has «orders» to change, never the money right)."""
from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from flask import abort, current_app, flash, redirect, render_template, request

from .. import finance
from ..users import person_name
from .common import author, current_user, get_conn, login_required
from .routes_orders import _responsible_options, local_iso

ROLES = frozenset({"owner", "partner"})
PAGE, CARD = "/finance", "/finance/card"


def _who() -> None:
    if current_user()["role"] not in ROLES:
        abort(403)


def _period(args, today: str) -> tuple:
    """From the 1st of this month to today unless chosen."""
    def day(name, default):
        try:
            return date.fromisoformat(str(args.get(name, "")).strip()[:10]).isoformat()
        except ValueError:
            return default
    start, end = day("from", today[:8] + "01"), day("to", today)
    return (end, start) if start > end else (start, end)


def _staff(conn) -> list:
    return _responsible_options(current_app, conn)


def _names(conn):
    main = current_app.config["AUTHOR"]
    return lambda login: person_name(conn, login, main)


def _back(page: str, form) -> str:
    keep = {k: form.get(k, "") for k in ("from", "to", "a", "r") if form.get(k, "")}
    return page + ("?" + urlencode(keep) if keep else "")


def _again(page: str, form, row_id: str) -> str:
    """Back to the page after a refusal; the row being changed stays open."""
    back = _back(page, form)
    return back + (("&" if "?" in back else "?") + "edit=" + row_id if row_id.isdigit() else "")


def register(app) -> None:
    def card_receipts(card_id):
        """For the order's card: what was got on cards for it (finance.card_info); the owner and the partner only."""
        if current_user()["role"] not in ROLES:
            return None
        info = finance.card_info(get_conn(), card_id)
        if info:
            names = _names(get_conn())
            for r in info["rows"]:
                r["who"] = names(r["receiver"])
        return info
    app.jinja_env.globals["card_receipts"] = card_receipts

    @app.route(PAGE)
    @login_required
    def finance_page():
        _who()
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _period(request.args, today)
        article = " ".join(request.args.get("a", "").split())
        rows = finance.list_expenses(conn, start, end, article)
        edit = None
        if request.args.get("edit", "").isdigit():
            try:
                edit = finance.get_expense(conn, int(request.args["edit"]))
            except finance.FinanceError as err:
                flash(str(err))
        from .. import finance_ledger, finance_split
        split = finance_split.settings(conn)
        members = finance_split.member_names(conn, split)
        advances = finance_split.list_advances(conn, start, end)
        for a in advances:
            a["giver_name"], a["holder_name"] = members.get(a["giver"], "—"), members.get(a["holder"], "—")
        return render_template("finance.html", tab="expenses", start=start, end=end, today=today, article=article, rows=rows,
                               totals=finance.totals_by(rows, "article"), total=round(sum(r["amount"] for r in rows), 2),
                               articles=finance.articles(conn), edit=edit, names=_names(conn), split=split, members=members,
                               split_label=finance_split.split_label, advances=advances, wallets=finance_ledger.wallets(conn, members),
                               wallet_label=lambda key: finance_ledger.wallet_label(conn, key, members),
                               events=[e for e in finance.list_events(conn) if e["kind"] in ("expense", "advance")][:30])

    @app.route(CARD)
    @login_required
    def finance_card_page():
        _who()
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _period(request.args, today)
        receiver = request.args.get("r", "").strip()
        rows = finance.list_receipts(conn, start, end, receiver)
        names = _names(conn)
        for r in rows:
            r["who"] = names(r["receiver"])
        edit = None
        if request.args.get("edit", "").isdigit():
            try:
                edit = finance.get_receipt(conn, int(request.args["edit"]))
            except finance.FinanceError as err:
                flash(str(err))
        query = request.args.get("q", "").strip()[:60]
        chosen = request.args.get("order", "").strip()
        return render_template("finance.html", tab="card", start=start, end=end, today=today, receiver=receiver, rows=rows,
                               totals=finance.totals_by([dict(r, receiver=r["who"]) for r in rows], "receiver"),
                               total=round(sum(r["amount"] for r in rows), 2), staff=_staff(conn), edit=edit, names=names,
                               query=query, found=finance.find_orders(conn, query) if query else [],
                               chosen=chosen if chosen.isdigit() else "",
                               events=[e for e in finance.list_events(conn) if e["kind"] == "receipt"][:30])

    def _done(page, ok_text):
        flash(ok_text)
        return redirect(_back(page, request.form))

    @app.route(PAGE + "/expense", methods=["POST"])
    @login_required
    def finance_expense_save():
        _who()
        conn = get_conn()
        form = request.form
        row_id = form.get("id", "").strip()
        try:
            if row_id:
                if not row_id.isdigit():
                    abort(400)
                wallet = form.get("wallet")
                if wallet is None:                                             # a form of before: «Кто платил»
                    changed = finance.update_expense(conn, int(row_id), form.get("day"), form.get("article"), form.get("amount"),
                                                     form.get("comment"), local_iso(), author(), split_to=form.get("split_to"),
                                                     payer=form.get("payer"))
                else:                                                          # «как было» keeps «Кто платил» of a row of before
                    changed = finance.update_expense(conn, int(row_id), form.get("day"), form.get("article"), form.get("amount"),
                                                     form.get("comment"), local_iso(), author(), split_to=form.get("split_to"),
                                                     wallet=None if wallet == "legacy" else wallet)
                text = "Расход изменён." if changed else "Изменений нет."
            else:
                finance.add_expense(conn, form.get("day"), form.get("article"), form.get("amount"), form.get("comment"), local_iso(), author(),
                                    split_to=form.get("split_to", ""), payer=form.get("payer", ""), wallet=form.get("wallet", ""))
                text = "Расход записан."
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
            return redirect(_again(PAGE, form, row_id))
        return _done(PAGE, text)

    @app.route(PAGE + "/expense/<int:row_id>/delete", methods=["POST"])
    @login_required
    def finance_expense_delete(row_id):
        _who()
        conn = get_conn()
        try:
            finance.delete_expense(conn, row_id, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
            return redirect(_back(PAGE, request.form))
        return _done(PAGE, "Расход удалён (виден в журнале).")

    @app.route(CARD, methods=["POST"])
    @login_required
    def finance_card_save():
        _who()
        conn = get_conn()
        form = request.form
        row_id = form.get("id", "").strip()
        staff = {o["login"] for o in _staff(conn)}
        from .. import orders
        try:
            if row_id:
                if not row_id.isdigit():
                    abort(400)
                got = finance.update_receipt(conn, int(row_id), form.get("day"), form.get("receiver"), form.get("amount"), form.get("order"),
                                             form.get("comment"), local_iso(), author(), staff, _names(conn))
                text = "Запись изменена." if got["changed"] else "Изменений нет."
            else:
                got = finance.add_receipt(conn, form.get("day"), form.get("receiver"), form.get("amount"), form.get("order"),
                                          form.get("comment"), local_iso(), author(), staff, _names(conn))
                text = "Записано: получено на карту."
            conn.commit()
        except (finance.FinanceError, orders.OrderError) as err:
            conn.rollback()
            flash(str(err))
            return redirect(_again(CARD, form, row_id))
        if got.get("own"):
            text += " В карточке заказа своя «Сумма предоплаты» — она не изменена, расхождение видно в карточке и здесь."
        if got.get("full"):
            text += " «Оплачено» не дописано: комментарий заказа заполнен до предела."
        return _done(CARD, text)

    @app.route(CARD + "/<int:row_id>/delete", methods=["POST"])
    @login_required
    def finance_card_delete(row_id):
        _who()
        conn = get_conn()
        from .. import orders
        try:
            finance.delete_receipt(conn, row_id, local_iso(), author(), _names(conn))
            conn.commit()
        except (finance.FinanceError, orders.OrderError) as err:
            conn.rollback()
            flash(str(err))
            return redirect(_back(CARD, request.form))
        return _done(CARD, "Запись удалена (видна в журнале).")
