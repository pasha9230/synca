"""«Настройки»: the general ones and the settings of every section (the owner 2026-12-17, the mockup 1; the navigation step 5, 2026-12-23,
plans/2026-12-23-nav-inventory.md §2.1–2.2). Every item belongs to one place: «Настройки (общие)» (the company, users and roles, security,
connections, modules, history, the look, «Все настройки разделов») or the ⚙ of a section of the menu («Продажи и клиенты», «Заказы и
доставка», «Товар и цены», «Склад и точки», «Деньги и отчёты», «Задачи и команда»). Only the place in the menu changes: the addresses, the
forms, the values and the rights stay (a page opens with the same roles as before; the menu inside shows a page only to who may open it: the
right of its route, common.check_access, plus the check the route or its former tab made).

An item with paths is a page of «Настройки» (the menu inside is drawn on it); an item without paths is a link to a setting that lives on
another page (↗: «Получатели денег» on «ДДС», «Наши точки», «Распределение по точкам» on «Компания»…).

base.html draws the menu inside on every page an item matches (hub()); the ⚙ of a section: /settings/section/<key> (its settings with a
line of what each is), «Все настройки разделов»: /settings/sections; the search: /settings/search and settings_hub.js."""
from __future__ import annotations

from typing import List, Optional

from flask import current_app, g, request
from werkzeug.exceptions import HTTPException

from .common import SECTION_OF, can, current_user, has_right, sums_open
from .. import users

# the places of the settings: «Настройки (общие)» and the sections of the menu (nav_catalog.MENU, in its order)
GENERAL = "general"
PLACES = ((GENERAL, "Настройки (общие)"), ("sales", "Продажи и клиенты"), ("orders", "Заказы и доставка"), ("goods", "Товар и цены"),
          ("stock", "Склад и точки"), ("money", "Деньги и отчёты"), ("team", "Задачи и команда"))
TITLES = dict(PLACES)
SECTIONS = tuple(key for key, _ in PLACES if key != GENERAL)


def _role() -> str:
    return current_user()["role"]


def _yes() -> bool:
    return True


def _owner() -> bool:                                       # «Роли и права»: the built-in owner only (routes_roles, the former tab)
    return _role() == "owner"


def _owner_partner() -> bool:                               # «Условия расчёта» (routes_calc_terms, the former tab)
    return _role() in ("owner", "partner")


def _money() -> bool:                                       # «Расчёты», «Товарный чек» (the former tabs of «Настройки заказов»)
    return has_right("money")


def _supplier() -> bool:                                    # «Письма поставщику» (the former tab)
    return has_right("supplier")


def _setup() -> bool:                                       # «Каналы уведомлений» (routes_main: «Настройка» only)
    return can("setup")


def _orders() -> bool:                                      # «Уведомления точек» (the block of «Уведомления»: who has «Заказы», not of a point)
    from .common import own_point
    return can("orders") and own_point() is None


def _km() -> bool:                                          # «Списание КМ» (nav_catalog: the menu's item)
    return can("orders") and has_right(("supplier", "oth_return"))


def _reviews() -> bool:                                     # «Отзывы» (nav_catalog: the owner and the partner)
    return can("analytics") and _role() in ("owner", "partner")


def _finance() -> bool:                                     # «Финансы», «Дашборд» (nav_catalog: the owner and the partner with «деньги»)
    return can("analytics") and has_right("money") and _role() in ("owner", "partner")


def _history_href() -> str:                                 # without «Настройка» (chats, viewer) «История» opens «События позиций»
    return "/history" if can("setup") else "/history/ads"


# key, place (PLACES), group (None: no heading), title, href (or a function), the paths it is active on ("=" exact, else a prefix; none —
# a link to a setting on another page), the extra check, the words the search knows it by
ITEMS = (
    # --- «Настройки (общие)» ----------------------------------------------------------------------------------------------------------
    # no «Компания» (the structure step 4, 2026-12-24): the page held the feed's settings, not the company's — it is «Товар и цены ⚙ →
    # Каналы и выгрузка → Остатки и публикация фида»; the only company data in the panel are the seller's details of «Товарный чек»
    # «Журнал» (the owner 2026-12-24, the structure step 2; since step 4 the first page of «Настройки (общие)»): what happened — who did what, the versions and the rollback, the state of
    # the system; the former «История», the same pages and rights
    ("history", GENERAL, None, "Журнал", _history_href, ("/history", "/points/history"), _yes,
     "журнал история что произошло кто что сделал версии откат события позиций каталог по часам история точек состояние системы сбои"),
    ("users", GENERAL, None, "Пользователи", "/users", ("/users",), _yes,
     "сотрудники приглашение пароль сбросить вход выключить роль ответственный за заказы клиентов подпись в таблице имя основного входа"),
    ("roles", GENERAL, None, "Роли и права", "/settings/roles", ("/settings/roles",), _owner,
     "права роль доступ функции галочки личные права"),
    ("security", GENERAL, None, "Безопасность и входы", "/users/security", ("/users/security",), _yes,
     "входы сессии пароль неверный пароль ip устройство завершить сессию сколько держать вход открытым дней лимит попыток подбор пароля блокировка"),
    # «Уведомления» (the owner 2026-12-24, the structure step 3): who gets what — critical, orders, mine, points — on one page; each value
    # is still set on its own page (⚙ «Продажи» → «Каналы уведомлений», ⚙ «Задачи» → «Уведомления», «Подключения → Telegram»)
    ("notifications", GENERAL, None, "Уведомления", "/settings/notifications", ("=/settings/notifications",), _yes,
     "уведомления кто что получает куда приходят сбои критичное telegram вк max колокольчик сторож чат администратора уведомления точек уведомления о сбоях каналы уведомлений мои уведомления"),
    ("connections", GENERAL, None, "Подключения", "/connections", (), _yes,
     "ключи пароли доступы авито webmim mim почта боты сайт telegram вк таблица openai"),
    ("modules", GENERAL, None, "Модули", "/settings/modules", ("/settings/modules",), _yes,
     "включатели тумблеры модули выключить включить переключатели"),
    ("ui_new", GENERAL, None, "Внешний вид", "/ui-new", (), _yes,
     "внешний вид стиль оформление новый вид"),
    # --- «Продажи и клиенты» ⚙ --------------------------------------------------------------------------------------------------------
    ("templates", "sales", "Сообщения", "Шаблоны клиенту", "/orders/templates", ("/orders/templates",), _yes,
     "шаблоны сообщений тексты лист ожидания автосообщения"),
    ("bot_answers", "sales", "Сообщения", "Автоответы бота точкам", "/orders/inbox/answers", ("/orders/inbox/answers",), _yes,
     "автоответы бота точкам вк ответ сам слова"),
    ("vk_copy", "sales", "Сообщения", "Копия событий заказа в ВК точки", "/connections/vk#copy", (), _setup,
     "копия событий вк точки приехал выдан отказ частичная выдача резервная копия запасной канал"),
    ("notify_channels", "sales", "Сообщения", "Каналы уведомлений", "/settings/notify/channels", ("/settings/notify/channels",), _setup,
     "каналы уведомлений telegram vk max whatsapp бот"),
    ("b2b_terms", "sales", "B2B-клиенты", "Условия по умолчанию", "/b2b/terms", ("/b2b/terms",), _yes,
     "условия клиентов b2b цены клиента"),
    ("b2b_programs", "sales", "B2B-клиенты", "Уровни и программы", "/b2b/programs", ("=/b2b/programs",), _yes,
     "уровни программы kpi бонус b2b"),
    ("b2b_kpi", "sales", "B2B-клиенты", "Программы-награды (KPI)", "/b2b/kpi", ("/b2b/kpi",), _yes,
     "программы kpi награда бонус баланс скидка следующий месяц начислить b2b"),
    ("b2b_settings", "sales", "B2B-клиенты", "Витрина и лимит долга", "/b2b/settings", ("/b2b/settings",), _yes,
     "витрина остатки рекомендованная цена страна производства лимит долга панель клиента телефон"),
    ("reviews_ask", "sales", "Отзывы", "Запрос отзыва и аккаунты отзывов", "/reviews?tab=settings", (), _reviews,
     "отзывы запрос отзыва шаблоны ответов аккаунты отзывов"),
    # --- «Заказы и доставка» ⚙ --------------------------------------------------------------------------------------------------------
    ("stages", "orders", "Заказы", "Воронки и этапы", "/orders/settings", ("=/orders/settings",), _yes,
     "воронка этап ответственный по умолчанию дежурный задача на возврат резерв правила"),
    ("fields", "orders", "Заказы", "Поля и виды задач", "/orders/settings/fields", ("/orders/settings/fields",), _yes,
     "свои поля виды задач"),
    ("tiktak", "orders", "Заказы", "Тик-Так (автодействия)", "/orders/settings/tiktak", ("/orders/settings/tiktak",), _yes,
     "автодействия автоматизация тик-так"),
    ("receipt", "orders", "Заказы", "Товарный чек", "/orders/settings/receipt", ("/orders/settings/receipt",), _money,
     "чек реквизиты продавца компания инн адрес телефон"),   # the company's details (step 4: no page «Компания»)
    ("supplier_mail", "orders", "Поставщик", "Шаблоны писем поставщику", "/supplier/templates", (), _supplier,
     "письма поставщику заявка корректировка возврат шаблоны свой шаблон новый"),
    ("supplier_returns", "orders", "Поставщик", "Возвраты поставщику: расписание черновиков", "/supplier/returns#schedule", (), _supplier,
     "возвраты поставщику черновик письма расписание раз в неделю согласование забор"),
    ("km_schedule", "orders", "Поставщик", "Списание КМ: расписание и отправка", "/orders/km?tab=schedule", (), _km,
     "маркировка км автофайл расписание отправка честный знак"),
    # --- «Товар и цены» ⚙ (цены и наценки Авито — вход из «Товар и цены», шаг 6; страницы те же) -----------------------------------
    ("avito_prices", "goods", "Цены", "Цены и наценки Авито", "/prices/avito", (), _yes,
     "цены наценки авито аккаунт поправки бренды порог остатка адреса остатки на авито"),
    ("brands", "goods", "Цены", "Общие бренды и наценки", "/settings/channels/general", ("/settings/channels/general", "/settings/brands"), _yes,
     "бренды наценки сезоны общие"),
    ("calc_terms", "goods", "Цены", "Условия расчёта", "/settings/calc-terms", ("/settings/calc-terms",), _owner_partner,
     "условия поставщика бонус еж скидка"),
    ("channels", "goods", "Каналы и выгрузка", "Каналы продаж", "/settings/channels", ("/settings/channels",), _yes,
     "каналы продаж сайт авито аккаунт что выгружать цены"),
    ("categories", "goods", "Каналы и выгрузка", "Категории товаров", "/settings/categories", ("/settings/categories",), _yes,
     "категории товаров поставщики каналы шины диски"),
    ("exclusions", "goods", "Каналы и выгрузка", "Исключения", "/settings/exclusions", ("/settings/exclusions",), _yes,
     "исключения не выгружать"),
    # the former «Настройки (общие) → Компания» (the structure step 4, 2026-12-24): what it holds is the feed's — the same page and form
    ("general", "goods", "Каналы и выгрузка", "Остатки и публикация фида", "/settings", ("=/settings",), _yes,
     "общие компания остатки отбор публикация порог остатка минимальный остаток диаметр лимит новых срок размещения за 4 шт комплект"),
    ("distribution", "goods", "Каналы и выгрузка", "Распределение по адресам Авито", "/settings#distribution", (), _yes,
     "распределение по точкам по адресам авито по умолчанию проценты штуки остаток"),
    # --- «Склад и точки» ⚙ ------------------------------------------------------------------------------------------------------------
    ("points_addr", "stock", "Точки", "Наши точки: адреса", "/connections/points", (), _yes,
     "точки адреса наши точки шиномонтаж"),
    ("points_notify", "stock", "Точки", "Уведомления точек и что видят точки", "/settings/notify#points-notify", (), _orders,
     "уведомления точек что видят точки другие точки доход точек"),
    # --- «Деньги и отчёты» ⚙ ----------------------------------------------------------------------------------------------------------
    ("avito_costs", "money", "Деньги", "Расходы Авито (%)", "/economics/avito-costs", ("/economics/avito-costs",), _yes,   # step 4
     "расходы авито комиссия авито реклама процент юнит экономика"),
    ("recipients", "money", "Деньги", "Получатели денег", "/finance/money/dds?v=opens#recipients", (), _finance,
     "кто получил получатель предоплата принять деньги партнёр водитель точка кошелёк"),
    ("money", "money", "Деньги", "Расчёты с точками", "/orders/settings/money", ("/orders/settings/money",), _money,
     "ставки выплата точке доход точек подписи долей"),
    ("split_shares", "money", "Деньги", "Деление прибыли: доли", "/finance/split/settings", (), _finance,
     "доли проценты партнёров настройки деления прибыли"),
    ("plan", "money", "Деньги", "План месяца", "/dashboard/plan", (), _finance,
     "план оборот цель месяца дашборд"),
    # --- «Задачи и команда» ⚙ ---------------------------------------------------------------------------------------------------------
    ("notify", "team", None, "Уведомления", "/settings/notify", ("/settings/notify", "/points/notify"), _yes,
     "уведомления мои уведомления звук задач колокольчик утренняя сводка telegram"),
)

# a line of what is inside, on the page of the ⚙ and «Все настройки разделов»
NOTES = {
    "general": "порог остатка, публикация, комплекты «за 4 шт.», распределение по адресам", "avito_costs": "комиссия и реклама Авито для прибыли", "users": "сотрудники, точки, клиенты B2B, водители", "roles": "что может каждая роль",
    "security": "журнал входов, сессии", "connections": "доступы и ключи: Авито, WebMIM, почта, боты, сайт", "modules": "все переключатели",
    "history": "что произошло: кто что сделал, версии и откат, состояние системы", "notifications": "кто что получает: сбои, заказы, мне, точкам", "ui_new": "вид панели",
    "templates": "тексты сообщений и лист ожидания", "bot_answers": "бот ВК отвечает точкам сам по словам", "notify_channels": "Telegram, Max, ВКонтакте", "b2b_terms": "общие бренды и % клиентов",
    "b2b_programs": "скидки уровней, KPI", "b2b_settings": "остатки словами, лимит долга", "reviews_ask": "когда и как просить отзыв",
    "stages": "этапы, ответственный по умолчанию, дежурный", "fields": "свои поля карточки", "tiktak": "что делать само при смене этапа",
    "receipt": "реквизиты чека", "supplier_mail": "заявка, корректировка, свои шаблоны", "supplier_returns": "черновики писем о возвратах", "km_schedule": "автофайл и отправка",
    "avito_prices": "по каждому аккаунту: наценки, бренды, адреса, остатки", "brands": "сезоны, наценки брендов", "calc_terms": "бонусы и скидки поставщика", "channels": "Авито, сайт, бот, B2B",
    "categories": "шины и диски по каналам", "exclusions": "что не выгружать",
    "points_addr": "адреса и данные точек", "points_notify": "что и куда приходит точкам, что они видят",
    "distribution": "по умолчанию, если у кабинета Авито не задано своё",
    "recipients": "кто может принять оплату: участники, точки, водитель", "money": "ставки выплат точкам",
    "split_shares": "доли участников", "plan": "для Дашборда",
    "notify": "мои уведомления, утренняя сводка",
}

# what the search finds inside a page (the item's own check applies): the parent item, the title, the address, the words; OWNER_ONLY:
# the blocks only the administrator sees on their page
OWNER_ONLY = frozenset({"Ответственный за заказы клиентов", "Имя основного входа", "Лист ожидания: предложения клиентам"})
INSIDE = (
    ("users", "Ответственный за заказы клиентов", "/users", "b2b заказы клиентов ответственный"),
    ("users", "Пригласить пользователя", "/users", "приглашение ссылка новый сотрудник"),
    ("users", "Сбросить вход", "/users", "пароль забыл"),
    ("users", "Имя основного входа", "/users", "имя администратор"),
    ("general", "Остатки и отбор", "/settings", "порог остатка"),
    ("stages", "Ответственный по умолчанию для новых заказов", "/orders/settings", "ответственный"),
    ("stages", "Клиенты с точек: дежурный", "/orders/settings", "дежурный"),
    ("stages", "Задача на возврат", "/orders/settings", "возврат поставщику"),
    ("stages", "Ответ клиента на напоминание о резерве", "/orders/settings", "резерв слова"),
    ("notify", "Мои уведомления", "/settings/notify#mine-notify", "звук задач"),
    ("templates", "Лист ожидания: предложения клиентам", "/orders/templates#wait-auto", "автоотправка"),
    ("money", "Ставки выплат точкам", "/orders/settings/money", "75 за шину"),
    ("b2b_settings", "Лимит долга клиентов", "/b2b/settings#credit", "лимит долг"),
    ("b2b_settings", "Остатки в каталоге клиента", "/b2b/settings#stock", "остатки словами"),
    ("b2b_settings", "Рекомендованная цена клиенту", "/b2b/settings#rec", "рекомендованная"),
    ("b2b_settings", "Страна производства", "/b2b/settings#made", "страна"),
    ("connections", "Авито: аккаунты", "/connections/avito", "авито ключи аккаунт"),
    ("connections", "WebMIM (поставщик)", "/connections/webmim", "mim пароль api"),
    ("connections", "Почта (письма поставщику)", "/connections/mail", "gmail пароль приложения"),
    ("connections", "Боты Telegram и Max", "/connections/bots", "бот ответственный за заказы бота"),
    ("connections", "Сайт", "/connections/site", "ключ сайта"),
    ("connections", "Telegram-уведомления", "/connections/telegram", "telegram"),
    ("connections", "ВКонтакте", "/connections/vk", "вк точки"),
    ("connections", "Google-таблица", "/connections/sheet", "таблица"),
)

SECTIONS_HREF = "/settings/sections"                       # «Все настройки разделов»


def gear_href(section: str) -> str:
    """The ⚙ of a section of the menu: the page of its settings."""
    return "/settings/section/" + section


def _endpoint(path: str) -> Optional[str]:
    adapter = getattr(g, "_hub_adapter", None)
    if adapter is None:                                      # once a request: base.html asks on every page
        adapter = g._hub_adapter = current_app.url_map.bind("localhost")
    try:
        return adapter.match(path.split("#")[0].split("?")[0], method="GET")[0]
    except HTTPException:
        return None


# pages whose route checks a right itself (no item of the settings covers them any more): «Работа с поставщиком» (2026-12-24)
GET_RIGHTS = {"supplier_mail_templates_page": "supplier", "supplier_mails_page": "supplier", "supplier_returns_page": "supplier",
              "supplier_returns_draft_page": "supplier", "supplier_recipients_page": "supplier", "supplier_recipients_export": "supplier"}


def opens(path: str) -> bool:
    """The person may open the page by GET: the same tables as common.check_access (the route may still check more)."""
    endpoint = _endpoint(path)
    section = SECTION_OF.get(endpoint or "")
    if section is None:
        return False
    user = current_user()
    role, perms = user["role"], user["perms"]
    if role in ("point", "client", "driver"):                # the panels of a point, a driver and a client are not touched
        return False
    if users.level(perms, section) < users.VIEW:
        return False
    if section == "analytics" and not users.has_right(perms, "money"):
        return False
    return sums_open(endpoint)


def allowed(href: str) -> bool:
    """opens() and, when an item of the menu covers the address, the check of that item (the route's own: «Роли и права», «Письма
    поставщику», «Расчёты»…): what the search may lead to."""
    if not opens(href):
        return False
    path = href.split("#")[0].split("?")[0]
    right = GET_RIGHTS.get(_endpoint(path) or "")
    if right and not has_right(right):
        return False
    best, extra = 0, None
    for item in ITEMS:
        for pattern in item[5]:
            score = _matches(path, pattern)
            if score > best:
                best, extra = score, item[6]
    return extra is None or bool(extra())


def _href(item) -> str:
    return item[4]() if callable(item[4]) else item[4]


def _visible() -> List[dict]:
    """Once a request: the items this person may open, in the order of ITEMS; «Все настройки разделов» at the end of the general ones when
    any section has a setting for the person."""
    cached = getattr(g, "_hub_rows", None)
    if cached is not None:
        return cached
    rows = []
    for key, place, group, title, href, paths, extra, words in ITEMS:
        link = _href((key, place, group, title, href))
        if extra() and opens(link):
            rows.append({"key": key, "section": place, "group": group, "title": title, "href": link, "paths": paths, "words": words,
                         "note": NOTES.get(key, ""), "outside": not paths})
    if any(r["section"] != GENERAL for r in rows):
        at = max((i for i, r in enumerate(rows) if r["section"] == GENERAL), default=-1) + 1
        rows.insert(at, {"key": "sections", "section": GENERAL, "group": None, "title": "Все настройки разделов", "href": SECTIONS_HREF,
                         "paths": ("=" + SECTIONS_HREF,), "words": "все настройки разделов шестерёнка настройки раздела список",
                         "note": "ссылки на ⚙ каждого раздела", "outside": False})
    g._hub_rows = rows
    return rows


def of_section(section: str) -> List[dict]:
    """The settings of a section this person may open (its ⚙; [] — no ⚙ for the person)."""
    return [r for r in _visible() if r["section"] == section]


def groups(rows: List[dict]) -> List[tuple]:
    """[(heading, [rows])] in their order."""
    out: List[tuple] = []
    for row in rows:
        if not out or out[-1][0] != row["group"]:
            out.append((row["group"], []))
        out[-1][1].append(row)
    return out


def _matches(path: str, pattern: str) -> int:
    if pattern.startswith("="):
        return len(pattern) if path == pattern[1:] else 0
    return len(pattern) if path == pattern or path.startswith(pattern.rstrip("/") + "/") else 0


def hub() -> dict:
    """Once a request (g: the menu of base.html and the head of the page). What base.html draws: {active (the item of this page or None),
    section (its place: "general" or a section of the menu), section_title, crumb, seg [{title, href, on}] («Общие» / «Разделы»),
    groups of the place [(heading, [items])], gear (the ⚙ of the section, "" for the general ones), first (where «Настройки (общие)» of
    the menu leads; "" — nothing to open)}."""
    cached = getattr(g, "_hub", None)
    if cached is not None:
        return cached
    g._hub = _hub()
    return g._hub


def _hub() -> dict:
    if not current_user() or _role() in ("point", "client", "driver"):
        return {"active": None, "first": ""}
    rows = _visible()
    path = request.path
    best, active = 0, None
    for row in rows:
        for pattern in row["paths"]:
            score = _matches(path, pattern)
            if score > best:
                best, active = score, row
    general = [r for r in rows if r["section"] == GENERAL and not r["outside"]]
    first = general[0]["href"] if general else ""
    if path == "/settings/search" and rows:                    # the results of the search: inside «Настройки», no item lit
        active = {"key": "search", "section": GENERAL, "group": None, "title": "Поиск по настройкам"}
    if path.startswith("/settings/section/"):                  # the ⚙ of a section: its own page
        section = path[len("/settings/section/"):]
        if section in SECTIONS and of_section(section):
            active = {"key": "gear", "section": section, "group": None, "title": TITLES[section] + ": настройки раздела"}
    if not active:
        return {"active": None, "first": first or (SECTIONS_HREF if rows else "")}
    section = active["section"]
    own = [r for r in rows if r["section"] == section]
    seg = []
    if general:
        seg.append({"title": "Общие", "href": first, "on": section == GENERAL})
    if any(r["key"] == "sections" for r in rows) and first != SECTIONS_HREF:
        seg.append({"title": "Разделы", "href": SECTIONS_HREF, "on": section != GENERAL})
    return {"active": active, "section": section, "section_title": TITLES[section], "groups": groups(own), "seg": seg,
            "crumb": "Общие" if section == GENERAL else TITLES[section] + " ⚙", "gear": "" if section == GENERAL else gear_href(section),
            "first": first or SECTIONS_HREF}


def index() -> List[dict]:
    """Everything the search knows for this person: [{title, where, href, words, section}] — the pages, the ⚙ of the sections, what is
    inside them, the switches of «Модули» (who opens «Модули»)."""
    rows = _visible()
    by_key = {r["key"]: r for r in rows}
    out = []
    for section in SECTIONS:
        if of_section(section):
            out.append({"title": "Настройки раздела «%s»" % TITLES[section], "where": TITLES[section] + " ⚙", "href": gear_href(section),
                        "words": "шестерёнка настройки раздела " + " ".join(r["title"] for r in of_section(section)), "section": section})
    for row in rows:
        out.append({"title": row["title"], "where": _where(row), "href": row["href"], "words": row["words"], "section": row["section"]})
    for parent, title, href, words in INSIDE:
        own = by_key.get(parent)
        if own is None or not allowed(href) or (title in OWNER_ONLY and not _owner()):
            continue
        out.append({"title": title, "where": _where(own) + " → " + own["title"], "href": href, "words": words, "section": own["section"]})
    if "modules" in by_key:
        from .common import get_conn
        from . import modules_hub
        for row in modules_hub.items(get_conn()):
            if row["href"] and not allowed(row["href"]):         # a switch whose own page the person may not open: not found
                continue
            out.append({"title": row["title"], "where": TITLES[GENERAL] + " → Модули → " + row["group"],
                        "href": row["href"] or "/settings/modules", "words": row.get("what") or "", "section": GENERAL})
    return out


def _where(row) -> str:
    place = TITLES[row["section"]] + ("" if row["section"] == GENERAL else " ⚙")
    return place + (" → " + row["group"] if row["group"] else "")


def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace("ё", "е").split())


def search(query: str, limit: int = 60) -> List[dict]:
    """The rows of index() every word of `query` is found in (the title first)."""
    words = _norm(query).split()
    if not words:
        return []
    found = []
    for row in index():
        title, rest = _norm(row["title"]), _norm(row["where"] + " " + row["words"])
        if all(w in title or w in rest for w in words):
            found.append((0 if all(w in title for w in words) else 1, row))
    found.sort(key=lambda pair: pair[0])
    return [row for _, row in found[:limit]]


def register(app) -> None:
    app.jinja_env.globals["settings_hub"] = hub
    from . import nav_catalog
    app.jinja_env.globals["nav_menu"] = nav_catalog.menu            # the office's menu of seven sections (base.html, 2026-12-23)

    def _office_only():
        from flask import abort
        if _role() in ("point", "client", "driver"):
            abort(403)

    @app.route("/settings/search")
    def settings_search():
        """The search over all the settings without a script (settings_hub.js finds the same as you type)."""
        from flask import render_template
        _office_only()
        query = (request.args.get("q") or "").strip()[:100]
        return render_template("settings_search.html", q=query, found=search(query))

    @app.route("/settings/search.json")
    def settings_search_json():
        """The index for settings_hub.js: only what the person may open."""
        from flask import jsonify
        _office_only()
        return jsonify([{k: row[k] for k in ("title", "where", "href", "words")} for row in index()])

    @app.route("/settings/section/<section>")
    def settings_section(section):
        """The ⚙ of a section of the menu (the owner 2026-12-23): its settings, each with a line of what is inside; links to the pages
        where they live (nothing is saved here)."""
        from flask import abort, render_template
        _office_only()
        own = of_section(section) if section in SECTIONS else []
        if not own:
            abort(404)
        return render_template("settings_section.html", blocks=[{"key": section, "title": TITLES[section], "href": "", "groups": groups(own)}])

    @app.route("/settings/sections")
    def settings_sections():
        """«Все настройки разделов» of «Настройки (общие)»: the ⚙ of every section the person has, with their settings."""
        from flask import abort, render_template
        _office_only()
        blocks = [{"key": s, "title": TITLES[s], "href": gear_href(s), "groups": groups(of_section(s))} for s in SECTIONS if of_section(s)]
        if not blocks:
            abort(404)
        return render_template("settings_section.html", blocks=blocks)
