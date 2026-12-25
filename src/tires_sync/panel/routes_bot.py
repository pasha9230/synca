"""The bot-seller in the panel (bot.py, the owner 2026-12-04/08): «Подключения → Боты» (the token, on/off, what the bot offers, whom the
requests go to), the webhook of Telegram (/hook/telegram/<secret>) and «Чаты → Бот» (the journal of the dialogs, an answer by hand)."""
from __future__ import annotations

import json
import logging
import os
import threading

from flask import abort, flash, make_response, redirect, render_template, request

from .. import bot, bot_max, bot_telegram, channels, reliability, site_api, store
from ..secretbox import SecretKeyError
from ..transport import urllib_transport
from .common import author, current_user, get_conn, login_required
from .routes_orders import from_panel, local_iso

log = logging.getLogger("tires_sync.bot")


def register(app) -> None:
    def bot_unread() -> int:
        try:
            return bot.unread(get_conn())
        except Exception:                                              # noqa: BLE001 — a count never breaks the page
            return 0
    app.jinja_env.globals["bot_unread"] = bot_unread

    def http():
        return app.config.get("BOT_HTTP") or urllib_transport

    def loader(conn):
        """() → (offers, settings, ref, brand_map) as the cycle reads them; `BOT_LOAD` (tests) gives its own."""
        given = app.config.get("BOT_LOAD")
        if given is not None:
            return lambda: given(conn)

        def load():
            from ..settings_store import active_settings
            from .data import load_merged, load_reference
            settings = active_settings(conn)
            try:
                parsed = load_merged(conn, settings, app.config["UNLOAD_PATH"])
                ref = load_reference(app.config["REFERENCE_PATH"])
            except Exception:                                          # noqa: BLE001 — no unload yet: the bot answers «ничего нет»
                return None, settings, None, None
            return list((getattr(parsed, "offers", None) or {}).values()), settings, ref, store.load_brand_map(conn)
        return load

    def sender_for(conn):
        box = app.config.get("SECRET_BOX")

        def pick(transport):
            if transport == "tg":
                return bot_telegram.sender(conn, box, http())
            if transport == "max":
                return bot_max.sender(conn, box, http())
            return None
        return pick

    # ---- «Подключения → Боты» -----------------------------------------------------------------------------------------------------

    def route_view(conn, box) -> dict:
        """What the page shows of the way to Telegram: only the host of the relay and of the proxy (their paths and passwords are secrets)."""
        from urllib.parse import urlsplit
        from .. import connections, tg_route
        found = tg_route.settings(conn, box) if box is not None else {"base": "", "proxy": ""}
        return {"base": urlsplit(found["base"]).hostname if found["base"] else "", "proxy": urlsplit(found["proxy"]).hostname if found["proxy"] else "",
                "check": connections.get_check(conn, "tg_route", 0)}

    def page():
        conn = get_conn()
        box = app.config.get("SECRET_BOX")
        tg = bot_telegram.config(conn)
        status, max_status = {}, {}
        if box is not None:
            from .. import connections
            status = connections.secret_status(conn, box, bot_telegram.KIND, 0).get("bot_token") or {}
            max_status = connections.secret_status(conn, box, bot_max.KIND, 0).get("bot_token") or {}
        resp = make_response(render_template(
            "conn_bots.html", tabs={"active": "bots", "services": reliability.status(conn)}, box_ok=box is not None,
            tg=tg, tg_token=status, route=route_view(conn, box), mx=bot_max.config(conn), mx_token=max_status, mx_api=bot_max.api_base(conn), mx_default=bot_max.API, mode=bot.mode(conn), modes=bot.MODES, to=bot.manager(conn), managers=site_api.managers(conn),
            bot_channel=channels.bot_row(conn), day_limit=bot.day_limit(conn), limit_max=bot.LIMIT_MAX, dialogs=conn.execute("SELECT COUNT(*) FROM bot_dialog").fetchone()[0]))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/connections/bots")
    @login_required
    def connections_bots_page():
        return page()

    @app.route("/connections/bots", methods=["POST"])
    @login_required
    def connections_bots():
        try:
            bot.save_settings(get_conn(), new_mode=request.form.get("mode", "site"), to=request.form.get("to", "").strip(), now=local_iso(),
                              author=author(), limit=request.form.get("limit"))
            flash("Настройки бота сохранены.")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/bots")

    # ---- «Подключения → Боты → Ответы и заказ» (bot_setup, the scenario 2026-12-25) ------------------------------------------------

    @app.route("/connections/bots/setup")
    @login_required
    def connections_bots_setup_page():
        from .. import bot_setup, message_texts
        conn = get_conn()
        zones = bot_setup.zones(conn)
        rows = [zones[i] if i < len(zones) else ("", "") for i in range(bot_setup.ZONES_MAX)]
        resp = make_response(render_template(
            "conn_bots_setup.html", tabs={"active": "bots", "services": reliability.status(conn)}, flags=bot_setup.FLAGS,
            on=bot_setup.flags(conn), texts=bot_setup.TEXTS, values=bot_setup.texts(conn), zones=rows, text_max=bot_setup.TEXT_MAX,
            cancel_on=message_texts.enabled(conn, message_texts.BOT_CANCELLED), mount=bot_setup.mount_prices(conn), radii=bot_setup.MOUNT_RADII,
            consent_version=bot_setup.consent_version(conn), popular="\n".join(bot_setup.popular_sizes(conn)), phone=bot_setup.shop_phone(conn),
            link=bot_setup.site_link(conn)))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/connections/bots/setup", methods=["POST"])
    @login_required
    def connections_bots_setup():
        from .. import bot_setup, message_texts
        conn = get_conn()
        try:
            changed = bot_setup.save(conn, request.form, local_iso(), author())
            cancel = request.form.get("on_cancel") == "1"
            if message_texts.switch(conn, message_texts.BOT_CANCELLED, cancel, author(), local_iso()):
                changed.append("Сообщать об отмене заказа")
            conn.commit()
            flash("Сохранено: %s." % ", ".join(changed) if changed else "Изменений нет.")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/bots/setup")

    # ---- «Подключения → Боты → Машины и размеры» (bot_cars: «Подбор по машине» of the bot and GET /api/site/v1/cars) ----------------

    @app.route("/connections/bots/cars")
    @login_required
    def connections_bots_cars_page():
        from .. import bot_cars, bot_setup
        conn = get_conn()
        resp = make_response(render_template(
            "conn_bots_cars.html", tabs={"active": "bots", "services": reliability.status(conn)}, rows=bot_cars.all_rows(conn), blank=3,
            history=bot_cars.history(conn), cars_on=bot_setup.on(conn, "cars"), catalog_on=bot_setup.on(conn, "catalog")))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/connections/bots/cars", methods=["POST"])
    @login_required
    def connections_bots_cars():
        from .. import bot_cars
        request.max_form_parts = 8 * (bot_cars.ROWS_MAX + 30)          # one field per cell: the table of a few hundred cars fits
        try:
            changed = bot_cars.save_form(get_conn(), request.form, local_iso(), author())
            flash("Сохранено: %s." % ", ".join(changed) if changed else "Изменений нет.")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/bots/cars")

    @app.route("/connections/bots/cars/import", methods=["POST"])
    @login_required
    def connections_bots_cars_import():
        from .. import bot_cars
        raw = request.form.get("json", "")
        upload = request.files.get("file")
        if upload is not None and upload.filename:
            raw = upload.read(2 * 1024 * 1024 + 1).decode("utf-8", "replace")
        try:
            changed, count = bot_cars.import_json(get_conn(), raw, local_iso(), author(), replace=request.form.get("replace") == "1")
            flash("Импорт: прочитано %d машин; %s." % (count, ", ".join(changed) if changed else "изменений нет"))
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/bots/cars")

    @app.route("/connections/bots/telegram/token", methods=["POST"])
    @login_required
    def connections_bots_tg_token():
        conn = get_conn()
        try:
            bot_telegram.save_token(conn, app.config.get("SECRET_BOX"), request.form.get("token", ""), local_iso(), author())
            channels.ensure_bot(conn, local_iso(), author())
            flash("Токен бота сохранён. Нажмите «Включить бота».")
        except SecretKeyError:
            flash("Мастер-ключ недоступен: токен не сохранён.", "error")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/bots")

    def public_base(conn) -> str:
        return (os.environ.get("TIRES_PUBLIC_BASE") or store.get_state(conn, "public_base") or request.url_root or "").rstrip("/")

    @app.route("/connections/bots/telegram/on", methods=["POST"])
    @login_required
    def connections_bots_tg_on():
        conn = get_conn()
        try:
            name = bot_telegram.turn_on(conn, app.config.get("SECRET_BOX"), public_base(conn), local_iso(), author(), http())
            channels.ensure_bot(conn, local_iso(), author())
            flash("Бот включён%s: покупатели могут писать ему в Telegram." % ((" (@%s)" % name) if name else ""))
        except (ValueError, bot_telegram.TelegramError) as err:
            flash(str(err), "error")
        return redirect("/connections/bots")

    @app.route("/connections/bots/telegram/route", methods=["POST"])
    @login_required
    def connections_bots_tg_route():
        """«Связь с Telegram»: the relay and the proxy (empty — removed). The bot and the notifications both use them."""
        from .. import tg_route
        conn = get_conn()
        box = app.config.get("SECRET_BOX")
        try:
            def field(name):                      # empty: kept as it is; «Убрать»: removed
                if request.form.get("clear_" + name) == "1":
                    return ""
                return request.form.get(name, "").strip() or None
            found = tg_route.save(conn, box, field("base"), field("proxy"), local_iso(), author())
            how = " и ".join(p for p in ("через ретранслятор" if found["base"] else "", "через прокси" if found["proxy"] else "") if p) or "напрямую"
            flash("Связь с Telegram сохранена: %s. Нажмите «Проверить связь»." % how)
        except SecretKeyError:
            flash("Мастер-ключ недоступен: настройки не сохранены.", "error")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/bots#tg-route")

    @app.route("/connections/bots/telegram/check", methods=["POST"])
    @login_required
    def connections_bots_tg_check():
        """«Проверить связь»: getMe of the bot along the route (the token of the bot, else the one of the notifications)."""
        from .. import connections
        conn = get_conn()
        box = app.config.get("SECRET_BOX")
        tok = bot_telegram.token(conn, box)
        if not tok and box is not None:
            try:
                tok = connections.get_secret(conn, box, "telegram", 0, "bot_token") or ""
            except SecretKeyError:
                tok = ""
        if not tok:
            flash("Сначала сохраните токен бота: связь проверяется его именем.", "error")
            return redirect("/connections/bots#tg-route")
        from .. import tg_route
        tg_route.refresh()                        # «Сохранить» may have gone to another worker: read the settings anew
        try:
            me = bot_telegram.call(http(), tok, "getMe") or {}
            connections.record_check(conn, "tg_route", 0, True, "Telegram отвечает (бот @%s)" % (me.get("username") or "?"), local_iso())
        except bot_telegram.TelegramError as err:
            connections.record_check(conn, "tg_route", 0, False, str(err), local_iso())
        conn.commit()
        return redirect("/connections/bots#tg-route")

    @app.route("/connections/bots/telegram/off", methods=["POST"])
    @login_required
    def connections_bots_tg_off():
        bot_telegram.turn_off(get_conn(), app.config.get("SECRET_BOX"), local_iso(), author(), http())
        flash("Бот выключен: Telegram больше не передаёт ему сообщения.")
        return redirect("/connections/bots")

    @app.route("/connections/bots/max/token", methods=["POST"])
    @login_required
    def connections_bots_max_token():
        conn = get_conn()
        try:
            if "api" in request.form:
                bot_max.save_api(conn, request.form.get("api", ""), local_iso(), author())
            if request.form.get("token", "").strip():
                bot_max.save_token(conn, app.config.get("SECRET_BOX"), request.form.get("token", ""), local_iso(), author())
                channels.ensure_bot(conn, local_iso(), author())
            flash("Настройки бота Max сохранены. Нажмите «Включить бота».")
        except SecretKeyError:
            flash("Мастер-ключ недоступен: токен не сохранён.", "error")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/connections/bots#max")

    @app.route("/connections/bots/max/on", methods=["POST"])
    @login_required
    def connections_bots_max_on():
        conn = get_conn()
        try:
            name = bot_max.turn_on(conn, app.config.get("SECRET_BOX"), public_base(conn), local_iso(), author(), http())
            channels.ensure_bot(conn, local_iso(), author())
            flash("Бот Max включён%s." % ((" (%s)" % name) if name else ""))
        except (ValueError, bot_max.MaxError) as err:
            flash(str(err), "error")
        return redirect("/connections/bots#max")

    @app.route("/connections/bots/max/off", methods=["POST"])
    @login_required
    def connections_bots_max_off():
        bot_max.turn_off(get_conn(), app.config.get("SECRET_BOX"), local_iso(), author(), http())
        flash("Бот Max выключен.")
        return redirect("/connections/bots#max")

    # ---- the webhook (public: the secret in the address and in Telegram's header) ------------------------------------------------

    locks = {}
    guard = threading.Lock()

    def lock_of(key):
        """The messages of one chat one after another (two quick presses never run at once in this process)."""
        with guard:
            if len(locks) > 2000:
                locks.clear()
            return locks.setdefault(key, threading.Lock())

    def after_answer(job, key=None) -> None:
        def work():
            conn = store.open_db(app.config["DB_PATH"])          # the schema is the app's already: no migration a message
            try:
                with lock_of(key), app.app_context():                  # a thread has no context of the request: the clock (local_iso), http()
                    job(conn)
            except Exception:                                          # noqa: BLE001 — logged without the address (the secret)
                conn.rollback()
                log.exception("a message of the Telegram bot was not answered")
            finally:
                conn.close()
        runner = app.config.get("BOT_HOOK_RUN")
        if runner is not None:
            runner(work)
        else:
            threading.Thread(target=work, name="bot-telegram", daemon=True).start()

    @app.route("/hook/telegram/<secret>", methods=["POST"])
    def telegram_hook(secret):
        try:
            conn = get_conn()
            if not bot_telegram.hook_ok(conn, secret, request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")):
                return app.response_class("", status=404, mimetype="text/plain")
            if (request.content_length or 0) > bot_telegram.MAX_BODY:
                return app.response_class("", status=413, mimetype="text/plain")
            raw = request.stream.read(bot_telegram.MAX_BODY + 1)
            if len(raw) > bot_telegram.MAX_BODY:
                return app.response_class("", status=413, mimetype="text/plain")
            update = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            return app.response_class("ok", status=200, mimetype="text/plain")        # not ours to repeat
        except Exception as err:                                           # noqa: BLE001 — Flask would log the address with the secret
            log.error("Telegram's webhook: the request failed (%s)", type(err).__name__)
            return app.response_class("", status=503, mimetype="text/plain")
        box = app.config.get("SECRET_BOX")

        def job(c):
            tok = bot_telegram.token(c, box)
            if not tok:
                return
            link = http()
            from .. import messenger_tg                       # the same token as the notifications: the answers to the chats of the points first
            if messenger_tg.same_bot(c, box) and messenger_tg.take(c, box, update, local_iso(), link):
                return
            bot_telegram.take(c, update, local_iso(), loader(c), lambda chat, out: bot_telegram.send(link, tok, chat, out),
                              answer=lambda q: bot_telegram.answer_button(link, tok, q))
            from .. import bot_ask                                # a question of the buyer: to the manager at once (else the next minute)
            bot_ask.forward_tick(c, box, local_iso(), link)
        found = bot_telegram.event_of(update)
        after_answer(job, ("tg", found[0]) if found else None)
        return app.response_class("ok", status=200, mimetype="text/plain")

    @app.route("/hook/max/<secret>", methods=["POST"])
    def max_hook(secret):
        try:
            conn = get_conn()
            if not bot_max.hook_ok(conn, secret, request.headers.get("X-Max-Bot-Api-Secret", "")):
                return app.response_class("", status=404, mimetype="text/plain")
            if (request.content_length or 0) > bot_max.MAX_BODY:
                return app.response_class("", status=413, mimetype="text/plain")
            raw = request.stream.read(bot_max.MAX_BODY + 1)
            if len(raw) > bot_max.MAX_BODY:
                return app.response_class("", status=413, mimetype="text/plain")
            update = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            return app.response_class("ok", status=200, mimetype="text/plain")
        except Exception as err:                                           # noqa: BLE001 — Flask would log the address with the secret
            log.error("Max's webhook: the request failed (%s)", type(err).__name__)
            return app.response_class("", status=503, mimetype="text/plain")
        box = app.config.get("SECRET_BOX")

        def job(c):
            tok = bot_max.token(c, box)
            if not tok:
                return
            link, base = http(), bot_max.api_base(c)
            bot_max.take(c, update, local_iso(), loader(c), lambda chat, out: bot_max.send(link, base, tok, chat, out),
                         answer=lambda cb: bot_max.answer_button(link, base, tok, cb))
            from .. import bot_ask
            bot_ask.forward_tick(c, box, local_iso(), link)
        found = bot_max.event_of(update)
        after_answer(job, ("max", found[0]) if found else None)
        return app.response_class("ok", status=200, mimetype="text/plain")

    # ---- «Чаты → Бот» ---------------------------------------------------------------------------------------------------------------

    def office_only():
        if current_user()["role"] in ("point", "client"):
            abort(403)

    @app.route("/chats/bot")
    @app.route("/chats/bot/<int:dialog_id>")
    @login_required
    def chats_bot_page(dialog_id=None):
        office_only()
        conn = get_conn()
        current = None
        if dialog_id is not None:
            row = conn.execute("SELECT id, transport, name, username, phone, created_at FROM bot_dialog WHERE id = ?", (dialog_id,)).fetchone()
            if row is None:
                abort(404)
            if from_panel():
                bot.read(conn, dialog_id)
            current = {"id": row[0], "transport": bot.TRANSPORTS.get(row[1], row[1]), "name": row[2] or "Без имени", "username": row[3],
                       "phone": row[4], "created_at": row[5], "messages": bot.messages(conn, dialog_id),
                       "can_send": sender_for(conn)(row[1]) is not None}
        return render_template("chats_bot.html", rows=bot.dialogs(conn), current=current)

    @app.route("/chats/bot/<int:dialog_id>/send", methods=["POST"])
    @login_required
    def chats_bot_send(dialog_id):
        office_only()
        conn = get_conn()
        try:
            if bot.reply(conn, dialog_id, request.form.get("text", ""), current_user()["login"] or author(), local_iso(), sender_for(conn)):
                flash("Сообщение отправлено.")
            else:
                flash("Бот этого мессенджера выключен: сообщение не отправлено.", "error")
        except ValueError as err:
            flash(str(err), "error")
        return redirect("/chats/bot/%d" % dialog_id)
