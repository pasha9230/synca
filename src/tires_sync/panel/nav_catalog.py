"""The one description of the panel's places (the owner 2026-12-23, the navigation, step 2): every page and action of the office with its
title, address, who may open it, the words the search knows it by and its former names. The search «Найти» (Ctrl+K) reads it now; the
renamings (step 3) and the menu of seven sections (step 4) are built from it, so it is not the search's own list.

The settings stay described in settings_hub.ITEMS / INSIDE (its menu inside reads them); `entries()` gives them too, as the kind «setting».

The office's menu (step 4) is built from here too: SECTIONS put the places in its seven sections, `menu()` gives what base.html draws.

A place is shown only to who may open it: the right of its route (settings_hub.opens — the tables of common.check_access) and the place's
own check (the same as the menu of base.html: «Финансы» the owner and the partner with «деньги», «Изменения цен» the owner…). The panels of a
point, a driver and a client are not touched: nothing here for them."""
from __future__ import annotations

from flask import g, request
from urllib.parse import urlencode
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

from . import settings_hub
from .common import AS_POINT_PAGES, AS_POINT_ROLES, NEEDS, OPEN, can, current_user, has_right

KINDS = (("action", "Действия"), ("page", "Страницы"), ("setting", "Настройки"))

# the sections of the menu (the owner 2026-12-23, plans/2026-12-23-nav-inventory.md §2.1)
MENU = {"home": "Главная", "sales": "Продажи и клиенты", "orders": "Заказы и доставка", "goods": "Товар и цены", "stock": "Склад и точки",
        "money": "Деньги и отчёты", "team": "Задачи и команда", "general": "Настройки"}


# the former names of the settings' places (the renamings of 2026-12-23, step 3): found by them, shown as «было: …»
SETTING_OLD = {"/connections/points": ("Точки выдачи",), "/settings": ("Общие", "Компания"),   # «Компания» → the feed's (step 4)
               "/settings#distribution": ("Распределение по точкам",), "/supplier/templates": ("Письма поставщику",),
               "/history": ("История",), "/history/ads": ("История",)}            # «Журнал» (the structure step 2, 2026-12-24)

class Place(NamedTuple):
    key: str
    kind: str                       # action | page
    title: str
    href: str
    where: str                      # where it stands now (the menu → the tab), shown under the title
    menu: str                       # the section of the new menu (MENU)
    check: Callable[[], bool]       # the place's own check, above the right of the route
    words: str = ""                 # the other words people say («оплата», «аванс» → «Предоплата»)
    old: Tuple[str, ...] = ()       # the former names: found, shown as «было: …»


def _role() -> str:
    return current_user()["role"]


def _office() -> bool:
    return _role() not in ("point", "client", "driver")


def _yes() -> bool:
    return True


def _orders() -> bool:
    return can("orders")


def _orders_edit() -> bool:
    return can("orders", "edit")


def _money() -> bool:
    return has_right("money")


def _finance() -> bool:                                     # «Финансы» (base.html): the owner and the partner with «деньги»
    return can("analytics") and has_right("money") and _role() in ("owner", "partner")


def _analytics_money() -> bool:                             # «Юнит-экономика», «Отчёт по заказам», «Выплаты точкам»
    return can("analytics") and has_right("money")


def _owner() -> bool:
    return _role() == "owner"


def _supplier() -> bool:
    return has_right("supplier")


def _km() -> bool:
    return has_right(("supplier", "oth_return"))


SUPPLIER = "Заказы и доставка → Работа с поставщиком"


def _handovers() -> bool:
    return can("chats") and can("orders", "edit")


def _reviews() -> bool:
    return can("analytics") and _role() in ("owner", "partner")


def _purchase() -> bool:
    return has_right("see_purchase")


def _bulk() -> bool:
    return has_right("bulk")


ORDER = "Карточка заказа"
DEALS = "Карточка заказа → Деньги"
FIN = "Деньги и отчёты"
FIN_MONEY = FIN

PLACES: Tuple[Place, ...] = (
    # --- actions: what is done, not where it lies ----------------------------------------------------------------------------------
    Place("act_prepay", "action", "Предоплата", "/orders", DEALS, "orders", _orders_edit,
          "аванс предоплата часть денег вперёд оплата заказа кто получил деньги", ("Дополнительно → Предоплата",)),
    Place("act_refund", "action", "Вернуть деньги клиенту", "/finance/money/refund", DEALS + " → Вернуть клиенту", "money", _finance,
          "возврат денег вернуть деньги отказ возврат предоплаты вернули клиенту"),
    Place("act_rest", "action", "Получили остаток от клиента", "/orders", ORDER + " → Выдано", "orders", _orders_edit,
          "остаток доплата при выдаче выдано деньги оплачено оплатили оплата сама когда точка выдала"),
    Place("act_new_order", "action", "Новый заказ", "/orders/new", "Заказы и доставка → Заказы", "orders", _orders_edit,
          "создать заказ оформить заказ добавить заказ"),
    Place("act_webmim", "action", "Оформить в WebMIM", "/orders", ORDER + " → WebMIM", "orders", _orders_edit,
          "mim вебмим поставщик заказать у поставщика оформить у поставщика"),
    Place("act_partial", "action", "Частичная выдача, невыкуп, отмена, возврат", "/orders", ORDER + " → Завершить", "orders", _orders_edit,
          "выдал часть получил частично невыкуп отмена возврат завершить заказ"),
    Place("act_merge", "action", "Объединить или разъединить заказы", "/orders", ORDER, "orders", _orders_edit,
          "объединить разъединить склеить заказы"),
    Place("act_bulk", "action", "Закрыть заказы разом", "/orders/bulk", "Заказы и доставка → Заказы → Ещё", "orders", _bulk,
          "массово закрыть много заказов разом"),
    Place("act_cleanup", "action", "Убрать пустые карточки", "/orders/cleanup", "Заказы и доставка → Заказы", "orders", _bulk,
          "пустые карточки очистить удалить пустые"),
    Place("act_km_mark", "action", "Отметить списание КМ", "/orders/km-mark", "Заказы и доставка → Заказы → Ещё", "orders", _km,
          "маркировка коды списать км честный знак"),
    Place("act_sale", "action", "Распродажа поставщика", "/prices/sale", "Товар и цены → Изменения цен → Распродажа", "goods", _owner,
          "распродажа скидка поставщика акция пока есть остаток"),
    Place("act_prices_bulk", "action", "Массовая правка цен", "/prices/bulk", "Товар и цены → Изменения цен", "goods", _owner,
          "своя цена массово поменять цены много цен"),
    Place("act_work_as", "action", "Работать как …", "/work-as", "Вверху, рядом с колокольчиком", "general", _yes,
          "войти как точка клиент b2b водитель за другого посмотреть глазами"),
    Place("act_feed", "action", "Обновить фид", "/feed/update", "Главная", "goods", _yes,
          "фид обновить авито выгрузить сейчас"),
    # --- pages ---------------------------------------------------------------------------------------------------------------------
    Place("home", "page", "Главная", "/", "Меню", "home", _yes, "сводка обзор дня старт что сделать избранное закрепить"),
    Place("orders", "page", "Заказы", "/orders", "Продажи", "orders", lambda: _orders() and _role() != "point",
          "заказы доска список воронка b2c b2b"),
    Place("orders_inbox", "page", "Вопросы точек и бота", "/orders/inbox", "Продажи и клиенты", "sales", _orders,   # the structure step 1
          "вопросы точек менеджеры точек вк бот спорные команды выдал забрал не ушло клиенту не дошло отправьте вручную входящие",
          ("Входящие", "Входящие заказы", "Входящие от менеджеров")),
    Place("orders_webmim", "page", "Сверка с WebMIM", "/orders/webmim", "Продажи → Заказы → Ещё", "orders", _orders,
          "сверка mim вебмим поставщик статусы"),
    Place("orders_deleted", "page", "Удалённые", "/deleted", "Продажи → Заказы → Ещё", "orders", _orders,
          "корзина удалённые восстановить"),
    Place("deliveries", "page", "Доставки", "/deliveries", "Продажи", "orders", lambda: _orders() and _role() != "point",
          "доставка водитель рейс отвезти машина"),
    Place("supplier_work", "page", "Работа с поставщиком", "/supplier", "Заказы и доставка", "orders",
          lambda: _orders() and (_km() or _supplier()), "поставщик mim списание км возвраты письма шаблоны регулярные задачи"),
    Place("supplier_returns", "page", "Возвраты поставщику", "/supplier/returns", SUPPLIER + " → Возвраты", "orders",
          lambda: _orders() and _supplier(), "возврат поставщику согласование забор письмо менеджеру mim черновик расписание отх"),
    Place("supplier_mail", "page", "Письма поставщику", "/supplier/mail", SUPPLIER + " → Письма", "orders", lambda: _orders() and _supplier(),
          "письма почта поставщик журнал писем заявка gmail"),
    Place("chats", "page", "Чаты", "/chats", "Продажи", "sales", lambda: can("chats"), "чаты авито переписка сообщения бот точки"),
    Place("calls", "page", "Звонки", "/calls", "Продажи", "sales", lambda: can("calls"), "звонки телефон позвонить"),
    Place("handovers", "page", "Переданные точками", "/handovers", "Продажи", "sales", _handovers,
          "переданные клиенты от точек передали"),
    Place("clients", "page", "Клиенты (CRM)", "/clients", "Продажи → Клиенты (CRM)", "sales", lambda: can("clients"),
          "клиенты покупатели crm база дубли", ("CRM",)),
    Place("b2b", "page", "Клиенты B2B", "/b2b", "Продажи → B2B", "sales", lambda: can("users"),
          "b2b шиномонтаж мастера оптовые партнёры клиенты b2b", ("B2B",)),
    Place("b2b_requests", "page", "Заявки B2B", "/b2b/requests", "Продажи → B2B → Заявки", "sales", lambda: can("users"),
          "заявки b2b новые клиенты стать партнёром"),
    Place("b2b_points", "page", "Пункты B2B-партнёров", "/b2b", "Продажи и клиенты → Клиенты B2B → карточка клиента → «Как работает»", "sales",
          lambda: can("users"), "b2b партнёр раздаёт наши заказы вознаграждение за шину наличные покупателей у партнёра",
          ("Пункт выдачи B2B",)),
    Place("b2b_referrals", "page", "Передачи клиентов B2B", "/b2b/referrals", "Продажи → B2B → Передачи", "sales", lambda: can("users"),
          "передаёт клиентов бонус за клиента"),
    Place("b2b_analytics", "page", "Аналитика B2B", "/b2b/analytics", "Деньги и отчёты → Отчёты", "money", lambda: can("users"),
          "отчёт b2b продажи клиентов"),
    Place("shares", "page", "Ссылки для клиентов", "/shares", "Продажи", "sales", lambda: can("chats"),
          "ссылка подборка поделиться отправить клиенту"),
    Place("tasks", "page", "Задачи", "/tasks", "Организация", "team", _orders, "задачи дела напоминания поручения"),
    Place("calendar", "page", "Календарь", "/calendar", "Организация", "team", _orders, "календарь сроки дни"),
    Place("team", "page", "Команда", "/team", "Организация", "team", lambda: can("team"), "команда чат сотрудников группы"),
    Place("alerts", "page", "Уведомления", "/alerts", "Колокольчик вверху", "team", lambda: can("alerts"),
          "уведомления тревоги колокольчик"),
    Place("km", "page", "Списание КМ", "/orders/km", SUPPLIER + " → Списание КМ", "orders", lambda: _orders() and _km(),
          "маркировка коды км честный знак списание файлы"),
    Place("reviews", "page", "Отзывы", "/reviews", "Организация", "sales", _reviews, "отзывы репутация яндекс авито запрос отзыва"),
    Place("catalog", "page", "Каталог", "/catalog", "Товар и фид", "goods", lambda: can("catalog"), "каталог шины позиции товар остатки диски"),
    Place("new", "page", "Новые позиции", "/new", "Товар и фид", "goods", lambda: can("catalog"), "новые позиции новинки"),
    Place("mappings", "page", "Сопоставления", "/mappings", "Товар и фид", "goods", lambda: can("catalog"),
          "сопоставления модели пары поставщиков"),
    Place("photos", "page", "Фото шин", "/photos/review", "Товар и фид → Фото шин", "goods", lambda: can("catalog"),
          "фото картинки сгенерировать изображения", ("Генерация",)),
    Place("feeds", "page", "Фиды", "/feeds", "Товар и фид → Фиды", "goods", lambda: can("catalog"),      # step 5: the channels are many
          "фид авито объявления история выгрузки каналы", ("Фиды Авито",)),
    Place("our_points", "page", "Наши точки", "/connections/points", "Склад и точки", "stock", _yes,
          "точки адреса наши точки шиномонтаж", ("Точки выдачи",)),   # «выдачи» only in the former name: shown «было: …»
    Place("oth", "page", "На ОТХ", "/oth", "Товар и фид", "stock", lambda: can("catalog"),
          "отх ответственное хранение на точке возврат поставщику"),
    Place("stock", "page", "Остатки по местам", "/stock", "Товар и фид", "stock", lambda: can("catalog"),
          "остатки склад где лежит в пути на водителе свой склад"),
    Place("own_below", "page", "Цена ниже закупки", "/catalog/own-below", "Товар и фид", "goods", lambda: can("catalog") and _purchase(),
          "ниже закупки убыток своя цена"),
    Place("prices_changes", "page", "Изменения цен", "/prices/changes", "Товар и фид", "goods", lambda: can("catalog") and _owner(),
          "изменения цен резкое изменение выгрузка цен"),
    Place("avito_prices", "page", "Цены и наценки Авито", "/prices/avito", "Товар и цены", "goods", _yes,
          "цены наценки авито аккаунт поправки бренды сезоны порог остатка адреса остатки на авито",
          ("Подключения → Цены и наценки",)),   # the navigation step 6 (2026-12-23): the way in moved, the pages are the same
    Place("analytics", "page", "Продажи и этапы", "/analytics", "Деньги и отчёты → Отчёты", "money", lambda: can("home"),   # step 5: one «воронка» only
          "аналитика продажи воронка конверсия чат заказ выдан время на этапах", ("Продажи и воронка",)),
    Place("dashboard", "page", "Дашборд", "/dashboard", "Деньги и отчёты → Отчёты", "money", _finance, "дашборд цифры план месяца оборот"),
    Place("dashboard_plan", "page", "План месяца", "/dashboard/plan", "Деньги и отчёты → Дашборд → План", "money", _finance,
          "план оборот цель месяца"),
    Place("economics", "page", "Юнит-экономика", "/economics", "Деньги и отчёты → Отчёты", "money", _analytics_money,
          "юнит экономика маржа прибыль условия поставщика"),
    Place("ads", "page", "Аналитика рекламы", "/economics/ads", "Деньги и отчёты → Отчёты", "money", _analytics_money,
          "реклама продвижение ставки авито расходы на рекламу"),
    Place("orders_report", "page", "Отчёт по заказам", "/orders/report", "Деньги и отчёты → Отчёты", "money", _analytics_money, "отчёт заказы выгрузка"),
    Place("payouts", "page", "Выплаты точкам", "/points/payouts", "Деньги и отчёты → Деньги", "money", _analytics_money,
          "выплаты точкам к выплате расчёт с точками начисления снятия с кассы корректировки", ("Пункты выдачи",)),
    Place("payouts_analytics", "page", "Аналитика точек", "/points/payouts/analytics", "Деньги и отчёты → Отчёты", "money", _analytics_money,
          "точки аналитика выдачи по точкам"),
    Place("money_cash", "page", "Касса и долги", "/finance/money", FIN_MONEY, "money", _finance,
          "касса долги деньги наличные кошельки остаток денег", ("Финансы",)),
    Place("money_dds", "page", "Движение денег (ДДС)", "/finance/money/dds", FIN_MONEY, "money", _finance,
          "ддс движение денег приход расход кошельки"),
    Place("money_card", "page", "Получено на карту", "/finance/money/card", FIN_MONEY, "money", _finance,
          "перевели на карту оплата на карту оплатили оплачено деньги пришли поступления"),
    Place("money_recipients", "page", "Получатели денег", "/finance/money/dds?v=opens#recipients", FIN + " → Движение денег (ДДС)", "money", _finance,
          "кто получил получатель предоплата принять деньги партнёр водитель точка кошелёк"),
    Place("money_ops", "page", "Операции", "/finance/ledger", FIN + " → Движение денег (ДДС)", "money", _finance, "операции проводки журнал денег"),
    Place("money_expenses", "page", "Расходы", "/finance", FIN, "money", _finance, "расходы траты затраты бензин аренда"),
    Place("money_split", "page", "Деление прибыли", "/finance/split", FIN, "money", _finance, "деление прибыли доли партнёров закрыть период"),
    Place("money_close", "page", "Закрыть период по шагам", "/finance/close", FIN, "money", _finance,
          "закрыть период закрытие месяца по шагам сверка чистой прибыли мастер как закрыть"),
    Place("money_split_settings", "page", "Доли в делении прибыли", "/finance/split/settings", FIN + " → Деление прибыли → Настройки", "money",
          _finance, "доли проценты партнёров настройки деления"),
    Place("money_report", "page", "Отчёт за период", "/finance/report", FIN, "money", _finance, "отчёт за период итоги месяца акт"),
    Place("money_file", "page", "Расчёт по файлу", "/finance/file", FIN + " → Деление прибыли", "money", _finance, "файл расчёт выгрузка mim"),
    Place("ui_new", "page", "Внешний вид", "/ui-new", "Настройки (общие)", "general", lambda: can("setup"), "внешний вид стиль оформление",
          ("Новый вид",)),
    Place("system_status", "page", "Состояние системы", "/history/system", "Настройки (общие) → Журнал", "general", _yes,
          "состояние системы сбой сбои ошибки журнал логи лог мониторинг работает ли что сломалось обмены сторож здоровье health"),
    Place("whatsnew", "page", "Что нового", "/whats-new", "Меню, внизу", "general", _yes, "новости обновления что нового тур"),
)


HEADING = "#"                       # an entry of SECTIONS that is a heading of a group inside a section (its title second), not a place

# the office's menu (the owner 2026-12-23, step 4; the mockup plans/2026-12-23-nav-mockup.html): the sections in order and their items —
# the key of a place of PLACES, the menu's own short name ("" — the place's title), the icon (_ui.html ICONS), the other paths the item is
# lit on (its own address always). An item stands in the menu when the person may open it (visible); an empty section is not drawn.
# «Главная» is one link above the sections; «Настройки (общие)» and «Что нового» stand under them (base.html).
SECTIONS: Tuple[Tuple[str, Tuple[Tuple[str, str, str, Tuple[str, ...]], ...]], ...] = (
    ("sales", (("chats", "", "chat", ()), ("calls", "", "clock", ()), ("orders_inbox", "Вопросы точек", "inbox", ()),
               ("clients", "", "users", ()),
               ("handovers", "", "hand", ()), ("shares", "", "send", ()), ("reviews", "", "sparkle", ()),
               ("b2b", "", "layers", ()), ("b2b_requests", "", "inbox", ()), ("b2b_referrals", "", "users", ()))),
    ("orders", (("orders", "", "clipboard", ()), ("deliveries", "", "send", ()),
                ("orders_webmim", "", "refresh", ()), ("act_bulk", "Закрыть разом", "check-circle", ()),
                ("supplier_work", "", "send", ("/orders/km", "/orders/km-mark", "/supplier-mail", "/orders/templates/supplier")),
                ("orders_deleted", "", "x-circle", ()))),
    ("goods", (("catalog", "", "tire", ("/draft", "/publish")), ("new", "", "sparkle", ()), ("mappings", "", "link", ("/pairs",)),
               ("avito_prices", "", "plug", ()), ("act_prices_bulk", "Своя цена", "edit", ()), ("act_sale", "Распродажи", "arrow-down", ()),
               ("prices_changes", "", "arrow-up", ("/prices",)), ("own_below", "Ниже закупки", "warn", ()),
               ("photos", "", "image", ("/photos",)), ("feeds", "", "upload", ()))),
    ("stock", (("stock", "", "layers", ()), ("oth", "", "undo", ()), ("our_points", "", "home", ()))),
    # two groups (the structure step 5, 2026-12-24): «Деньги» — what is counted and paid, «Отчёты» — what is looked at; a heading
    # (HEADING, its title) is drawn only above an item the person sees
    ("money", ((HEADING, "Деньги", "", ()),
               ("money_cash", "", "report", ("/finance/money",)), ("money_card", "", "download", ("/finance/card",)),
               ("money_dds", "", "list", ("/finance/ledger",)), ("money_expenses", "", "minus-circle", ()),
               ("payouts", "", "layers", ()), ("money_split", "", "users", ("/finance/file",)), ("money_close", "Закрыть период", "check-circle", ()), ("money_report", "", "report", ()),
               (HEADING, "Отчёты", "", ()),
               ("dashboard", "", "chart", ()), ("analytics", "", "arrow-up", ()), ("economics", "", "chart", ()),
               ("ads", "Реклама", "chart", ()), ("orders_report", "", "report", ()),
               ("payouts_analytics", "Аналитика точек", "chart", ()), ("b2b_analytics", "Аналитика B2B", "chart", ()))),
    ("team", (("tasks", "", "check", ()), ("calendar", "", "calendar", ()), ("team", "", "chat", ()))),
)
BY_KEY = {p.key: p for p in PLACES}
IN_MENU = {key: section for section, items in SECTIONS for key, _, _, _ in items if key != HEADING}
assert set(IN_MENU) <= set(BY_KEY), "an item of the menu that is not a place"


def _lit(path: str, pattern: str) -> int:
    """How well the path falls under the item's address (its length; 0 — not): the address itself or a page under it."""
    pattern = pattern.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
    if pattern == "/":
        return 1 if path == "/" else 0
    return len(pattern) if path == pattern or path.startswith(pattern + "/") else 0


def menu() -> List[dict]:
    """Once a request: the sections of the office's menu this person sees, [{key, title, links: [{key, title, href, icon, on}], on}];
    the item of this page lit — the longest address it falls under; on a page of «Настройки» none, or the ⚙ «Настройки раздела» of its
    section (step 5, 2026-12-23: the last item of a section that has settings for the person; «Настройки (общие)» lights itself)."""
    cached = getattr(g, "_nav_menu", None)
    if cached is not None:
        return cached
    path, out = request.path, []
    hub = settings_hub.hub()
    settings_page = bool(hub.get("active"))
    gear_on = hub.get("section") if settings_page else None     # a page of the ⚙ of a section lights its «Настройки раздела»
    best, lit = 0, None
    for section, items in SECTIONS:
        shown, heading = [], None
        for key, short, icon, also in items:
            if key == HEADING:                                  # drawn above the next item the person sees (none — not drawn)
                heading = {"key": "", "heading": short, "title": short, "href": "", "icon": "", "on": False}
                continue
            place = BY_KEY[key]
            if not visible(place):
                continue
            item = {"key": key, "title": short or place.title, "href": place.href, "icon": icon, "on": False}
            score = 0 if settings_page else max(_lit(path, pattern) for pattern in (place.href,) + also)
            if score > best:
                best, lit = score, item
            if heading:
                shown.append(heading)
                heading = None
            shown.append(item)
        if shown and settings_hub.of_section(section):          # the ⚙ of the section (step 5): its settings, last in the section
            gear = {"key": "gear_" + section, "title": "Настройки раздела", "href": settings_hub.gear_href(section), "icon": "sliders",
                    "on": False, "gear": True}
            shown.append(gear)
            if gear_on == section:
                best, lit = 10 ** 6, gear
        if shown:
            out.append({"key": section, "title": MENU[section], "links": shown, "on": False})
    if lit:
        lit["on"] = True
        for section in out:
            section["on"] = section["on"] or any(item is lit for item in section["links"])
    g._nav_menu = out
    return out


def _endpoint(path: str) -> Optional[str]:
    return settings_hub._endpoint(path)


def opens(href: str) -> bool:
    """The person may open the address: the right of its route (common.check_access), for the office only."""
    if not _office():
        return False
    endpoint = _endpoint(href)
    if endpoint in AS_POINT_PAGES:                          # «Работать как …»: the person's own role
        return current_user()["real_role"] in AS_POINT_ROLES
    if endpoint in OPEN:
        return endpoint is not None
    right = NEEDS.get(endpoint or "")                       # the right its forms need (a page of them checks it itself: «Отметить списание КМ»)
    return settings_hub.opens(href) and (not right or has_right(right))


def visible(place: Place) -> bool:
    return opens(place.href) and bool(place.check())


def entries() -> List[dict]:
    """Every place this person may open: [{key, kind, title, href, where, menu, words, old}] — the pages and the actions, then the
    settings (settings_hub.index: the items, what is inside them, the switches of «Модули»)."""
    # a place of the menu is shown where it stands in it; where it stood before is still found (its words)
    out = [{"key": p.key, "kind": p.kind, "title": p.title, "href": p.href, "where": MENU[IN_MENU[p.key]] if p.key in IN_MENU else p.where,
            "menu": p.menu, "words": p.words + (" " + p.where if p.key in IN_MENU else ""), "old": list(p.old)} for p in PLACES if visible(p)]
    pages = {row["href"] for row in out}
    for row in settings_hub.index():
        if row["href"] in pages:                             # «Наши точки»: a page of the menu, not a second line of the settings
            continue
        out.append({"key": "", "kind": "setting", "title": row["title"], "href": row["href"], "where": row["where"],
                    "menu": row["section"], "words": "настройки " + row["words"], "old": list(SETTING_OLD.get(row["href"], ()))})
    return out


def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace("ё", "е").split())


def _hit(word: str, text: str) -> bool:
    """The word is in the text, or its stem (a word of five letters and more without its last two: «предоплату» finds «предоплата»)."""
    return word in text or (len(word) >= 5 and word[:-2] in text)


def find(query: str, limit: int = 5) -> List[dict]:
    """The groups of the places every word of `query` is found in (title, where, words or a former name), the titles first:
    [{"key": action|page|setting, "title", "items": [{"type", "title", "subtitle", "url"}], "more", "all_url"}]."""
    words = _norm(query).split()
    if not words:
        return []
    found: Dict[str, list] = {kind: [] for kind, _ in KINDS}
    for row in entries():
        title, old = _norm(row["title"]), _norm(" ".join(row["old"]))
        rest = _norm(row["where"] + " " + row["words"])
        if not all(_hit(w, title) or _hit(w, rest) or _hit(w, old) for w in words):
            continue
        rank = 0 if all(_hit(w, title) for w in words) else 1
        by_old = rank and old and all(_hit(w, old) for w in words) and not all(_hit(w, title + " " + rest) for w in words)
        subtitle = row["where"] + (" · было: " + ", ".join(row["old"]) if by_old else "")
        found[row["kind"]].append((rank, {"type": row["kind"], "title": row["title"], "subtitle": subtitle, "url": row["href"]}))
    groups = []
    for kind, heading in KINDS:
        rows = [item for _, item in sorted(found[kind], key=lambda pair: pair[0])]
        if rows:
            groups.append({"key": kind + "s", "title": heading, "items": rows[:limit], "more": len(rows) > limit,
                           "all_url": "/settings/search?" + urlencode({"q": query}) if kind == "setting" else ""})
    return groups
