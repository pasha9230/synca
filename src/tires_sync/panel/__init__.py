from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.routing import IntegerConverter
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from ..secretbox import load_box
from .common import can, can_post, check_access, check_csrf, close_conn, csrf_token, current_user, get_conn, has_right, seen_sums, sees, shows, is_agent_path, once_field, view_only, VIEW_ONLY_NOTE

REQUIRED = ("SECRET_KEY", "PASSWORD_HASH", "DB_PATH", "UNLOAD_PATH", "REFERENCE_PATH")


# The journal of actions (audit) is written by both clocks: the panel's own actions in UTC (now_iso), the orders, the chats, the points,
# the identifier commands and the cycle's Avito pushes in Moscow time (local_iso, moscow_iso, moscow_now). The actions written in Moscow
# time, found by reading every write (tests/test_audit_clock.py keeps the list whole: a new action must be put on one side). «Вернуть
# поставщику» / «Отменить» of /oth write in Moscow time as the rest of the order (review 2026-11-08: «callback_done», «callback_cancel»,
# «chat_handover_taken», «oth_back_on_sale» were UTC from there; «oth_return» / «oth_return_undo» before that day are UTC, shown 3 hours
# early). Some are told by their author: «ids_bound» and «account_live» (audit_dt); a sale («sale_added», «sale_reversed») from an order is
# Moscow, typed by hand UTC: both are shown as UTC.
MOSCOW_AUDIT = frozenset({
    "delivery_assign", "delivery_remove", "delivery_seen", "delivery_money", "delivery_collect", "delivery_drop", "delivery_expense", "delivery_partial", "b2b_cash_driver",   # «Доставки» и панель водителя (delivery, 2026-12-17): local_iso
    "supplier_mail_template", "supplier_mail_sent", "supplier_returns_schedule", "supplier_returns_draft",                  # «Письма поставщику» (supplier_mail, 2026-12-08): local_iso
    "bot_callback", "bot_order", "bot_reply", "bot_settings", "tg_route", "bot_setup", "bot_ask_sent", "bot_cancel_ask", "bot_partner_lead", "bot_consent", "bot_forget", "bot_cars", "bot_lost", "bot_redelivered",   # the bot-seller (bot.py, routes_bot): local_iso
    "point_cash", "point_cash_confirm", "point_cash_cancel",                               # «Сняли с кассы» (point_cash): local_iso
    "site_callback", "site_callback_status", "site_lead", "b2b_lead_new", "site_key", "site_key_revoke", "site_settings", "site_webhook_secret", "site_order", "site_order_test", "site_order_cancel", "site_hook_failed", "site_order_patch", "site_client", "site_offer_unavailable",   # the site of the shop (site_api, routes_site): local_iso
    "custom_field", "custom_field_order", "task_type",                # «Поля и задачи» (routes_fields, 2026-12-02): local_iso
    "panel_news_sent", "panel_news_saved", "panel_news_stopped", "panel_news_resumed", "panel_news_extended", "panel_news_deleted",   # «Новости для панелей»: local_iso
    "points_late_counted", "points_late_undone",                      # «Учесть в следующем периоде» (finance_split.count_points_late): local_iso
    "ads_bid_set", "ads_bid_threshold", "calc_terms_moved", "sales_terms_recount", "sales_terms_recount_undo",
    "finance_import_link", "finance_import_link_undo",              # «Повтор импорта» (import_link.choose): local_iso      # «Изменить цену просмотра» (ads_bid_set): local_iso
    "calc_terms_general_ezh", "calc_terms_general_ezh_undo",          # «ЕЖ для всех товаров» (calc_terms.add_general_ezh): local_iso      # «Изменить цену просмотра» (ads_bid_set): local_iso
    "alerts_clear_all", "alerts_resolve_done", "tiktak_add", "tiktak_update", "tiktak_switch", "tiktak_delete", "tiktak_mail_hours", "autosend_add", "autosend_cancel", "autosend_update", "avito_price_push", "avito_stock_push", "avito_stock_restore", "avito_stock_check", "avito_stock_job", "avito_webhook_subscribe",
    "avito_webhook_unsubscribe", "callback", "callback_cancel", "callback_done", "callback_extend", "chat_assign", "chat_assign_default",
    "chat_delete", "chat_handover", "chat_handover_cancel", "chat_handover_nothing", "chat_handover_order", "chat_handover_taken", "chat_restore", "client_own_name", "client_pickup", "client_share_created", "clients_linked", "critical", "id_scheme",
    "ids_rebound", "inbox_dismiss", "inquiry", "inquiry_failed", "inquiry_merged", "mirror_adopt", "mirror_reissue", "mirror_reissue_own", "mirror_unreissue_own",
    "order_chain_link", "order_chain_unlink", "order_chat_link", "order_chat_unlink", "order_delete", "order_item_mim", "order_item_purchase", "order_item_sale_mark", "order_merge", "order_mim_extra", "order_rate", "order_source_point", "point_adjust", "point_adjust_cancel", "point_close", "point_close_cancel", "point_paid", "point_paid_cancel", "point_paid_request", "point_paid_request_closed", "point_rate",
    "order_no_arrival", "order_no_arrival_undone", "order_delete_arrived", "order_done_empty", "return_unagreed", "oth_storage_unreturn", "point_item_fix", "point_item_fix_undone",
    "order_restore", "order_unmerge", "oth_return", "oth_return_undo", "orders_bulk_delete", "orders_bulk_move", "orders_bulk_undo", "orders_cleanup_new", "orders_empty_delete", "orders_fill_responsible", "orders_km_mark", "orders_km_answer", "orders_km_auto", "orders_km_file", "orders_km_schedule", "orders_km_columns", "orders_km_brands", "orders_km_sent", "orders_km_unsent", "orders_km_unmark", "orders_km_file_delete",
    "oth_act_file_added", "oth_act_file_deleted", "oth_act_file_replaced", "oth_act_signed", "oth_buyer_found", "oth_mim_check", "oth_mim_storage", "oth_mim_storage_list", "oth_not_taken", "oth_back_on_sale", "oth_sold_early", "oth_issued_early", "oth_return_cancelled", "oth_marks_back", "oth_client_swap", "oth_detach", "oth_item_to_return", "oth_manual_no_id", "oth_manual_no_price",
    "reserve_words", "oth_new_client", "oth_numbers", "oth_reattach", "oth_return_agreed", "oth_return_amount", "oth_return_unagreed", "oth_split", "oth_storage_back", "order_partial_issue", "order_partial_arrive",
    "oth_point_sale", "oth_storage_reopen", "oth_storage_split", "oth_storage_take", "oth_take",
    "oth_untake", "point_action", "price_guard_accept", "price_guard_keep", "return_flow_migrated", "review_account", "review_answer", "review_answer_delete", "review_ask_settings", "review_autosend",
    "review_link", "review_template", "yandex_review", "shop_order_cancel", "staff_note",
    "sheet_repair_blank", "sheet_resync", "stage_names_templates", "stage_off_board", "pipeline_created", "b2b_pipeline", "stage_renamed", "unsent_by_hand",
    "tasks_owner_reassigned"})


def _handovers_new(conn) -> int:
    """«Переданные точками»: the requests nobody of the office took yet (the item of the menu lights with them; chat_handover.counts).
    Counted once per request (common.once): the menu and «Главная» show the same number."""
    from .common import once
    try:
        from .. import chat_handover
        return once("handovers_new", lambda: chat_handover.counts(conn)["new"])
    except Exception:                                                  # noqa: BLE001 - a counter is never worth the page
        return 0


def tasks_counter(conn, login: str, author: str, point: bool, as_point=None) -> dict:
    """The number of «Задачи» (tasks.counter: mine, late or due today), once per request for the same person and view (common.once)."""
    from .. import order_notify, tasks
    from .common import once
    from .routes_orders import local_iso
    task_login = order_notify.task_login(conn, login, author)
    return once(("tasks", task_login, point, as_point),
                lambda: tasks.counter(conn, task_login, order_notify.get_owner_login(conn), local_iso(), point, as_point=as_point))


def b2b_new(conn) -> int:
    """The new B2B orders (b2b_orders.fresh) of «Заказы» in the menu and of «Главная», once per request (common.once)."""
    from .. import b2b_orders
    from .common import once
    return once("b2b_new", lambda: len(b2b_orders.fresh(conn)))


def b2b_requests(conn) -> int:
    """The B2B requests waiting (b2b_clients.pending_count) of «B2B» in the menu and of «Главная», once per request (common.once)."""
    from .. import b2b_clients
    from .common import once
    return once("b2b_requests", lambda: b2b_clients.pending_count(conn))


def _chat_wait(conn) -> int:
    """The menu counter of «Чаты», counted once per request (common.once): the menu and «Главная» show the same number."""
    from .common import once
    return once("chat_wait", lambda: _chat_wait_count(conn))


def _chat_wait_count(conn) -> int:
    """The menu counter of «Чаты»: «Ждут ответа» (chats.waiting, the same as the filter of the chats; п. 7 of the audit, 2026-11-08) — the
    whole panel's but the points' accounts (the owner 2026-10-26); for the manager of a point, the chats of its account only (none without one)."""
    from flask import g
    from .. import chats as chats_store
    from .. import connections
    from .common import author, own_point, point_account
    cache = g.setdefault("chat_wait_starts", {})                      # «Чаты» read them already on this request: once (review 08.11)
    if own_point() is None:
        default = connections.chats_default_account(conn, author())    # the menu counts what its link opens: the account the person answers for
        if default is not None:                                        # (routes_chats, the owner 2026-10-29); the review 08.11: 59 against 14
            return chats_store.waiting_total(conn, account_id=default, cache=cache)
        return chats_store.waiting_total(conn, without_points=True, cache=cache)
    account = point_account()
    if account is None:
        return 0
    return chats_store.waiting_total(conn, account_id=account, cache=cache)


class SafeInt(IntegerConverter):
    regex = r"\d{1,15}"


def create_app(config: dict) -> Flask:
    from . import body_limits
    app = Flask(__name__)
    app.url_map.converters["int"] = SafeInt                              # a number in an address has at most 15 digits: more is a 404, not a database error
    app.config.update(config)
    missing = [key for key in REQUIRED if not app.config.get(key)]
    if missing:
        raise RuntimeError("missing panel config: %s" % ", ".join(missing))
    app.config.setdefault("NOW", datetime.utcnow)
    if "MAX_CONTENT_LENGTH" not in config:                             # Flask has the key already (None): setdefault would leave no limit at all
        app.config["MAX_CONTENT_LENGTH"] = body_limits.DEFAULT
    app.config.setdefault("AUTHOR", "owner")
    app.config.setdefault("MAX_LOGIN_FAILURES", 5)
    app.config.setdefault("LOGIN_WINDOW_SECONDS", 900)
    app.config.setdefault("PHOTOS_ROOT", Path(app.config["DB_PATH"]).resolve().parent / "photos")
    app.config.setdefault("SECRET_BOX", load_box(app.config.get("SECRET_KEY_FILE")))
    from .. import login_policy
    from .. import reliability                                      # the breaker of the outside services keeps its state in this base
    reliability.bind(app.config["DB_PATH"], reliability.owner_alert(lambda: app.config.get("SECRET_BOX")))
    from .. import tg_route                                            # the way to Telegram (a relay / a proxy, «Подключения → Боты»)
    tg_route.bind(app.config["DB_PATH"], lambda: app.config.get("SECRET_BOX"))
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
    from flask import request as _request
    from flask.sessions import SecureCookieSessionInterface

    class QuietPublicSessions(SecureCookieSessionInterface):
        """The public client page never sets or refreshes a cookie, whatever a template or a handler does with the session. That nobody acted
        for the days of «Сколько держать вход открытым» (login_policy) the server sees itself (session_valid); the cookie lives GRACE_DAYS
        longer, so that the person is told why instead of a bare refusal."""

        def open_session(self, app, request):
            if request.cookies.get(self.get_cookie_name(app)) and not self._quiet(request.path):
                try:
                    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=login_policy.get(get_conn(), app.config)["days"] + login_policy.GRACE_DAYS)
                except sqlite3.Error:                                # a busy base: the page itself says so, the term stays as it was
                    pass
            return super().open_session(app, request)

        def save_session(self, app, session, response):
            if self._quiet(_request.path):
                return None
            return super().save_session(app, session, response)

        @staticmethod
        def _quiet(path):                                            # /static/: neither reads the base nor refreshes the cookie
            return path.startswith(("/s/", "/p/", "/hook/", "/static/")) or is_agent_path(path)

    app.session_interface = QuietPublicSessions()
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=login_policy.FIELDS["days"][0] + login_policy.GRACE_DAYS)     # Flask has the key already (31 days)
    if int(app.config.get("TRUST_PROXY", 0) or 0):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=int(app.config["TRUST_PROXY"]), x_proto=1)     # nginx says https: links are https
    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["once_field"] = once_field
    app.jinja_env.globals.update(can=can, can_post=can_post, has_right=has_right, current_user=current_user, sees=sees, shows=shows, view_only=view_only, view_only_note=VIEW_ONLY_NOTE)
    from .common import role_names
    app.jinja_env.filters["seen_sums"] = seen_sums
    app.jinja_env.filters["role_label"] = lambda key: role_names().get(key, key)

    def account_label(account_id):
        from .common import get_conn
        from .. import connections
        return connections.display_name(get_conn(), account_id)

    app.jinja_env.globals["account_label"] = account_label
    app.jinja_env.globals["brand_label"] = lambda key: __import__("re").sub(r"^S\d+:", "", key or "")
    from .. import connections as _connections
    def _number(value):
        """A finite number, or None for an empty or broken value."""
        if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if number == number and abs(number) != float("inf") else None

    def money(value):
        """12345.6 -> «12 346 ₽» with no-break spaces; «—» on empty."""
        number = _number(value)
        if number is None:
            return "—"
        return ("−" if round(number) < 0 else "") + "{:,.0f}".format(abs(number)).replace(",", "\u00a0") + "\u00a0₽"

    def money_k(value):
        """Money to the kopeck where it has kopecks: 11049.54 -> «11 049,54 ₽», 533.0 -> «533 ₽»; «—» on empty."""
        number = _number(value)
        if number is None:
            return "—"
        cents = int(round(abs(number) * 100))
        whole = "{:,}".format(cents // 100).replace(",", " ")
        return ("−" if number < 0 and cents else "") + whole + (",%02d" % (cents % 100) if cents % 100 else "") + " ₽"

    def money_delta(value):
        """A change of money: «+1 200 ₽», «−1 200 ₽» (a real minus), «0 ₽»; «—» on empty."""
        number = _number(value)
        if number is None:
            return "—"
        sign = "+" if round(number) > 0 else ("−" if round(number) < 0 else "")
        return sign + "{:,.0f}".format(abs(number)).replace(",", "\u00a0") + "\u00a0₽"

    def pct(value, digits=1):
        """12.345 -> «12,3» (the sign % stays in the template); «—» on empty."""
        number = _number(value)
        if number is None:
            return "—"
        text = "%.*f" % (digits, number)
        return (text.lstrip("-") if float(text) == 0 else text).replace(".", ",").replace("-", "−")         # no «−0,0»

    def phone(value):
        """+7 900 111-22-33 for a Russian number; the text as it is otherwise; «—» on empty."""
        text = "" if value is None else str(value).strip()
        return _connections.format_phone(text) if text else "—"

    # Dates: everything is shown in Moscow time by one rule (docs/design.md §7). The base keeps two clocks: Moscow (orders, chats, the
    # points, the life of positions: local_iso / moscow_now / store.moscow_iso / Avito's stamps) and UTC (the panel's now_iso, the cycle,
    # the commands' cli._now, the connections; never the server's own zone): a UTC field is shown
    # through the «_utc» filters, which add three hours. Tables: «20.10 12:00» (the year when not this one); journals and hints:
    # «20.10.2026 12:00:05»; a date alone: «20.10.2026» / «20.10». Empty: «—».
    def _stamp(value):
        text = "" if value is None else str(value).strip()
        for size, pattern in ((19, "%Y-%m-%dT%H:%M:%S"), (16, "%Y-%m-%dT%H:%M"), (10, "%Y-%m-%d")):
            try:
                return datetime.strptime(text[:size].replace(" ", "T"), pattern), size
            except ValueError:
                continue
        return None, 0

    def _today():
        from .common import now
        return (now() + timedelta(hours=3)).date()                       # the panel clock is UTC, the stamps are shown in Moscow time

    def _shown(value, shift, full):
        at, size = _stamp(value)
        if at is None:
            return "—" if value is None or not str(value).strip() else str(value)
        if size == 10:                                                   # a date with no time is a calendar day: never shifted
            return at.strftime("%d.%m.%Y" if full or at.year != _today().year else "%d.%m")
        at += timedelta(hours=shift)
        if full:
            return at.strftime("%d.%m.%Y %H:%M:%S" if size == 19 else "%d.%m.%Y %H:%M")
        return at.strftime("%d.%m %H:%M" if at.year == _today().year else "%d.%m.%Y %H:%M")

    def dt(value):
        """A Moscow stamp in full: 2026-10-20T12:00:05 -> 20.10.2026 12:00:05."""
        return _shown(value, 0, True)

    def dt_utc(value):
        """A UTC stamp in full, in Moscow time: 2026-10-20T21:30:00 -> 21.10.2026 00:30:00."""
        return _shown(value, 3, True)

    def dt_at(value):
        """A Moscow stamp for a sentence: 2026-11-26T14:30:05 -> 26.11.2026 в 14:30 (a bare date: 26.11.2026)."""
        at, size = _stamp(value)
        if at is None:
            return "—" if value is None or not str(value).strip() else str(value)
        return at.strftime("%d.%m.%Y") if size == 10 else at.strftime("%d.%m.%Y в %H:%M")

    def short_dt(value):
        """A Moscow stamp in a table: 20.10 12:00 (the year only when it is not this one)."""
        return _shown(value, 0, False)

    def short_dt_utc(value):
        """A UTC stamp in a table, in Moscow time."""
        return _shown(value, 3, False)

    def day(value):
        """A calendar day: 2026-10-20 -> 20.10 (the year only when it is not this one); «—» on empty."""
        at, _size = _stamp(value)
        if at is None:
            return "—" if value is None or not str(value).strip() else str(value)
        return at.strftime("%d.%m" if at.year == _today().year else "%d.%m.%Y")

    def audit_dt(entry):
        """The time of a record of the journal of actions in Moscow time. The journal is written by both clocks (the panel's own actions
        in UTC; the orders, the chats and the identifier commands in Moscow time): which one is told by the action and its author.
        A sale recorded from an order is written in Moscow time but cannot be told from a sale typed by hand: both are shown as UTC."""
        action, author = entry.get("action", ""), str(entry.get("author") or "")
        moscow = (action in MOSCOW_AUDIT or (action == "ids_bound" and author.startswith("ids-"))
                  or (action == "account_live" and author == "mirror-go-live"))
        return dt(entry.get("at")) if moscow else dt_utc(entry.get("at"))

    months = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")

    def hm(value):
        """A Moscow stamp: 2026-10-07T15:46:50 -> 15:46"""
        at, size = _stamp(value)
        return at.strftime("%H:%M") if at and size > 10 else ""

    def day_label(value):
        """The day over the messages of a chat: Сегодня, Вчера, 7 октября (2025)."""
        at, _size = _stamp(value)
        if at is None:
            return ""
        today = _today()
        if at.date() == today:
            return "Сегодня"
        if at.date() == today - timedelta(days=1):
            return "Вчера"
        return "%d %s%s" % (at.day, months[at.month - 1], "" if at.year == today.year else " %d" % at.year)

    def period_label(start, end):
        """A period on a button: 1–17 декабря, 27 ноября – 24 декабря (the year only when it is not this one, or the two differ)."""
        a, b = _stamp(start)[0], _stamp(end)[0]
        if a is None or b is None:
            return "Период: %s — %s" % (day(start), day(end))
        year = " %d" % b.year if b.year != _today().year or a.year != b.year else ""
        last = "%d %s%s" % (b.day, months[b.month - 1], year)
        if a.date() == b.date():
            return last
        if (a.year, a.month) == (b.year, b.month):
            return "%d–%s" % (a.day, last)
        return "%d %s%s – %s" % (a.day, months[a.month - 1], " %d" % a.year if a.year != b.year else "", last)

    app.jinja_env.globals["period_label"] = period_label
    app.jinja_env.filters.update(money=money, money_k=money_k, money_delta=money_delta, phone=phone)
    app.jinja_env.filters.update(dt=dt, dt_at=dt_at, dt_utc=dt_utc, short_dt=short_dt, short_dt_utc=short_dt_utc, day=day, hm=hm, day_label=day_label)
    app.jinja_env.globals["audit_dt"] = audit_dt

    def chat_client(chat_row, order_id=None):
        """The client card of a chat (5A): by the chat, else by its order; None when there is none or the base cannot say."""
        from .common import get_conn
        from .. import clients
        try:
            conn = get_conn()
            return clients.client_of_chat(conn, chat_row) or (clients.client_of_order(conn, order_id) if order_id else None)
        except Exception:
            return None

    app.jinja_env.globals["chat_client"] = chat_client
    from . import texts
    app.jinja_env.filters["pct"] = pct
    def author_label(author_):
        """The author of a record: the names of the server, else the person's name (users.person_name; the owner's main login by
        «Имя основного входа», the owner 2026-10-30), else as written («система», «менеджер Альфа»)."""
        if author_ in texts.AUTHOR_NAMES:
            return texts.author_label(author_)
        from .common import get_conn
        from .. import users as _users
        return _users.person_name(get_conn(), author_, app.config["AUTHOR"])

    def event_text(event):
        """A record of the order journal as a person reads it (alert_view.journal_text): no service marks «[резерв:…]», no logins."""
        from flask import g
        from .. import alert_view
        from .common import get_conn
        if "people_names" not in g:
            g.people_names = alert_view.people_names(get_conn())
        return alert_view.journal_text(event, g.people_names)

    app.jinja_env.filters["event_text"] = event_text
    def audit_text(entry):
        """A record of the journal of actions; the purchase, the profit and the bonus only for who may see them (common.sees)."""
        from .common import MONEY_SEE, sees
        return texts.audit_text(entry, frozenset(kind for kind in MONEY_SEE if not sees(kind)))

    app.jinja_env.globals.update(run_text=texts.run_text, audit_text=audit_text, author_label=author_label, draft_status=texts.draft_status)
    def _visible_new_count(conn) -> int:
        """The menu counter of new positions: only goods of brands that are on for publication."""
        from .. import new_filter, store
        from ..settings_store import active_settings
        try:
            goods = store.new_since(conn, store.get_new_marker(conn))["goods"]
            return len(new_filter.visible(active_settings(conn), goods))
        except Exception:
            return store.count_new_since(conn, store.get_new_marker(conn))

    class LazyNav:
        """Menu counters are computed on first use, so fragments rendered without the menu cost nothing."""

        def __init__(self):
            self._data = None

        def _load(self):
            if self._data is None:
                from .common import once
                self._data = once("nav", self._count)                 # one LazyNav per render_template: the numbers once per request
            return self._data

        def _count(self):
            from .common import get_conn
            from .. import chats as chats_store, staging, store
            conn = get_conn()
            staged = staging.summary(conn)
            pairs = store.get_state(conn, "nav_pending_pairs")
            if pairs is None:
                from .routes_main import context
                from . import service
                try:
                    _, settings, parsed, ref = context(app)
                    pairs = str(service.unmatched_models(conn, parsed, ref)[0])
                    store.set_state(conn, "nav_pending_pairs", pairs)
                except Exception:
                    pairs = "0"
            from .service import draft_rev
            data = {
                "staged": staged["count"] if not staged["stale"] else 0, "stale": staged["stale"],
                "draft_id": staged["draft_id"], "rev": draft_rev(staged["changes"]),
                "new_count": _visible_new_count(conn),
                "pending_pairs": int(pairs) if pairs.isdigit() else 0,
                "chat_wait": _chat_wait(conn), "handovers_new": _handovers_new(conn)}
            from flask import session
            from .routes_alerts import nav_counts
            data.update(nav_counts(conn, session["user"]))
            from .common import current_user, own_point
            counted = tasks_counter(conn, session["user"], app.config["AUTHOR"], own_point() is not None, current_user()["as_point"])
            data.update(tasks=counted["count"], tasks_late=counted["late"])
            data["b2b_new"] = 0                                  # «Заказы»: the new B2B orders (b2b_orders, 2026-12-07); the office only
            if own_point() is None and current_user()["role"] not in ("point", "client"):
                try:
                    data["b2b_new"] = b2b_new(conn)
                except Exception:                              # noqa: BLE001 - the menu must stay
                    logging.getLogger(__name__).exception("the count of the new B2B orders failed")
            return data

        def __getattr__(self, name):
            return self._load().get(name)

    @app.context_processor
    def navigation():
        from flask import session
        if not session.get("user"):
            return {"nav": {}}
        from .page_prefs import state
        return {"nav": LazyNav(), "page_filter": state}

    from .. import users as _users
    _users.warm()
    app.teardown_appcontext(close_conn)
    body_limits.register(app)                                          # first: check_csrf reads the form
    app.before_request(check_csrf)
    app.before_request(check_access)                                   # after the CSRF check: one right per page (common.SECTION_OF)
    from . import page_prefs
    app.before_request(page_prefs.remember)                            # after the right: the person's own filters of a list page
    app.after_request(page_prefs.after_post)
    from . import stay                                                 # after an action: the same tab, filters and page of the list
    app.after_request(stay.after_post)
    app.after_request(stay.remember)

    def _client_signed_in() -> bool:
        from .common import current_user
        return current_user()["role"] == "client"

    @app.after_request
    def security_headers(response):
        from flask import g, request, session
        if request.path.startswith("/p/"):
            # the buyer's page of a client's set (routes_client_share): no cookies, no indexing, no referrer, its own form only
            response.headers.pop("Set-Cookie", None)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; img-src 'self'; style-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            return response
        if request.path.startswith("/s/"):
            # the public client page: no cookies, no indexing, no referrer, nothing but our own pictures and styles
            response.headers.pop("Set-Cookie", None)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; img-src 'self'; style-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            return response
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
            "frame-ancestors 'none'")
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.endpoint in ("shop_page", "shop_photo", "shop_cart_add", "shop_cart_page", "shop_cart_set", "shop_checkout", "shop_orders_page", "shop_order_page",
                                "shop_profile_page", "shop_profile_save", "shop_order_cancel", "shop_columns", "shop_filters_view",
                                "shop_share_new", "shop_share_create", "shop_shares_page", "shop_share_revoke", "shop_share_phone", "shop_prices_page", "shop_prices_save", "shop_requests_page", "shop_request_status", "shop_request_order", "shop_calc",
                                "shop_issue_page", "shop_issue_action", "shop_income_page", "shop_income_cash",
                                "shop_msgr", "shop_msgr_messages", "shop_msgr_send", "shop_msgr_file") \
                or (request.endpoint in ("whatsnew_page", "work_as_page") and _client_signed_in()):    # «Что нового» in the client's frame
            # the client's catalog: no scripts, no picture from outside (a supplier's host is never asked by the client's browser), not kept
            # scripts: a page's own of /static (g.shop_script) and/or only the one tag of the chat «Офис» carrying this answer's nonce
            # (routes_messenger.nonce: messenger.js of /static, the new messages and the sound); never inline, never eval, never outside
            scripts = (["'self'"] if getattr(g, "shop_script", False) else []) + (["'nonce-%s'" % g.msgr_nonce] if getattr(g, "msgr_nonce", "") else [])
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; img-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; form-action 'self'; base-uri 'none'; "
                "frame-ancestors 'none'" + ("; script-src %s; connect-src 'self'" % " ".join(scripts) if scripts else ""))
            if getattr(g, "msgr_nonce", ""):
                response.headers["Cache-Control"] = "private, no-store"     # a page with a nonce is never kept
            response.headers.setdefault("Cache-Control", "private, no-store")       # «Вид 2» of /shop: our own script only
        if response.mimetype == "text/html" and session.get("user"):
            # a page of a signed-in person is never kept: after «Выйти» the browser's «Назад» shows nothing on a shared computer (2026-12-26)
            response.headers.setdefault("Cache-Control", "private, no-store")
        return response

    from . import routes, routes_addresses, routes_channels, routes_alerts, routes_catalog, routes_connections, routes_description, routes_drafts, routes_economics, routes_feedupdate, routes_history, routes_funnel, routes_chats, routes_health, routes_img, routes_main, routes_mappings, routes_mypoint, routes_point_payouts, routes_order_bulk, routes_order_cleanup, routes_km, routes_supplier_mail, routes_orders, routes_pairs, routes_agent, routes_market, routes_photos, routes_points, routes_share, routes_users, routes_roles, routes_vk, routes_clients, routes_analytics, routes_ads, routes_ads_bid, routes_avito_webhook, routes_search, routes_calls, routes_sheet, routes_inquiry, routes_shop, routes_shop_b2b, routes_client_terms, tour

    routes.register(app)
    tour.register(app)
    routes_main.register(app)
    from . import settings_hub
    settings_hub.register(app)                                         # «Настройки»: the menu inside, the search (2026-12-17)
    from . import nav_hot
    nav_hot.register(app)                                              # the hot counters of the menu and its sections (2026-12-24)
    routes_mappings.register(app)
    routes_connections.register(app)
    routes_channels.register(app)
    from . import routes_categories
    routes_categories.register(app)
    routes_description.register(app)
    routes_addresses.register(app)
    routes_catalog.register(app)
    routes_pairs.register(app)
    routes_drafts.register(app)
    routes_feedupdate.register(app)
    routes_history.register(app)
    routes_economics.register(app)
    routes_funnel.register(app)
    routes_share.register(app)
    routes_vk.register(app)
    routes_points.register(app)
    routes_orders.register(app)
    routes_order_cleanup.register(app)
    routes_km.register(app)
    from . import routes_supplier_sale
    routes_supplier_sale.register(app)
    from . import routes_prices_tools
    routes_prices_tools.register(app)
    routes_supplier_mail.register(app)
    from . import routes_supplier_work
    routes_supplier_work.register(app)
    routes_order_bulk.register(app)
    routes_chats.register(app)
    from . import routes_handovers
    routes_handovers.register(app)
    routes_alerts.register(app)
    routes_img.register(app)
    routes_photos.register(app)
    routes_agent.register(app)
    routes_market.register(app)
    routes_health.register(app)
    routes_users.register(app)
    routes_roles.register(app)
    routes_clients.register(app)
    routes_calls.register(app)
    routes_analytics.register(app)
    routes_ads.register(app)
    routes_ads_bid.register(app)
    routes_mypoint.register(app)
    routes_point_payouts.register(app)
    from . import routes_point_notify                                  # «Уведомления точек», «Оповещение» (2026-11-25)
    routes_point_notify.register(app)
    from . import routes_calc_terms                                    # «Настройки → Условия расчёта» (2026-11-30)
    routes_calc_terms.register(app)
    from . import routes_finance                                       # «Аналитика → Финансы» (2026-11-30)
    routes_finance.register(app)
    from . import routes_finance_file                                  # «Финансы → Расчёт по файлу» (2026-11-30)
    routes_finance_file.register(app)
    from . import routes_finance_split                                 # «Финансы → Раздел прибыли» (2026-11-30)
    routes_finance_split.register(app)
    from . import routes_finance_ledger                                # «Финансы → Журнал операций, ДДС» (2026-11-30)
    routes_finance_ledger.register(app)
    from . import routes_money                                         # «Финансы → Деньги»: Касса, кто должен кассе (2026-12-15)
    routes_money.register(app)
    from . import routes_finance_dash                                  # «Аналитика → Дашборд» (2026-11-30)
    routes_finance_dash.register(app)
    from . import routes_period_report                                 # «Финансы → Отчёт за период» (2026-12-01)
    routes_period_report.register(app)
    from . import routes_reviews                                       # «Отзывы» (2026-12-01)
    routes_reviews.register(app)
    routes_avito_webhook.register(app)
    routes_search.register(app)
    routes_sheet.register(app)
    routes_inquiry.register(app)
    from . import routes_tasks
    routes_tasks.register(app)
    from . import routes_calendar                                      # «Календарь» (due_calendar, 2026-12-01)
    routes_calendar.register(app)
    from . import routes_team                                          # «Сообщения»: the inner chats of the team (team_chat, №82)
    routes_team.register(app)
    from . import routes_panel_news                                    # «Команда → Новости для панелей» and the news of a panel (2026-12-27)
    routes_panel_news.register(app)
    from . import routes_messenger                                     # «Чаты → Точки / Клиенты B2B» and the window (messenger, 2026-12-17)
    routes_messenger.register(app)
    from . import routes_delivery                                      # «Доставки» and the panel of a driver (delivery, 2026-12-17)
    routes_delivery.register(app)
    from . import routes_fields                                        # «Свои поля» и «Виды задач» (custom_fields, 2026-12-02)
    routes_fields.register(app)
    from . import routes_tiktak                                        # «Тик-Так»: own automations (tiktak, 2026-12-08)
    routes_tiktak.register(app)
    from . import routes_stock                                         # «Остатки по местам», «Модули» (stock_places, 2026-12-02)
    routes_stock.register(app)
    from . import routes_tire_spec                                     # «Вес и объём» of a position (tire_spec, 2026-12-04)
    routes_tire_spec.register(app)
    from . import routes_unsent
    routes_unsent.register(app)
    from . import routes_site                                          # the API of the site of the shop, «Подключения → Сайт» (2026-12-07)
    routes_site.register(app)
    from . import routes_bot                                           # the bot-seller: «Подключения → Боты», «Чаты → Бот» (2026-12-08)
    routes_bot.register(app)
    from . import routes_order_webmim
    routes_order_webmim.register(app)
    from . import routes_autosend
    routes_autosend.register(app)
    from . import routes_intercity
    routes_intercity.register(app)
    from . import routes_receipt
    routes_receipt.register(app)
    routes_shop.register(app)
    routes_shop_b2b.register(app)
    from . import routes_shop_wheels                  # «Диски» of the client's panel (b2b_wheels, 2026-12-17)
    routes_shop_wheels.register(app)
    from . import routes_client_share
    routes_client_share.register(app)          # «Поделиться», «Управление ценами», the buyer's page /p/ (2026-12-08)
    routes_client_terms.register(app)
    from . import routes_b2b_clients
    routes_b2b_clients.register(app)
    from . import routes_b2b_groups                  # «B2B → Компании» (b2b_groups, 2026-12-25)
    routes_b2b_groups.register(app)
    from . import routes_b2b_kpi
    routes_b2b_kpi.register(app)
    from . import routes_design
    routes_design.register(app)
    from . import routes_whatsnew
    routes_whatsnew.register(app)

    from flask import render_template

    from ..settings_store import SettingsNotInitialized

    @app.errorhandler(OverflowError)
    def too_big_number(_err):                                            # a number typed or sent that no database column can hold
        return "Слишком большое число в запросе.", 400

    @app.errorhandler(413)
    def too_big_body(_err):                                              # a file over MAX_CONTENT_LENGTH: a plain page, not the bare error of Flask
        from flask import jsonify, request
        text = "Файл слишком большой: вернитесь назад и выберите файл поменьше."
        if request.headers.get("X-Requested-With") == "fetch":           # a chat sends without a reload and shows the error itself
            return jsonify(ok=False, error="Файл слишком большой: выберите файл поменьше."), 413
        _forget_stale_session()
        return render_template("message.html", text=text), 413

    def _forget_stale_session():                                         # a page of an error never draws the menu of a session that is over
        from flask import session
        from .common import drop_stale_session, session_valid
        if session.get("user") and not session_valid():
            drop_stale_session()

    @app.errorhandler(403)
    def forbidden(_err):
        _forget_stale_session()
        return render_template("error.html", nav={}, code=403, title="Нет доступа",
                               text="У вас нет прав на эту страницу или действие. Если они нужны, спросите администратора."), 403

    @app.errorhandler(404)
    def not_found(_err):
        _forget_stale_session()
        return render_template("error.html", nav={}, code=404, title="Страница не найдена", text="Такой страницы нет: возможно, её удалили или ссылка неточная."), 404

    @app.errorhandler(500)
    def server_error(_err):
        text = "Что-то пошло не так. Попробуйте ещё раз; если повторится, напишите администратору."
        try:
            return render_template("error.html", nav={}, code=500, title="Ошибка на сервере", text=text), 500
        except Exception:                                                # the page itself failed (the database, the menu): plain text
            return text, 500

    @app.errorhandler(SettingsNotInitialized)
    def not_initialized(error):
        return render_template("message.html", text=str(error)), 503

    return app
