"""«Настройки → Модули» (the owner 2026-12-12): every switch of the panel on one page, by groups. Nothing is copied: a row reads the switch
where it lives and changes it by the same function its own page calls (the same journal); the right to change is that of its own form
(common.can_post of its endpoint and the check its handler makes), else the row is shown switched off. No new setting is made here.

An item: {key, group (its tab), sub (its subgroup), tab (slug), title, what, href, on, may, kind}; kind «switch» goes to /settings/modules/switch (switch() below), kind «post» (the
bots: they call Telegram/Max on the way) is a form straight to the endpoint of its own page; `may_on` False: switched on only on its own
page (a mode must be chosen there)."""
from __future__ import annotations

from typing import Callable, Dict, List, Optional

from flask import current_app

from .common import can, can_post, current_user

# the tabs of the page (the owner 2026-12-14: «разбей на вкладки»): slug for ?tab=, the name; a row's `group` is the name of its tab, `sub` the
# heading of its subgroup inside the tab (in the order the rows are added)
TABS = (("orders", "Заказы"), ("points", "Точки"), ("b2b", "B2B и клиенты"), ("channels", "Каналы и Авито"),
        ("messages", "Сообщения и уведомления"), ("finance", "Финансы"), ("stock", "Склад"))
GROUPS = tuple(name for _, name in TABS)
TAB_OF = {name: slug for slug, name in TABS}
TEXT_SUBS = {"client": "Клиенту", "point": "Точкам", "manager": "Менеджеру"}      # message_texts.TO → the subgroup of «Сообщения»


class HubError(ValueError):
    """A switch refused; the text is for the person."""


def _role() -> str:
    return current_user()["role"]


def _owner() -> bool:
    return _role() == "owner"


def _office() -> bool:
    from .common import own_point
    return own_point() is None


def _points_switch() -> bool:                                  # routes_point_notify._may_switch_points
    from .routes_point_notify import SWITCH_ROLES
    return _role() in SWITCH_ROLES and can("orders", "edit") and _office()


def _review_editor() -> bool:
    from .. import avito_reviews
    return _role() in avito_reviews.EDITORS


def _finance_role() -> bool:
    from .routes_finance import ROLES
    return _role() in ROLES


def _yes() -> bool:
    return True


# ---- the rows ------------------------------------------------------------------------------------------------------------------------

def _row(rows: list, key: str, group: str, title: str, what: str, href: str, on: bool, endpoint: str, extra: Callable[[], bool] = _yes,
         **more) -> None:
    rows.append(dict({"key": key, "group": group, "title": title, "what": what, "href": href, "on": bool(on), "kind": "switch",
                      "may": bool(can_post(endpoint) and extra()), "may_on": True}, **more))


def _accounts(conn) -> List[dict]:
    from .. import connections
    return [dict(a, label=connections.display_name(conn, a["id"])) for a in connections.list_accounts(conn)]


def items(conn) -> List[dict]:
    """Every switch with its state now and whether the person may change it; in the order of TABS, then of SUBS inside a tab."""
    from .. import (avito_reviews, avito_stock, addr_split, b2b_money, b2b_program, bot_max, bot_telegram, channels, connections,
                    daily_summary, finance_dds, km_auto, message_texts, notify_channels as nc, order_points, order_report, order_sheet,
                    order_wait, point_notify as pn, point_summary as ps, review_ask, site_api, stock_places as sp, supplier_mail,
                    telegram_news, tiktak)
    rows: List[dict] = []
    # Заказы
    g = "Заказы"
    for a in tiktak.listing(conn):
        _row(rows, "tiktak:%d" % a["id"], g, "Тик-Так: %s" % a["name"], "своё автодействие по заказам", "/orders/settings/tiktak/%d" % a["id"],
             a["enabled"], "tiktak_switch", _owner, sub="Тик-Так: автодействия")
    s = km_auto.settings(conn)
    for k, title, what in (("send_file", "Списание КМ: прислать файл", "по расписанию — задача и Telegram администратору с файлом на списание"),
                           ("mail_auto", "Списание КМ: отправлять файл письмом сам", "файл по расписанию уходит письмом поставщику и "
                                                                                   "сам отмечается «Отправил»"),
                           ("remind_unsent", "Списание КМ: напомнить, что файл не отправлен", "напоминание, если файл на списание не отправлен"),
                           ("remind_answer", "Списание КМ: напомнить, что нет ответа MIM", "напоминание, если нет ответа на файл MIM"),
                           ("remind_old", "Списание КМ: напомнить, что заказы ждут списания", "напоминание о заказах, которые давно ждут списания")):
        _row(rows, "km:" + k, g, title, what, "/orders/km?tab=schedule", s[k], "orders_km_settings", sub="Списание КМ")
    for sch in km_auto.schedules(conn):
        _row(rows, "km_schedule:%d" % sch["id"], g, "Списание КМ: расписание %s, %s" % (sch["day_name"], sch["at"]),
             "в этот день и час панель сама собирает файл на списание", "/orders/km?tab=schedule", sch["active"], "orders_km_schedule_toggle",
             sub="Списание КМ")
    sh = order_sheet.settings(conn)
    _row(rows, "sheet", g, "Google-таблица заказов", "панель сама записывает заказы в Google-таблицу", "/connections/sheet",
         sh["enabled"], "connections_sheet", sub="Google-таблица")
    # Точки
    g = "Точки"
    _row(rows, "point_income", g, "Страница «Доход» у точек", "точки видят свой доход, бонусы и KPI", "/settings/notify#points-notify",
         order_report.income_shown(conn), "points_notify", _points_switch, sub="Что видят точки")
    _row(rows, "point_compare", g, "Вкладка «Другие точки» у точек", "в «Сводках» точки видят итоги других точек",
         "/settings/notify#points-notify", ps.compare_shown(conn), "points_notify", _points_switch, sub="Что видят точки")
    # B2B и клиенты
    g = "B2B и клиенты"
    _row(rows, "b2b_program", g, "B2B: программы и уровни", "скидка клиента «Продаёт» по уровню за заказы и шины месяца", "/b2b/programs",
         b2b_program.enabled(conn), "b2b_programs_save", sub="B2B-клиенты")
    _row(rows, "b2b_credit", g, "B2B: лимит долга", "клиент не оформит заказ, пока долг больше лимита его уровня", "/b2b/settings#credit",
         b2b_money.settings(conn)["on"], "b2b_credit_save", sub="B2B-клиенты")
    _row(rows, "review_auto", g, "Автозапрос отзывов", "просьба оставить отзыв уходит клиенту сама; выключено — задача менеджеру",
         "/reviews?tab=settings#ask", review_ask.auto_on(conn), "reviews_ask_auto", _owner, sub="Отзывы")
    for a in _accounts(conn):
        flags = avito_reviews.account_flags(conn, a["id"])
        for k, name in avito_reviews.FLAGS.items():
            _row(rows, "review:%d:%s" % (a["id"], k), g, "Отзывы, %s: %s" % (a["label"], name), "отзывы этого аккаунта Авито",
                 "/reviews?tab=settings#acc-%d" % a["id"], flags[k], "reviews_account_save", _review_editor, sub="Отзывы")
    # Каналы и Авито
    g = "Каналы и Авито"
    for a in _accounts(conn):
        sub = "Авито: %s" % a["label"]
        mode = avito_stock.config(conn, a["id"])["mode"]
        _row(rows, "avito_stock:%d" % a["id"], g, "Остатки на Авито, %s" % a["label"], "остаток объявлений уходит на Авито ступенями; "
             "сейчас: %s" % avito_stock.MODE_LABELS[mode], "/connections/avito/%d#stock" % a["id"], mode != "off", "connections_account_stock",
             may_on=False, sub=sub)
        _row(rows, "addr_split:%d" % a["id"], g, "Не повторять адрес, %s" % a["label"], "одна позиция на разных аккаунтах — на разных точках",
             "/connections/avito/%d#tab-addr" % a["id"], addr_split.enabled(conn, a["id"]), "addresses_split", sub=sub)
        _row(rows, "own_photos:%d" % a["id"], g, "Свои фото шин, %s" % a["label"], "в объявлениях аккаунта — свои фото из библиотеки",
             "/connections/avito/%d" % a["id"], connections.account_own_photos(conn, a["id"]), "connections_account_own_photos", sub=sub)
    from .routes_photos import SWITCH_KEY
    from .. import photo_library, store
    _row(rows, "photos_feed", g, "Свои фото шин в фиде", "в объявлениях — свои фото из библиотеки вместо фото поставщика", "/photos/review",
         store.get_state(conn, SWITCH_KEY) == "1", "photos_switch", sub="Фото шин")
    _row(rows, "photos_queue", g, "Очередь генерации фото", "новые фото шин ставятся в очередь и генерируются", "/photos/review?tab=queue",
         not photo_library.queue_stopped(conn), "photos_queue_switch", sub="Фото шин")
    _row(rows, "site_callbacks", g, "Сайт: приём заявок «Перезвоните»", "заявки с сайта становятся задачами «Перезвонить»",
         "/connections/site", site_api.callbacks_on(conn), "connections_site", sub="Сайт")
    for ch in channels.list_extra(conn):
        if ch["kind"] == channels.BOT:                             # the bot's channel: on/off with the bot (routes_channels)
            continue
        _row(rows, "channel:%d" % ch["id"], g, "Канал продаж «%s»" % ch["name"], "файл канала отдаётся по ссылке",
             "/settings/channels/ch-%d?tab=feed" % ch["id"], ch["enabled"], "settings_channel_switch", sub="Свои каналы продаж")
    for name, title, mod, path in (("telegram", "Бот-продавец в Telegram", bot_telegram, "/connections/bots/telegram"),
                                   ("max", "Бот-продавец в Max", bot_max, "/connections/bots/max")):
        on = mod.is_on(conn)
        endpoint = "connections_bots_%s_%s" % ("tg" if name == "telegram" else "max", "off" if on else "on")
        _row(rows, "bot:" + name, g, title, "покупатели подбирают шины и оформляют заказ в чате", "/connections/bots#" +
             ("tg" if name == "telegram" else "max"), on, endpoint, kind="post", action=path + ("/off" if on else "/on"), sub="Боты-продавцы")
    # Сообщения и уведомления: to the client, to the points, to the managers, to the supplier, the panel's own news
    g = "Сообщения и уведомления"
    _row(rows, "wait_auto", g, "Автоотправка предложений из листа ожидания", "появилась позиция или аналог — клиенту в чат уходит "
         "предложение само; выключено — менеджеру задача с готовым текстом", "/orders/templates#wait-auto", order_wait.auto_on(conn),
         "orders_wait_autosend", _owner, sub="Клиенту")
    for p in order_points.list_points(conn):
        _row(rows, "point_notify:%d" % p["id"], g, "Уведомления точки «%s»" % p["name"], "всплывающие уведомления на «Рабочем месте» точки",
             "/settings/notify#points-notify", pn.state(conn, p["id"])["enabled"], "points_notify", _office, sub="Точкам")
    for t in message_texts.listing(conn):
        _row(rows, "text:" + t["key"], g, "Сообщение: %s" % t["name"], "выключено — это сообщение никому не уходит", "/orders/templates#t-" +
             t["key"], t["enabled"], "orders_text_switch", sub=TEXT_SUBS.get(t["to"], "Менеджеру"))
    for t in supplier_mail.listing(conn):
        if t["km"]:
            continue
        _row(rows, "smail:" + t["key"], g, "Письмо поставщику: %s" % t["name"], "выключено — такие письма не отправляются",
             "/orders/templates/supplier#m-" + t["key"], t["enabled"], "supplier_mail_template_switch", sub="Поставщику")
    for name, title in nc.CHANNELS.items():
        _row(rows, "notify:" + name, g, "Уведомления в канал «%s»" % title, "новости панели уходят получателям этого канала",
             "/settings/notify/channels#ch-" + name, nc.get(conn, name)["on"], "settings_notify_channel_save", _owner, sub="Команде")
    for n in telegram_news.switches(conn):
        _row(rows, "tg_news:" + n["kind"], g, "Telegram: %s" % n["name"], "сообщение в Telegram %s" % n["who"], "/settings/notify",
             n["on"], "telegram_news_toggle", sub="Команде")
    _row(rows, "daily_summary", g, "Утренняя сводка", "сводка за вчера приходит после 9:00 МСК", "/settings/notify", daily_summary.is_on(conn),
         "summary_toggle", sub="Команде")
    # Финансы
    _row(rows, "dds_supplier", "Финансы", "ДДС: закупка у поставщика", "закупка проданных заказов сама считается долгом поставщику",
         "/finance/dds?v=opens", finance_dds.settings(conn)["supplier_auto"], "finance_dds_settings", _finance_role, sub="ДДС")
    # Склад: own places and where the goods come from
    _row(rows, "own_stock", "Склад", "Модуль: Свой склад", "места хранения своих шин: приход, расход, перемещение, инвентаризация",
         "/stock#own", sp.own_on(conn), "settings_modules_page", lambda: can("setup", "edit"), sub="Свой склад")
    from .. import tochki_feed
    tochki_id = tochki_feed.config(conn)["supplier_id"]
    for sup in connections.list_suppliers(conn):
        if sup["id"] == 1:                                         # the main supplier is never off (connections.set_supplier_on)
            continue
        _row(rows, "supplier:%d" % sup["id"], "Склад", "Поставщик «%s»" % sup["name"], "выключенный нигде не виден и не используется, загрузка "
             "не идёт", "/connections/tochki" if sup["id"] == tochki_id else "/connections/webmim/%d" % sup["id"],
             connections.supplier_on(conn, sup["id"]), "connections_supplier_switch", _owner, sub="Поставщики")
    order = {name: i for i, name in enumerate(GROUPS)}
    for r in rows:
        r["tab"] = TAB_OF[r["group"]]
    rows.sort(key=lambda r: order[r["group"]])                     # stable: the subgroups keep the order they were added in
    return rows


def tabs(rows: List[dict]) -> List[dict]:
    """The tabs with their subgroups: {slug, name, rows, on, total, subs: [{name, rows}]}; an empty tab is still shown (0 из 0)."""
    out = []
    for slug, name in TABS:
        mine = [r for r in rows if r["group"] == name]
        subs: Dict[str, list] = {}
        for r in mine:
            subs.setdefault(r.get("sub") or name, []).append(r)
        out.append({"slug": slug, "name": name, "rows": mine, "on": sum(1 for r in mine if r["on"]), "total": len(mine),
                    "subs": [{"name": k, "rows": v} for k, v in subs.items()]})
    return out


def tab_slug(value) -> str:
    """?tab= of the page: a known slug, else the first tab."""
    value = str(value or "")
    return value if value in dict(TABS) else TABS[0][0]


def grouped(rows: List[dict]) -> List[dict]:
    return [{"name": name, "rows": [r for r in rows if r["group"] == name]} for name in GROUPS if any(r["group"] == name for r in rows)]


# ---- the switch: the same function as its own page --------------------------------------------------------------------------------------

def _num(value) -> str:
    return str(value)                                   # as saved: the form takes it back unchanged (no rounding)


def switch(conn, key: str, on: bool, now: str, local: str, author: str) -> str:
    """Change one switch (the row must be `may`: the caller checks); returns the text for the person; HubError when refused."""
    from .. import users
    head, _, rest = str(key).partition(":")
    box = current_app.config.get("SECRET_BOX")
    word = "включено" if on else "выключено"
    if head == "wait_auto":
        from .. import order_wait
        return "Автоотправка предложений из листа ожидания: %s." % word if order_wait.set_auto(conn, on, now, author) else "Настройка не менялась."
    if head == "tiktak":
        from .. import tiktak
        try:
            tiktak.set_enabled(conn, int(rest), on, local, author)
        except tiktak.TikTakError as err:
            raise HubError(str(err)) from None
        return "Автодействие %s." % ("включено" if on else "выключено")
    if head == "km":
        from .. import km_auto
        s = km_auto.settings(conn)
        if rest not in km_auto.SWITCHES:
            raise HubError("Нет такой настройки.")
        form = {k: ("1" if (on if k == rest else s[k]) else "") for k in km_auto.SWITCHES}
        form.update({k: str(s[k]) for k in km_auto.LIMITS})
        km_auto.save_settings(conn, form, local, author)
        return "Списание КМ: %s." % word
    if head == "km_schedule":
        from .. import km_auto
        try:
            current = km_auto._schedule(conn, int(rest))
        except km_auto.AutoError as err:
            raise HubError(str(err)) from None
        if bool(current["active"]) != bool(on):
            km_auto.toggle_schedule(conn, current["id"], local, author)
        return "Расписание %s." % ("включено" if on else "выключено")
    if head == "sheet":
        from .. import order_sheet
        s = order_sheet.settings(conn)
        if on and (not s["url"] or s["url"] != s["secret_for"]):
            raise HubError("Сначала впишите адрес таблицы и секрет в «Подключения → Google-таблица».")
        try:
            order_sheet.save_settings(conn, s["url"], on, now, author)
        except order_sheet.SheetError as err:
            raise HubError(str(err)) from None
        return "Google-таблица: %s." % word
    if head == "point_income":
        from .. import order_report
        order_report.set_income_shown(conn, on, now, author)
        return "Точки видят страницу «Доход»." if on else "Страница «Доход» скрыта от точек."
    if head == "point_compare":
        from .. import point_summary
        point_summary.set_compare_shown(conn, on, now, author)
        return "Точки видят вкладку «Другие точки» в «Сводках»." if on else "Вкладка «Другие точки» скрыта от точек."
    if head == "point_notify":
        from .. import point_notify as pn
        if pn.state(conn, int(rest))["enabled"] != bool(on):
            try:
                pn.switch(conn, int(rest), on, local, author, users.person_name(conn, current_user()["login"], current_app.config.get("AUTHOR", "")))
            except pn.NotifyError as err:
                conn.rollback()
                raise HubError(str(err)) from None
        return "Уведомления точки включены." if on else "Уведомления точки выключены."
    if head == "b2b_program":
        from .. import b2b_program
        s = b2b_program.settings(conn)
        form = {"on": "1" if on else "", "first": s["first"], "guard_pct": _num(s["guard_pct"])}
        for t in s["tiers"]:
            form.update({"name_" + t["code"]: t["name"], "pct_" + t["code"]: _num(t["pct"]), "from_" + t["code"]: str(int(t["from"])),
                         "orders_" + t["code"]: str(int(t["orders"]))})
        try:
            b2b_program.save_settings(conn, form, now, author)
        except b2b_program.ProgramError as err:
            raise HubError(str(err)) from None
        return "Программы B2B: %s." % word
    if head == "b2b_credit":
        from .. import b2b_money
        s = b2b_money.settings(conn)
        form = dict({"on": "1" if on else "", "since": s["since"]}, **{"limit_" + c: str(v) for c, v in s["limits"].items()})
        try:
            b2b_money.save_settings(conn, form, now, author)
        except b2b_money.MoneyError as err:
            raise HubError(str(err)) from None
        return "Лимит долга B2B: %s." % word
    if head == "review_auto":
        from .. import review_ask
        return "Автозапрос отзывов %s." % ("включён" if on else "выключен") if review_ask.set_auto(conn, on, local, author) else "Настройка не менялась."
    if head == "review":
        from .. import avito_reviews, connections
        account, _, flag = rest.partition(":")
        if flag not in avito_reviews.FLAGS or connections.get_account(conn, int(account)) is None:
            raise HubError("Нет такой настройки.")
        flags = avito_reviews.account_flags(conn, int(account))
        flags[flag] = bool(on)
        avito_reviews.set_account_flags(conn, int(account), flags["load_on"], flags["answer_on"], flags["ask_on"], local, author)
        text = "Отзывы: «%s» — %s." % (avito_reviews.FLAGS[flag], word)
        return text + (" " + avito_reviews.ASK_NEEDS_LOAD if flags["ask_on"] and not flags["load_on"] else "")
    if head == "supplier":
        from .. import connections
        try:
            connections.set_supplier_on(conn, int(rest), on, now, author)
        except ValueError as err:
            raise HubError(str(err)) from None
        return ("Поставщик включён: его позиции вернутся после ближайшей загрузки." if on else
                "Поставщик выключен: его позиции больше нигде не видны и не используются, загрузка остановлена. Настройки сохранены.")
    if head == "avito_stock":
        from .. import avito_stock, connections
        if connections.get_account(conn, int(rest)) is None:
            raise HubError("Нет такого аккаунта.")
        if on:
            raise HubError("Остатки на Авито включаются в карточке аккаунта: там выбирается режим (все объявления или список).")
        cfg = avito_stock.config(conn, int(rest))
        if cfg["mode"] != "off":
            avito_stock.save_config(conn, int(rest), "off", "\n".join(cfg["codes"]), str(cfg["cap"] or ""), now, author)
        return "Остатки на Авито: выключено."
    if head == "addr_split":
        from .. import addr_split, connections
        if connections.get_account(conn, int(rest)) is None:
            raise HubError("Нет такого аккаунта.")
        addr_split.set_enabled(conn, int(rest), on, now, author)
        return "«Не повторять адрес на других аккаунтах»: %s. Адреса сменятся при ближайшем цикле." % word
    if head == "own_photos":
        from .. import connections
        if connections.get_account(conn, int(rest)) is None:
            raise HubError("Нет такого аккаунта.")
        connections.set_account_own_photos(conn, int(rest), on, now, author)
        return "Свои фото шин в этом аккаунте %s. Применится при ближайшем цикле." % ("включены" if on else "выключены")
    if head == "channel":
        from .. import channels
        found = channels.get_extra(conn, int(rest))
        if found is None or found["kind"] == channels.BOT:
            raise HubError("Нет такого канала.")
        channels.set_extra_enabled(conn, found["id"], on, now, author)
        return "Канал включён: файл снова отдаётся по ссылке." if on else "Канал выключен: по ссылке файл больше не отдаётся."
    if head == "site_callbacks":
        from .. import site_api
        try:
            site_api.save_settings(conn, min_stock_text=str(site_api.min_stock(conn)), on=on, to=site_api.manager(conn), now=local,
                                   author=author, hook_url=None)
        except ValueError as err:
            raise HubError(str(err) + " Выберите ответственного за заявки в «Подключения → Сайт».") from None
        return "Приём заявок с сайта: %s." % word
    if head == "notify":
        from .. import notify_channels as nc
        if rest not in nc.CHANNELS:
            raise HubError("Нет такого канала.")
        c = nc.get(conn, rest)
        try:
            nc.save(conn, box, rest, on, c["to"], c["kinds"], now, author, url=None, token=None)
        except nc.ChannelError as err:
            conn.rollback()
            raise HubError(str(err)) from None
        return "«%s»: %s." % (nc.CHANNELS[rest], word)
    if head == "tg_news":
        from .. import telegram_news
        if rest not in telegram_news.KINDS:
            raise HubError("Нет такой настройки.")
        telegram_news.set_on(conn, rest, on, now, author)
        return "«%s» в Telegram: %s." % (telegram_news.KINDS[rest], word)
    if head == "daily_summary":
        from .. import daily_summary
        daily_summary.set_on(conn, on, now, author)
        return "Утренняя сводка включена: придёт после 9:00 МСК." if on else "Утренняя сводка выключена."
    if head == "text":
        from .. import message_texts, orders
        try:
            message_texts.switch(conn, rest, on, author, now)
        except orders.OrderError as err:
            raise HubError(str(err)) from None
        return "Сообщение снова отправляется." if on else "Сообщение выключено: никому не отправляется."
    if head == "photos_feed":
        from .routes_photos import SWITCH_KEY
        from .. import store
        store.set_state(conn, SWITCH_KEY, "1" if on else "0")
        return "Свои фото в фиде включены." if on else "Свои фото в фиде выключены."
    if head == "photos_queue":
        from .. import photo_library, store
        store.set_state(conn, photo_library.QUEUE_STOP_KEY, "0" if on else "1")
        return "Очередь запущена." if on else "Очередь остановлена."
    if head == "smail":
        from .. import supplier_mail
        try:
            supplier_mail.switch(conn, rest, on, local, author)
        except supplier_mail.MailError as err:
            raise HubError(str(err)) from None
        return "Шаблон включён." if on else "Шаблон выключен: такие письма не отправляются."
    if head == "dds_supplier":
        from .. import finance_dds
        s = finance_dds.settings(conn)
        form = {"auto_from": s["auto_from"], "cash_wallet": s["cash_wallet"], "tk_wallet": s["tk_wallet"], "prepay_wallet": s["prepay_wallet"],
                "supplier_auto": "1" if on else "", "cash_days": str(s["cash_days"])}
        try:
            finance_dds.save_settings(conn, form, local, author)
        except finance_dds.DdsError as err:
            raise HubError(str(err)) from None
        return "ДДС: закупка у поставщика %s." % ("считается" if on else "не считается")
    if head == "own_stock":
        from .. import stock_places as sp
        sp.set_own_on(conn, on, now, author)
        return "«Свой склад» %s." % ("включён" if on else "выключен")
    raise HubError("Нет такой настройки.")


def find(rows: List[dict], key: str) -> Optional[dict]:
    return next((r for r in rows if r["key"] == key), None)


def states(conn) -> Dict[str, bool]:
    """key → on: for the tests («до = после»)."""
    return {r["key"]: r["on"] for r in items(conn)}
