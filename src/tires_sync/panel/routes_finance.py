"""«Аналитика → Финансы» (the owner 2026-11-30, stage 1; finance.py): «Расходы» and «Получено на карту». The owner and the partner only:
the pages are in «analytics» (the money right), the writes in «orders» with the money right (the partner changes nothing in «analytics»),
as «Выплаты точкам»; every view checks the role itself as well (a manager of chats has «orders» to change, never the money right)."""
from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from flask import abort, current_app, flash, redirect, render_template, request

from .. import finance, form_once
from ..users import person_name
from .common import author, can_post, current_user, get_conn, login_required, once_answer
from .routes_orders import _responsible_options, local_iso

ROLES = frozenset({"owner", "partner"})
PAGE, CARD = "/finance", "/finance/card"
CARD_NOW = "/finance/money/card"                     # the page lives inside «Деньги» since 2026-12-15 (routes_money)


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


def _staff(conn, every: bool = False, keep: str = "") -> list:
    """«Кто получил»: the receivers of «Получатели денег» (finance_recipients) as {"login", "label"}; `every`: the hidden and the merged
    too (the logins of the participants of «Раздел прибыли» keep each one they name)."""
    from .. import finance_recipients
    main = current_app.config["AUTHOR"]
    if every:
        return finance_recipients.every(conn, main)
    return finance_recipients.choices(conn, main, keep)


def _names(conn):
    """A receiver by its name in «Получатели денег»; anybody else (the author of a row) by the person's name."""
    from .. import finance_recipients
    main = current_app.config["AUTHOR"]
    shown = finance_recipients.label_fn(conn, main)
    return lambda login: shown(login) if login else person_name(conn, login, main)


def recipients_view(conn) -> dict:
    """What the block «Получатели денег» (_recipients.html, in «ДДС → Кошельки») shows."""
    from .. import finance_recipients
    main = current_app.config["AUTHOR"]
    items = finance_recipients.listing(conn, main)
    effect = finance_recipients.effective(conn, main)
    return {"recipients": items, "recipient_wallets": finance_recipients.wallet_choices(conn),
            "recipient_counts": finance_recipients.counts(conn), "recipient_effect": effect,
            "recipient_unset": sum(1 for i in items if not i["hidden"] and not i["merged_into"] and effect[i["key"]]["how"] == "none"),
            "bound_wallet": lambda key: finance_recipients.bound_wallet(conn, key), "cash_wallet": finance_recipients.cash_wallet(conn),
            "can_recipients": current_user()["role"] == "owner" and can_post("finance_recipients_save")}


def _back(page: str, form) -> str:
    keep = {k: form.get(k, "") for k in ("from", "to", "a", "r") if form.get(k, "")}
    return page + ("?" + urlencode(keep) if keep else "")


def _again(page: str, form, row_id: str) -> str:
    """Back to the page after a refusal; the row being changed stays open, the form of a new one too (add=1: folded on a phone)."""
    back = _back(page, form)
    return back + ("&" if "?" in back else "?") + ("edit=" + row_id if row_id.isdigit() else "add=1")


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
            from .. import money_refund                          # «Вернули клиенту» (2026-12-16): what was given back, what may be
            info["refunds"] = money_refund.of_order(get_conn(), card_id)
            for r in info["refunds"]:
                r["who"] = "из кассы" if r["from_kassa"] else names(r["receiver"])
            info["refund_open"] = round(sum(x["available"] for x in money_refund.open_sums(get_conn(), current_app.config["AUTHOR"],
                                                                                           order_id=card_id)), 2)
        return info
    app.jinja_env.globals["card_receipts"] = card_receipts

    def refund_due(card_id):
        """For the order's card: the plaque «Клиент платил N ₽ — не возвращено M ₽» (money_refund.open_sums of the order); the money roles."""
        if current_user()["role"] not in ROLES:
            return None
        from .. import money_refund
        items = money_refund.open_sums(get_conn(), current_app.config["AUTHOR"], order_id=card_id)
        if not items:
            return None
        ways: dict = {}                                                   # a transfer / the cash at the point: each its own «left»
        for x in items:
            ways.setdefault(x["way"], {"left": x["left"], "sum": 0.0})["sum"] += x["available"]
        left = round(sum(min(w["left"], w["sum"]) for w in ways.values()), 2)
        return {"took": round(sum(x["took"] for x in items), 2), "left": left, "why": items[0]["why"]}
    app.jinja_env.globals["refund_due"] = refund_due

    def prepay_info(card_id):
        """For the order's card: how «Предоплата» was got (order_prepay); the owner and the partner only (the money right)."""
        if current_user()["role"] not in ROLES:
            return None
        from .. import b2b_money, finance_recipients, order_prepay
        conn = get_conn()
        info = order_prepay.get(conn, card_id)
        login = b2b_money.login_of_order(conn, card_id)
        info.update(ways=order_prepay.WAYS, b2b=bool(login), balance=b2b_money.balance(conn, login) if login else None,
                    receivers=finance_recipients.choices(conn, current_app.config["AUTHOR"], info["receiver"]))
        return info
    app.jinja_env.globals["prepay_info"] = prepay_info

    def prepay_how(card_id=None):
        """«Как получена предоплата» and «Кто получил» for the office who has no money right (the operator) and for a new order (the owner
        2026-12-15: money without a receiver is not counted — the choice is obligatory): {way, receiver, ways, receivers}; None for a point,
        a client."""
        if current_user()["role"] in ("point", "client"):
            return None
        from .. import finance_recipients, order_prepay
        conn = get_conn()
        info = order_prepay.get(conn, int(card_id)) if card_id else {"way": "", "receiver": ""}
        return {"way": info["way"], "receiver": info["receiver"], "ways": {k: v for k, v in order_prepay.WAYS.items() if k != "balance"},
                "receivers": finance_recipients.choices(conn, current_app.config["AUTHOR"], info["receiver"])}
    app.jinja_env.globals["prepay_how"] = prepay_how

    def prepay_rest(card_id):
        """«Частичная оплата» (order_prepay, the owner 2026-12-14): {"prepay", "rest"} while the client owes the rest of an open order, else
        None. For everyone who sees the order (the point too: it takes the rest at the issue)."""
        from .. import order_prepay
        return order_prepay.rests(get_conn(), [card_id]).get(int(card_id))
    app.jinja_env.globals["prepay_rest"] = prepay_rest

    def order_money(card_id, total):
        """The block «Деньги» of the order's card (order_money.summary, read only); the money of the business for the owner and the partner."""
        from .. import order_money as om
        conn = get_conn()
        money = current_user()["role"] in ROLES
        info = om.summary(conn, card_id, total, money)
        names = _names(conn)
        info["prepay_by"] = names(info["prepay_by"]) if info["prepay_by"] else ""
        info["prepay_receiver"] = ""
        if money and info["prepay"] and info["prepay_way"] == "card":
            from .. import order_prepay
            receiver = order_prepay.get(conn, int(card_id))["receiver"]
            info["prepay_receiver"] = names(receiver) if receiver else ""
        if info["sale"]:
            info["sale"]["by"] = names(info["sale"]["by"]) if info["sale"]["by"] else ""
        for e in (info["b2b"] or {}).get("entries", []):
            e["by"] = names(e["by"]) if e["by"] else ""
        return info
    app.jinja_env.globals["order_money"] = order_money

    def prepay_full(card_id):
        """Whole («Частичная оплата» not ticked, order_prepay) — for the window of those who do not choose the way (the operator, 2026-12-14)."""
        from .. import order_prepay
        return order_prepay.get(get_conn(), int(card_id))["full"]
    app.jinja_env.globals["prepay_full"] = prepay_full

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
        return render_template("finance.html", tab="expenses", add=request.args.get("add") == "1", start=start, end=end, today=today, article=article, rows=rows,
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
        from .. import finance_recipients
        main = current_app.config["AUTHOR"]
        rows = finance.list_receipts(conn, start, end, finance_recipients.group_keys(conn, main, receiver) if receiver else "")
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
        return render_template("finance.html", tab="card", add=request.args.get("add") == "1", start=start, end=end, today=today, receiver=receiver, rows=rows,
                               totals=finance.totals_by([dict(r, receiver=r["who"]) for r in rows], "receiver"),
                               total=round(sum(r["amount"] for r in rows), 2), staff=_staff(conn, keep=edit["receiver"] if edit else ""),
                               edit=edit, names=names, query=query, found=finance.find_orders(conn, query) if query else [],
                               chosen=chosen if chosen.isdigit() else "",
                               events=[e for e in finance.list_events(conn) if e["kind"] in ("receipt", "recipient")][:30])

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
            form_once.take(conn, form_once.of(form), local_iso())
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
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            return redirect(_again(PAGE, form, row_id) if err.changed else _back(PAGE, form))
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
            form_once.take(conn, form_once.of(form), local_iso())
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
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            return redirect(_again(CARD_NOW, form, row_id) if err.changed else _back(CARD_NOW, form))
        except (finance.FinanceError, orders.OrderError) as err:
            conn.rollback()
            flash(str(err))
            return redirect(_again(CARD_NOW, form, row_id))
        if got.get("own"):
            text += " В карточке заказа своя «Сумма предоплаты» — она не изменена, расхождение видно в карточке и здесь."
        if got.get("full"):
            text += " «Оплачено» не дописано: комментарий заказа заполнен до предела."
        return _done(CARD_NOW, text)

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
            return redirect(_back(CARD_NOW, request.form))
        return _done(CARD_NOW, "Запись удалена (видна в журнале).")

    # ---- «Получатели денег» (finance_recipients, the owner 2026-12-12): the administrator changes, the partner looks ----------------

    def _owner_only() -> None:
        _who()
        if current_user()["role"] != "owner":
            abort(403)

    def _recipients_done(text):
        """Back to «ДДС → Кошельки» (the block lives there since 2026-12-14), the period kept."""
        flash(text)
        keep = {k: request.form.get(k, "") for k in ("from", "to", "g") if request.form.get(k, "")}
        keep["v"] = "opens"
        return redirect("/finance/money/dds?" + urlencode(keep) + "#recipients")

    @app.route(CARD + "/recipients", methods=["POST"])
    @login_required
    def finance_recipients_save():
        _owner_only()
        from .. import finance_recipients
        conn = get_conn()
        form = request.form
        rows = []
        for i, key in enumerate(form.getlist("rk")):
            row = {"key": key, "name": form.get("rn_%d" % i, ""), "hidden": form.get("rh_%d" % i) == "1",
                   "merged_into": form.get("rm_%d" % i, "")}
            if ("rw_%d" % i) in form:
                row["wallet"] = form.get("rw_%d" % i, "")
            rows.append(row)
        try:
            changed = finance_recipients.save(conn, rows, current_app.config["AUTHOR"], local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            return _recipients_done(str(err))
        return _recipients_done("Получатели сохранены: изменено %d." % changed if changed else "Изменений нет.")

    @app.route(CARD + "/recipients/add", methods=["POST"])
    @login_required
    def finance_recipients_add():
        _owner_only()
        from .. import finance_recipients
        conn = get_conn()
        try:
            finance_recipients.add(conn, request.form.get("name"), request.form.get("wallet", ""), local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            return _recipients_done(str(err))
        return _recipients_done("Получатель добавлен.")

    @app.route(CARD + "/recipients/remove", methods=["POST"])
    @login_required
    def finance_recipients_remove():
        _owner_only()
        from .. import finance_recipients
        conn = get_conn()
        try:
            got = finance_recipients.remove(conn, request.form.get("key", ""), local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            return _recipients_done(str(err))
        return _recipients_done("Получатель удалён." if got == "deleted" else "Получатель скрыт: по нему есть записи или он из панели — записи остались.")
