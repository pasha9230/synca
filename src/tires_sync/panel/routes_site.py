"""The API v1 of the site of the shop (site_api.py, stage 1, the owner 2026-12-07) under /api/site/v1: its own bearer key (as routes_market:
only the sha256 is kept, a new key revokes the old one, none issued — always refused), no session, no cookie, no CSRF; JSON in and out,
errors {error, message}; a body of 1 MB at most; a POST with `Idempotency-Key` answers a repeat with the reply it had (another body: 422).
Stage 2 (site_catalog, site_orders, site_hooks): GET /catalog, /catalog/changes, /catalog/<id>, /offers, /points, POST /orders/quote,
POST /orders, GET /orders/changes, GET /orders/<id>, POST /orders/<id>/cancel; the webhooks go from the minutely timer (cli chats-sync).
Routes of stage 1: GET /health, POST /callbacks («Перезвоните мне»), POST /leads («Стать партнёром» → «B2B → Заявки»), POST /orders/<id>/notices («Уведомления клиенту»). The panel's side:
«Подключения → Сайт» (the key, the settings), the status of a request in «Задачи», «Позвонили клиенту» in the card of an order."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from flask import Blueprint, abort, flash, jsonify, make_response, redirect, render_template, request
from werkzeug.exceptions import RequestEntityTooLarge

from .. import reliability, site_api, site_catalog, site_filters, site_hooks, site_orders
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

    def loads():
        """(the loads as the cycle reads them, the general settings, a brand's name for a position) for «Что выгружать»."""
        from .. import store
        from ..settings_store import active_settings
        from .data import load_merged, load_reference
        conn = get_conn()
        settings = active_settings(conn)
        parsed = load_merged(conn, settings, app.config["UNLOAD_PATH"])
        ref, brand_map = load_reference(app.config["REFERENCE_PATH"]), store.load_brand_map(conn)
        return parsed, settings, lambda o: site_catalog._brand(o, ref, brand_map)

    def export_view(rule=None, counts=None) -> dict:
        """«Что выгружать»: the choices from the loads, the rule shown (the posted one of a preview, else the saved one, else «Как на Авито»
        with the boxes of «Свои настройки» set as Avito sells now) and the numbers of a preview."""
        conn = get_conn()
        parsed, settings, label = loads()
        found = site_filters.choices(conn, parsed.offers.values(), settings, label)
        if rule is None:
            rule = site_filters.saved(conn) or dict(found["seed"], mode="avito")
        return {"choices": found, "rule": rule, "counts": counts, "on_site": len(site_filters.on_site(conn)),
                "season_names": site_filters.SEASONS, "stud_names": site_filters.STUDS}

    def page(new_key: str = "", new_secret: str = "", tab: str = "", export=None):
        conn = get_conn()
        tab = "export" if tab == "export" else "main"
        resp = make_response(render_template(
            "conn_site.html", tabs={"active": "site", "services": reliability.status(conn)}, box_ok=app.config.get("SECRET_BOX") is not None,
            new_key=new_key, has_key=site_api.has_key(conn), min_stock=site_api.min_stock(conn), callbacks=site_api.callbacks_on(conn),
            to=site_api.manager(conn), managers=site_api.managers(conn), new_secret=new_secret, hook_url=site_hooks.url(conn),
            has_secret=site_hooks.has_secret(conn), catalog_rev=site_catalog.rev(conn), outbox=site_hooks.pending(conn), tab=tab,
            export=(export or export_view()) if tab == "export" else None))
        resp.headers["Cache-Control"] = "no-store"                       # the key is never kept by a cache nor put in a flash
        return resp

    @app.route("/connections/site")
    @login_required
    def connections_site_page():
        return page(tab=request.args.get("tab", ""))

    @app.route("/connections/site/filters", methods=["POST"])
    @login_required
    def connections_site_filters():
        """«Что выгружать»: «Проверить» shows «сейчас N → станет M» for the boxes as they are (nothing kept); «Сохранить» keeps them — when
        it takes off 20 % of the site's catalog or more, only after «Да, сохранить» in the window of the numbers (do=save_confirmed); the
        catalog of the site takes them at its next refresh (the cycle)."""
        conn = get_conn()
        rule = site_filters.from_form(request.form)
        parsed, settings, _label = loads()
        counts = site_filters.preview(conn, parsed.offers.values(), settings, rule, local_iso()[:10], parsed.unavailable)
        do = request.form.get("do")
        if do == "save_confirmed" and request.form.get("seen") != site_filters.digest(rule):
            do = "save"                                                    # the boxes changed after the window: ask again
        if do not in ("save", "save_confirmed"):
            return page(tab="export", export=export_view(rule, counts))
        try:
            if do == "save" and rule["mode"] == "own":
                site_filters.check(rule)
            if do == "save" and site_filters.needs_confirm(counts):        # a big cut: only from the window of the numbers
                return page(tab="export", export=dict(export_view(rule, counts), confirm=site_filters.digest(rule)))
            site_filters.save(conn, rule, local_iso(), author(), counts)
        except ValueError as err:
            flash(str(err), "error")
            return page(tab="export", export=export_view(rule, counts))
        flash("Сохранено. Сейчас на сайте %d → станет %d (снимется %d, добавится %d). Применится при ближайшем обновлении каталога." % (
            counts["now"], counts["then"], counts["removed"], counts["added"]))
        return redirect("/connections/site?tab=export")

    @app.route("/connections/site", methods=["POST"])
    @login_required
    def connections_site():
        conn = get_conn()
        try:
            site_api.save_settings(conn, min_stock_text=request.form.get("min_stock", ""), on=request.form.get("callbacks") == "1",
                                   to=request.form.get("to", "").strip(), now=local_iso(), author=author(),
                                   hook_url=request.form.get("hook_url", ""))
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
