from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import abort, current_app, flash, g, has_app_context, redirect, request, session
from itsdangerous import BadData, URLSafeTimedSerializer
from markupsafe import Markup

from .. import form_once, functions, login_policy, roles, store, users


def get_conn():
    if "conn" not in g:
        g.conn = store.connect(current_app.config["DB_PATH"])
    return g.conn


def close_conn(exc=None) -> None:
    conn = g.pop("conn", None)
    if conn is not None:
        conn.close()


def now() -> datetime:
    return current_app.config["NOW"]()


def local_today():
    """«Today» for the owner: Moscow time (UTC+3, no daylight saving), not the server's UTC day."""
    return (now() + timedelta(hours=3)).date()


def now_iso() -> str:
    return now().isoformat(timespec="seconds")


def csrf_token() -> str:
    token = session.get("csrf")
    if not token:
        token = secrets.token_hex(16)
        session["csrf"] = token
    return token


def once_field() -> Markup:
    """The hidden field of a form that writes money: its own key (form_once), another for every form drawn. autocomplete="off": «Назад» and a
    reload never bring the key of before back into a new form."""
    return Markup('<input type="hidden" name="%s" value="%s" autocomplete="off">') % (form_once.FIELD, form_once.new_key())


def once_answer(err) -> None:
    """Says a form_once.Repeated: calmly when it is a double press, as an error when the data are others (nothing of them is written). What was
    typed is not put back into the new form: the first record may be the very operation, the person looks at the list first."""
    flash(str(err), "error" if err.changed else "ok")


AGENT_PREFIXES = ("/api/image-jobs", "/api/photo-copies", "/api/review-sheet",     # the photo agent: a bearer token instead of a session
                  "/api/market-snapshots",                                         # the prices of the competitors from the Mac (routes_market)
                  "/api/site")                                                     # the site of the shop: its own bearer key (routes_site)


def is_agent_path(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in AGENT_PREFIXES)


def check_csrf():
    if is_agent_path(request.path):
        return None
    # VK's and Avito's callbacks: their own secrets; «Хочу эти шины» of a buyer (/p/, routes_client_share): no session at all — the
    # token of the link, a limit per address and a trap field instead
    if request.method not in ("GET", "HEAD", "OPTIONS") and not request.path.startswith("/hook/") and request.endpoint != "buyer_want":
        sent = request.form.get("csrf", "")
        expected = session.get("csrf", "")
        if not session.get("user") and request.endpoint and (request.endpoint not in OPEN or (request.endpoint == "login" and not expected)):
            # nobody is signed in (the sign-in ended while the page stood open): nothing is done, the sign-in page says why. The word goes in
            # the address: a cookie set here would let another site's form replace the real session (SameSite=Lax does not send it)
            return redirect("/login" if session.get("idle_out") else "/login?out=1")
        if not sent or not expected or not secrets.compare_digest(sent.encode("utf-8"), expected.encode("utf-8")):
            abort(400)
    return None


def safe_path(target: str) -> str:
    """A page of this panel to come back to: a local path only (never another site, never the login or draft screens)."""
    if not target.startswith("/") or target.startswith("//") or "\\" in target or any(ord(c) < 32 or ord(c) == 127 for c in target):
        return ""
    if target.split("?")[0] in ("/login", "/logout") or target.startswith(("/draft/", "/catalog/review", "/catalog/table", "/catalog/preview", "/publish")):
        return ""
    return target


def remember_page(target: str = "") -> None:
    """Remember the page the owner works on, so that confirming or cancelling brings them back to it."""
    if not target:
        from urllib.parse import urlsplit
        parts = urlsplit(request.headers.get("Referer", ""))
        if parts.netloc and parts.netloc != request.host:
            return
        target = parts.path + ("?" + parts.query if parts.query else "")
    target = safe_path(target)
    if target:
        session["return_to"] = target


def return_page(default: str = "/", keep: bool = False) -> str:
    target = safe_path(session.get("return_to", ""))
    if not keep:
        session.pop("return_to", None)
    return target or default


def epoch_login(conn, user: str):
    """Whose session counter applies: the owner of the shared password has the global one."""
    return None if user == current_app.config["AUTHOR"] else user


LOGIN_ALERT_FAILURES = 30          # more failed sign-ins than this in the window, all addresses together: the owner hears (never a lock)
LOGIN_ALERT_QUIET = LOGIN_ALERT_FAILURES // 2   # the window fell to this or lower: the series is over, the next crossing is a new alert
LOGIN_ALERT_KEY = "login_alert_at"  # the time of the alert of the series going on; "" none; "0<time>" its send failed at that time


def client_key(address: str = "") -> str:
    """Whose failed sign-ins count together: the IPv4 address, or the /64 network of an IPv6 one (one subscriber holds the whole /64).
    `address`: a written one instead of this request's."""
    address = address or request.remote_addr or "?"
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6 and ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return str(ipaddress.ip_network("%s/64" % ip, strict=False)) if ip.version == 6 else str(ip)


def _policy(conn) -> dict:
    return login_policy.get(conn, current_app.config)


def _login_since(conn) -> str:
    return (now() - timedelta(minutes=_policy(conn)["minutes"])).isoformat(timespec="seconds")


def _login_key(login: str) -> str:
    return users.normalize(login)[:60]


def _known_address(conn, login: str) -> bool:
    """This address signed in with this login lately (login_policy.KNOWN_DAYS)."""
    since = (now() - timedelta(days=login_policy.KNOWN_DAYS)).isoformat(timespec="seconds")
    here = client_key()
    return any(client_key(row[0]) == here for row in conn.execute(
        "SELECT DISTINCT ip FROM panel_login_log WHERE login = ? AND ok = 1 AND at >= ? AND ip != ''", (login, since)).fetchall())


DEVICE = "tires_device"        # the cookie of a known device: marks of the logins signed in from this browser, signed; no session and no sign-in


def _device_box():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="tires-device")


def _device_mark(login: str) -> str:
    """A login in that cookie: only its HMAC — whoever reads the cookie of a shared computer learns no login."""
    key = current_app.config["SECRET_KEY"]
    return hmac.new(key.encode("utf-8") if isinstance(key, str) else key, ("tires-device-login:" + login).encode("utf-8"), hashlib.sha256).hexdigest()


def _known_device(login: str) -> bool:
    mark = _device_mark(login)
    return any([hmac.compare_digest(mark.encode(), x.encode("utf-8")) for x in _device_marks()])         # a list: every one is compared


def _device_marks() -> list:
    try:
        found = _device_box().loads(request.cookies.get(DEVICE, ""), max_age=login_policy.DEVICE_DAYS * 86400)
    except BadData:
        return []
    return [x for x in found if isinstance(x, str)] if isinstance(found, list) else []


def remember_device(response, login: str):
    """After a good sign-in: this browser is a known device of the login (and of the few before it: a shared computer of a point)."""
    mark = _device_mark(_login_key(login))
    value = _device_box().dumps([mark] + [x for x in _device_marks() if x != mark][:4])
    response.set_cookie(DEVICE, value, max_age=login_policy.DEVICE_DAYS * 86400, httponly=True, samesite="Lax",
                        secure=bool(current_app.config.get("SESSION_COOKIE_SECURE")))
    return response


def login_blocked(conn, login: str = "", inside: bool = False) -> bool:
    """Too many failed sign-ins in the window (the limits of «Безопасность и входы», login_policy): from this address to this login, from
    this address to all of them, or to this login from everywhere. Over the last one a known device or address of the login goes on, any
    other has one try: the right password always signs in from a new phone at the first go, a guesser with many addresses gets one password
    per address. `login`: as typed; "" — a one-time link (an invitation, «Сбросить вход»), which has the count of its own; `inside`: the
    person is signed in already (a new password): no limit over every address. The answer never depends on whether the login exists.
    After a False: login_failed or login_passed."""
    g.login_try = None
    limits, since, key, here = _policy(conn), _login_since(conn), _login_key(login), client_key()
    if store.count_login_failures(conn, here, since, key) >= limits["pair"] or store.count_login_failures(conn, here, since) >= limits["address"]:
        return True
    if not key or inside or store.count_login_failures(conn, None, since, key) < limits["login"] or _known_device(key) \
            or _known_address(conn, key):
        return False
    g.login_try = store.claim_login_try(conn, here, now_iso(), key, since)
    if g.login_try is not None:
        return False
    login_failed(conn, login, refused=True)                 # turned away unread: the alert about guessing still hears it
    return True


def login_passed(conn) -> None:
    """The password was right: the one try over the limit (login_blocked) is no failure."""
    if g.get("login_try") is not None:
        store.drop_login_try(conn, g.login_try)
        g.login_try = None


def login_failed(conn, login: str = "", refused: bool = False) -> bool:
    """Count a failed sign-in for this address and this login. A success never wipes the count: one's own login would otherwise reset the
    guessing of another's password. Many failures from everywhere together (a botnet) tell the owner. True: it was the one try over the
    limit of the login (counted already), the answer is that of a refusal."""
    last = g.get("login_try") is not None
    g.login_try = None
    if not last:
        store.add_login_failure(conn, client_key(), now_iso(), _login_key(login), refused)
    try:
        total = conn.execute("SELECT COUNT(*) FROM login_attempt WHERE at >= ?", (_login_since(conn),)).fetchone()[0]
        if total > LOGIN_ALERT_FAILURES:
            _tell_owner_of_guessing(conn)
        elif total <= LOGIN_ALERT_QUIET:                    # the series ended: its sent mark goes (a failed send keeps its retry time)
            conn.execute("UPDATE app_state SET value = '' WHERE key = ? AND value >= '1'", (LOGIN_ALERT_KEY,))
            conn.commit()
    except Exception:                                       # noqa: BLE001 - the failure is counted; the sign-in page answers whatever the alert does
        logging.getLogger("tires_sync.panel").exception("the alert about failed sign-ins was not sent")
    return last


LOGIN_ALERT_RETRY = timedelta(minutes=5)       # Telegram did not take the alert: the next failed sign-in tries again this soon, not in an hour


def _tell_owner_of_guessing(conn) -> None:
    """Once a series (the owner 2026-10-27: every series, no longer once an hour), by its own mark: never through cli._alert, whose pause
    would let a guesser silence the alerts of the services. The mark is taken in one statement, so of two workers only one sends; it stays
    while the series goes on (login_failed clears it). A refused send leaves "0<time>": the next try in 5 minutes."""
    at = now()
    if not store.claim_state(conn, LOGIN_ALERT_KEY, at.isoformat(timespec="seconds"), "0" + (at - LOGIN_ALERT_RETRY).isoformat(timespec="seconds")):
        return
    text = ("Tires Sync: больше %d неудачных входов в панель за %d мин. Похоже на подбор пароля: адреса в журнале действий."
            % (LOGIN_ALERT_FAILURES, _policy(conn)["minutes"]))
    from .. import notify
    from ..transport import urllib_transport
    log = logging.getLogger("tires_sync.panel")
    try:
        from .. import critical
        send = notify.notifier_for(conn, current_app.config.get("SECRET_BOX"), http=current_app.config.get("TG_HTTP") or urllib_transport) \
            if critical.telegram_allowed(False) else None                # not critical (2026-11-06): the journal below keeps it
        if send is not None:
            send(text)
    except Exception:                                       # noqa: BLE001 - the sign-in page answers whatever Telegram does
        log.exception("the alert about failed sign-ins was not sent")
        try:
            store.set_state(conn, LOGIN_ALERT_KEY, "0" + at.isoformat(timespec="seconds"))
        except Exception:                                   # noqa: BLE001 - a busy base: the mark stays, the next try with the next series
            log.exception("the mark of the alert about failed sign-ins was not moved back")
    store.write_audit(conn, now_iso(), "system", "alert", {"text": text})      # after the send: a busy base never costs the message


def shared_mark() -> str:
    """The mark of the shared owner password in its sessions: a new PANEL_PASSWORD_HASH in panel.env ends them all."""
    key = current_app.config["SECRET_KEY"]
    return hmac.new(key if isinstance(key, bytes) else str(key).encode("utf-8"), str(current_app.config["PASSWORD_HASH"]).encode("utf-8"),
                    hashlib.sha256).hexdigest()[:16]


# What an open tab asks by itself, on a timer: never an action of the person (the sign-in would live as long as a forgotten tab does)
POLLS = frozenset({
    "alerts_feed",                                         # the bell (bell.js)
    "tasks_feed", "mypoint_feed",                          # the sound of the office and of a point (notify.js)
    "mypoint_notify_ask", "mypoint_notify_answer",         # «Разрешите уведомления» (notify.js): asked by the page, not by a press
    "chats_refresh",                                       # «Чаты» (app.js)
    "order_webmim_cabinet",                                # «Проверить в кабинете MIM» of an order (app.js): a minute after the window opens
    "team_messages",                                       # «Сообщения» (team.js)
    "msgr_messages", "mypoint_msgr_messages", "shop_msgr_messages",     # the chat «Офис» (messenger.js)
})
AUTO_RELOAD = "tires_auto"     # the cookie notify.js sets for a moment when «Рабочее место» reloads itself


def person_acts() -> bool:
    """This request is an action of the person: a page opened, a form sent. Not one: a poll (POLLS), what a script or the page itself reads
    (fetch, pictures, sound: the browser names them), «Рабочее место» reloading itself."""
    if request.endpoint in POLLS:
        return False
    if request.method in ("GET", "HEAD"):
        if request.headers.get("X-Requested-With") == "fetch":
            return False
        if request.headers.get("Sec-Fetch-Dest", "document") not in ("document", "iframe", "frame"):
            return False
        if request.endpoint == "mypoint_page" and request.cookies.get(AUTO_RELOAD):
            return False
    return True


def _idle_over(conn, sid: str, row) -> bool:
    """No action for the days of «Сколько держать вход открытым» (login_policy); else the time of this request is written, not on every page.
    `row`: users_admin.session_row; a session without one keeps the time in its cookie."""
    from .. import users_admin
    stamp, days = now_iso(), _policy(conn)["days"]
    last = row["acted"] if row else str(session.get("acted", ""))
    if last and last < (now() - timedelta(days=days)).isoformat(timespec="seconds"):
        if row:
            users_admin.end_idle(conn, sid, stamp)
        g.idle_out = days
        return True
    fresh = (now() - timedelta(minutes=users_admin.TOUCH_MINUTES)).isoformat(timespec="seconds")
    if person_acts():
        if str(session.get("acted", "")) < fresh:
            users_admin.touch(conn, sid, stamp)
            session["seen"] = session["acted"] = stamp
        return False
    if not row and not last:                                           # known from now on: a tab with polls only ends in its time too
        session["acted"] = stamp
    if str(session.get("seen", "")) < fresh:
        users_admin.touch(conn, sid, stamp, acted=False)
        session["seen"] = stamp
    return False


def drop_stale_session() -> None:
    """The session is not valid any more (session_valid said so): it goes, and one that ended by itself leaves the word why for the
    sign-in page (kept until the next sign-in: a poll of another tab must not eat it, as it would a flash)."""
    days = g.get("idle_out")
    drop_session()
    if days:
        session["idle_out"] = days


def session_valid() -> bool:
    g.idle_out = None
    user = session.get("user")
    if not user:
        return False
    conn = get_conn()
    login = epoch_login(conn, user)
    if login is not None and (not users.exists(conn, login) or not users.is_active(conn, login)):      # the user was removed or switched off
        return False
    if login is not None:                                              # a person of a B2B company whose point or company is no more
        from .. import b2b_groups
        if (b2b_groups.resolve(conn, login) or {}).get("blocked"):
            return False
    if login is None and not secrets.compare_digest(str(session.get("pw", "")), shared_mark()):        # the shared password was changed
        return False
    if session.get("epoch") != store.get_session_epoch(conn, login):
        return False
    from .. import users_admin
    sid = session.get("sid")
    row = users_admin.session_row(conn, sid)
    if sid and row is None:                                            # a mark without its row opens nothing: every sign-in with a mark wrote
        return False                                                   # the row (users_admin.signed_in), so the row was cleaned as too old
    if row and row["ended"]:                                           # «Завершить» of this one session («Пользователи → Входы»), or idle:
        if row["ended_by"] == users_admin.IDLE:                        # another request of the same tab was the first to see it
            g.idle_out = _policy(conn)["days"]
        return False
    return not _idle_over(conn, sid, row)


def author() -> str:
    """Who is acting, for the journal and the settings versions. The owner or the partner working as a point (as_point): «<name> за точку
    «X»» (as a client: «за клиента «X»», as a driver: «за водителя «X»»), so that the journal shows who pressed it; never a login then, so
    nothing may look a person up by it (current_user()["real_login"])."""
    user = session.get("user") or current_app.config["AUTHOR"]
    if session.get("user") and any(session.get(key) is not None for key in MODES):
        acting = current_user()
        if acting["as_point"] is not None:
            return as_point_author(get_conn(), acting["real_login"], acting["as_point_name"])
        if acting.get("acting"):
            return store.actor(acting["login"])
    return user


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        valid = session_valid()
        if not valid:
            if session.get("user"):
                drop_stale_session()
            return redirect("/login")
        return view(*args, **kwargs)

    return wrapper


def review_or_back(conn, back: str):
    """After a settings change: back to the same page, the change waits in the working draft with the others (the owner 2026-10-29: changes
    pile up, the bar of the page says how many and applies them at once; the page /draft/N is still there as «Подробнее»)."""
    from .. import staging
    from .service import plural
    staged = staging.summary(conn)
    if staged["draft_id"] is not None and not staged["stale"]:
        remember_page(back)                                # «Подробнее» (/draft/N) and its «Вернуться к правке» lead back here
        flash("В черновике, не применено: %d %s. Нажмите «Применить», когда закончите." % (
            staged["count"], plural(staged["count"], "правка", "правки", "правок")), "ok")
    elif staged["draft_id"] is None:
        flash("Изменений нет: настройки уже такие.")
    return redirect(back)



# ---- rights: one check for every page -----------------------------------------------------------------------------------------------
# Every endpoint of the panel is named here once: its section (the level is «смотреть» for GET and «менять» for POST) and, for the dangerous
# actions, the right it needs on top. An endpoint missing from these tables is refused (403) and fails tests/test_roles.py.

OPEN = frozenset({
    "static", "login", "logout", "health", "invite_page",
    "login_reset_page",                                    # «Сбросить вход»: the one-time link (its own token, like an invitation)
    "account_photo", "stored_photo",                       # the photos Avito reads (a token in the address)
    "share_public", "share_photo",                         # the client's page of a link (its own token)
    "buyer_page", "buyer_photo", "buyer_want",             # the buyer's page of a B2B client's set (routes_client_share: its own token)
    "vk_hook",                                             # VK's callbacks (their own secret)
    "avito_hook",                                          # Avito's messenger webhook (a secret in the address)
    "telegram_hook", "max_hook",                           # the bot's webhooks of Telegram and Max (a secret in the address and in their header)
    "agent_jobs", "agent_fail", "agent_ref", "agent_result", "agent_copy_upload", "agent_copies_todo", "agent_review_sheet",   # bearer token
    "agent_work", "agent_run_done",
    "market_intake",                                       # the prices of the competitors (routes_market): its own bearer token
    "channel_feed_public",                                 # the file of an added channel of «Каналы продаж» (its own token in the address)
    "site_api.health", "site_api.callbacks", "site_api.leads", "site_api.notices", "site_api.unknown",
    "site_api.catalog", "site_api.catalog_changes", "site_api.catalog_item", "site_api.offers", "site_api.points", "site_api.wheels", "site_api.orders_quote",
    "site_api.orders_create", "site_api.orders_changes", "site_api.order_get", "site_api.order_cancel",
    "site_api.order_patch", "site_api.clients_upsert", "site_api.cars",                                                   # the site of the shop (routes_site): its own bearer key
})
SECTION_OF = {}
for _section, _endpoints in {
    "home": ("index", "analytics_page"),
    "orders": ("orders_page", "order_card_page", "order_oth_back", "order_storage_back", "order_arrived_message", "order_arrived_told", "order_merge_page", "order_merge", "order_unmerge", "order_chain_link", "order_chain_unlink", "order_again", "client_new_order", "order_oth_agreed", "order_oth_unagree", "order_oth_buyer", "order_oth_take", "order_oth_untake", "order_oth_at_point", "order_ad_position", "order_delete", "order_return_undo", "order_done_empty_note", "order_item_delete", "order_item_update", "order_item_purchase", "order_item_purchase_reset", "order_item_sale_mark", "order_item_add", "order_move",
               "order_note", "order_sale", "order_sale_reverse", "order_save", "order_autosave", "order_point_sale", "order_task_run", "order_task_skip", "order_task_send",
               "order_messages_send",
               "order_want_delete", "order_want_update", "order_want_add", "orders_export_file", "orders_inbox_page", "orders_dispute_confirm", "orders_dispute_dismiss",
               "order_item_find", "order_new_page", "order_new", "order_blank", "orders_bulk_page", "orders_bulk_check",
               "orders_bulk_run", "orders_bulk_undo_page", "orders_bulk_undo_run", "orders_cleanup_page", "orders_cleanup_run", "orders_empty_delete", "orders_km_mark_page", "orders_km_mark_run",
               "orders_bulk_tag", "orders_bulk_responsible", "orders_bulk_delete",    # the side panel of «Список» in «Новый вид»
               "deleted_page", "deleted_restore", "orders_webmim_page", "order_webmim_link", "order_webmim_create", "order_webmim_resolve", "order_webmim_cabinet",
               "order_tochki_placed", "order_delivery_tomorrow",           # «Заказ поставщику» (order_supplier)
               "catalog_wait"),                                    # «В лист ожидания» of the catalog makes an order: the right of a new order
    "chats": ("chats_page", "chat_assign", "chat_items_add", "chat_create_deal", "chat_delete", "chat_link", "chat_send", "chat_send_image", "chat_stage", "chat_status",
              "chat_unlink", "chat_wait", "chat_handoff", "chat_take", "chats_merge", "chats_refresh", "share_create", "share_list", "share_price", "share_revoke",
              "share_created", "share_new"),
    "alerts": ("alerts_page", "alerts_ack", "alerts_order_ack", "alerts_purchase_ack", "alerts_critical_ack", "alerts_feed", "alerts_go", "alerts_take", "alerts_accept_all", "alerts_bulk"),
    "calls": ("calls_page", "call_record", "call_create_order", "call_handoff"),
    "clients": ("clients_page", "client_page", "client_save", "client_merge", "client_split_order", "client_split_chat",
                "clients_duplicates", "client_tag", "client_unmerge", "client_skip"),
    "catalog": ("price_changes_page", "purchase_changes_page", "price_changes", "feeds_page", "new_positions", "new_positions_seen", "mappings", "accept_confident", "confirm_brand", "export_mappings", "import_mappings",
                "confirm_model", "save_old_model_name", "catalog", "catalog_cancel", "catalog_item_page", "catalog_price_history", "catalog_own_below", "catalog_own_below_export", "supplier_sale_page", "supplier_sale_preview", "supplier_sale_apply", "supplier_sale_brands", "prices_bulk_page", "prices_bulk_preview", "prices_bulk_apply", "prices_export_page", "wheel_item_page", "wheel_catalog_photo", "catalog_market_switch", "catalog_market_token", "catalog_own_price", "catalog_own_price_bulk", "catalog_own_price_inline", "wheel_own_price", "wheel_feed_stage", "wheel_columns", "catalog_preview", "catalog_stage", "catalog_table", "brands", "oth_page", "oth_return", "oth_to_return",
                "pairs_page", "pairs_forget", "pairs_not_pair",    # «Пары поставщиков»: who sees the catalog sees it; «Забыть пару», «Это не пара» need «менять»
                "feed_update_page", "feed_update_confirm", "feed_update_fetch",
                "history_ads", "history_catalog", "photos_feed", "photos_frame_action", "photos_generate", "photos_priority", "photos_queue_switch", "photos_ref", "photos_review", "photos_switch"),
    "analytics": ("economics_page", "economics_brand", "economics_params", "economics_sales", "economics_sale_add", "economics_sales_export",
                  "economics_sale_new", "economics_sale_reverse", "economics_terms", "economics_avito_costs", "economics_funnel", "orders_report", "orders_settings_money",
                  "orders_report_export",
                  "ads_analytics_page"),        # «Аналитика рекламы» (the owner 2026-11-11): the owner and the partner, never a point
    "setup": ("draft", "draft_cancel", "draft_confirm", "catalog_review", "publish_result", "summary_toggle", "telegram_news_toggle",
              "settings_notify_channels", "settings_notify_channel_save", "settings_notify_channel_test", "settings_notify_channel_chat_ids",      # a draft shows the markups: the owner's
              "settings_notifications_page",               # «Настройки (общие) → Уведомления» (2026-12-24): only shown, as its pages
              "settings_page", "settings_notify_page", "settings_brands_page", "settings_brand_card", "settings_draft", "settings_pending", "settings_exclusions_page", "settings_pricing",
              "settings_brand_plan_cancel",                # «Отменить» a planned % of «Бренды и наценки»: as settings_pricing
              "settings_channels_page", "settings_channel_page", "settings_channel_export", "settings_channel_prices", "settings_channel_terms",
              "settings_categories_page", "settings_categories_save",   # «Категории товаров» (routes_categories, 2026-12-17)
              "settings_brands_old",                       # 2026-12-08: «Бренды и условия» of a channel; /settings/brands → «Общие настройки»
              "settings_channel_plan_cancel",              # «Каналы продаж» (routes_channels, 2026-12-07): who edits the markups
              "settings_channel_brands", "settings_channels_add", "settings_channel_rename", "settings_channel_switch",
              "settings_channel_delete",                   # 2026-12-08: own brands, more channels (an Avito account: the right «connections» too)
              "history", "history_rollback", "connections_page", "connections_add_account", "connections_account_brand_pricing", "connections_account_brands",
              "connections_account_check", "account_contact_name", "account_sheet_label", "account_problems_to", "account_responsible", "account_exclude_types", "connections_account_keys",
              "connections_account_live", "account_modes", "account_phone", "account_phone_source", "connections_account_photo_base",
              "connections_account_own_photos", "connections_account_photo_style", "connections_account_pricing", "connections_account_stock", "connections_account_title", "connections_avito_page",
              "connections_account_page", "connections_add_supplier", "connections_supplier_switch", "connections_excluded_brand", "connections_excluded_brands_bulk",
              "connections_excluded_size", "connections_telegram_page", "connections_telegram", "connections_telegram_test",
              "connections_telegram_user_chat", "connections_tochki_page", "connections_tochki", "connections_tochki_check",
              "connections_tochki_sample", "connections_webmim_page", "connections_webmim", "connections_webmim_check",
              "connections_webmim_orders", "connections_webmim_orders_check", "connections_oth_storages_refresh", "connections_oth_storages_save",
              "connections_oth_storages_find", "description_page", "description_save", "addresses_page",
              "addresses_save", "addresses_split", "point_rules", "connections_points_page", "connections_points_code", "connections_points_delete",
              "connections_points_save", "connections_vk_page", "connections_vk", "connections_vk_copy", "connections_openai_page", "connections_openai",
              "connections_openai_clear", "connections_sheet_page", "connections_sheet", "connections_sheet_check", "connections_sheet_resync",
              "photos_agent_token", "orders_settings_page", "orders_duty", "orders_return_task", "orders_reserve_words",
              "orders_command_delete", "orders_command_add", "orders_default_responsible", "orders_rule_delete", "orders_rule_toggle",
              "orders_rule_add", "orders_stage_delete", "orders_stage_shift", "orders_stage_update", "orders_stage_add",
              "orders_pipeline_add", "orders_pipeline_rename", "orders_pipeline_delete",     # «Воронки и этапы» (the owner 2026-12-01)
              "orders_templates_page", "orders_template_delete", "orders_template_samples", "orders_template_save",
              "orders_wait_autosend",                     # «Автоотправка предложений из листа ожидания»: the route lets the owner only
              "orders_bot_answer_delete", "orders_bot_answer_toggle", "orders_bot_answer_add", "orders_report_rates",
              "orders_bot_answers_page"),     # «Автоответы бота точкам» (⚙ «Продажи», 2026-12-24): as its forms
    "users": ("users_page", "users_invite", "users_role", "users_active", "users_invite_revoke",
              "users_login_reset", "users_login_reset_revoke",     # «Сбросить вход»: the owner only (EDIT of «Пользователи»)
              "users_shop_responsible",                 # «Ответственный за заказы клиентов» (shop_cart.RESPONSIBLE_KEY)
              "users_main_name",                        # «Имя основного входа» (users.MAIN_NAME_KEY)
              "users_card", "users_delete", "users_restore", "users_session_end", "users_sessions_end",   # the card of a person, «Удалить»,
              "users_security", "users_security_save", "users_shop_backup",    # the sessions, «Безопасность и входы», «Запасной» (users_admin, 2026-12-17)
              "users_sheet_label",                      # «Подпись в таблице заказов» of a person (users.SHEET_LABEL_PREF)
              "users_clients_page", "users_client_page", "users_client_save",     # the conditions of the clients
              "client_brands_save",                     # «Бренды клиента» (client_brands, 2026-12-17)
              "users_client_preview",                   # «Каталог глазами клиента»
              "client_terms_old_list", "client_terms_old_card", "client_terms_old_preview",   # the old addresses of the conditions (redirects)
              "b2b_page", "b2b_level_add", "b2b_level_remove", "b2b_requests_page", "b2b_request_accept", "b2b_request_reject",   # «B2B»
              "b2b_lead_page", "b2b_lead_in_work",       # «B2B → Заявки»: a lead of the site «Стать партнёром» (2026-12-07)
              "b2b_programs_page", "b2b_client_new_page", "b2b_client_create", "b2b_client_page", "b2b_client_save",   # (2026-12-07):
              "b2b_client_status", "b2b_contact_save", "b2b_contact_remove", "b2b_client_addresses", "b2b_address_save",   # the owner
              "b2b_address_remove", "b2b_address_default", "b2b_client_orders", "b2b_client_journal",   # changes, the partner looks
              "b2b_programs_save", "b2b_client_program", "b2b_program_models_save", "b2b_program_tier_save",   # «Программы» (b2b_program)
              "b2b_program_pin_save",                    # «Закрепить уровень» (2026-12-08)
              "b2b_companies_page", "b2b_company_new_page", "b2b_company_create", "b2b_company_page", "b2b_company_save",   # «Компании»
              "b2b_company_remove", "b2b_company_join", "b2b_company_leave", "b2b_member_add", "b2b_member_save",   # (b2b_groups, 2026-12-25)
              "b2b_member_active", "b2b_member_password", "b2b_member_remove", "b2b_company_restore", "b2b_companies_export",
              "b2b_kpi_page", "b2b_kpi_new_page", "b2b_kpi_create", "b2b_kpi_program_page", "b2b_kpi_save",   # «Программы (KPI)»
              "b2b_kpi_version_undo", "b2b_kpi_give", "b2b_kpi_refuse", "b2b_kpi_award_undo",   # (b2b_kpi, 2026-12-25)
              "b2b_kpi_writeoff", "b2b_kpi_writeoff_undo",
              "b2b_program_version_undo", "b2b_credit_limits_undo",   # «Отменить» a version of the levels / of the limits (2026-12-25)
              "b2b_methods_save", "b2b_address_confirm", "b2b_paid_mark", "b2b_cash_received", "b2b_cash_undo",   # «Как работает клиент», «подтверждён», «Ждут оплаты» (2026-12-10)
              "b2b_client_money", "b2b_money_deposit", "b2b_money_withdraw", "b2b_money_pay", "b2b_money_settle",   # «Оплаты» and
              "b2b_money_undo", "b2b_money_refund", "b2b_money_limit", "b2b_analytics_page", "b2b_credit_save",   # «Аналитика» (b2b_money, 2026-12-08)
              "b2b_referrals_page", "b2b_referral_settings_save", "b2b_referral_order", "b2b_referral_bind",   # «Передаёт»
              "b2b_referral_nothing", "b2b_referral_level_save", "b2b_referral_pay", "b2b_referral_undo",   # (b2b_referral, 2026-12-08)
              "b2b_settings_page", "b2b_settings_save", "b2b_stock_save", "b2b_rec_save", "b2b_made_save",   # «B2B → Настройки»: the phone of the client's panel (2026-12-08)
              "settings_roles_page", "settings_role_create", "settings_role_page", "settings_role_remove",
              "settings_user_perms_page", "settings_user_perms_save",   # «Роли и права» (routes_roles): the built-in owner only
              "settings_roles_table", "settings_roles_like", "settings_roles_reset",   # the rights of a role (2026-12-11)
              "settings_roles_person", "settings_roles_rename", "settings_roles_undo", "settings_roles_hide", "settings_roles_show",   # (2026-12-26)
              "points_history", "history_points",       # «История → Точки» (and its old address): the owner and the partner only
              "system_status"),                         # «История → Состояние системы» (system_status, 2026-12-24): the same
    "self": ("account_password_page", "account_password", "orders_list_columns",     # «Колонки» of the list of orders: one's own setting
             "orders_hint_fold",                        # «Что делать сейчас» folded: one's own setting
             "order_card_layout",                       # the columns of the order's card in «Новый вид»: one's own setting
             "ads_analytics_columns",                   # «Колонки» of «Аналитика рекламы»: one's own setting (routes_ads: who sees the page only)
             "search", "search_json",                   # the search of the top bar: every role; search.scope_for narrows what it finds
             "tour_done", "tour_again",                 # «Обзор» (panel/tour.py): one's own mark «пройден», every role
             "whatsnew_page",                           # «Что нового» (routes_whatsnew): every role, its own items
             "home_favorite",                           # «Избранное» (favorites, 2026-12-23): one's own setting, the office only
             "tasks_feed",                              # the sound of one's own tasks «Позвонить…» (order_call.sounds): read-only
             "settings_notify_mine",                    # «Мои уведомления» of «Настройки → Уведомления» (office_notify): one's own setting
             "settings_search", "settings_search_json",   # the search of «Настройки» (settings_hub): only what the person may open; a point and a client — 403
             "settings_section", "settings_sections"),   # the ⚙ of a section and «Все настройки разделов» (settings_hub, 2026-12-23): the same
    "mypoint": ("mypoint_page", "mypoint_handed", "mypoint_income", "mypoint_income_request", "mypoint_income_cash", "mypoint_action", "mypoint_feed", "mypoint_handoff_cancel",
                "mypoint_handover_cancel",              # «Отменить передачу» of a request (chat_handover, 2026-12-05)
                "mypoint_not_taken",                    # «Водитель не забрал» of «Сегодня возврат!» (oth_point_return, 2026-11-12)
                "mypoint_oth_sale",                     # the window of «Продать» of a record on «На ОТХ» (oth_point_sale, ТЗ part D)
                "mypoint_partial_arrive",               # «Получил частично» (order_arrive, 2026-12-20)
                "mypoint_partial"),                     # «Частично»: the partial issue (order_partial, №78)
    "shop": ("shop_page", "shop_photo", "shop_export_file", "shop_orders_export",         # «Каталог для клиента»: the client's only (its photos through our server)
             "shop_cart_add", "shop_cart_page", "shop_cart_set", "shop_checkout", "shop_orders_page", "shop_order_page",   # its cart, its orders,
             "shop_profile_page", "shop_profile_save",                                                               # its profile,
             "shop_columns", "shop_filters_view",                                                                    # «Колонки», «Вид 1 / Вид 2»,
             "shop_order_cancel",                                                                                    # its early order cancelled
             "shop_address_request",                                                                                 # «Заявка на адрес» (B2B)
             "shop_share_new", "shop_share_create", "shop_shares_page", "shop_share_revoke", "shop_share_phone", "shop_prices_page", "shop_prices_save", "shop_requests_page", "shop_request_status", "shop_request_order", "shop_calc",
             "shop_issue_page", "shop_issue_action", "shop_income_page", "shop_income_cash",   # «Выдача», «Доход» (2026-12-10); «Поделиться», «Управление ценами», «Заявки покупателей» (2026-12-08)
             "shop_wheels_page", "shop_wheels_cart_add", "shop_wheels_photo",                                  # «Диски» (b2b_wheels, 2026-12-17)
             "shop_company_page", "shop_point_switch", "shop_refer_page", "shop_look_page", "shop_look_save"),                                                         # «Мои точки» of the owner of a B2B company (b2b_groups, 2026-12-25)
}.items():
    for _endpoint in _endpoints:
        SECTION_OF[_endpoint] = _section
SECTION_OF.update(tasks_page="orders", task_new="orders", task_close="orders", tasks_bulk="orders")
SECTION_OF["avito_prices_page"] = "setup"     # «Товар и цены → Цены и наценки Авито» (2026-12-23, step 6): as «Каналы продаж»; links only
SECTION_OF.update(handovers_page="chats", handover_take="chats", handover_order="chats", handover_nothing="chats")   # «Переданные точками» (2026-12-05)      # «Задачи» (routes_tasks, 2026-10-31): «менять» to set
SECTION_OF.update(orders_km_page="orders", orders_km_export="orders", orders_km_mark_ids="orders", orders_km_skip="orders", orders_km_unskip="orders")   # «Списание КМ» (routes_km, 2026-12-07)
SECTION_OF.update(orders_km_file_make="orders", orders_km_answer_upload="orders", orders_km_file_page="orders", orders_km_file_layout="orders",
                  orders_km_file_download="orders", orders_km_file_source="orders", orders_km_file_sent="orders",
                  orders_km_file_unsend="orders")   # «Списание КМ → Файлы» (routes_km, km_files, stage 2)
SECTION_OF.update(orders_km_done_export="orders", orders_km_unmark="orders", orders_km_file_delete="orders")   # «Списание КМ → Списано», «Удалить» (2026-12-08)
SECTION_OF.update(orders_km_schedule_add="orders", orders_km_schedule_toggle="orders", orders_km_schedule_delete="orders",
                  orders_km_settings="orders", orders_km_mail="orders", orders_km_columns="orders", orders_km_file_now="orders",
                  orders_km_edited_upload="orders", orders_km_brands="orders", orders_km_edited_page="orders", orders_km_edited_confirm="orders")   # «Списание КМ → Расписание и отправка» (km_auto, stage 3)
SECTION_OF.update(calendar_page="orders")                        # «Календарь» (routes_calendar, 2026-12-01): only reads, «смотреть»
# «Сообщения» (routes_team, ТЗ №82, 2026-12-04): «смотреть» reads one's own chats, «менять» writes; groups: the right «team» (team_chat)
TEAM_PAGES = frozenset({"team_page", "team_chat_page", "team_messages", "team_direct", "team_group_new", "team_send", "team_member_add",
                        "team_member_remove", "team_mute", "team_settings", "team_file"})
SECTION_OF.update({name: "team" for name in TEAM_PAGES})
# «Команда → Новости для панелей» (routes_panel_news, 2026-12-27): the office with the function «panel_news» (the views check it for a GET too,
# never a point); what a point, a client or a driver opens and closes is one's own news only («self», the handler checks whose)
SECTION_OF.update({name: "team" for name in ("team_news_page", "team_news_new", "team_news_card", "team_news_edit", "team_news_check", "team_news_save",
                                              "team_news_bulk", "team_news_export", "team_news_report_export")})
PANEL_NEWS_PAGES = frozenset({"panel_news_page", "panel_news_seen", "panel_news_close"})
SECTION_OF.update({name: "self" for name in PANEL_NEWS_PAGES})
# «Доставки» (routes_delivery, the owner 2026-12-17, the mockup 5): the office's runs under «Заказы» («смотреть» looks, «менять» puts the
# orders on a run); the driver's own panel under «Панель водителя» (DRIVER_PAGES: his own rows only, the handler checks)
SECTION_OF.update({name: "orders" for name in ("deliveries_page", "deliveries_assign", "deliveries_shift", "deliveries_remove", "deliveries_seen",
                                                "deliveries_drop")})
DRIVER_OWN_PAGES = frozenset({"driver_page", "driver_stop", "driver_picked", "driver_delivered", "driver_partial", "driver_partial_unload", "driver_money_take",
                              "driver_money_page", "driver_partial_issue", "driver_car_page", "driver_car_drop", "driver_expense_add"})
SECTION_OF.update({name: "driver" for name in DRIVER_OWN_PAGES})
# «Чаты → Точки / Клиенты B2B» (routes_messenger, 2026-12-17): the office's under «Чаты» (the handler refuses a point and a client); the
# window of a point (its own dialog only) and of a B2B client (its own only)
MSGR_POINT_PAGES = frozenset({"mypoint_msgr", "mypoint_msgr_messages", "mypoint_msgr_send", "mypoint_msgr_file"})
MSGR_CLIENT_PAGES = frozenset({"shop_msgr", "shop_msgr_messages", "shop_msgr_send", "shop_msgr_file"})
SECTION_OF.update({name: "chats" for name in ("msgr_points", "msgr_clients", "msgr_all", "msgr_chat", "msgr_messages", "msgr_send",
                                              "msgr_responsible", "msgr_task", "msgr_file", "msgr_settings_save")})
SECTION_OF.update({name: "mypoint" for name in MSGR_POINT_PAGES})
SECTION_OF.update({name: "shop" for name in MSGR_CLIENT_PAGES})
# «Поля и задачи» (routes_fields, the owner 2026-12-02): the settings are «Настройка» (the admin changes, the partner looks); the values
# of a card as the card: an order's «Заказы», a client's «CRM» (never a point: not in POINT_PAGES)
SECTION_OF.update(orders_fields_page="setup", orders_field_save="setup", orders_field_shift="setup", orders_task_type_save="setup",
                  order_fields_save="orders", client_fields_save="clients")
# «Тик-Так» (routes_tiktak): «Настройка» to look; the own automations — the function «tiktak_edit» (administrator and partner by default, 2026-12-25), the hours of letters — the administrator
SECTION_OF.update(tiktak_page="setup", tiktak_form="setup", tiktak_save="setup", tiktak_switch="setup", tiktak_copy="setup", tiktak_delete="setup", tiktak_mail_hours="setup", tiktak_bulk="setup")
# «Подключения → Сайт» (routes_site, 2026-12-07): «Настройка»; the key and the settings — the right «connections» (the administrator).
# The status of a request of the site — as a task (the office: routes_site checks may_take); «Позвонили клиенту» — «Заказы», never a point.
SECTION_OF.update(connections_site_page="setup", connections_site="setup", connections_site_key="setup", connections_site_key_revoke="setup",
                  connections_site_hook_secret="setup", connections_site_filters="setup",
                  site_callback_status="orders", order_notice_call="orders")
# The bot-seller (routes_bot, 2026-12-08): «Подключения → Боты» — «Настройка», the writes the right «connections» (the administrator);
# «Чаты → Бот» — «Чаты» of the office (routes_bot refuses a point), an answer by hand — the right «send».
SECTION_OF.update(connections_bots_page="setup", connections_bots="setup", connections_bots_tg_token="setup", connections_bots_tg_on="setup",
                  connections_bots_tg_off="setup", connections_bots_tg_route="setup", connections_bots_tg_check="setup", connections_bots_max_token="setup", connections_bots_max_on="setup",
                  connections_bots_max_off="setup", chats_bot_page="chats", chats_bot_send="chats",
                  connections_bots_setup_page="setup", connections_bots_setup="setup",
                  connections_bots_cars_page="setup", connections_bots_cars="setup", connections_bots_cars_import="setup")
SECTION_OF.update(finance_dash_export="analytics", ads_analytics_export="analytics", points_payouts_export="analytics")   # «Выгрузить» (export_any): as their pages
SECTION_OF.update(points_analytics_export="analytics", economics_export="analytics", economics_funnel_export="analytics",
                  analytics_export=SECTION_OF.get("analytics_page", "home"))      # «Выгрузить» of «Аналитика» (2026-12-16): as their pages
SECTION_OF.update(catalog_export_file="catalog", clients_export_file="clients", b2b_export_file=SECTION_OF["b2b_page"], b2b_waiting_export=SECTION_OF["b2b_page"], stock_export_file="catalog", reviews_export_file="analytics")   # «Выгрузить» (export_any, 2026-12-10): as their pages
SECTION_OF.update(stock_page="catalog", stock_own_place="catalog", stock_own_move="catalog",   # «Остатки по местам» (routes_stock, 2026-12-02):
                  settings_modules_page="setup")               # moves of «Свой склад» — «менять» in «Товар и фид»; «Модули» — «Настройка»
SECTION_OF.update(settings_modules_switch="setup")               # «Модули» (modules_hub, 2026-12-12): the switch checks the right of its own form
SECTION_OF.update(catalog_oth_manual="orders")                   # «Свой остаток (ОТХ)» of the catalog card (2026-11-03): stock of OTH, NEEDS below
SECTION_OF.update(tire_spec_save="orders")                       # «Вес и объём» of the catalog card (tire_spec, 2026-12-04): the office
SECTION_OF.update(order_partial_issue="orders", order_rest_confirm="orders", order_tk_pay="orders")                  # «Частичная выдача» of the card (order_partial, №78, 2026-12-03)
SECTION_OF.update(order_pipeline_move="orders")                    # «Перенести в воронку» of the card (2026-12-01)
SECTION_OF.update(order_channel_set="orders", orders_bulk_channel="orders", orders_bulk_pipeline="orders")   # «Канал продажи», «B2B» (2026-12-04)
SECTION_OF.update(order_unsent_by_hand="orders")                 # «Не дошло клиенту» → «Отправил вручную» (routes_unsent, 2026-10-31)
SECTION_OF.update(order_item_mim="orders", order_item_mim_extra="orders")    # «Заказы WebMIM» (routes_order_webmim, 2026-11-07)
SECTION_OF.update(order_autosend_add="orders", order_autosend_update="orders", order_autosend_cancel="orders")   # «Автосообщение клиенту»
SECTION_OF.update(order_intercity_save="orders", order_label_upload="orders", order_label_delete="orders",    # «Доставка в другой город»
                  order_label_file="orders")                                                                   # (routes_intercity, 2026-11-02)
# «Товарный чек» (routes_receipt, the owner 2026-11-13): who sees the money of the order (the routes check «money» themselves too);
# the send to the client's chat needs «отправлять клиенту», the seller's fields of «Настройки заказов» are changed by who sees the money
SECTION_OF.update(order_receipt_file="orders", order_receipt_send="orders", order_receipt_kept="orders", orders_receipt_settings="orders",
                  orders_receipt_settings_save="orders")
SECTION_OF.update(ui_new_page="setup",                           # «Новый вид» (routes_design, 2026-11-02): the owner changes, the partner looks
                  as_point_start="self", as_point_stop="self",   # «Работать как …»: check_access lets them by AS_POINT_PAGES
                  as_client_start="self", as_driver_start="self", work_as_page="self")
# the dangerous actions: the right is needed on top of «менять» in the section (POST only)
NEEDS = {"order_item_purchase": "money", "order_item_purchase_reset": "money", "order_item_sale_mark": "money", "supplier_sale_page": "money", "supplier_sale_preview": "money", "supplier_sale_apply": "money", "supplier_sale_brands": "money", "prices_bulk_page": "money", "prices_bulk_preview": "money", "prices_bulk_apply": "money", "prices_export_page": "money", "catalog_price_history": "money", "catalog_own_below": "money", "catalog_own_below_export": "money", "catalog_own_price": "money", "catalog_own_price_bulk": "money", "catalog_own_price_inline": "money", "wheel_own_price": "money", "catalog_market_token": "money", "catalog_market_switch": "money", "order_delete": "delete", "chat_delete": "delete", "deleted_restore": "delete",
         "orders_bulk_check": "bulk", "orders_bulk_run": "bulk", "orders_bulk_tag": "bulk", "orders_bulk_responsible": "bulk", "orders_bulk_delete": "delete", "orders_bulk_undo_run": "bulk", "orders_cleanup_run": "bulk", "orders_empty_delete": "delete", "orders_km_mark_page": "supplier", "orders_km_mark_run": "supplier", "chats_merge": "bulk",
         "draft_confirm": "publish", "feed_update_confirm": "publish", "pairs_forget": "publish", "pairs_not_pair": "publish", "feed_update_fetch": "publish", "history_rollback": "publish",
         "connections_account_live": "publish", "connections_account_stock": "publish",
         "order_sale_reverse": "delete", "order_webmim_create": "supplier", "order_webmim_resolve": "supplier", "order_webmim_cabinet": "supplier", "order_tochki_placed": "supplier",
         "order_arrived_message": "send",                 # it prepares a message to the client: who may send them (review 2026-10-30)
         "order_oth_agreed": ("supplier", "oth_return"),  # «Согласовано с поставщиком»: the owner, the partner and the operator (2026-12-04)
         "order_oth_unagree": "supplier",                 # «Отменить согласование»: the same people (the lead 2026-10-30)
         "order_oth_buyer": ("supplier", "oth_return"),   # «Есть покупатель — проверить в MIM»: as «Согласовано» (oth_buyer, 2026-12-08)
         "chat_send": "send", "chat_send_image": "send", "order_task_send": "send", "order_messages_send": "send", "orders_dispute_confirm": "send", "orders_dispute_dismiss": "send", "share_new": "send",
         "share_create": "send"}
SECTION_OF.update(connections_account_price_push="setup")       # «Цены сразу через API» (price_push, 2026-11-03): the owner, like «Остатки»
NEEDS.update(connections_account_price_push="publish")
NEEDS.update(connections_bots="connections", connections_bots_tg_token="connections", connections_bots_tg_on="connections",
             connections_bots_tg_off="connections", connections_bots_tg_route="connections", connections_bots_tg_check="connections", connections_bots_max_token="connections", connections_bots_max_on="connections",
             connections_bots_max_off="connections", chats_bot_send="send", connections_bots_setup="connections",
             connections_bots_cars="connections", connections_bots_cars_import="connections")
NEEDS.update(orders_km_mark_ids="supplier", orders_km_skip="supplier", orders_km_unskip="supplier")
NEEDS.update(orders_km_file_make="supplier", orders_km_answer_upload="supplier", orders_km_file_layout="supplier",
             orders_km_file_sent="supplier", orders_km_file_unsend="supplier")   # «Списание КМ → Файлы»: make, upload, «Отправил», undo   # «Списание КМ» (routes_km): mark / take out — the owner and the partner (as km_mark); look: routes_km.LOOK
NEEDS.update(orders_km_unmark="supplier", orders_km_file_delete="supplier")   # «Снять отметку», «Удалить» файл: the owner and the partner (2026-12-08)
NEEDS.update(orders_km_schedule_add="supplier", orders_km_schedule_toggle="supplier", orders_km_schedule_delete="supplier",
             orders_km_settings="supplier", orders_km_mail="supplier", orders_km_columns="supplier", orders_km_file_now="supplier",
             orders_km_edited_upload="supplier", orders_km_brands="supplier", orders_km_edited_confirm="supplier")   # «Списание КМ → Расписание и отправка»: the owner and the partner
NEEDS.update(connections_site="connections", connections_site_key="connections", connections_site_key_revoke="connections",
             connections_site_hook_secret="connections", connections_site_filters="connections")
# «Остатки на Авито» (avito_stock, the owner 2026-12-01): who switches it; the check only reads, a send is a write to Avito
SECTION_OF.update(connections_stock_page="setup", connections_stock_check="setup", connections_stock_push="setup", connections_stock_accounts="setup")
NEEDS.update(connections_stock_check="publish", connections_stock_push="publish", connections_stock_accounts="publish")
NEEDS.update(order_channel_set="money", orders_bulk_channel="money",      # «Канал продажи» moves the profit between the participants: money
             orders_bulk_pipeline="bulk")                              # «Перенести в воронку» of the selected (2026-12-04)
NEEDS.update(order_autosend_add="send", order_autosend_update="send", order_autosend_cancel="send")   # a message to the client (routes_autosend)
NEEDS.update(order_receipt_send="send", order_receipt_file="money", orders_receipt_settings_save="money")   # «Товарный чек»
# «Собрать фид сейчас» (feed_now, 2026-11-03): the owner and the partner (the lead's task) — exactly those who have «orders» to change and
# the right «supplier»; the partner has no «publish» and only looks at the catalog
# «Выплаты точкам» (ТЗ 95, routes_point_payouts): the ledger is the money's (analytics); «Рассчитан» writes: «orders» with the money right
SECTION_OF.update(points_payouts_page="analytics", points_analytics_page="analytics", points_payouts_settle="orders", points_payouts_unsettle="orders", points_payouts_adjust="orders",
                  points_payouts_request_close="orders", points_payouts_bulk="orders", order_arrival_back="orders")
NEEDS.update(points_payouts_settle="money", points_payouts_unsettle="money", points_payouts_adjust="money", points_payouts_request_close="money",
             points_payouts_bulk="money", order_arrival_back="money")
SECTION_OF.update(points_payouts_close_page="analytics", points_payouts_close="orders", points_payouts_close_cancel="orders")   # «Закрыть расчёт по дату»
NEEDS.update(points_payouts_close="money", points_payouts_close_cancel="money")
SECTION_OF.update(points_payouts_adjust_preview="analytics", points_payouts_adjust_cancel="orders", points_payouts_adjust_restore="orders")   # «Корректировка»
NEEDS.update(points_payouts_adjust_cancel="money", points_payouts_adjust_restore="money")
SECTION_OF.update(points_payouts_cash_confirm="orders", points_payouts_cash_cancel="orders")    # «Снятия с кассы» (point_cash): the money right
NEEDS.update(points_payouts_cash_confirm="money", points_payouts_cash_cancel="money")
# «Уведомления точек» and «Сводки» (routes_point_notify, the owner 2026-11-25): the point its own (POINT_PAGES); the office looks and
# switches on «Настройки → Уведомления» (forms to /points/notify; «Заказы»: «смотреть» to look, «менять» to switch — the observer looks only)
SECTION_OF.update(mypoint_notify="mypoint", mypoint_notify_tasks="mypoint", mypoint_notify_ask="mypoint", mypoint_notify_answer="mypoint", mypoint_notices="mypoint",
                  mypoint_notice_task="mypoint", points_notify="orders",
                  settings_notify_page="orders")     # «Настройки → Уведомления» holds «Уведомления точек» (2026-11-26): «Заказы» opens it; the summary needs «Настройка»
# «Шаблоны сообщений»: the texts that go by themselves (message_texts) — changed, reset and previewed by the owner and the partner (the owner
# 2026-12-01): «Заказы» to change with the right «supplier» (exactly those two); the page stays «Настройка», the switch of the waitlist the owner's
SECTION_OF.update(orders_text_save="orders", orders_text_reset="orders", orders_text_preview="orders", orders_text_switch="orders")
NEEDS.update(orders_text_save="supplier", orders_text_reset="supplier", orders_text_preview="supplier", orders_text_switch="supplier")   # «Отправлять / Выключено» (ТЗ 108)
# «Отзывы» (routes_reviews, the owner 2026-12-01): the page is the analytics' (the owner and the partner), the writes «orders» with the right
# «supplier» (exactly those two; answers go to Avito); each view checks the role itself, «Автозапрос отзывов» the owner only
SECTION_OF.update(reviews_page="analytics", reviews_refresh="orders", reviews_account_save="orders", reviews_accounts_save="orders", reviews_answer="orders",
                  reviews_answer_delete="orders", reviews_link="orders", reviews_template_save="orders", reviews_template_delete="orders",
                  reviews_ask_settings="orders", reviews_ask_auto="orders")
NEEDS.update(reviews_refresh="supplier", reviews_account_save="supplier", reviews_accounts_save="supplier", reviews_answer="supplier", reviews_answer_delete="supplier",
             reviews_link="supplier", reviews_template_save="supplier", reviews_template_delete="supplier", reviews_ask_settings="supplier",
             reviews_ask_auto="supplier")
# the mock-up 2026-12-03: «Верно»/«Не тот», the reviews of Yandex Maps, «Попросить» by a person — the same rights as the other writes
_REVIEW_WRITES = ("reviews_links", "reviews_yandex_add", "reviews_yandex_edit", "reviews_yandex_delete", "reviews_yandex_answer",
                  "reviews_yandex_link", "reviews_ask_send", "reviews_ask_call")
SECTION_OF.update({name: "orders" for name in _REVIEW_WRITES})
NEEDS.update({name: "supplier" for name in _REVIEW_WRITES})
SECTION_OF.update(feed_update_now="orders")
NEEDS.update(feed_update_now="supplier")
# «На возврат» of a position on the page «На ОТХ» (the owner 2026-11-07): the owner and the partner, as «Согласовано с поставщиком»; the page itself
# stays the catalog's, «Вернуть поставщику» stays the owner's
SECTION_OF.update(oth_to_return="orders", oth_cancel_return="orders")
NEEDS.update(oth_to_return="supplier", oth_cancel_return="supplier")
# the act of a return as a file (oth_return_act, the owner 2026-11-12): attached and deleted by the owner and the partner, as «На возврат»
# above; the office downloads it with «Заказы», the point its own point's from «Рабочее место» (routes_mypoint checks the point)
SECTION_OF.update(oth_return_act_upload="orders", oth_return_act_delete="orders", oth_return_act_file="orders", mypoint_return_act="mypoint")
NEEDS.update(oth_return_act_upload=("supplier", "oth_return"), oth_return_act_delete="supplier")    # the act: the operator too (2026-12-04)
# one act for several orders of a point (oth_point_return.act_for_orders, E3 of 2026-11-12): the same people, as «Согласовано» and the act
SECTION_OF.update(oth_return_act_orders="orders")
NEEDS.update(oth_return_act_orders=("supplier", "oth_return"))         # «Согласованы» of several orders: the operator too (2026-12-04)
SECTION_OF.update(oth_sent_back="orders")                     # «Вернули поставщику» of /oth: as the act of several orders (2026-11-22)
NEEDS.update(oth_sent_back=("supplier", "oth_return"))       # and the operator (users.RIGHTS «oth_return», 2026-12-04)
# «Изменить цену просмотра» of «Аналитика рекламы» (ads_bid_set, the owner 2026-11-13): the owner and the partner. The window is the
# analytics' (the money right); the writes are in «orders» with the money right, as the partner changes nothing in «analytics»; each view
# checks the role itself as well (routes_ads_bid)
SECTION_OF.update(ads_bid_page="analytics", ads_bid_set_price="orders", ads_bid_undo="orders", ads_bid_threshold="orders")
NEEDS.update(ads_bid_set_price="money", ads_bid_undo="money", ads_bid_threshold="money")
# «Настройки → Условия расчёта» (routes_calc_terms, the owner 2026-11-30): the owner and the partner, as «Изменить цену просмотра» above
SECTION_OF.update(settings_calc_terms_page="analytics", settings_calc_terms_add="orders")
NEEDS.update(settings_calc_terms_add="money")
# «Пересчитать продажи с 01.12» (terms_recount, the owner 2026-12-03): the owner only (the views check the role), as the page above
SECTION_OF.update(settings_calc_terms_recount_page="analytics", settings_calc_terms_recount="orders",
                  settings_calc_terms_recount_undo_page="analytics", settings_calc_terms_recount_undo="orders")     # «Отменить пересчёт»
NEEDS.update(settings_calc_terms_recount="money", settings_calc_terms_recount_undo="money")
SECTION_OF.update(settings_calc_terms_general="orders", settings_calc_terms_general_undo="orders")   # «ЕЖ для всех товаров» (2026-12-24):
NEEDS.update(settings_calc_terms_general="money", settings_calc_terms_general_undo="money")             # the owner only, as the recount
# «Аналитика → Финансы» (routes_finance, the owner 2026-11-30): the pages are the analytics' (the money right), the writes «orders» with the
# money right, as «Выплаты точкам»; each view checks the role (owner, partner) itself as well
SECTION_OF.update(finance_page="analytics", finance_card_page="analytics", finance_expense_save="orders", finance_expense_delete="orders",
                  finance_card_save="orders", finance_card_delete="orders")
NEEDS.update(finance_expense_save="money", finance_expense_delete="money", finance_card_save="money", finance_card_delete="money")
# «Получатели денег» (finance_recipients, the owner 2026-12-12): as «Получено на карту»; the views let the administrator only
SECTION_OF.update(finance_recipients_save="orders", finance_recipients_add="orders", finance_recipients_remove="orders")
NEEDS.update(finance_recipients_save="money", finance_recipients_add="money", finance_recipients_remove="money")
SECTION_OF.update(finance_file_page="analytics", finance_file_open="analytics", finance_file_upload="orders", finance_file_calc="orders",
                  finance_file_save="orders", finance_file_delete="orders")             # «Расчёт по файлу»: as the rest of «Финансы»
NEEDS.update(finance_file_upload="money", finance_file_calc="money", finance_file_save="money", finance_file_delete="money")
# «Финансы → Раздел прибыли» (routes_finance_split, the owner 2026-11-30): as the rest of «Финансы»
SECTION_OF.update(finance_split_page="analytics", finance_split_settings="analytics", finance_split_period="analytics",
                  finance_split_act="analytics", finance_split_import_open="analytics", finance_split_settings_save="orders",
                  finance_split_close="orders", finance_split_adjust="orders", finance_split_adjust_delete="orders",
                  finance_split_import="orders", finance_split_import_apply="orders", finance_split_import_cancel="orders",
                  finance_advance_save="orders", finance_advance_delete="orders", finance_split_repeats="analytics",
                  finance_split_repeat_choose="orders", finance_split_repeat_undo="orders")      # «Повтор импорта» (2026-12-24)
SECTION_OF.update(finance_close_page="analytics", finance_close_do="orders")      # «Закрыть период по шагам» (2026-12-25)
NEEDS.update(finance_close_do="money")
SECTION_OF.update(finance_split_points_late="orders")      # «Учесть в следующем периоде» (2026-12-26): as the corrections of the section
NEEDS.update(finance_split_points_late="money")
NEEDS.update(finance_split_repeat_choose="money", finance_split_repeat_undo="money")
NEEDS.update(finance_split_settings_save="money", finance_split_close="money", finance_split_adjust="money", finance_split_adjust_delete="money",
             finance_split_import="money", finance_split_import_apply="money", finance_split_import_cancel="money", finance_advance_save="money",
             finance_advance_delete="money")
# «Финансы → Журнал операций, ДДС» (routes_finance_ledger, the owner 2026-11-30): as the rest of «Финансы»
SECTION_OF.update(finance_ledger_page="analytics", finance_ledger_file="analytics", finance_ledger_export="analytics", finance_dds_page="analytics",
                  finance_dds_export="analytics", finance_split_export="analytics", finance_ledger_save="orders", finance_ledger_bulk="orders",
                  finance_ledger_delete="orders", finance_dds_open="orders", finance_dds_open_delete="orders", finance_dds_settings="orders")
NEEDS.update(finance_ledger_save="money", finance_ledger_bulk="money", finance_ledger_delete="money", finance_dds_open="money",
             finance_dds_open_delete="money", finance_dds_settings="money")
# «Финансы → Деньги» (routes_money, the owner 2026-12-15): the page as the rest of «Финансы»; «Сдал в кассу» — the function «cash_handover»
# (the administrator by default); the settings of the money — the administrator (the view checks the role)
SECTION_OF.update(finance_money_recipients="analytics", finance_money_page="analytics", money_handover_add="analytics", money_handover_cancel="analytics",
                  money_settings_save="orders")
NEEDS.update(money_settings_save="money", money_handover_add="money", money_handover_cancel="money")
# «Вернули клиенту» (money_refund, the owner 2026-12-16): the function «cash_refund» (the administrator by default); the page — as «Деньги»
SECTION_OF.update(money_refund_page="analytics", money_refund_add="analytics", money_refund_cancel="analytics")
NEEDS.update(money_refund_add="money", money_refund_cancel="money")
# «Аналитика → Дашборд» (routes_finance_dash, the owner 2026-11-30): as the rest of «Финансы»
SECTION_OF.update(finance_dash_page="analytics", finance_dash_settings="orders")
NEEDS.update(finance_dash_settings="money")
# «Финансы → Отчёт за период» (routes_period_report, the owner 2026-12-01): as the rest of «Финансы»
SECTION_OF.update(finance_report_page="analytics", finance_report_view="analytics", finance_report_act="analytics",
                  finance_report_saved_act="analytics", finance_report_cards="analytics", finance_report_saved_cards="analytics",
                  finance_report_issue="orders", finance_report_close="orders", finance_report_settle="orders",
                  finance_report_settle_undo="orders", finance_report_settings="orders", finance_report_send="orders")
NEEDS.update(finance_report_issue="money", finance_report_close="money", finance_report_settle="money", finance_report_settle_undo="money",
             finance_report_settings="money", finance_report_send="money")
# «Письма поставщику» (routes_supplier_mail, the owner 2026-12-08): «Подключения → Почта» — the administrator (the right «connections» by the
# prefix below); the templates, «Написать поставщику», «Отправить файл письмом», «Повторить» — the owner and the partner («supplier»)
SECTION_OF.update(connections_mail_page="setup", connections_mail_check="setup", connections_mail_forget="setup",
                  connections_mail_sender_add="setup", connections_mail_sender_save="setup", connections_mail_sender_switch="setup",
                  connections_mail_recipient_add="setup", connections_mail_recipient_save="setup", connections_mail_recipient_switch="setup",
                  connections_mail_defaults="setup",   # several boxes, the book of recipients, the defaults (mail_book, 2026-12-09)
                  supplier_mail_templates_page="orders", supplier_mail_template_save="orders", supplier_mail_template_reset="orders",
                  supplier_mail_template_switch="orders", order_supplier_mail_page="orders", order_supplier_mail_send="orders",
                  orders_km_file_mail_page="orders", orders_km_file_mail="orders", supplier_mails_page="orders", supplier_mail_retry="orders")
NEEDS.update(supplier_mail_template_save="supplier", supplier_mail_template_reset="supplier", supplier_mail_template_switch="supplier",
             order_supplier_mail_send="supplier", orders_km_file_mail="supplier", supplier_mail_retry="supplier")
# «Работа с поставщиком» (routes_supplier_work, the owner 2026-12-24): the group of «Списание КМ», «Возвраты», «Письма», «Шаблоны»; the
# former addresses lead to the new ones. «Возвраты» and the own templates: the owner and the partner («supplier»), never a point
SECTION_OF.update(supplier_work_page="orders", supplier_returns_page="orders", supplier_returns_schedule="orders", supplier_returns_draft="orders",
                  supplier_returns_draft_page="orders", supplier_returns_send="orders", supplier_returns_drop="orders",
                  supplier_returns_agree="orders", supplier_returns_taken="orders", supplier_mail_templates_old="orders",
                  supplier_mails_old="orders", supplier_mail_template_new="orders", supplier_mail_template_delete="orders")
NEEDS.update(supplier_returns_schedule="supplier", supplier_returns_draft="supplier", supplier_returns_send="supplier",
             supplier_returns_drop="supplier", supplier_returns_agree="supplier", supplier_returns_taken="supplier",
             supplier_mail_template_new="supplier", supplier_mail_template_delete="supplier")
# «Работа с поставщиком → Адресаты» (mail_book, the owner 2026-12-25): the same office people as «Возвраты»
SECTION_OF.update(supplier_recipients_page="orders", supplier_recipients_export="orders", supplier_recipient_add="orders",
                  supplier_recipient_save="orders", supplier_recipients_bulk="orders")
NEEDS.update(supplier_recipient_add="supplier", supplier_recipient_save="supplier", supplier_recipients_bulk="supplier")
NEEDS["catalog_oth_manual"] = "supplier"                         # the owner and the partner only (the lead 2026-11-03), never as a point
NEEDS.update({e: "connections" for e, s in SECTION_OF.items() if s == "setup" and e not in NEEDS
              and e.startswith(("connections_", "account_", "addresses_", "point_rules", "photos_agent", "description_"))})
# the manager of a point: the orders of the point only (the board, the file and the cards of the point)
# the point's own sale (the owner 2026-10-30, order_points.own_sales): the point edits the client, the date, the comment and the positions
# with their prices — of its own sale only (check_access); our orders (WebMIM), another point's and the purchase stay closed
POINT_SALE_PAGES = frozenset({"order_point_sale", "order_item_add", "order_item_update", "order_item_delete"})
POINT_PAGES = frozenset({"orders_page", "order_card_page", "order_arrived_told", "orders_export_file", "order_move", "order_note", "orders_list_columns", "orders_hint_fold", "account_password_page",
                         "account_password", "tour_done", "tour_again", "mypoint_page", "mypoint_handed", "mypoint_action", "mypoint_feed", "mypoint_handoff_cancel", "mypoint_handover_cancel",
                         "search", "search_json",   # the search: the point's own (search.scope_for)
                         "chats_page", "chats_refresh", "alerts_page", "alerts_feed", "alerts_ack", "alerts_accept_all", "alerts_bulk",       # the chats of the point's account, its alerts
                         "chat_send", "chat_send_image", "chat_status", "chat_assign", "chat_create_deal", "chat_link", "chat_unlink",
                         "chat_stage", "chat_handoff", "alerts_go",   # positions of an order (items, «клиент ждёт»): not the point's (the owner did not say)
                         "calls_page", "call_record", "call_create_order", "call_handoff",            # the calls of the point's account (own_call)
                         "tasks_page", "task_new", "task_close", "tasks_bulk",      # «Задачи»: its own only, to itself only (routes_tasks checks it)
                         "calendar_page",                              # «Календарь»: its own point's orders and own tasks (due_calendar.Scope)
                         "order_unsent_by_hand",                       # «Отправил вручную» by its own orders (card_id of the address)
                         "mypoint_return_act",                         # «Скачать акт» of a return of its own point (2026-11-12)
                         "mypoint_not_taken",                          # «Водитель не забрал» of its own «Сегодня возврат!» (2026-11-12)
                         "mypoint_oth_sale",                           # the window of «Продать» of its own record on «На ОТХ» (ТЗ part D)
                         "mypoint_partial_arrive",                     # «Получил частично»: its own order on the way (2026-12-20)
                         "mypoint_partial",                            # «Частично»: the partial issue of its own order (№78)
                         "mypoint_income",                             # «Доход»: its own sums, while the owner's switch is on (ТЗ 80)
                         "mypoint_income_request",                     # «Вычли с кассы и получили бонусы»: a request to the office (ТЗ 95)
                         "mypoint_income_cash",                        # «Сняли с кассы»: its own withdrawal (point_cash, ТЗ стр. 107)
                         "order_label_file",                           # «Скачать этикетки» of its own orders to another city (2026-11-02)
                         "mypoint_notify", "mypoint_notify_ask", "mypoint_notify_answer",   # its own notifications (2026-11-25)
                         "mypoint_notify_tasks",                       # its own switch of the sound of the office's tasks (2026-11-28)
                         "mypoint_notices", "mypoint_notice_task",     # «Сводки»: its week, return, the office's tasks (2026-11-25)
                         "whatsnew_page"}                              # «Что нового»: the point's items
                        | PANEL_NEWS_PAGES                             # the news of the office for the panels (panel_news)
                        | TEAM_PAGES                                   # «Сообщения»: its own chats only (team_chat.is_member)
                        | MSGR_POINT_PAGES                             # the window «Офис»: its own dialog only (routes_messenger)
                        | POINT_SALE_PAGES)          # no catalog nor its suggestions: the point sells its own tyres (the owner 2026-10-31)
# the client (a buyer): the own catalog and the own password, nothing else — not the search of the top bar either (its section is «self»)
CLIENT_PAGES = frozenset({"shop_page", "shop_photo", "account_password_page", "account_password", "tour_done", "tour_again",
                          "shop_cart_add", "shop_cart_page", "shop_cart_set", "shop_checkout", "shop_orders_page", "shop_order_page",
                          "shop_profile_page", "shop_profile_save", "shop_order_cancel", "shop_columns", "shop_filters_view", "whatsnew_page",
                          "shop_address_request", "shop_share_new", "shop_share_create", "shop_shares_page", "shop_share_revoke", "shop_share_phone", "shop_prices_page", "shop_prices_save", "shop_requests_page", "shop_request_status", "shop_request_order", "shop_calc",
                          "shop_issue_page", "shop_issue_action", "shop_income_page", "shop_income_cash",
                          "shop_export_file", "shop_orders_export",
                          "shop_wheels_page", "shop_wheels_cart_add", "shop_wheels_photo",
                          "shop_company_page", "shop_point_switch", "shop_refer_page", "shop_look_page", "shop_look_save"}) | PANEL_NEWS_PAGES | MSGR_CLIENT_PAGES          # «Выгрузить» of the client (export_any, 2026-12-10): its own rows
# the driver (the owner 2026-12-17): his own panel, his own password and «Что нового», nothing else
DRIVER_PAGES = DRIVER_OWN_PAGES | PANEL_NEWS_PAGES | frozenset({"account_password_page", "account_password", "tour_done", "tour_again", "whatsnew_page"})
# «CRM» is not the point's (the owner 2026-10-29: hidden; before, its own part of a client, 2026-10-26)
# a POST that only reads (an open «Чаты» page asks for fresh messages): «смотреть» is enough for the manager of a point
VIEW_POSTS = frozenset({"chats_refresh"})
# a POST that «смотреть» of its section opens to anyone: the handler checks the right of the switch's own form (modules_hub, 2026-12-12)
HUB_POSTS = frozenset({"settings_modules_switch"})


def role_names() -> dict:
    """{key: name} of the built-in roles as the administrator named them («Роли и права»); outside a page: the names of the system."""
    if not has_app_context():
        return users.ROLES
    if "role_names" not in g:
        g.role_names = roles.builtin_names(get_conn())
    return g.role_names


def current_user() -> dict:
    """{"login", "role", "point_id", "display_name", "real_role", "real_login", "as_point", "as_point_name", "acting", "acting_name", "perms",
    "role_id"} of the person signed in
    (the shared password is the owner). "role" is the built-in role (an own role's основа, roles.py): what the code knows of the person;
    "perms" the sections and the rights the person has now (roles.effective: the built-in role as users.MATRIX, or the own role, plus the
    person's own ticks) — every check of a section or a right reads them. «Работать как точка» (session as_point, checked here on every
    request): the role is «point» of that point, the rights the point's but never more than the person's own (roles.as_point), `real_role`
    is the person's own; a mode that no longer holds (the role was changed, the point deleted) ends here. «Работать как клиент / водитель»
    (as_client, as_driver; 2026-12-20): `login`, the role and the rights are that client's or driver's (roles.as_other), `real_login` the
    person's own. `acting`: «point» / «client» / «driver», "" — nobody but oneself; `acting_name` whose name the bar shows."""
    if "user_info" not in g:
        login = session.get("user") or ""
        if login and login == current_app.config["AUTHOR"]:
            info = {"role": "owner", "point_id": None, "display_name": "", "role_id": None, "own_perms": ""}
        else:
            info = users.get_role(get_conn(), login) if login else {"role": "", "point_id": None, "display_name": "", "role_id": None, "own_perms": ""}
        perms = roles.effective(get_conn(), info) if login else dict(roles.NOTHING)
        user = {"login": login, "role": info["role"], "point_id": info["point_id"], "display_name": info["display_name"],
                "real_role": info["role"], "real_login": login, "as_point": None, "as_point_name": "", "acting": "", "acting_name": "",
                "perms": perms, "role_id": info.get("role_id")}
        user["b2b_group"] = None
        if login and info["role"] == "client":           # «B2B → Компании» (b2b_groups, 2026-12-25): a person of a company works as its point
            from .. import b2b_groups
            group = b2b_groups.resolve(get_conn(), login, str(session.get(b2b_groups.SESSION_KEY) or ""))
            if group and not group.get("blocked"):
                point = users.get_role(get_conn(), group["point"])
                user.update(login=group["point"], display_name=point["display_name"], b2b_group=group)
                g.acting_author = {group["point"]: login}        # store.actor: the journals name the person, never the point
        mode = next((key for key in MODES if session.get(key) is not None), None) if login else None
        if mode and not _enter(user, mode):
            end_as_point(login, "invalid")
            g.acting_ended = MODES[mode]                         # check_access: a client's or a driver's page goes home with a word why
        g.user_info = user
    return g.user_info


# ---- «Работать как …» (the owner 2026-11-02, base-plan part 3: a point; 2026-12-20: a B2B client, a driver) ------------------------------
# The owner and the partner (Заман) work as the manager of a point, as a B2B client or as a driver. The session keeps one of as_point=<id>,
# as_client=<login>, as_driver=<login>; current_user() gives them that role (the menu, the pages, check_access, own_point) and, for a client
# and a driver, that login: their pages are of the login signed in. author() names them «<name> за точку «X»» / «за клиента «X»» /
# «за водителя «X»». Checked on every request: the person's own role is still owner or partner, the point is there, the client or the
# driver is there, switched on and not deleted; else the mode ends. A sign-out, a new password, a new epoch end it too.
AS_POINT_ROLES = frozenset({"owner", "partner"})
AS_POINT_PAGES = frozenset({"as_point_start", "as_point_stop", "as_client_start", "as_driver_start", "work_as_page"})
MODES = {"as_point": "point", "as_client": "client", "as_driver": "driver"}       # the key of the session: the role it gives
# their panel; the office's page one must see to have the mode; the office's section that caps their rights. A client's: the section where
# the office keeps the B2B clients («B2B» is «users»: the partner «смотреть», the owner «менять» — the owner 2026-12-22). A driver's: the
# orders; his panel shows money: the right «деньги»
AS_SECTION = {"client": ("shop", "b2b_page", "users"), "driver": ("driver", "deliveries_page", "orders")}
# as a client with «B2B» «смотреть» (view_only): what only shows another way and writes nothing of the client's (user_prefs._not_own)
CLIENT_LOOK_POSTS = frozenset({"shop_columns", "shop_filters_view"})
VIEW_ONLY_NOTE = "Только просмотр: в разделе «B2B» у вас право «смотреть» — корзина, заказ и изменения клиента недоступны."
# what is the client's or the driver's own even so: the password and the words of the chat (the reason is said on the page)
ACTING_CLOSED = frozenset({"account_password_page", "account_password", "shop_msgr_send"})


def view_only() -> bool:
    """Working as a client with «B2B» only «смотреть»: the client's panel is looked at, nothing is done in it (the bar says so, every
    form of a change shows «Только просмотр» in place of its button, check_access turns the press back with VIEW_ONLY_NOTE)."""
    user = current_user()
    return user.get("acting") == "client" and users.level(user["perms"], AS_SECTION["client"][0]) < users.EDIT


def _back_here() -> str:
    """The page of the panel the press came from (the Referer of this site), "" if none."""
    from urllib.parse import urlsplit
    parts = urlsplit(request.headers.get("Referer", ""))
    if parts.netloc != request.host:
        return ""
    return safe_path(parts.path + ("?" + parts.query if parts.query else ""))


def acting_point(conn, real_role: str, point_id):
    """{"id", "name"} of the point the person may work as; None: not their right or no such point."""
    if real_role not in AS_POINT_ROLES or isinstance(point_id, bool):
        return None
    try:
        point_id = int(point_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT id, name FROM point WHERE id = ?", (point_id,)).fetchone()
    return {"id": row[0], "name": row[1]} if row else None


def acting_people(conn, role: str, login=None) -> list:
    """The clients (role «client») or the drivers one may work as: active and not deleted, by the name: [{"login", "name"}]; `login`: that one."""
    rows = conn.execute("SELECT u.login, COALESCE(r.display_name, '') FROM panel_user u JOIN panel_user_role r ON r.login = u.login "
                        "WHERE r.role = ? AND r.active = 1 AND COALESCE(r.deleted_at, '') = '' AND u.login NOT IN (SELECT login FROM b2b_member)" + (" AND u.login = ?" if login is not None else ""),
                        (role,) if login is None else (role, str(login))).fetchall()
    return sorted(({"login": r[0], "name": r[1].strip() or r[0]} for r in rows), key=lambda p: (p["name"].casefold(), p["login"]))


def acting_level(own_perms: dict, role: str) -> int:
    """The person's own level of the office's section the panel of `role` belongs to: 0 — they may not work as one."""
    _panel, page, under = AS_SECTION[role]
    if not users.level(own_perms, SECTION_OF[page]) or (role == "driver" and "money" not in own_perms["rights"]):
        return 0
    return users.level(own_perms, under)


def acting_person(conn, real_role: str, own_perms: dict, role: str, login):
    """{"login", "name"} of the client or the driver the person may work as; None: not their right, or no such active one."""
    if real_role not in AS_POINT_ROLES or not isinstance(login, str) or not login or not acting_level(own_perms, role):
        return None
    return next(iter(acting_people(conn, role, login)), None)


def acting_author(conn, login: str, mark: str, name: str) -> str:
    return "%s%s%s»" % (users.person_name(conn, login, current_app.config["AUTHOR"]), mark, name)


def as_point_author(conn, login: str, point_name: str) -> str:
    from ..orders import ACTING_MARK
    return acting_author(conn, login, ACTING_MARK, point_name)


def own_prefixes(conn, login: str) -> tuple:
    """The beginnings of the authors of what `login` did working as somebody («<name> за точку «», «… за клиента «», «… за водителя «»)."""
    from ..orders import ACTING_MARKS
    return tuple(acting_author(conn, login, mark, "")[:-1] for mark in ACTING_MARKS)


def _enter(user: dict, key: str) -> bool:
    """current_user() in the mode `key`: the role, the rights, the author. False: it no longer holds."""
    from ..orders import ACTING_MARKS
    conn, login, perms, role = get_conn(), user["login"], user["perms"], MODES[key]
    if role == "point":
        point = acting_point(conn, user["real_role"], session.get(key))
        if point is None:
            return False
        user.update(role="point", point_id=point["id"], as_point=point["id"], as_point_name=point["name"], own_money=users.has_right(perms, "money"),
                    perms=roles.as_point(perms, conn),
                    acting="point", acting_name=point["name"])
        g.team_as_point = {login: point["id"]}           # «Сообщения» (team_chat._acting_point): that point's chats, no admin
        return True
    person = acting_person(conn, user["real_role"], perms, role, session.get(key))
    if person is None:
        return False
    info = users.get_role(conn, person["login"])
    section, _page, under = AS_SECTION[role]
    user.update(login=person["login"], role=role, point_id=info["point_id"], display_name=info["display_name"], role_id=info.get("role_id"),
                perms=roles.as_other(perms, conn, info, section, under), acting=role, acting_name=person["name"])
    g.acting_author = {person["login"]: acting_author(conn, login, ACTING_MARKS[1 if role == "client" else 2], person["name"])}     # store.actor
    return True


def end_as_point(login: str, why: str) -> None:
    """The mode ends — as a point, as a client, as a driver (the person's «Выйти», another choice, a new password, a sign-out, or it no
    longer holds); audited with whom it was. `login`: the person's own."""
    held = {key: session.pop(key) for key in MODES if session.get(key) is not None}
    g.pop("user_info", None)
    g.pop("acting_author", None)
    g.pop("team_as_point", None)
    if not held or not login:
        return
    conn = get_conn()
    for key, value in held.items():
        if key == "as_point":
            row = conn.execute("SELECT name FROM point WHERE id = ?", (value,)).fetchone() if isinstance(value, int) else None
            detail = dict({"point": value}, **({"name": row[0]} if row else {}), why=why)
        else:
            detail = {"login": str(value), "name": users.person_name(conn, str(value), "") or str(value), "why": why}
        store.write_audit(conn, now_iso(), login, "as_point_stop" if key == "as_point" else "as_client_stop" if key == "as_client" else "as_driver_stop", detail)
    if len(held) > 1 or "as_point" not in held:
        session.pop("csrf", None)                        # a page left open in another tab never acts for the next one


def own_logins(conn) -> set:
    """The logins the alerts know the owner or the partner working as a point, a client or a driver by: the alerts about their own press are not sent to them (the
    lead 2026-11-02); the other people hear as usual, a chat they share too. The shared password is the owner's login of the alerts. Out of
    the mode: none."""
    user = current_user()
    if not user.get("acting"):
        return set()
    from .. import order_notify
    found = {user["real_login"]}
    if user["real_login"] == current_app.config["AUTHOR"]:
        found |= order_notify.owner_logins(conn)
    return found


def drop_session(why: str = "signed_out") -> None:
    """session.clear() of a session that is over (a sign-out, a new epoch, the shared password changed): «Работать как точка» ends with it,
    in the journal too."""
    if any(session.get(key) is not None for key in MODES):
        end_as_point(session.get("user") or "", why)
    session.clear()


def once(key, compute):
    """A counter of the menu, the phone's bar and «Главная» counted once per request (2026-12-23): kept with this request only (its
    environ, not flask.g, which an app context of a test may share between requests), so the next request counts afresh; a failure is
    not kept (the caller has its own fallback). Outside a request it is simply computed."""
    from flask import has_request_context
    if not has_request_context():
        return compute()
    memo = request.environ.setdefault("tires_sync.counted_once", {})
    if key not in memo:
        memo[key] = compute()
    return memo[key]


def can(section: str, need: str = "view") -> bool:
    return users.level(current_user()["perms"], section) >= (users.EDIT if need == "edit" else users.VIEW)


def has_right(right: str) -> bool:
    return users.has_right(current_user()["perms"], right)


MONEY_SEE = {"purchase": "see_purchase", "profit": "see_profit", "bonus": "see_bonus"}


def sees(kind: str) -> bool:
    """The one check of the money on the pages (the owner 2026-12-14): «purchase» (the purchase, MIM's prices and sums), «profit» (the
    profit, the markup), «bonus» (the supplier's bonus + ЕЖ). Functions of «Роли и права», by default exactly the right «money»; never a
    point nor a client (nor «Работать как точка»)."""
    user = current_user()
    return user["role"] not in ("point", "client", "driver") and users.has_right(user["perms"], MONEY_SEE[kind])


def audit_text(entry: dict) -> str:
    """A record of the journal in words for this reader: without the money (and the markups) they may not see (texts.audit_text)."""
    from . import texts
    return texts.audit_text(entry, frozenset(kind for kind in MONEY_SEE if not sees(kind)))


def sums_seen() -> frozenset:
    """The money kinds shown on a page (a file) that prints the turnover too — «Деньги и отчёты» (the owner 2026-12-26: a switch off hides
    the sums everywhere). A sum left there would give the hidden one back by a subtraction: turnover − profit = the purchase and the other
    way round, so one of the two off hides both; the profit with the purchase gives the bonus, so with the bonus off the purchase goes."""
    seen = {kind for kind in MONEY_SEE if sees(kind)}
    if not {"purchase", "profit"} <= seen:
        seen -= {"purchase", "profit"}
    elif "bonus" not in seen:
        seen.discard("purchase")
    return frozenset(seen)


def shows(kind: str) -> bool:
    return kind in sums_seen()


def seen_sums(text) -> str:
    """The template filter for a text the panel wrote (a problem, a note, an issue of «Деньги и отчёты»): the sums of a line that names the
    purchase or the profit the reader may not see are «… ₽» (texts.without_sums)."""
    from . import texts
    hidden = {"purchase", "profit"} - sums_seen()
    return texts.without_sums(text, hidden) if hidden else text


# pages and files that are nothing but such a sum (the act of the split, the wizard of the closing, «Условия расчёта» …): closed whole for
# who may not see it, their links too (settings_hub.opens). Filled by the routes, as SECTION_OF
SUMS_PAGES: dict = {}


def sums_open(endpoint) -> bool:
    kind = SUMS_PAGES.get(endpoint)
    return kind is None or shows(kind)


def can_post(endpoint: str) -> bool:
    """For the templates: the person may send this form (the same tables as check_access for a POST; the server still checks)."""
    role, perms = current_user()["role"], current_user()["perms"]
    section = SECTION_OF.get(endpoint)
    if endpoint in OPEN:
        return True
    if endpoint in AS_POINT_PAGES:                       # as check_access: the person's own role
        return current_user()["real_role"] in AS_POINT_ROLES
    if endpoint in ACTING_CLOSED and current_user().get("acting") in AS_SECTION:
        return False
    fn = functions.ENDPOINT_FN.get(endpoint)                # a function of «Роли и права» opens its forms to whoever sees the section
    if section is None or users.level(perms, section) < (users.VIEW if fn or endpoint in HUB_POSTS or (role == "point" and endpoint in VIEW_POSTS)
                                                         else users.EDIT):
        return False
    if role == "point" and endpoint not in POINT_PAGES:
        return False
    if role == "client" and endpoint not in CLIENT_PAGES:
        return False
    if role == "driver" and endpoint not in DRIVER_PAGES:
        return False
    if section == "analytics" and not users.has_right(perms, "money") or not sums_open(endpoint):
        return False
    if fn:
        return users.has_right(perms, fn)
    return endpoint not in NEEDS or users.has_right(perms, NEEDS[endpoint])


def own_point():
    """The point a manager of a point is limited to; None for everybody else."""
    user = current_user()
    return user["point_id"] if user["role"] == "point" else None


def hide_purchase(rows) -> list:
    """The rows (tasks, events of the calendar) for who may not see the purchase: the panel's own task «WebMIM: нужно сверить» without its
    sums; any other task, a person's above all, as it is."""
    if sees("purchase"):
        return rows
    from .. import alert_tasks
    from . import texts
    for row in rows:
        if alert_tasks.names_purchase(row):
            row["note"] = texts.without_sums(row.get("note"), ("purchase",))
    return rows


def point_income_open(conn) -> bool:
    """The sums of «Доход» of a point are shown: to the point while the owner's switch is on; to the office with the right «деньги» — in
    «Работать как точка» too: the mode never shows a person the money closed to them under their own name."""
    from ..order_report import income_shown
    user = current_user()
    if own_point() is None:
        return has_right("money")
    return income_shown(conn) and (user["as_point"] is None or bool(user.get("own_money")))


def _card_point(card_id):
    row = get_conn().execute("SELECT point_id FROM order_card WHERE id = ?", (card_id,)).fetchone()
    return row[0] if row else None


def _own_sale(card_id, point_id) -> bool:
    """The order is the point's own sale (order_points.own_sales): what the point may edit."""
    from .. import order_points
    return card_id is not None and card_id in order_points.own_sales(get_conn(), point_id)


def point_account():
    """The Avito account whose chats the manager of a point sees (None: no chat); for everybody else None too: use own_point() first."""
    point = own_point()
    if point is None:
        return None
    row = get_conn().execute("SELECT avito_account_id FROM point WHERE id = ?", (point,)).fetchone()
    return row[0] if row else None


def own_chat(chat_row) -> bool:
    """The chat is of the account of the manager's point."""
    account = point_account()
    row = get_conn().execute("SELECT account_id FROM avito_chat WHERE id = ?", (chat_row,)).fetchone()
    return account is not None and row is not None and row[0] == account


def chat_of_other_point(chat_row) -> bool:
    """The chat's order is of another point: the manager may look at the chat, never act on that order through it. An order without a point
    is not another point's (a deal made by the owner from the chat of the point's account)."""
    row = get_conn().execute("SELECT c.point_id FROM avito_chat a JOIN order_card c ON c.id = a.order_id WHERE a.id = ?", (chat_row,)).fetchone()
    return row is not None and row[0] is not None and row[0] != own_point()


def own_call(call_row) -> bool:
    """The call is of the account of the manager's point."""
    account = point_account()
    row = get_conn().execute("SELECT account_id FROM avito_call WHERE id = ?", (call_row,)).fetchone()
    return account is not None and row is not None and row[0] == account


def own_client(client_id) -> bool:
    """The manager's point has a part of the client: an order of the point, a chat or a call of the point's account (clients.point_part)."""
    from .. import clients
    return clients.point_part(get_conn(), client_id, own_point(), point_account()) is not None


def own_event(event_id) -> bool:
    """The record is of an order of the manager's point."""
    row = get_conn().execute("SELECT c.point_id FROM order_event e JOIN order_card c ON c.id = e.order_id WHERE e.id = ?", (event_id,)).fetchone()
    return row is not None and row[0] == own_point()


def check_access():
    """before_request: the right of the page, after the CSRF check. Signed out: to the login page; no right: 403."""
    endpoint = request.endpoint
    if endpoint is None or endpoint in OPEN:              # the client's pages under /s/ are in OPEN by name: no prefix opens a page
        return None
    if not session_valid():
        if session.get("user"):
            drop_stale_session()
        return redirect("/login")
    user = current_user()
    if endpoint in AS_POINT_PAGES:                        # «Работать как точка» / «Выйти»: the owner's and the partner's own (the role
        if user["real_role"] not in AS_POINT_ROLES:       # of the person, not the point's they work as); «Выйти» always open to them
            abort(403)
        return None
    ended = g.get("acting_ended")
    if ended in AS_SECTION or (ended == "point" and request.method != "GET"):   # switched off meanwhile: nothing is done as oneself
        flash("Режим «Работать как …» закончился: %s больше не действует." % {"client": "клиент", "driver": "водитель"}.get(ended, "точка"), "error")
        return redirect("/")
    if endpoint in ACTING_CLOSED and user.get("acting") in AS_SECTION:
        abort(403)
    section = SECTION_OF.get(endpoint)
    if section is None:                                   # a page nobody gave a right to: closed
        abort(403)
    role = user["role"]
    if role == "client":                                  # before the level of the section: «self» would open the search
        if endpoint == "index":
            return redirect("/shop")
        if endpoint not in CLIENT_PAGES:
            abort(403)
    if role == "driver":                                  # his own panel only (the handler keeps him to his own rows)
        if endpoint == "index":
            return redirect("/driver")
        if endpoint not in DRIVER_PAGES:
            abort(403)
    if role == "point":
        if not user["point_id"]:                          # a manager of a point without a point sees nothing
            abort(403)
        if endpoint == "index":
            return redirect("/my-point")                  # «Рабочее место» is the point's start page (the board of its orders stays open)
        args = request.view_args or {}
        if endpoint not in POINT_PAGES or ("card_id" in args and _card_point(args["card_id"]) != user["point_id"]) \
                or ("chat_row" in args and not own_chat(args["chat_row"])) or ("event_id" in args and not own_event(args["event_id"])) \
                or ("call_row" in args and not own_call(args["call_row"])) \
                or ("client_id" in args and not own_client(args["client_id"])) \
                or (request.method == "POST" and "chat_row" in args and chat_of_other_point(args["chat_row"])) \
                or (endpoint in POINT_SALE_PAGES and not _own_sale(args.get("card_id"), user["point_id"])):
            abort(403)
    perms = user["perms"]
    if request.method == "POST" and section == AS_SECTION["client"][0] and view_only():   # looks only: the press is turned back with a word
        if endpoint in CLIENT_LOOK_POSTS:
            return None
        flash(VIEW_ONLY_NOTE, "error")
        return redirect(_back_here() or "/shop")
    fn = functions.ENDPOINT_FN.get(endpoint) if request.method == "POST" else None    # «Роли и права → функции» (2026-12-11): the
    # function replaces «менять» of the section and the right of NEEDS for its forms; by default it is exactly them (functions.default)
    if users.level(perms, section) < (users.EDIT if request.method == "POST" and not fn and not (role == "point" and endpoint in VIEW_POSTS)
                                      and endpoint not in HUB_POSTS
                                      else users.VIEW):
        abort(403)
    if section == "analytics" and not users.has_right(perms, "money"):
        abort(403)
    if not sums_open(endpoint):
        abort(403)
    if fn:
        if not users.has_right(perms, fn):
            abort(403)
        return None
    right = NEEDS.get(endpoint)
    if right and request.method == "POST" and not users.has_right(perms, right):
        abort(403)
    export = functions.EXPORT_ENDPOINT.get(endpoint)      # «Выгрузить» of a section switched off for the role (on by default)
    if export and not users.has_right(perms, export):
        abort(403)
    return None


def changed_after_check(form, seen: str) -> bool:
    """«Сохранить» pressed in a window «было → станет» whose form was changed after «Проверить» (its `seen` no longer matches the
    values sent): nothing may be written — the window is shown again with the warning (the partial _changed_after.html, the owner
    2026-12-25: «ничего не сохраняется» — the window used to come back silently)."""
    return form.get("do") == "save" and bool(form.get("seen")) and form.get("seen") != seen
