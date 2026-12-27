"""«Выдача» and «Доход» of a B2B client's panel (the owner 2026-12-10, b2b_methods).

«Выдача» — the client that works as «Пункт B2B-партнёра» (switched on in its card): the orders we bring to its point, as «Рабочее место» of our
points shows them — «Едут», «На точке», «Выдано», «Вернуть поставщику» — and the same presses («Приехал», «Выдал», «Отказ клиента»,
«Передал поставщику»): routes_mypoint.act with the same checks, the same journal of the point (point_log) and the same one press per token.
Nothing of money: the buyer, the tyres and the quantity only.

«Доход» — shown when «Пункт B2B-партнёра» or «Передаёт клиентов» is on, or the programs of the levels are: the tabs «Доход» (the fee of the
issue: order_report / point_payouts of its point — «К начислению», «К выплате», «Выплачено», the history), «Бонусы» (the bonus of the
handed-over clients, b2b_referral) and «KPI» (the level of a buyer, b2b_program.progress). Every figure comes from the settings; the
client sees only its own money, never our purchase or earning. The CSP of the client's pages: no script, everything works by forms."""
from __future__ import annotations

import re
import secrets

from flask import abort, current_app, flash, redirect, request

from .. import b2b_look, b2b_methods, b2b_program, b2b_referral, form_once, order_manager as mgr, order_report, orders, point_log, point_payouts
from .common import author, current_user, get_conn, now_iso, once_answer
from .routes_orders import local_iso

ISSUE_TABS = {"moving": "Едут", "here": "На точке", "issued": "Выдано", "oth": "На ОТХ", "return": "Вернуть поставщику"}
# the presses of «Рабочее место» a partner has (the owner 2026-12-10, answer 4): «Передал курьеру ТК», the answers of the seventh day on ОТХ
ISSUE_ACTIONS = ("arrived", "issued", "refuse", "act_signed", "shipped", "oth_issued", "oth_here")
INCOME_TABS = {"income": "Доход", "bonus": "Бонусы", "kpi": "KPI"}


def income_tabs(conn, login: str) -> dict:
    """The tabs of «Доход» this client has (empty: no «Доход» at all)."""
    m = b2b_program.models(conn, login)
    on = b2b_program.enabled(conn)
    out = {}
    if m["issues"] and b2b_methods.point_of(conn, login) is not None:
        out["income"] = INCOME_TABS["income"]
    if m["hands"] or b2b_referral.listing(conn, login=login, limit=1):
        out["bonus"] = INCOME_TABS["bonus"]
    if on:
        out["kpi"] = INCOME_TABS["kpi"]
    return out


def nav_front(conn, login: str) -> list:
    """The sections of the ways of work, right after «Каталог» (the owner 2026-12-26): «Выдача» («Пункт B2B-партнёра») and «Передать
    клиента» («Передаёт клиентов») — each switch of the card gives its section at once."""
    items = []
    if b2b_methods.issues(conn, login):
        items.append({"href": "/shop/issue", "icon": "box-down", "label": "Выдача", "tour": "issue"})
    if b2b_referral.may_hand(conn, login):
        items.append({"href": "/shop/refer", "icon": "send", "label": "Передать клиента", "tour": "refer"})
    return items


def nav_extra(conn, login: str) -> list:
    """The items at the end of the client's menu (_shop_nav.html `shop_nav_extra`): «Диски» and «Доход» when they are on."""
    items = []
    from .. import b2b_wheels
    if b2b_wheels.on(conn):                                  # «Диски» (2026-12-17): the cell of «Категории товаров» on
        items.append({"href": "/shop/wheels", "icon": "tire", "label": "Диски", "tour": "wheels"})
    if income_tabs(conn, login):
        items.append({"href": "/shop/income", "icon": "chart", "label": "Доход", "tour": "income"})
    return items


def nav_items(conn, user: dict) -> list:
    """Every section of the client's menu in the default order (_shop_nav.html draws them, /shop/look orders them): href, icon, label, the
    prefixes that make it current, `bar` (on the phone's bar), `count` (the name of the digit the frame gives), `tour`. «Выдача» and
    «Передать клиента» right after «Каталог» (the owner 2026-12-26); «Мои точки» of the owner of a company before the last item, as the
    menu always had it."""
    login = user["login"]
    items = [{"href": "/shop", "icon": "tire", "label": "Каталог", "exact": True, "bar": True, "tour": "nav-catalog"}] + nav_front(conn, login) + [
        {"href": "/shop/cart", "icon": "cart", "label": "Корзина", "bar": True, "count": "cart", "tour": "cart"},
        {"href": "/shop/orders", "icon": "clipboard", "label": "Мои заказы", "bar": True, "count": "orders", "count_title": "Заказы в работе"},
        {"href": "/shop/shares", "icon": "send", "label": "Мои подборки", "also": ("/shop/share/",), "tour": "shares"},
        {"href": "/shop/requests", "icon": "inbox", "label": "Заявки покупателей", "count": "requests", "tour": "requests"},
        {"href": "/shop/calc", "icon": "sliders", "label": "Калькулятор", "tour": "calc"},
        {"href": "/whats-new", "icon": "sparkle", "label": "Что нового", "bar": True, "dot": True},
        {"href": "/shop/profile", "icon": "user", "label": "Личный кабинет", "bar": True, "also": ("/account", "/shop/prices")}] + nav_extra(conn, login)
    if (user.get("b2b_group") or {}).get("kind") == "owner":
        items = items[:-1] + [{"href": "/shop/company", "icon": "clipboard", "label": "Мои точки"}] + items[-1:]
    return items


def _point(conn, login: str) -> int:
    pid = b2b_methods.point_of(conn, login) if b2b_methods.issues(conn, login) else None
    if pid is None:
        abort(404)
    return pid


def _card_view(conn, card: dict, now: str = "") -> dict:
    from .. import order_intercity, order_oth
    code = card["stage"]["code"]
    out = {"card": card, "label": mgr.label(card), "token": secrets.token_hex(12),
           "lines": ["%s × %s" % (i["name"], i["qty"]) for i in card["items"] if i["qty"] >= 1] or ["Шины не указаны"],
           "intercity": order_intercity.on(card) and code not in order_oth.RETURNING, "since": card.get("entered_at") or "",
           "oth_asked": False, "oth_question": ""}
    if code in order_oth.RETURNING:
        out["oth_asked"] = order_oth.question_open(conn, card)
        out["oth_question"] = order_oth.question(conn, card, now) if out["oth_asked"] else ""
    return out


def issue_view(conn, point_id: int, today: str) -> dict:
    from . import routes_mypoint as mp
    rows = {"moving": [], "here": [], "issued": [], "oth": [], "return": []}
    now = local_iso()
    for card in mp._cards(conn, point_id):
        code = card["stage"]["code"]
        rows["moving" if code in ("placed", "moving") else "here"].append(_card_view(conn, card, now))
    rows["issued"] = [dict(r, lines=mp.issue_lines(r["card"])[1:-1]) for r in mp._issued(conn, point_id, today)]
    rows["return"] = [dict(r, lines=["%s × %s" % (i["name"], i["qty"]) for i in r["lines"]]) for r in mp._returns(conn, point_id)]
    returning = {r["card"]["id"] for r in rows["return"]}
    rows["oth"] = [_card_view(conn, card, now) for card in mp._oth_cards(conn, point_id) if card["id"] not in returning]   # «На ОТХ»
    return rows


def income_view(conn, login: str, today: str) -> dict:
    """The figures of «Доход»: of the point (the fee), of the handed-over clients (the bonus), of the level (KPI)."""
    out = {"pickup": None, "bonus": None, "kpi": None}
    pid = b2b_methods.point_of(conn, login)
    if pid is not None:
        report = point_payouts.ledger_report(conn, point_payouts.LEDGER_FROM, today, today)
        rows = point_payouts.items(conn, point_payouts.LEDGER_FROM, today, pid, report)
        waiting = order_report.waiting(conn, today, pid)
        bal = point_payouts.balance(conn, pid, today, report)
        from .. import b2b_cash
        cash = b2b_cash.owed_of(conn, login)
        out["pickup"] = {"fee": b2b_methods.fee(conn, login, today), "cash_due": cash["due"] if cash else 0.0, "today": today, "waiting": round(sum(w["expected"] for w in waiting), 2),
                         "waiting_rows": waiting, "owed": bal["total"], "paid": round(sum(r["paid_sum"] for r in rows), 2),
                         "rows": list(reversed(rows))[:200]}
    s = b2b_referral.settings(conn)
    t = b2b_referral.totals(conn, login, s)
    out["bonus"] = {"tiers": s["tiers"], "totals": t, "owed": max(0.0, t["owed"]), "paid": t["paid"], "bonus": t["bonus"]}
    if b2b_program.enabled(conn):
        ps = b2b_program.settings(conn)
        out["kpi"] = {"progress": b2b_program.progress(conn, login, today, ps), "tiers": ps["tiers"], "sells": b2b_program.models(conn, login)["sells"]}
    pk = out["pickup"] or {"waiting": 0.0, "owed": 0.0, "paid": 0.0}
    out["cards"] = {"waiting": pk["waiting"], "owed": round(pk["owed"] + out["bonus"]["owed"], 2), "paid": round(pk["paid"] + out["bonus"]["paid"], 2)}
    return out


def register(app) -> None:
    from .routes_shop import _page

    @app.context_processor
    def shop_nav_items():
        """`shop_nav_extra` of the client's menu (_shop_nav.html adds its items): «Выдача» and «Доход» when they are on. Only for a
        signed-in client (the office's pages never ask the base for it)."""
        try:
            user = current_user()
            if not user or user.get("role") != "client":
                return {}
            conn = get_conn()
            front = nav_front(conn, user["login"])
            return {"shop_nav_extra": nav_extra(conn, user["login"]), "shop_nav_front": front,
                    "shop_may_refer": any(it["href"] == "/shop/refer" for it in front),
                    "shop_nav": b2b_look.arrange(nav_items(conn, user), b2b_look.order(conn, user["login"])),
                    "shop_look": b2b_look.look(conn, user["login"])}
        except Exception:                                    # noqa: BLE001 - a menu item never breaks a page
            current_app.logger.exception("the client's menu items")
            return {}

    @app.route("/shop/refer")
    def shop_refer_page():
        """«Передать клиента» (the owner 2026-12-26): its own section — the form, the client's handoffs and its bonuses. The form is the one
        of «Личный кабинет» (routes_shop.shop_profile_save, part «referral»), back here."""
        conn, login = get_conn(), current_user()["login"]
        handed = b2b_referral.listing(conn, login=login, limit=30)
        may = b2b_referral.may_hand(conn, login)
        if not may and not handed:
            abort(404)
        return _page("shop_refer.html", conn, login, referral={"may": may, "list": handed, "totals": b2b_referral.totals(conn, login)})

    @app.route("/shop/look")
    def shop_look_page():
        """⚙ «Вид кабинета» (the owner 2026-12-26): the style and the order of the menu of this cabinet, kept on the server (b2b_look)."""
        conn, user = get_conn(), current_user()
        shown = b2b_look.arrange(nav_items(conn, user), b2b_look.order(conn, user["login"]))
        return _page("shop_look.html", conn, user["login"], looks=b2b_look.choices(conn, user["login"]), menu=shown,
                     changed=bool(b2b_look.order(conn, user["login"])) or b2b_look.look(conn, user["login"]) != b2b_look.DEFAULT)

    @app.route("/shop/look", methods=["POST"])
    def shop_look_save():
        """The style (`look`), one step of a section (`move` = href, `step` = up/down) or «Вернуть как было» (`reset`) — of the cabinet the
        page runs as (its own login; nothing in the form names another client)."""
        conn, user = get_conn(), current_user()
        login, stamp, who = user["login"], now_iso(), author()
        if request.form.get("reset"):
            if b2b_look.reset(conn, login, stamp, who):
                flash("Вид кабинета — как было: «%s», разделы по умолчанию." % b2b_look.NAMES[b2b_look.DEFAULT], "ok")
        elif request.form.get("move"):
            menu = b2b_look.arrange(nav_items(conn, user), b2b_look.order(conn, login))
            shown, labels = [it["href"] for it in menu], {it["href"]: it["label"] for it in menu}
            if b2b_look.move(conn, login, shown, request.form.get("move", ""), -1 if request.form.get("step") == "up" else 1, stamp, who,
                             label=labels.get(request.form.get("move", ""), "")):
                flash("Порядок разделов сохранён.", "ok")
        elif request.form.get("look"):
            key = request.form.get("look", "")
            if key not in b2b_look.NAMES:
                abort(400)
            if b2b_look.set_look(conn, login, key, stamp, who):
                flash("Стиль «%s» сохранён." % b2b_look.NAMES[key], "ok")
        anchor = "#menu" if request.form.get("move") else ""
        return redirect("/shop/look" + anchor)

    @app.route("/shop/issue")
    def shop_issue_page():
        conn, login = get_conn(), current_user()["login"]
        pid = _point(conn, login)
        today = local_iso()[:10]
        tab = request.args.get("tab", "")
        rows = issue_view(conn, pid, today)
        tab = tab if tab in ISSUE_TABS else ("here" if rows["here"] or not rows["moving"] else "moving")
        from .routes_mypoint import REFUSE_CHOICES, tel as mp_tel
        return _page("shop_issue.html", conn, login, tab=tab, tabs=ISSUE_TABS, rows=rows, counts={k: len(v) for k, v in rows.items()},
                     tel=mp_tel, refuse_reasons=[(k, v or "Другая причина") for k, v in REFUSE_CHOICES.items() if k != "status"])   # «Точка не передала статус»: the office's

    @app.route("/shop/issue/<int:card_id>/<action>", methods=["POST"])
    def shop_issue_action(card_id, action):
        """A press of «Выдача»: what «Рабочее место» does (routes_mypoint.act), its own point's order only; «Выдал» and «Передал поставщику»
        need their second step (confirm / handover = yes), «Отказ клиента» its reason; one press per token (order_command_log)."""
        from . import routes_mypoint as mp
        conn, login = get_conn(), current_user()["login"]
        pid = _point(conn, login)
        if action not in ISSUE_ACTIONS:
            abort(404)
        back = "/shop/issue?tab=%s" % (request.form.get("tab") if request.form.get("tab") in ISSUE_TABS else "here")
        if not conn.execute("SELECT 1 FROM order_card WHERE id = ? AND point_id = ?", (card_id, pid)).fetchone():
            abort(404)
        if action in ("oth_issued", "oth_here") and not conn.execute("SELECT 1 FROM order_card c JOIN order_stage s ON s.id = c.stage_id "
                                                                    "WHERE c.id = ? AND s.code = 'oth'", (card_id,)).fetchone():
            flash("Этот заказ сейчас не на ОТХ: обновите страницу.", "error")
            return redirect(back)
        if not conn.execute("SELECT 1 FROM order_card WHERE id = ? AND point_id = ?", (card_id, pid)).fetchone():
            abort(404)
        card = orders.get_card(conn, card_id)
        token = str(request.form.get("token") or "").strip()[:64]
        if not re.fullmatch(r"[0-9a-f]{24}", token):
            flash("Отметка не выполнена: обновите страницу.", "error")
            return redirect(back)
        reason = mp._refuse_reason() if action == "refuse" and request.form.get("reason") != "status" else ""
        if reason and mgr.REFUSE_REASONS[2].casefold() in reason.casefold():     # «Точка не передала статус» is the office's mark only
            reason = ""
        if action == "refuse" and not reason:
            flash("Отказ не отмечен: выберите причину (или впишите свою).", "error")
            return redirect(back)
        if action in ("issued", "oth_issued", "shipped") and request.form.get("confirm") != "yes":
            flash("Выдача не отмечена: подтвердите кнопкой «Да, выдал».", "error")
            return redirect(back)
        if action == "act_signed" and request.form.get("handover") != "yes":
            flash("Передача не отмечена: подтвердите кнопкой «Да, передал».", "error")
            return redirect(back)
        now = local_iso()
        claimed = conn.execute("INSERT OR IGNORE INTO order_command_log (message_id, at, sender, word, order_id, outcome) VALUES (?,?,?,?,?,'обрабатывается')",
                               ("page-" + token, now, "панель клиента: %s" % author(), mp.ACTIONS[action], card["id"]))
        conn.commit()
        if claimed.rowcount != 1:
            flash("Эта отметка уже выполнена.", "info")
            return redirect(back)
        try:
            from . import routes_vk
            _send, deliver, notify = routes_vk.channel(current_app, conn, now)
            outcome, answer, ok = mp.act(conn, card, action, author(), now, deliver, notify, mp._tell(conn, now), reason,
                                         rest_paid=request.form.get("rest_paid") == "yes")     # «Частичная оплата» (2026-12-14)
        except Exception:                                    # noqa: BLE001 - the press must not stay «обрабатывается»
            conn.rollback()
            current_app.logger.exception("«Выдача» of a client: %s of order %s failed", action, card_id)
            outcome, answer, ok = "ошибка при выполнении", "Не получилось выполнить отметку. Напишите менеджеру.", False
        conn.execute("UPDATE order_command_log SET outcome = ? WHERE message_id = ?", (outcome, "page-" + token))
        conn.commit()
        if ok and not outcome.startswith("уже"):
            point_log.record(conn, now, author(), pid, action, card["id"], outcome)
            point_log.remember(conn, card, action, pid, author(), now)
        flash(answer, "info" if ok else "error")
        return redirect(back)

    @app.route("/shop/income/cash", methods=["POST"])
    def shop_income_cash():
        """«Оставил себе из наличных» — «Сняли с кассы» of our points (point_cash.add): the partner's reward taken from the buyers' cash;
        «К выплате» and its cash debt fall by the sum at once."""
        from .. import point_cash
        from ..amounts import parse_amount
        conn, login = get_conn(), current_user()["login"]
        pid = _point(conn, login)
        try:
            try:
                amount = parse_amount(request.form.get("amount", ""))
            except ValueError:
                raise point_payouts.PayoutError("Сумма: нужно число.")
            from .. import b2b_cash
            form_once.check(conn, form_once.of(request.form))          # a repeat of the whole sum: said so, not «Больше, чем наличных»
            held = b2b_cash.owed_of(conn, login)
            if held is None or amount > held["due"] + 0.005:
                raise point_payouts.PayoutError("Больше, чем наличных у вас: %s ₽." % ("%.2f" % (held["due"] if held else 0)).replace(".00", ""))
            done = point_cash.add(conn, pid, request.form.get("day", ""), amount, request.form.get("comment", ""), local_iso(), author(),
                                  once=form_once.of(request.form))
            conn.commit()
            flash("Записано: оставили себе %s ₽ из наличных." % ("%.2f" % done["amount"]).replace(".00", ""), "ok")
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
        except point_payouts.PayoutError as err:
            conn.rollback()
            flash(str(err), "error")
        return redirect("/shop/income?tab=income")

    @app.route("/shop/income")
    def shop_income_page():
        conn, login = get_conn(), current_user()["login"]
        tabs = income_tabs(conn, login)
        if not tabs:
            abort(404)
        tab = request.args.get("tab", "")
        tab = tab if tab in tabs else next(iter(tabs))
        return _page("shop_income.html", conn, login, tab=tab, tabs=tabs, v=income_view(conn, login, local_iso()[:10]))
