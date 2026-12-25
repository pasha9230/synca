"""«Подключения → ВК»: the community that writes to the points' managers, and the address VK calls with their answers."""
from __future__ import annotations

import logging
import threading

from flask import flash, redirect, render_template, request

from .. import connections, order_vk_copy, store, vk_callback, vk_catchup
from ..secretbox import SecretKeyError
from ..transport import urllib_transport
from .common import author, get_conn, login_required, now, now_iso
from .routes_connections import NO_KEY, _save_secrets


def channel(app, conn, local: str):
    """What the bot needs to act on a manager's message (vk_catchup.channel), with the keys and the transports of the panel. Needs no request:
    it also runs after the answer to VK has gone."""
    config = app.config
    sender, deliver, notify = vk_catchup.channel(conn, local, config.get("SECRET_BOX"), vk_http=config.get("VK_HTTP") or urllib_transport,
                                                 avito_http=config.get("AVITO_HTTP") or urllib_transport,
                                                 tg_http=config.get("TG_HTTP") or urllib_transport)
    return sender, deliver, _not_to_oneself(conn, notify, local)


def _not_to_oneself(conn, notify, local: str):
    """In a request of the owner or the partner working as a point: an alert whose way is their own Telegram is not sent (they pressed it;
    the lead 2026-11-02); every other way as usual."""
    from flask import has_request_context, session
    from .. import order_notify
    from .common import current_user, own_logins
    skip = own_logins(conn) if has_request_context() and session.get("user") else set()
    if not skip:
        return notify

    def quiet(card, text):
        way = order_notify.route(conn, card)
        if way["channel"] == "telegram" and way["why"] in skip:          # «why» of Telegram: the login it goes to
            said = "в свой Telegram не отправлено: нажал сам, работая за " + {"client": "клиента", "driver": "водителя"}.get(current_user().get("acting"), "точку")
            try:
                order_notify._event(conn, card["id"], local, "Оповещение %s" % said)
            except Exception:                                           # noqa: BLE001 - the press is done; only the note is lost
                conn.rollback()
            return said
        return notify(card, text)
    return quiet


def after_answer(app, job) -> None:
    """The work on a VK message runs right after «ok» has gone, in this process, on its own connection to the base. VK does not say how long
    it waits; it repeats an event in 10 seconds when the answer is late, and stops calling a server that fails several times in a row,
    while a message to Avito alone may take up to a minute (two calls, 30 seconds each at worst). `VK_RUN` (tests) runs it in place."""
    def work():
        conn = store.connect(app.config["DB_PATH"])
        try:
            job(conn)
        except Exception:
            logging.getLogger("tires_sync.vk").exception("the work on a VK message failed")
        finally:
            conn.close()
    runner = app.config.get("VK_RUN")
    if runner is not None:
        runner(work)
    else:
        threading.Thread(target=work, name="vk-message", daemon=True).start()


def register(app) -> None:
    @app.route("/connections/vk")
    @login_required
    def connections_vk_page():
        conn = get_conn()
        box = app.config.get("SECRET_BOX")
        tabs = {"active": "vk", "account_id": None, "supplier_id": None, "suppliers": [], "accounts": []}
        return render_template(
            "conn_vk.html", tabs=tabs, box_ok=box is not None, vk=dict({"group_id": "", "confirmation": ""}, **connections.get_config(conn, "vk", 0)),
            vk_secrets=connections.secret_status(conn, box, "vk", 0), hook_url="%shook/vk/%s" % (request.url_root, vk_callback.path_token(conn)),
            events=vk_callback.recent(conn), copy=order_vk_copy.settings(conn), copy_events=order_vk_copy.EVENTS,
            copy_history=order_vk_copy.history(conn))

    @app.route("/connections/vk/copy", methods=["POST"])
    @login_required
    def connections_vk_copy():
        """«Копия событий заказа в ВК точки» (the owner 2026-12-25): the switches of the events; the change is written to «Журнал»."""
        changes = order_vk_copy.save(get_conn(), {key: request.form.get(key) == "on" for key, _ in order_vk_copy.EVENTS}, now_iso(), author())
        flash(order_vk_copy.describe({"changes": changes}) if changes else "Ничего не изменилось.")
        return redirect("/connections/vk#copy")

    @app.route("/connections/vk", methods=["POST"])
    @login_required
    def connections_vk():
        conn = get_conn()
        group_id = request.form.get("group_id", "").strip()
        confirmation = request.form.get("confirmation", "").strip()
        secret = request.form.get("callback_secret", "").strip()
        if not (group_id.isascii() and group_id.isdigit() and len(group_id) <= 20):
            flash("Номер сообщества: только цифры.")
        elif not vk_callback.CONFIRMATION.match(confirmation):
            flash("Строка подтверждения: латинские буквы и цифры, до 32 знаков (как в окне ВК).")
        elif secret and not vk_callback.SECRET.match(secret):
            flash("Секретный ключ: латинские буквы, цифры, «_» и «-», до 50 знаков.")
        else:
            connections.set_config(conn, "vk", 0, {"group_id": group_id, "confirmation": confirmation}, now_iso(), author())
            _save_secrets(app, "vk", 0, [("callback_secret", secret), ("token", request.form.get("token", ""))])
            flash("Настройки ВК сохранены.")
        return redirect("/connections/vk")

    # ---- public: VK calls it; no login, no cookie, no CSRF token (VK cannot have one)
    @app.route("/hook/vk/<token>", methods=["POST"])
    def vk_hook(token):
        try:
            conn = get_conn()
            status, text = vk_callback.handle(conn, app.config.get("SECRET_BOX"), token, request.get_data(cache=False, as_text=False)[:20000], now(),
                                              channel=lambda db, local: channel(app, db, local), run=lambda job: after_answer(app, job))
        except Exception as err:      # noqa: BLE001  Flask would log the failure with the address, that is with the secret (audit 2026-12-23)
            logging.getLogger("tires_sync.vk").error("VK's callback: the request failed (%s)", type(err).__name__)
            return app.response_class("", status=503, mimetype="text/plain")
        return app.response_class(text, status=status, mimetype="text/plain")
