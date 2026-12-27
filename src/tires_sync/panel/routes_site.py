"""The API v1 of the site of the shop (site_api.py, stage 1, the owner 2026-12-07) under /api/site/v1: its own bearer key (as routes_market:
only the sha256 is kept, a new key revokes the old one, none issued — always refused), no session, no cookie, no CSRF; JSON in and out,
errors {error, message}; a body of 1 MB at most; a POST with `Idempotency-Key` answers a repeat with the reply it had (another body: 422).
Stage 2 (site_catalog, site_orders, site_hooks): GET /catalog, /catalog/changes, /catalog/<id>, /offers, /points, POST /orders/quote,
POST /orders, GET /orders/changes, GET /orders/<id>, POST /orders/<id>/cancel; the webhooks go from the minutely timer (cli chats-sync).
Stage 3: PATCH /orders/<id> (the client's change before the supplier, If-Match), POST /clients, the webhook offer.unavailable. /bookings is
not made: the owner cancelled the booking of the mounting (2026-12-01, a live queue at the points).
Routes of stage 1: GET /health, POST /callbacks («Перезвоните мне»), POST /leads («Стать партнёром» → «B2B → Заявки»), POST /orders/<id>/notices («Уведомления клиенту»). The panel's side:
«Подключения → Сайт» (the key, the settings), the status of a request in «Задачи», «Позвонили клиенту» in the card of an order."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from flask import Blueprint, abort, flash, jsonify, make_response, redirect, render_template, request
from werkzeug.exceptions import RequestEntityTooLarge

from .. import reliability, site_api, site_catalog, site_hooks, site_orders
from .common import author, current_user, get_conn, login_required, now, own_point, safe_path
from .routes_orders import local_iso

PREFIX = "/api/site/v1"
MAX_BODY = 1024 * 1024
api = Blueprint("site_api", __name__, url_prefix=PREFIX)


def _error(status: int, code: str, message: str, extra=None):
    resp = jsonify(dict(extra or {}, error=code, message=message))
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _utc(value) -> str:
    if not value:
        return now().replace(microsecond=0).isoformat() + "+00:00"
    try:
        return datetime.fromisoformat(str(value)[:19]).replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return now().replace(microsecond=0).isoformat() + "+00:00"


@api.before_request
def _gate():
    conn = get_conn()
    if not site_api.authorized(conn, request.headers.get("Authorization", "")):
        return _error(403, "unauthorized", "нужен Bearer-ключ сайта")
    request.max_content_length = MAX_BODY                        # before the body is read
    if (request.content_length or 0) > MAX_BODY:
        return _error(413, "invalid", "тело больше 1 МБ")
    return None


def _body():
    """(raw bytes, parsed JSON) of the request; an ApiError for a body too big or not JSON."""
    try:
        raw = request.get_data(cache=True)
    except RequestEntityTooLarge:
        raise site_api.ApiError(413, "invalid", "тело больше 1 МБ") from None
    if not raw:
        return raw, {}
    try:
        return raw, json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise site_api.ApiError(400, "invalid", "не JSON") from None


def _post(handler):
    """A POST of the site: the reply of a repeated Idempotency-Key, else the handler's (status, body), kept under the key."""
    conn = get_conn()
    try:
        raw, data = _body()
        key = str(request.headers.get("Idempotency-Key") or "").strip()[:200]
        digest = site_api.body_hash(request.method, request.path, raw)
        if key:
            kept = site_api.replay(conn, key, digest)
            if kept is not None:
                body = dict(kept[1], replayed=True) if isinstance(kept[1], dict) and "order" in kept[1] and "replayed" in kept[1] else kept[1]
                return jsonify(body), kept[0]
        status, body = handler(conn, data)
    except site_api.ApiError as err:
        conn.rollback()
        return _error(err.status, err.code, err.message, err.extra)
    if key and status < 500:
        site_api.remember(conn, key, digest, status, body, local_iso())
    return jsonify(body), status


@api.route("/health")
def health():
    conn = get_conn()
    cycle = _utc(conn.execute("SELECT MAX(started) FROM run").fetchone()[0])
    # cycleAt/stockAt: the site's schema (HealthSchema); cycle_at: the contract's table §3.1. rev: of the catalog (site_catalog)
    return jsonify(ok=True, rev=site_catalog.rev(conn), cycleAt=cycle, stockAt=cycle, outboxPending=site_hooks.pending(conn), cycle_at=cycle)


def _get(handler):
    """A GET of the site: the handler's body, an ApiError as {error, message}."""
    conn = get_conn()
    try:
        return handler(conn)
    except site_api.ApiError as err:
        conn.rollback()
        return _error(err.status, err.code, err.message, err.extra)


def _int_arg(name: str, default=None, low: int = 0, high: int = 10 ** 12):
    raw = request.args.get(name)
    if raw is None or raw == "":
        if default is None:
            raise site_api.ApiError(400, "invalid", "нужен %s" % name)
        return default
    if not raw.isascii() or not raw.isdigit() or not low <= int(raw) <= high:
        raise site_api.ApiError(400, "invalid", "%s: целое от %d до %d" % (name, low, high))
    return int(raw)


@api.route("/cars")
def cars():
    """«Машины и размеры» of the panel (bot_cars): the cars and their factory sizes for the site's choice by the car."""
    from .. import bot_cars

    def handle(conn):
        found = bot_cars.api_list(conn)
        return jsonify(cars=found, count=len(found))
    return _get(handle)


@api.route("/catalog")
def catalog():
    def handle(conn):
        limit = _int_arg("limit", site_catalog.PAGE_MAX, 1, site_catalog.PAGE_MAX)
        return jsonify(site_catalog.page(conn, str(request.args.get("cursor") or "")[:200], limit))
    return _get(handle)


@api.route("/catalog/changes")
def catalog_changes():
    def handle(conn):
        since = _int_arg("since_rev")
        limit = _int_arg("limit", site_catalog.PAGE_MAX, 1, site_catalog.PAGE_MAX)
        found = site_catalog.page(conn, str(request.args.get("cursor") or "")[:200], limit, since=since)
        found["removed"] = [] if found["nextCursor"] else site_catalog.removed_since(conn, since)    # with the last page (as the mock)
        return jsonify(found)
    return _get(handle)


@api.route("/catalog/<goods_id>")
def catalog_item(goods_id):
    def handle(conn):
        found = site_catalog.one(conn, goods_id[:80])
        if found is None:
            raise site_api.ApiError(404, "not_found", "нет позиции")
        return jsonify(found)
    return _get(handle)


@api.route("/offers")
def offers():
    def handle(conn):
        ids = [i.strip() for i in str(request.args.get("ids") or "").split(",") if i.strip()]
        if len(ids) > site_catalog.OFFERS_MAX:
            raise site_api.ApiError(400, "invalid", "ids: не больше %d" % site_catalog.OFFERS_MAX)
        return jsonify(site_catalog.offers(conn, list(dict.fromkeys(i[:80] for i in ids))))
    return _get(handle)


@api.route("/points")
def points():
    return _get(lambda conn: jsonify(site_catalog.points(conn)))


@api.route("/wheels")
def wheels():
    """The discs of the site (2026-12-24): empty until «Диски» is switched on for the site (off by default); then the discs of today's
    fresh WebMIM unload the site's choice of brands and diameters lets through, from the site's «Минимальный остаток», priced by
    «Общие настройки → Диски». Read-only: an order of a disc from the site is for later (the catalog of tyres is not touched)."""
    def handle(conn):
        from flask import current_app
        from .. import wheel_channel
        found = wheel_channel.for_channel(conn, "site", current_app.config["UNLOAD_PATH"], site_api.min_stock(conn))
        return jsonify({"items": [wheel_channel.as_json(d, p) for d, p in sorted(found, key=lambda dp: dp[0].goods_id)]})
    return _get(handle)


@api.route("/orders/quote", methods=["POST"])
def orders_quote():
    def handle(conn, data):
        found = site_orders.quote(conn, site_orders.parse_lines(data))
        return 200, {"lines": found["lines"], "total": found["total"]}
    return _post(handle)


@api.route("/orders", methods=["POST"])
def orders_create():
    return _post(lambda conn, data: site_orders.create(conn, site_orders.parse_order(data), local_iso()))


@api.route("/orders/changes")
def orders_changes():
    def handle(conn):
        since = _int_arg("since_rev", 0)
        limit = _int_arg("limit", site_orders.CHANGES_MAX, 1, site_orders.CHANGES_MAX)
        return jsonify(site_orders.changes(conn, since, local_iso(), limit))
    return _get(handle)


@api.route("/orders/<int(signed=True):order_id>")
def order_get(order_id):
    def handle(conn):
        found = site_orders.view(conn, order_id, local_iso())
        if found is None:
            raise site_api.ApiError(404, "not_found", "нет заказа")
        return jsonify(found)
    return _get(handle)


@api.route("/orders/<int(signed=True):order_id>", methods=["PATCH"])
def order_patch(order_id):
    """Stage 3: the client's change before the supplier (site_orders.update); If-Match — the version the site saw."""
    def handle(conn, data):
        version = site_orders.if_match(request.headers.get("If-Match"))
        return site_orders.update(conn, order_id, site_orders.parse_patch(data), version, local_iso())
    return _post(handle)


@api.route("/clients", methods=["POST"])
def clients_upsert():
    """Stage 3: the client of a phone (site_orders.upsert_client)."""
    return _post(lambda conn, data: site_orders.upsert_client(conn, data, local_iso()))


@api.route("/orders/<int(signed=True):order_id>/cancel", methods=["POST"])
def order_cancel(order_id):
    def handle(conn, data):
        if not isinstance(data, dict):
            raise site_api.ApiError(400, "invalid", "нужен JSON-объект")
        reason = data.get("reason", "")
        if not isinstance(reason, str):
            raise site_api.ApiError(400, "invalid", "reason: строка")
        return 200, site_orders.cancel(conn, order_id, reason, local_iso())
    return _post(handle)


@api.route("/callbacks", methods=["POST"])
def callbacks():
    def handle(conn, data):
        parsed = site_api.parse_callback(data)
        found = site_api.callback_id(conn, parsed["site_id"])
        if found:
            return 200, {"ok": True, "id": found}
        if not site_api.callbacks_on(conn):
            raise site_api.ApiError(503, "busy", "приём заявок с сайта выключен в панели")
        site_api.check_limit(conn, local_iso())
        return 200, {"ok": True, "id": site_api.add_callback(conn, parsed, local_iso())}
    return _post(handle)


@api.route("/leads", methods=["POST"])
def leads():
    def handle(conn, data):
        from .. import b2b_clients
        parsed = site_api.parse_lead(data)
        found = b2b_clients.lead_id(conn, parsed["site_id"])
        if found:
            return 200, {"ok": True, "id": found}
        if not site_api.callbacks_on(conn):
            raise site_api.ApiError(503, "busy", "приём заявок с сайта выключен в панели")
        site_api.check_limit(conn, local_iso())
        return 200, {"ok": True, "id": site_api.add_lead(conn, parsed, local_iso())}
    return _post(handle)


@api.route("/orders/<int:order_id>/notices", methods=["POST"])
def notices(order_id):
    def handle(conn, data):
        site_order_id, rows = site_api.parse_notices(data)
        found = site_api.find_order(conn, order_id, site_order_id)
        return 200, {"ok": True, "count": site_api.add_notices(conn, found, rows, local_iso(), site_order_id=site_order_id)}
    return _post(handle)


@api.route("/", defaults={"rest": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
@api.route("/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def unknown(rest):
    return _error(404, "not_found", "нет ручки %s %s" % (request.method, "/" + rest))


def register(app) -> None:
    app.register_blueprint(api)

    def order_notices(order_id):
        """The block «Уведомления клиенту» of the card: the office only (None to a point and to «работать как точка»)."""
        if own_point() is not None or current_user()["role"] in ("point", "client"):
            return None
        return site_api.notices_view(get_conn(), order_id)
    app.jinja_env.globals["order_notices"] = order_notices

    def page(new_key: str = "", new_secret: str = ""):
        conn = get_conn()
        resp = make_response(render_template(
            "conn_site.html", tabs={"active": "site", "services": reliability.status(conn)}, box_ok=app.config.get("SECRET_BOX") is not None,
            new_key=new_key, has_key=site_api.has_key(conn), min_stock=site_api.min_stock(conn), callbacks=site_api.callbacks_on(conn),
            limits=site_api.limits(conn), limit_max=site_api.LIMIT_MAX, to=site_api.manager(conn), managers=site_api.managers(conn), new_secret=new_secret, hook_url=site_hooks.url(conn),
            has_secret=site_hooks.has_secret(conn), catalog_rev=site_catalog.rev(conn), outbox=site_hooks.pending(conn)))
        resp.headers["Cache-Control"] = "no-store"                       # the key is never kept by a cache nor put in a flash
        return resp

    @app.route("/connections/site")
    @login_required
    def connections_site_page():
        if request.args.get("tab") == "export":                         # «Что выгружать» of PR #198: «Каналы продаж → Сайт» now
            return redirect("/settings/channels/site")
        return page()

    @app.route("/connections/site/filters", methods=["GET", "POST"])
    @login_required
    def connections_site_filters():
        """«Что выгружать» of PR #198 is «Настройки → Каналы продаж → Сайт» now (2026-12-07)."""
        return redirect("/settings/channels/site")

    @app.route("/connections/site", methods=["POST"])
    @login_required
    def connections_site():
        conn = get_conn()
        try:
            site_api.save_settings(conn, min_stock_text=request.form.get("min_stock", ""), on=request.form.get("callbacks") == "1",
                                   to=request.form.get("to", "").strip(), now=local_iso(), author=author(),
                                   hook_url=request.form.get("hook_url", ""), limit_hour=request.form.get("limit_hour"),
                                   limit_day=request.form.get("limit_day"))
            flash("Настройки сайта сохранены.")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/site")

    @app.route("/connections/site/key", methods=["POST"])
    @login_required
    def connections_site_key():
        conn = get_conn()
        key = site_api.issue_key(conn)
        from .. import store
        store.write_audit(conn, local_iso(), author(), "site_key", {})
        return page(key)

    @app.route("/connections/site/hook-secret", methods=["POST"])
    @login_required
    def connections_site_hook_secret():
        box = app.config.get("SECRET_BOX")
        if box is None:
            flash("Мастер-ключ недоступен: секрет вебхука не выпущен.", "error")
            return redirect("/connections/site")
        return page(new_secret=site_hooks.issue_secret(get_conn(), box, local_iso(), author()))

    @app.route("/connections/site/key/revoke", methods=["POST"])
    @login_required
    def connections_site_key_revoke():
        conn = get_conn()
        site_api.revoke_key(conn)
        from .. import store
        store.write_audit(conn, local_iso(), author(), "site_key_revoke", {})
        flash("Ключ сайта отозван: сайт больше не подключается.")
        return redirect("/connections/site")

    @app.route("/site/callbacks/<int:callback>/<status>", methods=["POST"])
    @login_required
    def site_callback_status(callback, status):
        from .routes_alerts import may_take
        if not may_take():
            abort(403)
        try:
            site_api.set_status(get_conn(), callback, status, current_user()["login"], local_iso())
            flash("Заявка: %s." % site_api.STATUSES[status])
        except (ValueError, KeyError) as err:
            flash(str(err) if isinstance(err, ValueError) else "Неизвестный статус.", "error")
        return redirect(safe_path(str(request.form.get("back") or "")[:300]) or "/tasks")

    @app.route("/orders/<int:card_id>/notices/call", methods=["POST"])
    @login_required
    def order_notice_call(card_id):
        if own_point() is not None:
            abort(403)
        try:
            site_api.mark_call(get_conn(), card_id, current_user()["login"], local_iso())
            flash("Звонок клиенту отмечен.")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/orders/%d#notices" % card_id)
