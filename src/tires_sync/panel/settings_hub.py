"""«Настройки» — one section (the owner 2026-12-17, the mockup 1): the former «Настройки», «Настройки заказов», «Пользователи» and the
general rules of «B2B» under two directions, «Компания и система» and «Заказы и продажи», with the menu inside and the search over all
the settings. Only the place in the menu changes: the addresses, the forms, the values and the rights stay (a page opens with the same
roles as before; the menu inside shows a page only to who may open it: the right of its route, common.check_access, plus the check the
route or its former tab made).

base.html draws the menu inside on every page an item matches (hub()); the search: /settings/search (routes_main) and settings_hub.js."""
from __future__ import annotations

from typing import List, Optional

from flask import current_app, g, request
from werkzeug.exceptions import HTTPException

from .common import SECTION_OF, can, current_user, has_right
from .. import users

DIRECTIONS = (("system", "Компания и система"), ("orders", "Заказы и продажи"))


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


def _history_href() -> str:                                 # without «Настройка» (chats, viewer) «История» opens «События позиций»
    return "/history" if can("setup") else "/history/ads"


# key, direction, group (None: no heading), title, href (or a function), the paths it is active on ("=" exact, else a prefix), the extra
# check, the words the search knows it by
ITEMS = (
    ("general", "system", None, "Общие", "/settings", ("=/settings",), _yes,
     "остатки отбор публикация распределение по точкам порог остатка"),
    ("users", "system", None, "Пользователи", "/users", ("/users",), _yes,
     "сотрудники приглашение пароль сбросить вход выключить роль ответственный за заказы клиентов подпись в таблице имя основного входа"),
    ("roles", "system", None, "Роли и права", "/settings/roles", ("/settings/roles",), _owner,
     "права роль доступ функции галочки личные права"),
    ("modules", "system", None, "Модули", "/settings/modules", ("/settings/modules",), _yes,
     "включатели тумблеры модули выключить включить"),
    ("notify", "system", None, "Уведомления", "/settings/notify", ("/settings/notify", "/points/notify"), _yes,
     "уведомления telegram колокольчик звук уведомления точек каналы уведомлений"),
    ("history", "system", None, "История", _history_href, ("/history", "/points/history"), _yes,
     "журнал версии откат события позиций каталог по часам история точек"),
    ("security", "system", None, "Безопасность и входы", "/users/security", ("/users/security",), _yes,
     "входы сессии пароль неверный пароль ip устройство завершить сессию"),
    ("connections", "system", None, "Подключения", "/connections", (), _yes,
     "ключи пароли авито webmim mim почта боты сайт telegram вк таблица"),
    ("ui_new", "system", None, "Новый вид", "/ui-new", (), _yes,                 # was an item of the menu (step 4 of the navigation, 2026-12-23)
     "внешний вид стиль оформление новый вид"),
    ("stages", "orders", "Заказы", "Воронки и этапы", "/orders/settings", ("=/orders/settings",), _yes,
     "воронка этап ответственный по умолчанию дежурный задача на возврат резерв правила"),
    ("fields", "orders", "Заказы", "Поля и виды задач", "/orders/settings/fields", ("/orders/settings/fields",), _yes,
     "свои поля виды задач"),
    ("tiktak", "orders", "Заказы", "Тик-Так (автодействия)", "/orders/settings/tiktak", ("/orders/settings/tiktak",), _yes,
     "автодействия автоматизация тик-так"),
    ("money", "orders", "Заказы", "Расчёты с точками", "/orders/settings/money", ("/orders/settings/money",), _money,
     "ставки выплата точке доход точек подписи долей"),
    ("receipt", "orders", "Заказы", "Товарный чек", "/orders/settings/receipt", ("/orders/settings/receipt",), _money,
     "чек реквизиты продавца"),
    ("templates", "orders", "Сообщения", "Шаблоны клиенту", "/orders/templates", ("/orders/templates",), _yes,
     "шаблоны сообщений тексты лист ожидания автосообщения"),
    ("supplier_mail", "orders", "Сообщения", "Письма поставщику", "/orders/templates/supplier", ("/orders/templates/supplier",), _supplier,
     "письма поставщику заявка корректировка возврат"),
    ("channels", "orders", "Товар и цены", "Каналы продаж", "/settings/channels", ("/settings/channels", "/settings/brands", "/settings/categories"), _yes,
     "каналы продаж бренды наценки сайт авито аккаунт что выгружать цены"),
    ("exclusions", "orders", "Товар и цены", "Исключения", "/settings/exclusions", ("/settings/exclusions",), _yes,
     "исключения не выгружать"),
    ("calc_terms", "orders", "Товар и цены", "Условия расчёта", "/settings/calc-terms", ("/settings/calc-terms",), _owner_partner,
     "условия поставщика бонус еж скидка"),
    ("b2b_terms", "orders", "B2B-клиенты", "Условия по умолчанию", "/b2b/terms", ("/b2b/terms",), _yes,
     "условия клиентов b2b цены клиента"),
    ("b2b_programs", "orders", "B2B-клиенты", "Уровни и программы", "/b2b/programs", ("=/b2b/programs",), _yes,
     "уровни программы kpi бонус b2b"),
    ("b2b_settings", "orders", "B2B-клиенты", "Витрина и лимит долга", "/b2b/settings", ("/b2b/settings",), _yes,
     "витрина остатки рекомендованная цена страна производства лимит долга панель клиента телефон"),
)

# what the search finds inside a page (the item's own check applies): the parent item, the title, the address, the words; OWNER_ONLY:
# the blocks only the administrator sees on their page
OWNER_ONLY = frozenset({"Ответственный за заказы клиентов", "Имя основного входа", "Лист ожидания: предложения клиентам"})
INSIDE = (
    ("users", "Ответственный за заказы клиентов", "/users", "b2b заказы клиентов ответственный"),
    ("users", "Пригласить пользователя", "/users", "приглашение ссылка новый сотрудник"),
    ("users", "Сбросить вход", "/users", "пароль забыл"),
    ("users", "Имя основного входа", "/users", "имя администратор"),
    ("general", "Остатки и отбор", "/settings", "порог остатка"),
    ("general", "Распределение по точкам по умолчанию", "/settings", "точки адреса"),
    ("stages", "Ответственный по умолчанию для новых заказов", "/orders/settings", "ответственный"),
    ("stages", "Клиенты с точек: дежурный", "/orders/settings", "дежурный"),
    ("stages", "Задача на возврат", "/orders/settings", "возврат поставщику"),
    ("stages", "Ответ клиента на напоминание о резерве", "/orders/settings", "резерв слова"),
    ("notify", "Мои уведомления", "/settings/notify#mine-notify", "звук задач"),
    ("notify", "Каналы уведомлений", "/settings/notify/channels", "telegram vk max whatsapp"),
    ("templates", "Лист ожидания: предложения клиентам", "/orders/templates#wait-auto", "автоотправка"),
    ("money", "Ставки выплат точкам", "/orders/settings/money", "75 за шину"),
    ("channels", "Общие бренды и наценки", "/settings/channels/general", "бренды наценки сезоны"),
    ("channels", "Категории товаров", "/settings/categories", "категории товаров поставщики каналы шины диски"),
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
    ("connections", "Наши точки", "/connections/points", "точки адреса"),
)


def _endpoint(path: str) -> Optional[str]:
    adapter = getattr(g, "_hub_adapter", None)
    if adapter is None:                                      # once a request: base.html asks on every page
        adapter = g._hub_adapter = current_app.url_map.bind("localhost")
    try:
        return adapter.match(path.split("#")[0].split("?")[0], method="GET")[0]
    except HTTPException:
        return None


def opens(path: str) -> bool:
    """The person may open the page by GET: the same tables as common.check_access (the route may still check more)."""
    endpoint = _endpoint(path)
    section = SECTION_OF.get(endpoint or "")
    if section is None:
        return False
    user = current_user()
    role, perms = user["role"], user["perms"]
    if role in ("point", "client"):                          # the panels of a point and of a client are not touched
        return False
    if users.level(perms, section) < users.VIEW:
        return False
    if section == "analytics" and not users.has_right(perms, "money"):
        return False
    return True


def allowed(href: str) -> bool:
    """opens() and, when an item of the menu covers the address, the check of that item (the route's own: «Роли и права», «Письма
    поставщику», «Расчёты»…): what the search may lead to."""
    if not opens(href):
        return False
    path = href.split("#")[0].split("?")[0]
    best, extra = 0, None
    for item in ITEMS:
        for pattern in item[5]:
            score = _matches(path, pattern)
            if score > best:
                best, extra = score, item[6]
    return extra is None or bool(extra())


# the items that open a page of their own (not inside «Настройки»): ↗ in its menu; since the menu of seven sections (2026-12-23) not items
# of the main menu any more — reached from here
OUTSIDE = frozenset({"connections", "ui_new"})


def _href(item) -> str:
    return item[4]() if callable(item[4]) else item[4]


def _visible() -> List[dict]:
    rows = []
    for key, direction, group, title, href, paths, extra, words in ITEMS:
        link = _href((key, direction, group, title, href))
        if extra() and opens(link):
            rows.append({"key": key, "direction": direction, "group": group, "title": title, "href": link, "paths": paths, "words": words,
                         "outside": key in OUTSIDE})
    return rows


def _matches(path: str, pattern: str) -> int:
    if pattern.startswith("="):
        return len(pattern) if path == pattern[1:] else 0
    return len(pattern) if path == pattern or path.startswith(pattern.rstrip("/") + "/") else 0


def hub() -> dict:
    """Once a request (g: the menu of base.html and the head of the page). What base.html draws: {active (the item of this page or None), direction, directions [{key, title, href, on}], groups of the
    direction [(heading, [items])], first (where «Настройки» of the menu leads; "" — nothing to open)}."""
    cached = getattr(g, "_hub", None)
    if cached is not None:
        return cached
    g._hub = _hub()
    return g._hub


def _hub() -> dict:
    if not current_user() or _role() in ("point", "client"):
        return {"active": None, "first": ""}
    rows = _visible()
    path = request.path
    best, active = 0, None
    for row in rows:
        for pattern in row["paths"]:
            score = _matches(path, pattern)
            if score > best:
                best, active = score, row
    if path == "/settings/search" and rows:                    # the results of the search: inside «Настройки», no item lit
        active = {"key": "search", "direction": "system", "group": None, "title": "Поиск по настройкам"}
    direction = active["direction"] if active else "system"
    directions = []
    for key, title in DIRECTIONS:
        own = [r for r in rows if r["direction"] == key and not r["outside"]]
        if own:
            directions.append({"key": key, "title": title, "href": own[0]["href"], "on": key == direction})
    groups: List[tuple] = []
    for row in rows:
        if row["direction"] != direction:
            continue
        if not groups or groups[-1][0] != row["group"]:
            groups.append((row["group"], []))
        groups[-1][1].append(row)
    first = next((r["href"] for r in rows if not r["outside"]), "")
    return {"active": active, "direction": direction, "directions": directions, "groups": groups, "first": first,
            "direction_title": dict(DIRECTIONS)[direction]}


def index() -> List[dict]:
    """Everything the search knows for this person: [{title, where, href, words}] — the pages, what is inside them, the switches of
    «Модули» (who opens «Модули»)."""
    rows = _visible()
    by_key = {r["key"]: r for r in rows}
    out = []
    for row in rows:
        out.append({"title": row["title"], "where": _where(row), "href": row["href"], "words": row["words"]})
    for parent, title, href, words in INSIDE:
        own = by_key.get(parent)
        if own is None or not allowed(href) or (title in OWNER_ONLY and not _owner()):
            continue
        out.append({"title": title, "where": _where(own) + " → " + own["title"], "href": href, "words": words})
    if "modules" in by_key:
        from .common import get_conn
        from . import modules_hub
        for row in modules_hub.items(get_conn()):
            if row["href"] and not allowed(row["href"]):         # a switch whose own page the person may not open: not found
                continue
            out.append({"title": row["title"], "where": "Компания и система → Модули → " + row["group"], "href": row["href"] or "/settings/modules",
                        "words": row.get("what") or ""})
    return out


def _where(row) -> str:
    return dict(DIRECTIONS)[row["direction"]] + (" → " + row["group"] if row["group"] else "")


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

    @app.route("/settings/search")
    def settings_search():
        """The search over all the settings without a script (settings_hub.js finds the same as you type)."""
        from flask import abort, render_template
        if _role() in ("point", "client"):
            abort(403)
        query = (request.args.get("q") or "").strip()[:100]
        return render_template("settings_search.html", q=query, found=search(query))

    @app.route("/settings/search.json")
    def settings_search_json():
        """The index for settings_hub.js: only what the person may open."""
        from flask import abort, jsonify
        if _role() in ("point", "client"):
            abort(403)
        return jsonify([{k: row[k] for k in ("title", "where", "href", "words")} for row in index()])
