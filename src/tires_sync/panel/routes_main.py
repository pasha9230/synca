from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlencode

from flask import abort, flash, redirect, render_template, request

from .. import analytics, daily_summary, new_filter, order_alerts, staging, store, tochki_feed
from ..settings_store import active_settings, get_active
from .common import SECTION_OF, author, can, current_user, get_conn, has_right, login_required, now, now_iso
from .data import load_merged, load_reference
from ..transport import urllib_transport
from . import service


def context(app):
    conn = get_conn()
    settings = active_settings(conn)
    parsed = load_merged(conn, settings, app.config["UNLOAD_PATH"])
    ref = load_reference(app.config["REFERENCE_PATH"])
    return conn, settings, parsed, ref


def catalog_scope(app, conn, parsed):
    """The settings and positions the catalog page shows with no filters (as `routes_catalog.build` makes them)."""
    from .routes_catalog import _view_settings
    _, raw = get_active(conn)
    staged = staging.summary(conn)
    effective = _view_settings(conn, raw, {} if staged["stale"] else staged["changes"])
    view, _ = tochki_feed.catalog_view(conn, parsed, app.config["UNLOAD_PATH"])
    return effective, service.hide_excluded(view, raw, conn, load_reference(app.config["REFERENCE_PATH"]))      # 4tochki: worked brands only


def register(app) -> None:
    from . import favorites
    app.jinja_env.globals["fav_here"] = favorites.here               # the star «В избранное» of the top bar (base.html)
    app.jinja_env.globals["mobile_bar"] = favorites.bar              # the bottom bar of a phone (base.html, office-mobile.css)

    def _feed_data(conn, settings, parsed, ref):
        return service.dashboard_data(conn, settings, parsed, ref, app.config["UNLOAD_PATH"], app.config.get("FEED_ROOT", ""),
                                      now().replace(tzinfo=None), catalog=catalog_scope(app, conn, parsed), login=current_user()["login"],
                                      author=app.config["AUTHOR"])

    @app.route("/")
    @login_required
    def index():
        """«Главная» = «Что сделать» (the owner 2026-12-23, the navigation, step 7): the cards of what waits for an action for this role
        (home_todo: the counters the panel has already), a few figures of the day (analytics.day_numbers; the money only with «деньги»),
        «Избранное» (favorites) and the person's own orders. The full «Дашборд» is in «Деньги и отчёты» (a link for who may open it)."""
        from . import favorites, home_todo, nav_catalog
        conn, settings, parsed, ref = context(app)
        local = (now() + timedelta(hours=3)).replace(tzinfo=None)                  # Moscow, as the times of the base
        day = analytics.day_numbers(conn, local, with_money=has_right("money"), without_points=True)   # the staff's page: not the points' chats
        login = current_user()["login"]
        todo = home_todo.cards(conn, login, local, day, app.config["AUTHOR"])
        d = _feed_data(conn, settings, parsed, ref)
        for a in d["attention"]:                                         # «#readiness» of «Фиды»: the block is on «Фиды» only (п. 13)
            if a["href"].startswith("#"):
                a["href"] = "/feeds" + a["href"]
        d["attention"] = [a for a in d["attention"] if _opens(a["href"])]      # no «Включить» to a closed page (Б1, П4 of the audit 08.11)
        fav = favorites.items(conn, login)
        pinned = {row["key"] for row in fav}
        return render_template("dashboard.html", d=d, day=day, mine=analytics.my_day(conn, login, local), todo=todo, fav=fav,
                               fav_max=favorites.MAX, fav_choice=[p for p in favorites.pinnable() if p.key not in pinned and p.key != "home"],
                               full_dash=nav_catalog.visible(nav_catalog.BY_KEY["dashboard"]),
                               journal=_journal_links())

    def _journal_links():
        """«Что произошло» on «Главная» (the owner 2026-12-24, the structure step 2): «Журнал» of «Настройки (общие)» and «Состояние
        системы», each for who may open it (their rights as before); [(title, href)]."""
        from . import nav_catalog, settings_hub
        out = [("Что произошло", row["href"]) for row in settings_hub.of_section(settings_hub.GENERAL) if row["key"] == "history"]
        if nav_catalog.visible(nav_catalog.BY_KEY["system_status"]):
            out.append(("Состояние системы", "/history/system"))
        return out

    @app.route("/favorites", methods=["POST"])
    @login_required
    def home_favorite():
        """«Избранное»: «В избранное» (the star of the top bar, «Добавить» of «Главной»), «Убрать», «Выше» — one's own setting (favorites)."""
        from . import favorites
        from .common import safe_path
        if current_user()["role"] in ("point", "client", "driver") or current_user().get("acting"):
            abort(403)
        conn, login = get_conn(), current_user()["login"]
        key, what = str(request.form.get("key") or ""), request.form.get("do")
        try:
            if what == "add":
                favorites.add(conn, login, key)
                flash("Добавлено в избранное: «%s»." % favorites.nav_catalog.BY_KEY[key].title, "ok")
            elif what == "remove":
                favorites.remove(conn, login, key)
                flash("Убрано из избранного.", "ok")
            elif what == "up":
                favorites.up(conn, login, key)
            else:
                abort(400)
        except favorites.FavoriteError as err:
            flash(str(err), "error")
        return redirect(safe_path(request.form.get("next") or "") or "/")

    @app.route("/settings/notify")
    @login_required
    def settings_notify_page():
        """«Настройки › Уведомления»: the morning summary in Telegram (was a line of the main page; п. 27 of the audit, 2026-11-08) and
        «Уведомления точек» with «Что видят точки» (the owner 2026-11-26: who has «Заказы», never a point). Section «Заказы» (common):
        the summary is shown to who has «Настройка» only."""
        from .common import own_point
        from .routes_point_notify import notify_values
        conn = get_conn()
        if not can("setup") and (own_point() is not None or current_user()["role"] == "point"):
            abort(403)
        values = notify_values(conn) if can("orders") and own_point() is None and current_user()["role"] != "point" else {}
        from .. import office_notify
        mine = office_notify.get(conn, current_user()["login"]) if current_user()["role"] != "point" else None
        if mine is not None:
            mine["hot"] = office_notify.hot_sound(conn, current_user()["login"])     # «Переданные клиенты» (2026-12-24)
        from .. import telegram_news
        return render_template("settings_notify.html", tab="notify", ntab="main", summary_on=daily_summary.is_on(conn), mine=mine,
                               news=telegram_news.switches(conn), **values)

    @app.route("/settings/notify/telegram", methods=["POST"])
    @login_required
    def telegram_news_toggle():
        """«Точка передала клиента» / «Новый B2B-заказ» in the office's Telegram (telegram_news, the owner 2026-12-07): on unless switched off."""
        from .. import telegram_news
        kind = str(request.form.get("kind") or "")
        if kind not in telegram_news.KINDS:
            abort(400)
        on = request.form.get("on") == "1"
        telegram_news.set_on(get_conn(), kind, on, now_iso(), author())
        flash("«%s» в Telegram: %s." % (telegram_news.KINDS[kind], "включено" if on else "выключено"))
        return redirect("/settings/notify")

    # ---- «Настройки → Уведомления → Каналы» (notify_channels, the owner 2026-12-10) --------------------------------------------------
    def _channels_page(found_ids=None):
        from .. import notify_channels as nc, telegram_news
        conn = get_conn()
        on = {k: telegram_news.is_on(conn, k) for k in telegram_news.KINDS}
        builtin = {"handover": "✓" if on.get("handover") else "выкл", "order_b2b": "✓" if on.get("b2b_order") else "выкл",
                   "km": "✓" if on.get("km") else "выкл", "critical": "✓ всегда"}
        return render_template("settings_notify_channels.html", tab="notify", ntab="channels", events=nc.EVENTS,
                               channels=nc.channel_rows(conn, app.config.get("SECRET_BOX")), builtin=builtin, found_ids=found_ids, is_owner=current_user()["role"] == "owner",
                               whatsapp_note=nc.WHATSAPP_NOTE)

    def _channel_owner(name):
        from .. import notify_channels as nc
        if name not in nc.CHANNELS:
            abort(404)
        if current_user()["role"] != "owner":                    # keys and recipients: the owner only (the partner looks)
            abort(403)

    @app.route("/settings/notify/channels")
    @login_required
    def settings_notify_channels():
        if not can("setup"):
            abort(403)
        return _channels_page()

    @app.route("/settings/notify/channels/<name>", methods=["POST"])
    @login_required
    def settings_notify_channel_save(name):
        from .. import notify_channels as nc
        _channel_owner(name)
        conn = get_conn()
        form = request.form
        try:
            to = nc.recipients_of(name, form.get("to", ""))
            nc.save(conn, app.config.get("SECRET_BOX"), name, form.get("on") == "1", to,
                    {k: form.get("kind_" + k) == "1" for k, _ in nc.EVENTS}, now_iso(), author(),
                    url=form.get("url") if name == "whatsapp" else None, token=None if name == "vk" else form.get("token", ""))
        except nc.ChannelError as err:
            conn.rollback()
            flash(str(err), "error")
            return redirect("/settings/notify/channels#ch-" + name)
        flash("«%s»: сохранено." % nc.CHANNELS[name])
        return redirect("/settings/notify/channels#ch-" + name)

    @app.route("/settings/notify/channels/<name>/test", methods=["POST"])
    @login_required
    def settings_notify_channel_test(name):
        from .. import notify_channels as nc
        _channel_owner(name)
        got = nc.test(get_conn(), app.config.get("SECRET_BOX"), name, now_iso(), http=app.config.get("TG_HTTP") or urllib_transport)
        if got["sent"] and not got["failed"]:
            flash("«%s»: тестовое сообщение отправлено (%d)." % (nc.CHANNELS[name], got["sent"]))
        else:
            flash("«%s»: не отправлено — %s" % (nc.CHANNELS[name], "; ".join(got["failed"])[:300]), "error")
        return redirect("/settings/notify/channels#ch-" + name)

    @app.route("/settings/notify/channels/telegram/chat-ids", methods=["POST"])
    @login_required
    def settings_notify_channel_chat_ids():
        from .. import notify_channels as nc
        _channel_owner("telegram")
        try:
            found = nc.chat_ids(get_conn(), app.config.get("SECRET_BOX"), http=app.config.get("TG_HTTP") or urllib_transport)
        except nc.ChannelError as err:
            flash(str(err), "error")
            return redirect("/settings/notify/channels#ch-telegram")
        return _channels_page(found_ids=found)

    @app.route("/settings/notify/mine", methods=["POST"])
    @login_required
    def settings_notify_mine():
        """«Мои уведомления» (office_notify, the owner 2026-11-27/28): one's own sound and notifications of the important tasks."""
        from .. import office_notify
        if current_user()["role"] == "point":
            abort(403)
        sound = request.form.get("sound") == "1"
        office_notify.put(get_conn(), current_user()["login"], sound)
        msg = "Звук важных задач включён: не чаще 2 раз в день, в рабочее время." if sound else "Звук и уведомления важных задач выключены."
        if request.form.get("hot_form"):                  # «Переданные клиенты» (2026-12-24): a form of before has no such field
            hot = office_notify.put_hot(get_conn(), current_user()["login"], request.form.get("hot") == "1")
            msg += " Звук переданных клиентов: %s." % ("включён" if hot else "выключен")
        flash(msg)
        return redirect("/settings/notify#mine-notify")

    def _opens(href: str) -> bool:
        """The person may open the page of a line of «Требует внимания» (an outside link: yes)."""
        if not href.startswith("/"):
            return True
        try:
            endpoint, _args = app.url_map.bind("localhost").match(href.split("#")[0].split("?")[0], method="GET")
        except Exception:                                                # no such page here: the line is not the person's to act on
            return False
        section = SECTION_OF.get(endpoint)
        return section is not None and can(section) and (section != "analytics" or has_right("money"))

    @app.route("/feeds")
    @login_required
    def feeds_page():
        """The feeds on one page: the accounts, the last run, the readiness, what needs attention about them."""
        conn, settings, parsed, ref = context(app)
        d = _feed_data(conn, settings, parsed, ref)
        return render_template("feeds.html", d=d, feed_attention=d["attention"])

    @app.route("/summary/toggle", methods=["POST"])
    @login_required
    def summary_toggle():
        on = request.form.get("on") == "1"
        daily_summary.set_on(get_conn(), on, now_iso(), author())
        flash("Утренняя сводка включена: придёт после 9:00 МСК." if on else "Утренняя сводка выключена.")
        return redirect("/settings/notify")

    @app.route("/new")
    @login_required
    def new_positions():
        conn, settings, parsed, _ref = context(app)
        run = store.last_run(conn)
        days = request.args.get("days", "")
        days = int(days) if days.isascii() and days.isdigit() and 0 < int(days) <= 3650 else None
        if days:
            cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat(timespec="seconds")
            after = store.run_before(conn, cutoff)
        else:
            after = store.get_new_marker(conn)
        report = store.new_since(conn, after) if run else None
        if report:
            report["goods"] = new_filter.visible(settings, report["goods"])                   # goods of brands that are off for publication are not shown
        for g in (report or {}).get("goods", ()):                                  # rows saved earlier hold the supplier's Russian spelling
            offer = parsed.offers.get(g["goods_id"])
            if offer is not None and offer.name_orig:
                g["name"] = offer.name_orig
        runs = conn.execute("SELECT COUNT(*) FROM run").fetchone()[0]
        return render_template("new_positions.html", run=run, report=report, days=days, only_baseline=runs <= 1)

    @app.route("/new/seen", methods=["POST"])
    @login_required
    def new_positions_seen():
        conn = get_conn()
        run = store.last_run(conn)
        if run:
            store.mark_new_seen(conn, run["id"])
            flash("Отмечено: новые позиции до этого запуска просмотрены.")
        return redirect("/new")
