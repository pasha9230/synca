"""The section «B2B» of the panel (the owner 2026-12-07, b2b_clients.py): the menu item «B2B» with the tabs «Клиенты» (the list with the
search and the filters, the levels), «Заявки» (the clients' requests of an address, the site's leads «Стать партнёром»), «Условия» (routes_client_terms),
«Программы (KPI)» (a stub: waits for the owner); a new client; the card of a client with «Основное» (the fields, the status, the
contacts), «Адреса» (one «по умолчанию», the history, the requests), «Условия», «Заказы» (read only), «Журнал».
Section «users» as the conditions were: the owner changes, the partner looks (common.SECTION_OF; an own role at most looks)."""
from __future__ import annotations

from datetime import date

from flask import abort, current_app, flash, make_response, redirect, render_template, request

from .. import b2b_clients as b2b, b2b_methods as methods, b2b_money as money, b2b_program as program, b2b_referral as referral, users
from .. import b2b_export, form_once, users_admin
from . import export_view
from .common import audit_text, author, can, can_post, get_conn, has_right, now_iso, once_answer, shows

SECTION_TABS = (("clients", "Клиенты", "/b2b"), ("companies", "Компании", "/b2b/companies"), ("requests", "Заявки", "/b2b/requests"), ("terms", "Условия", "/b2b/terms"),
                ("programs", "Программы (KPI)", "/b2b/programs"), ("referrals", "Передачи", "/b2b/referrals"),
                ("analytics", "Аналитика", "/b2b/analytics"),
                ("settings", "Настройки", "/b2b/settings"))
CARD_TABS = (("main", "Основное", ""), ("addresses", "Адреса", "/addresses"), ("terms", "Условия", "/terms"), ("orders", "Заказы", "/orders"),
             ("program", "Программа", "/program"), ("money", "Оплаты", "/money"), ("journal", "Журнал", "/journal"))


def client_or_404(conn, login: str) -> str:
    login = users.normalize(login)
    if not b2b.is_client(conn, login):
        abort(404)
    return login


def _names(conn) -> dict:
    return {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}


def section_values(conn, section_tab: str) -> dict:
    """What the head of the section draws (_b2b_head.html)."""
    return {"section_tab": section_tab, "section_tabs": _open_tabs(SECTION_TABS), "pending": b2b.pending_count(conn)}


def _open_tabs(tabs) -> tuple:
    """«Условия» (the clients' %, routes_client_terms) only for who may see the purchase: closed there, not linked here."""
    return tabs if shows("purchase") else tuple(t for t in tabs if t[0] != "terms")


def card_values(conn, login: str, tab: str) -> dict:
    """What the head of a client's card draws (_b2b_client_head.html)."""
    from .. import b2b_groups
    cid = b2b_groups.company_of(conn, login)
    return dict(section_values(conn, "clients"), login=login, info=users.get_role(conn, login), card=b2b.info(conn, login), tab=tab,
                company=b2b_groups.company(conn, cid) if cid else None,
                tabs=_open_tabs(CARD_TABS), card_pending=b2b.pending_count(conn, login), kinds=b2b.KINDS, statuses=b2b.STATUSES)


def _waiting_values(conn, login: str, back: str) -> dict:
    """What «Ждут оплаты» (_b2b_waiting.html) draws: of one client (`login`) or of all."""
    from .. import b2b_cash
    return {"waiting": money.waiting(conn, login), "wallets": money.wallets(conn), "wallet0": money.default_wallet(conn), "pay_back": back,
            "pay_one": bool(login), "cash_due": [c for c in b2b_cash.due(conn, login) if login or c["due"] > money.CENT],
            "cash_received": b2b_cash.received(conn, login) if login else [], "cash_wallets": b2b_cash.wallets(conn),
            "xport_waiting": export_view.window(b2b_export.WAITING, "/b2b/waiting/export", [("login", login)] if login else [])}


ORDER_GROUPS = {"active": "Активные", "waiting": "Ждут оплаты", "paid": "Оплаченные"}


def _order_group(pay, row) -> str:
    """«Активные» (in work), «Ждут оплаты» (sold, not paid in full), «Оплаченные» (sold and paid); "" — cancelled, deleted, or sold
    before «Считать с» of the money (its payment is not counted here)."""
    if not row["exists"] or row["stage_kind"] in ("lost", "closed"):
        return ""
    if pay is None:
        return "active" if row["stage_kind"] not in ("won",) else ""
    if pay["state"] == "open":
        return "active"
    if pay["state"] == "sold":
        return "waiting" if pay["due"] > money.CENT else "paid"
    return ""


PAY_BACKS = ("/b2b", "/b2b/settings", "/b2b/c/", "/orders", "/finance")      # where «Оплачено» may come back to (a path of ours)


def _pay_back() -> str:
    back = str(request.form.get("back") or "/b2b")
    return back if back.startswith(PAY_BACKS) and "//" not in back and "\\" not in back else "/b2b"


def _kpi_card(conn, login: str, today: str) -> dict:
    """«Программы (KPI)» of a client's card (b2b_kpi): the bonus balance and its entries, the awards, what the client sees."""
    from .. import b2b_kpi
    return {"balance": b2b_kpi.bonus_balance(conn, login), "entries": b2b_kpi.bonus_entries(conn, login), "awards": b2b_kpi.awards(conn, login, limit=50),
            "cabinet": b2b_kpi.cabinet(conn, login, today), "period_words": b2b_kpi.period_words, "status": b2b_kpi.STATUS}


def _field_error(err) -> None:
    flash(str(err), "field:" + err.field if err.field else "error")


def register(app) -> None:
    def b2b_pending() -> int:
        """The digit at «B2B» of the menu: the requests waiting (the owner and the partner)."""
        try:
            from . import b2b_requests                          # once per request: the menu, the phone's bar, «Главная»
            return b2b_requests(get_conn()) if can("users") else 0
        except Exception:
            return 0
    app.jinja_env.globals.update(b2b_pending=b2b_pending)

    def shop_support() -> dict:
        """The line «При возникновении вопросов: <телефон>» of the client's panel (shop_base.html, «Личный кабинет»): {} when not set."""
        try:
            return b2b.support_phone(get_conn())
        except Exception:
            return {}
    app.jinja_env.globals.update(shop_support=shop_support)

    # ---- the section ----------------------------------------------------------------------------------------------------------------

    def _b2b_list(conn):
        """The clients of «B2B → Клиенты» under the filters of the address, their money and the filters read."""
        from .routes_orders import local_iso
        f = {k: request.args.get(k, "").strip() for k in ("q", "status", "kind", "level", "manager")}
        clients = b2b.list_clients(conn, with_deleted=True, **f)
        from .. import b2b_groups                   # «Компания» of a point (b2b_groups, 2026-12-25): the list groups the points under it
        of = b2b_groups.companies_of(conn)
        named = {c["id"]: c["name"] for c in b2b_groups.companies(conn)}
        for c in clients:
            c["company_id"] = of.get(c["login"])
            c["company"] = named.get(c["company_id"], "")
        cash = money.figures(conn, [c["login"] for c in clients], local_iso()[:7])     # «Долг», «Лимит», «Баланс» (b2b_money)
        # a client deleted from the list («Пользователи → Удалить») stays here only while it owes: the debt is not lost (2026-12-26)
        clients = [dict(c, tag_list=list(c.get("tag_list") or []) + ["удалён, есть долг"]) if c.get("deleted") else c
                   for c in clients if not c.get("deleted") or cash[c["login"]]["debt"] > 0]
        debtors = request.args.get("debt") == "1"
        if debtors:
            clients = [c for c in clients if cash[c["login"]]["debt"] > 0]
        f["debt"] = "1" if debtors else ""
        return clients, cash, f

    @app.route("/b2b/export")
    def b2b_export_file():
        """«Выгрузить» (export_any, the owner 2026-12-10): the clients of the list under its filters."""
        conn = get_conn()
        clients, cash, _ = _b2b_list(conn)
        try:
            return export_view.send(b2b_export.CLIENTS, lambda fields: b2b_export.client_rows(clients, cash, b2b.KINDS, _names(conn)))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect("/b2b")

    @app.route("/b2b/waiting/export")
    def b2b_waiting_export():
        """«Выгрузить» of «Ждут оплаты»: of all the clients, or of one (`login`, its card)."""
        has_right("money") or abort(403)
        conn = get_conn()
        rows = money.waiting(conn, request.args.get("login", "").strip()[:60])
        try:
            return export_view.send(b2b_export.WAITING, lambda fields: b2b_export.waiting_rows(rows))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect("/b2b#waiting")

    @app.route("/b2b")
    def b2b_page():
        conn = get_conn()
        clients, cash, f = _b2b_list(conn)
        from .. import b2b_groups
        return render_template("b2b_clients.html", **_waiting_values(conn, "", "/b2b#waiting"), clients=clients, cash=cash,
                               rows=b2b_groups.grouped(clients, conn), f=f, filtered=any(f.values()), levels=b2b.levels(conn),
                               xport=export_view.window(b2b_export.CLIENTS, "/b2b/export"),
                               staff=b2b.staff(conn), names=_names(conn), kinds=b2b.KINDS, statuses=b2b.STATUSES,
                               **section_values(conn, "clients"))

    @app.route("/b2b/levels", methods=["POST"])
    def b2b_level_add():
        try:
            b2b.add_level(get_conn(), request.form.get("name", ""), now_iso(), author())
            flash("Группа добавлена.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect("/b2b#levels")

    @app.route("/b2b/levels/<int:level_id>/remove", methods=["POST"])
    def b2b_level_remove(level_id):
        try:
            b2b.remove_level(get_conn(), level_id, now_iso(), author())
            flash("Группа убрана из списка; у клиентов, где она стоит, она остаётся.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect("/b2b#levels")

    @app.route("/b2b/requests")
    def b2b_requests_page():
        conn = get_conn()
        status = request.args.get("status", "new")
        status = status if status in b2b.REQUEST_STATUSES or status == "all" else "new"
        return render_template("b2b_requests.html", rows=b2b.requests(conn, "" if status == "all" else status), status=status,
                               names=_names(conn), statuses=b2b.REQUEST_STATUSES, **section_values(conn, "requests"))

    def _back(default: str) -> str:
        nxt = request.form.get("next", "")
        return nxt if nxt.startswith("/b2b") and "//" not in nxt else default

    @app.route("/b2b/requests/<int:request_id>/accept", methods=["POST"])
    def b2b_request_accept(request_id):
        try:
            req = b2b.accept(get_conn(), request_id, now_iso(), author())
            flash("Заявка принята: адрес «%s» добавлен клиенту %s." % (req["text"], req["login"]), "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect(_back("/b2b/requests"))

    @app.route("/b2b/requests/<int:request_id>/reject", methods=["POST"])
    def b2b_request_reject(request_id):
        try:
            req = b2b.reject(get_conn(), request_id, request.form.get("reason", ""), now_iso(), author())
            flash("Заявка отклонена." if req["kind"] == "partner" else "Заявка отклонена: клиент увидит причину.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect(_back("/b2b/requests"))

    @app.route("/b2b/requests/<int:request_id>")
    def b2b_lead_page(request_id):
        """The card of a lead of the site «Стать партнёром»: the formats, the point and its address, the comment, the phone, the date,
        «Создать клиента» / «В работе» / «Отклонить», its journal."""
        conn = get_conn()
        found = b2b.lead(conn, request_id)
        if found is None:
            abort(404)
        journal = [dict(e, text=audit_text(e)) for e in b2b.lead_journal(conn, request_id)]
        return render_template("b2b_lead.html", r=found, journal=journal, names=_names(conn), **section_values(conn, "requests"))

    @app.route("/b2b/requests/<int:request_id>/work", methods=["POST"])
    def b2b_lead_in_work(request_id):
        try:
            b2b.lead_in_work(get_conn(), request_id, now_iso(), author())
            flash("Заявка в работе.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect(_back("/b2b/requests/%d" % request_id))

    @app.route("/b2b/programs")
    def b2b_programs_page():
        """«Программы»: the switch, the levels and the guard (settings), every client with a format ticked — the level, bought this
        month, the progress, the gain of the month (the same figures as the client's cabinet); «Проверить на прошлом месяце» (?check=1):
        the levels the rule gives this month from the month before, nothing written."""
        from .routes_orders import local_iso
        conn = get_conn()
        today = local_iso()[:10]
        check = request.args.get("check") == "1"
        try:                                                  # «не показываются: цена Авито ниже границы» (no unload: no list)
            from flask import current_app
            from .routes_shop import _offers
            hidden = program.below_floor(conn, _offers(current_app, conn).offers.values(), today)
        except Exception:
            current_app.logger.exception("b2b programs: the positions below the floor")
            hidden = None
        hv = program.history_view(conn, today)
        return render_template("b2b_programs.html", s=program.settings(conn, today), edit_v=hv["latest"], versions=hv, today=today,
                               limits={r["code"]: r for r in money.limit_rows(conn, latest=True)}, limits_h=money.limits_history(conn, today),
                               linked={r["levels_id"]: r for r in money.limits_history(conn, today)["rows"] if r.get("levels_id") and r["can_undo"]},
                               rows=program.clients_table(conn, today, check), hidden=hidden,
                               check=check, month=today[:7], prev=program.prev_month(today[:7]), sources=program.SOURCES,
                               **section_values(conn, "programs"))

    @app.route("/b2b/programs", methods=["POST"])
    def b2b_programs_save():
        try:
            from .routes_orders import local_iso
            conn = get_conn()
            before = set(program.codes(program.latest(conn)))
            typed = money.level_limits_typed(request.form, list(before) + ["new"])
            money.check_level_limits(conn, request.form, local_iso()[:10], typed)
            was_id = int(program.latest(conn)["id"])
            changed = program.save_settings(conn, request.form, now_iso(), author(), today=local_iso()[:10])
            new_id = int(program.latest(conn)["id"])
            changed = money.save_level_limits(conn, typed, set(program.codes(program.latest(conn))) - before, now_iso(), author(),
                                              form=request.form, today=local_iso()[:10], levels_id=new_id if new_id != was_id else None) or changed
            flash("Настройки программ сохранены. Уровни — новая версия с указанной даты, прежние остались в истории." if changed
                  else "Ничего не изменилось.", "ok")
        except (program.ProgramError, money.MoneyError) as err:
            _field_error(err)
        return redirect("/b2b/programs")

    @app.route("/b2b/programs/version/<int:version_id>/undo", methods=["POST"])
    def b2b_program_version_undo(version_id):
        """«Отменить» the last version of the levels (not in force yet or in force from today): the version before it acts again."""
        from .routes_orders import local_iso
        try:
            program.undo_version(get_conn(), version_id, now_iso(), author(), today=local_iso()[:10])
            both = money.undo_with_levels(get_conn(), version_id, now_iso(), author(), local_iso()[:10])
            flash("Версия уровней отменена%s: снова действуют прежние настройки." % (" вместе с лимитами долга, сохранёнными с ней" if both else ""), "ok")
        except program.ProgramError as err:
            flash(str(err), "error")
        return redirect("/b2b/programs#levels-history")

    # ---- «Настройки»: the client's panel (the owner 2026-12-08) ----------------------------------------------------------------------

    @app.route("/b2b/settings")
    def b2b_settings_page():
        from .. import shop_stock
        sr = shop_stock.rules(get_conn())
        from .. import brand_info, client_prices
        return render_template("b2b_settings.html", support=b2b.support_phone(get_conn()), stock=sr, stock_scale=shop_stock.scale(sr),
                               rec_pct=client_prices.rec_pct(get_conn()), made_rules=brand_info.rules(get_conn()), credit=money.settings(get_conn()),
                               tiers=program.settings(get_conn())["tiers"], program=program.settings(get_conn()), limit_rows=money.limit_rows(get_conn(), latest=True),
                               limits_h=money.limits_history(get_conn(), _today()), today=_today(),
                               **_waiting_values(get_conn(), "", "/b2b/settings#waiting"),
                               **section_values(get_conn(), "settings"))

    @app.route("/b2b/settings/made", methods=["POST"])
    def b2b_made_save():
        """«Страна производства» (the owner 2026-12-09, brand_info): the owner's word for a brand or a model, shown in «Подробнее» of the
        client's panel; never the Avito feed. The owner changes, the partner looks; the journal keeps each word."""
        from .. import brand_info
        try:
            if request.form.get("drop", "") != "":
                brand_info.drop_rule(get_conn(), request.form.get("drop"), now_iso(), author())
                flash("Правило убрано.", "ok")
            else:
                brand_info.add_rule(get_conn(), request.form, now_iso(), author())
                flash("Сохранено: «Подробнее» в панели клиента покажет страну производства.", "ok")
        except brand_info.MadeError as err:
            flash(str(err), "error")
        return redirect("/b2b/settings#made")

    @app.route("/b2b/settings/rec", methods=["POST"])
    def b2b_rec_save():
        """«Рекомендованная цена клиенту = наша цена клиенту + N %» (the owner 2026-12-08, client_prices): the owner changes, the partner
        looks; the journal keeps was → now. Our prices to the client and the feed never change by it."""
        from .. import client_prices
        try:
            changed = client_prices.save_rec_pct(get_conn(), request.form.get("rec_pct", ""), now_iso(), author())
            flash("Сохранено: рекомендованная цена в каталоге клиента пересчитана." if changed else "Изменений нет.", "ok" if changed else "info")
        except client_prices.PriceError as err:
            flash(str(err), "error")
        return redirect("/b2b/settings#rec")

    @app.route("/b2b/settings/stock", methods=["POST"])
    def b2b_stock_save():
        """«Остатки в каталоге клиента» (the owner 2026-12-08): from how many a position is shown, the bounds of the words, «мало» of a
        buyer's link. The owner changes, the partner looks (the section's EDIT)."""
        from .. import shop_stock
        try:
            changed = shop_stock.save(get_conn(), request.form, now_iso(), author())
            flash("Сохранено: каталог клиента показывает остатки по новым правилам." if changed else "Изменений нет.", "ok" if changed else "info")
        except shop_stock.RulesError as err:
            flash(str(err), "error")
        return redirect("/b2b/settings#stock")

    @app.route("/b2b/settings", methods=["POST"])
    def b2b_settings_save():
        try:
            phone = b2b.set_support_phone(get_conn(), request.form.get("support_phone", ""), now_iso(), author())
            flash("Телефон сохранён: клиенты видят его в «Личном кабинете» и внизу страниц." if phone else
                  "Телефон убран: строка «При возникновении вопросов» клиентам не показывается.", "ok")
        except b2b.ClientError as err:
            _field_error(err)
        return redirect("/b2b/settings")

    # ---- a new client ---------------------------------------------------------------------------------------------------------------

    def new_page(conn, form, error_field="", made=None, status=200):
        ps, cs = program.settings(conn), money.settings(conn)
        from .. import b2b_groups
        company = b2b_groups.company(conn, form.get("company") or request.args.get("company", ""))
        return render_template("b2b_client_new.html", form=form, error_field=error_field, staff=b2b.staff(conn), levels=b2b.levels(conn),
                               company=company if company and not company["removed_at"] else None,
                               kinds=b2b.KINDS, made=made, today=date.today().isoformat(), tiers=ps["tiers"], first=program.tier_info(ps, ps["first"]),
                               program_on=ps["on"], credit=cs, limit_rows=money.limit_rows(conn, cs), method_list=methods.METHODS, **section_values(conn, "clients")), status

    @app.route("/b2b/new")
    def b2b_client_new_page():
        conn = get_conn()
        lead = request.args.get("lead", "")
        if lead:                                    # «Создать клиента» of a lead of the site: the form comes filled
            try:
                return new_page(conn, b2b.lead_form(conn, lead))
            except b2b.ClientError as err:
                flash(str(err), "error")
                return redirect("/b2b/requests")
        return new_page(conn, {})

    @app.route("/b2b/new", methods=["POST"])
    def b2b_client_create():
        from .routes_orders import local_iso
        conn = get_conn()
        try:                                        # «Уровень B2B», «Лимит долга»: checked before anything is written
            tier, pin = program.clean_start(request.form, conn)
            limit = money.clean_limit(request.form.get("limit", ""))
            made = b2b.create(conn, request.form, now_iso(), author())
        except (b2b.ClientError, program.ProgramError, money.MoneyError) as err:
            _field_error(err)
            return new_page(conn, request.form, err.field, status=400)
        today = local_iso()[:10]
        try:                                        # the client is made: a step refused here is said, the client stays
            if any(request.form.get(k) == "1" for k, _n, _h in methods.METHODS):        # «Как работает клиент»
                methods.save(conn, made["login"], {k: request.form.get(k, "") for k, _n, _h in methods.METHODS}, today, now_iso(), author())
            program.start_level(conn, made["login"], tier, pin, today[:7], now_iso(), author())
            if limit is not None:
                money.set_limit(conn, made["login"], str(limit), now_iso(), author())
        except Exception:
            conn.rollback()
            current_app.logger.exception("b2b new client: the level, the formats or the limit")
            flash("Клиент %s создан, но формат, уровень или лимит не сохранились — проверьте их в карточке." % made["login"], "error")
            return redirect("/b2b/c/" + made["login"])
        if request.form.get("company"):             # «+ Новая точка» of a company (b2b_groups): the new client is its point
            from .. import b2b_groups
            try:
                b2b_groups.join(conn, made["login"], request.form.get("company"), now_iso(), author())
            except b2b_groups.GroupError as err:
                flash("Клиент %s создан, но в компанию не добавлен: %s" % (made["login"], err), "error")
        lead = request.form.get("lead", "")
        if lead:                                    # the client of a lead: the lead is «Принята», its person a contact
            try:
                b2b.lead_client_made(conn, lead, made["login"], now_iso(), author())
            except b2b.ClientError as err:
                flash("Клиент создан, но заявка не отмечена: %s" % err, "error")
        if made["password"]:                       # made here: shown once on this answer, never kept nor put into the session
            body, code = new_page(conn, {}, made=made)
            response = make_response(body, code)
            response.headers["Cache-Control"] = "no-store"          # the password never stays in a cache nor comes back with «Назад»
            return response
        flash("Клиент %s создан." % made["login"], "ok")
        return redirect("/b2b/c/" + made["login"])

    # ---- the card: «Основное» -------------------------------------------------------------------------------------------------------

    def main_page(conn, login, status=200, form=None, error_field="", contact_form=None):
        card = b2b.info(conn, login)
        people = b2b.contacts(conn, login)
        editing = next((c for c in people if str(c["id"]) == request.args.get("contact", "")), None) if can_post("b2b_contact_save") else None
        from .routes_orders import local_iso
        today = local_iso()[:10]
        from .. import b2b_cash
        state = methods.state(conn, login, today)
        return render_template("b2b_client.html", methods=state, method_list=methods.METHODS, orders_switch=methods.ORDERS,
                               may_order=methods.may_order(conn, login),
                               partner_cash=b2b_cash.owed_of(conn, login) if state["point_id"] else None,
                               prices=methods.prices(conn, login, today), form=form or card,
                               limit=money.limit_of(conn, login, today[:7]), credit=money.settings(conn), tiers=program.settings(conn)["tiers"], error_field=error_field, staff=b2b.staff(conn), names=_names(conn),
                               levels=b2b.levels(conn, with_removed=True), people=people, editing=editing,
                               contact_form=contact_form or editing or {}, roles=b2b.CONTACT_ROLES, status_hints=b2b.STATUS_HINTS,
                               debt=money.figures(conn, [login], today[:7]).get(login, {}).get("debt", 0),
                               open_work=users_admin.open_work(conn, login),
                               **card_values(conn, login, "main")), status

    @app.route("/b2b/c/<login>")
    def b2b_client_page(login):
        conn = get_conn()
        return main_page(conn, client_or_404(conn, login))

    @app.route("/b2b/c/<login>", methods=["POST"])
    def b2b_client_save(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            changed = b2b.save_info(conn, login, request.form, now_iso(), author())
        except b2b.ClientError as err:
            _field_error(err)
            return main_page(conn, login, 400, request.form, err.field)
        flash("Карточка клиента сохранена." if changed else "Изменений нет.", "ok")
        return redirect("/b2b/c/" + login)

    @app.route("/b2b/c/<login>/status", methods=["POST"])
    def b2b_client_status(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            to = request.form.get("status", "")
            if b2b.set_status(conn, login, to, now_iso(), author()):
                flash("Статус: %s — %s." % (b2b.STATUSES[to], b2b.STATUS_HINTS[to]), "ok")
        except (b2b.ClientError, users.UserError) as err:
            flash(str(err), "error")
        return redirect("/b2b/c/" + login)

    @app.route("/b2b/c/<login>/contacts", methods=["POST"])
    def b2b_contact_save(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        cid = request.form.get("id", "").strip()
        try:
            b2b.save_contact(conn, login, cid, request.form, now_iso(), author())
        except b2b.ClientError as err:
            _field_error(err)
            return main_page(conn, login, 400, error_field=err.field, contact_form=request.form)
        flash("Контакт сохранён." if cid else "Контакт добавлен.", "ok")
        return redirect("/b2b/c/%s#contacts" % login)

    @app.route("/b2b/c/<login>/contacts/<int:contact_id>/remove", methods=["POST"])
    def b2b_contact_remove(login, contact_id):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            b2b.remove_contact(conn, login, contact_id, now_iso(), author())
            flash("Контакт удалён.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect("/b2b/c/%s#contacts" % login)

    # ---- the card: «Адреса» ---------------------------------------------------------------------------------------------------------

    def addresses_page(conn, login, status=200, form=None, error_field="", editing=None):
        history = [dict(e, text=audit_text(e)) for e in b2b.journal(conn, login, b2b.ADDRESS_ACTIONS, 30)]
        return render_template("b2b_client_addresses.html", addresses=b2b.addresses(conn, login), removed=b2b.addresses(conn, login, True),
                               reqs=b2b.requests(conn, login=login, limit=50), history=history, names=_names(conn), form=form or {},
                               error_field=error_field, editing=editing, limits=b2b.ADDRESS_LIMITS, **card_values(conn, login, "addresses")), status

    @app.route("/b2b/c/<login>/addresses")
    def b2b_client_addresses(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        editing = b2b.address(conn, login, request.args.get("edit")) if request.args.get("edit") and can_post("b2b_address_save") else None
        return addresses_page(conn, login, form=editing, editing=editing)

    @app.route("/b2b/c/<login>/addresses", methods=["POST"])
    def b2b_address_save(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        aid = request.form.get("id", "").strip()
        try:
            b2b.save_address(conn, login, aid, request.form, now_iso(), author())
        except b2b.ClientError as err:
            _field_error(err)
            return addresses_page(conn, login, 400, request.form, err.field, b2b.address(conn, login, aid) if aid else None)
        flash("Адрес сохранён." if aid else "Адрес добавлен.", "ok")
        return redirect("/b2b/c/%s/addresses" % login)

    @app.route("/b2b/c/<login>/addresses/<int:address_id>/remove", methods=["POST"])
    def b2b_address_remove(login, address_id):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            b2b.remove_address(conn, login, address_id, now_iso(), author())
            flash("Адрес удалён: клиенту больше не предлагается, прошлые заказы не меняются.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect("/b2b/c/%s/addresses" % login)

    @app.route("/b2b/c/<login>/addresses/<int:address_id>/default", methods=["POST"])
    def b2b_address_default(login, address_id):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            b2b.set_default(conn, login, address_id, now_iso(), author())
            flash("Адрес по умолчанию выбран.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect("/b2b/c/%s/addresses" % login)

    # ---- the card: «Заказы», «Журнал» -----------------------------------------------------------------------------------------------

    @app.route("/b2b/c/<login>/orders")
    def b2b_client_orders(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        since, until = (request.args.get(k, "").strip()[:10] for k in ("from", "to"))
        try:
            since and date.fromisoformat(since)
            until and date.fromisoformat(until)
        except ValueError:
            since = until = ""
        rows = b2b.orders_of(conn, login, since, until)
        group = request.args.get("g", "")
        group = group if group in ORDER_GROUPS else ""
        pays = {i: o for o in money.orders(conn, login, all_days=True) for i in o["ids"]}
        for o in rows:
            o["pay"] = pays.get(o["id"])
            o["group"] = _order_group(o["pay"], o)
        counts = {g: sum(1 for o in rows if o["group"] == g) for g in ORDER_GROUPS}
        shown = [o for o in rows if o["group"] == group] if group else rows
        return render_template("b2b_client_orders.html", orders_list=shown, summary=b2b.orders_summary(rows), since=since, until=until,
                               group=group, groups=ORDER_GROUPS, group_counts=counts,
                               **_waiting_values(conn, login, "/b2b/c/%s/orders#waiting" % login), **card_values(conn, login, "orders"))

    # ---- the card: «Программа» ----------------------------------------------------------------------------------------------------

    @app.route("/b2b/c/<login>/program")
    def b2b_client_program(login):
        from .routes_orders import local_iso
        conn = get_conn()
        login = client_or_404(conn, login)
        today = local_iso()[:10]
        month = request.args.get("m", "")
        month = month if program.month_valid(month) and month <= today[:7] else today[:7]
        s = program.settings(conn)
        return render_template("b2b_client_program.html", s=s, models=program.models(conn, login), model_list=methods.METHODS,
                               ref=referral.totals(conn, login), ref_s=referral.settings(conn), ref_paid=referral.payouts(conn, login),
                               ref_list=referral.listing(conn, login=login, limit=50), today=today, names=_names(conn),
                               progress=program.progress(conn, login, today, s), month_view=program.month_orders(conn, login, month),
                               history=program.history(conn, login), sources=program.SOURCES,
                               prev=program.prev_month(month), next=program.next_month(month) if month < today[:7] else "",
                               kpi=_kpi_card(conn, login, today), **card_values(conn, login, "program"))

    @app.route("/b2b/c/<login>/program/models", methods=["POST"])
    def b2b_program_models_save(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        changed = program.set_models(conn, login, request.form, now_iso(), author())
        flash("Форматы работы сохранены." if changed else "Ничего не изменилось.", "ok")
        return redirect("/b2b/c/%s/program" % login)

    @app.route("/b2b/c/<login>/program/tier", methods=["POST"])
    def b2b_program_tier_save(login):
        from .routes_orders import local_iso
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            program.set_tier(conn, login, request.form.get("tier", ""), request.form.get("reason", ""), local_iso()[:7], now_iso(), author())
            flash("Уровень этого месяца изменён; причина — в журнале.", "ok")
        except program.ProgramError as err:
            _field_error(err)
        return redirect("/b2b/c/%s/program" % login)

    @app.route("/b2b/c/<login>/program/pin", methods=["POST"])
    def b2b_program_pin_save(login):
        """«Закрепить уровень» / «Снять закрепление» (b2b_program.set_pin): the administrator only (the rights of «B2B»)."""
        from .routes_orders import local_iso
        conn = get_conn()
        login = client_or_404(conn, login)
        code = request.form.get("pin", "") if request.form.get("action") != "unpin" else ""
        try:
            changed = program.set_pin(conn, login, code, request.form.get("pin_reason", ""), local_iso()[:7], now_iso(), author())
            flash(("Уровень закреплён: пересчёт 1-го числа его не меняет." if code else
                   "Закрепление снято: со следующего месяца уровень снова считается сам.") if changed else "Ничего не изменилось.", "ok")
        except program.ProgramError as err:
            _field_error(err)
        return redirect("/b2b/c/%s/program" % login)

    # ---- «Оплаты» of a client and «Аналитика» (b2b_money, the owner 2026-12-08) --------------------------------------------------

    @app.route("/b2b/c/<login>/money")
    def b2b_client_money(login):
        """The client's balance, debt, limit; its orders with the payment of each; the payments and the advances (the journal)."""
        has_right("money") or abort(403)
        from .routes_orders import local_iso
        conn = get_conn()
        login = client_or_404(conn, login)
        rows = money.orders(conn, login)
        from .. import b2b_cash as _cash
        return render_template("b2b_client_money.html", rows=rows, sm=money.summary(conn, login, local_iso()[:7], rows=rows),
                               entries=money.entries(conn, login), s=money.settings(conn), tiers=program.settings(conn)["tiers"],
                               manual_h=money.manual_history(conn, login),
                               wallets=money.wallets(conn), wallet0=money.default_wallet(conn), dds_from=money.dds_from(conn),
                               today=local_iso()[:10], names=_names(conn), waiting=money.waiting(conn, login), pay_back="/b2b/c/%s/money#waiting" % login, pay_one=True,
                               cash_due=_cash.due(conn, login), cash_received=_cash.received(conn, login), cash_wallets=_cash.wallets(conn),
                               **card_values(conn, login, "money"))

    def _today() -> str:
        from .routes_orders import local_iso
        return local_iso()[:10]

    def _money_action(login, work, done: str, back: str = ""):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            said = work(conn, login)
            flash(said if isinstance(said, str) else done, "ok")
        except form_once.Repeated as err:
            once_answer(err)
        except money.MoneyError as err:
            _field_error(err)
        return redirect(back % login if back else "/b2b/c/%s/money" % login)

    @app.route("/b2b/c/<login>/money/deposit", methods=["POST"])
    def b2b_money_deposit(login):
        def work(conn, who):
            got = money.deposit(conn, who, request.form, now_iso(), author(), _today())
            return "Аванс зачислен." + (" С баланса оплачены заказы: %s." % ", ".join("№%d" % i for i in got["paid"]) if got["paid"] else "")
        return _money_action(login, work, "")

    @app.route("/b2b/c/<login>/money/withdraw", methods=["POST"])
    def b2b_money_withdraw(login):
        return _money_action(login, lambda conn, who: money.withdraw(conn, who, request.form, now_iso(), author(), _today()), "Списано с баланса.")

    @app.route("/b2b/c/<login>/money/pay/<int:order_id>", methods=["POST"])
    def b2b_money_pay(login, order_id):
        return _money_action(login, lambda conn, who: money.pay(conn, who, order_id, request.form, now_iso(), author(), _today()),
                             "Оплата заказа №%d записана." % order_id)

    @app.route("/b2b/c/<login>/money/refund/<int:order_id>", methods=["POST"])
    def b2b_money_refund(login, order_id):
        return _money_action(login, lambda conn, who: "Переплата %s ₽ по заказу №%d возвращена на баланс." % (
            money.refund(conn, who, order_id, now_iso(), author(), _today()), order_id), "")

    @app.route("/b2b/c/<login>/money/settle", methods=["POST"])
    def b2b_money_settle(login):
        def work(conn, who):
            got = money.settle(conn, who, now_iso(), author(), today=_today())
            return ("С баланса оплачены заказы: %s." % ", ".join("№%d" % i for i in got)) if got else \
                "Оплачивать с баланса нечего: нет денег на балансе или неоплаченных выполненных заказов."
        return _money_action(login, work, "")

    @app.route("/b2b/c/<login>/money/undo/<int:entry_id>", methods=["POST"])
    def b2b_money_undo(login, entry_id):
        return _money_action(login, lambda conn, who: money.undo(conn, who, entry_id, request.form.get("reason", ""), now_iso(), author()),
                             "Запись отменена.")

    @app.route("/b2b/c/<login>/money/limit", methods=["POST"])
    def b2b_money_limit(login):
        def work(conn, who):
            changed = money.set_limit(conn, who, request.form.get("limit", ""), now_iso(), author())
            return "Лимит сохранён." if changed else "Ничего не изменилось."
        return _money_action(login, work, "", "/b2b/c/%s#limit" if request.form.get("back") == "main" else "")

    @app.route("/b2b/analytics")
    def b2b_analytics_page():
        """«B2B → Аналитика»: ordered (orders, pieces, ₽), paid, the debt, the average order — by month and by client."""
        has_right("money") or abort(403)
        from .routes_orders import local_iso
        conn = get_conn()
        today = local_iso()[:10]
        since, until = request.args.get("from", ""), request.args.get("to", "")
        ok = lambda d: len(d) == 10 and d[4] == "-" and d[7] == "-" and d.replace("-", "").isdigit()     # noqa: E731
        until = until if ok(until) else today
        since = since if ok(since) else until[:4] + "-01-01"
        if since > until:
            since, until = until, since
        return render_template("b2b_analytics.html", a=money.analytics(conn, since, until), **section_values(conn, "analytics"))

    @app.route("/b2b/credit", methods=["POST"])
    def b2b_credit_save():
        """«B2B → Настройки → Лимит долга» (b2b_money.save_settings): the administrator."""
        try:
            changed = money.save_settings(get_conn(), request.form, now_iso(), author(), today=_today())
            flash("Лимит долга сохранён. Новые суммы — версия с указанной даты, прежние остались в истории." if changed
                  else "Ничего не изменилось.", "ok")
        except money.MoneyError as err:
            _field_error(err)
        return redirect("/b2b/settings#credit")

    @app.route("/b2b/credit/version/<int:version_id>/undo", methods=["POST"])
    def b2b_credit_limits_undo(version_id):
        """«Отменить» the last version of the limits of the levels (not in force yet or from today): the one before acts again."""
        try:
            money.undo_limits(get_conn(), version_id, now_iso(), author(), today=_today())
            flash("Версия лимитов отменена: снова действуют прежние суммы.", "ok")
        except money.MoneyError as err:
            flash(str(err), "error")
        return redirect("/b2b/settings#credit-history")
    # ---- «Передаёт»: the handoffs of the partners and their bonuses (b2b_referral, the owner 2026-12-08) -----------------------------

    @app.route("/b2b/referrals")
    def b2b_referrals_page():
        conn = get_conn()
        status = request.args.get("status", "new")
        status = status if status in referral.STATUSES or status == "all" else "new"
        return render_template("b2b_referrals.html", rows=referral.listing(conn, "" if status == "all" else status), status=status,
                               statuses=referral.STATUSES, partners=referral.partners(conn), rs=referral.settings(conn), names=_names(conn),
                               **section_values(conn, "referrals"))

    def _ref_action(work, back: str, done: str):
        try:
            said = work(get_conn())
            flash(said if isinstance(said, str) else done, "ok")
        except form_once.Repeated as err:
            once_answer(err)
        except referral.ReferralError as err:
            _field_error(err)
        return redirect(back)

    @app.route("/b2b/referrals/settings", methods=["POST"])
    def b2b_referral_settings_save():
        return _ref_action(lambda conn: "Бонусы передачи сохранены." if referral.save_settings(conn, request.form, now_iso(), author())
                           else "Ничего не изменилось.", "/b2b/referrals#rates", "")

    @app.route("/b2b/referrals/<int:rid>/order", methods=["POST"])
    def b2b_referral_order(rid):
        def work(conn):
            card_id = referral.make_order(conn, rid, author(), now_iso())
            return "Создан заказ №%d." % card_id
        return _ref_action(work, "/b2b/referrals", "")

    @app.route("/b2b/referrals/<int:rid>/bind", methods=["POST"])
    def b2b_referral_bind(rid):
        return _ref_action(lambda conn: referral.bind_order(conn, rid, request.form.get("order", ""), author(), now_iso()),
                           "/b2b/referrals", "Заказ привязан к передаче.")

    @app.route("/b2b/referrals/<int:rid>/nothing", methods=["POST"])
    def b2b_referral_nothing(rid):
        return _ref_action(lambda conn: referral.nothing(conn, rid, author(), now_iso()), "/b2b/referrals", "Передача закрыта: нечего предложить.")

    @app.route("/b2b/c/<login>/referral/level", methods=["POST"])
    def b2b_referral_level_save(login):
        login = client_or_404(get_conn(), login)
        return _ref_action(lambda conn: referral.set_level(conn, login, request.form.get("month", ""), request.form.get("tier", ""),
                                                           request.form.get("reason", ""), now_iso(), author()),
                           "/b2b/c/%s/program#referral" % login, "Уровень передачи за месяц сохранён.")

    @app.route("/b2b/c/<login>/referral/pay", methods=["POST"])
    def b2b_referral_pay(login):
        from .routes_orders import local_iso
        login = client_or_404(get_conn(), login)
        return _ref_action(lambda conn: "Выплата %s ₽ записана." % referral.pay(conn, login, request.form, now_iso(), author(), local_iso()[:10]),
                           "/b2b/c/%s/program#referral" % login, "")

    @app.route("/b2b/c/<login>/referral/undo/<int:paid_id>", methods=["POST"])
    def b2b_referral_undo(login, paid_id):
        login = client_or_404(get_conn(), login)
        return _ref_action(lambda conn: referral.undo_pay(conn, login, paid_id, request.form.get("reason", ""), now_iso(), author()),
                           "/b2b/c/%s/program#referral" % login, "Выплата отменена.")

    # ---- «Как работает клиент» and «Ждут оплаты» (the owner 2026-12-10) ------------------------------------------------------------

    @app.route("/b2b/c/<login>/methods", methods=["POST"])
    def b2b_methods_save(login):
        """The three switches of the card (b2b_methods.save): the administrator; «Пункт B2B-партнёра» makes the client's point once."""
        from .routes_orders import local_iso
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            got = methods.save(conn, login, request.form, local_iso()[:10], now_iso(), author())
        except methods.MethodError as err:
            _field_error(err)
            return redirect("/b2b/c/%s#methods" % login)
        if got["made"]:
            flash("Сохранено. Для «Пункта B2B-партнёра» создана точка: выберите её в заказах, которые везём этому клиенту.", "ok")
        else:
            flash("Сохранено." if got["changed"] else "Ничего не изменилось.", "ok")
        return redirect("/b2b/c/%s#methods" % login)

    @app.route("/b2b/c/<login>/addresses/<int:address_id>/confirm", methods=["POST"])
    def b2b_address_confirm(login, address_id):
        conn = get_conn()
        login = client_or_404(conn, login)
        on = request.form.get("on") == "1"
        try:
            if b2b.set_confirmed(conn, login, address_id, on, now_iso(), author()):
                flash("Адрес подтверждён: клиент может выбрать его при заказе." if on else
                      "Подтверждение снято: клиенту этот адрес больше не предлагается.", "ok")
        except b2b.ClientError as err:
            flash(str(err), "error")
        return redirect("/b2b/c/%s/addresses" % login)

    @app.route("/b2b/paid", methods=["POST"])
    def b2b_paid_mark():
        """«Оплачено» of a row or «Отметить выбранные оплаченными» of «Ждут оплаты» (b2b_money.mark_paid → pay): one logic for every
        place the table is drawn (the list, the card, «Настройки», «Заказы», «Финансы»)."""
        from .routes_orders import local_iso
        back = str(request.form.get("back") or "/b2b")
        if not back.startswith(PAY_BACKS) or "//" in back or "\\" in back:
            back = "/b2b"
        one = str(request.form.get("one") or "").strip()
        picked = [one] if one else request.form.getlist("pick")
        ids = [int(v) for v in picked if v.isascii() and v.isdigit() and len(v) <= 12]
        if not ids:
            flash("Отметьте заказы, которые клиент оплатил.", "error")
            return redirect(back)
        amounts = {i: request.form.get("amount_%d" % i, "") for i in ids}
        got = money.mark_paid(get_conn(), ids, amounts, request.form.get("wallet", ""), now_iso(), author(), local_iso()[:10],
                              once=request.form.get(form_once.FIELD, ""))
        if got["repeated"]:
            flash(form_once.SAID, "ok")
        if got["paid"]:
            flash("Оплата записана: %s." % ", ".join("№%d — %s ₽" % (i, ("%.2f" % a).replace(".00", "")) for i, a in got["paid"]), "ok")
        for i, text in got["failed"]:
            flash("Заказ №%d: %s" % (i, text), "error")
        return redirect(back)

    @app.route("/b2b/cash/received", methods=["POST"])
    def b2b_cash_received():
        """«Получено» of «Наличные за выдачу» (b2b_cash.receive): the administrator."""
        from .. import b2b_cash
        from .routes_orders import local_iso
        conn = get_conn()
        login = client_or_404(conn, request.form.get("login", ""))
        back = _pay_back()
        try:
            got = b2b_cash.receive(conn, login, request.form.get("amount", ""), request.form.get("wallet", ""), local_iso()[:10],
                                   request.form.get("comment", ""), now_iso(), author(), once=form_once.of(request.form))
            flash("Получено %s ₽ наличными: в ДДС — перевод из «Наличных у точек»." % ("%.2f" % got["amount"]).replace(".00", ""), "ok")
        except form_once.Repeated as err:
            once_answer(err)
        except b2b_cash.CashError as err:
            flash(str(err), "error")
        return redirect(back)

    @app.route("/b2b/cash/undo/<int:cash_id>", methods=["POST"])
    def b2b_cash_undo(cash_id):
        from .. import b2b_cash
        conn = get_conn()
        login = client_or_404(conn, request.form.get("login", ""))
        try:
            b2b_cash.undo(conn, login, cash_id, now_iso(), author())
            flash("«Получено» отменено, перевод в ДДС удалён.", "ok")
        except b2b_cash.CashError as err:
            flash(str(err), "error")
        return redirect(_pay_back())

    @app.route("/b2b/c/<login>/journal")
    def b2b_client_journal(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        journal = [dict(e, text=audit_text(e)) for e in b2b.journal(conn, login)]
        return render_template("b2b_client_journal.html", journal=journal, names=_names(conn), **card_values(conn, login, "journal"))
