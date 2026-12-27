"""The functions inside the sections that «Роли и права» switches per role (the owner 2026-12-11): «Выгрузить» by section, «Отметить
списание КМ», the price changes, «Оплачено» of B2B, «Ожидаемый бонус ₽» of «Списание КМ»…

A function is a key next to the rights of users.RIGHTS: roles.effective() puts the switched-on ones into the person's "rights", so
users.has_right(perms, key) and common.NEEDS read them as any right. Its value by default (no switch of the administrator) is exactly what
the code did before (the test «до = после», test_role_functions):
- an action (`endpoints`, POST forms): the role changes the section (`section` «менять») and holds the right `right` of common.NEEDS, as
  check_access asked; switched on, the role needs only to see the section (the function opens its forms, nothing else of the section);
- «Выгрузить» and a column (`always`): on for everybody who sees the page (the page keeps its own checks).
`bases`: the основа a function means something for (a point exports its own orders; a client its catalog); `requires`: a right the role
must hold too (the price pages show the purchase: never without «видеть закупку и прибыль»), else it is off whatever the switch."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

OFFICE_BASES = ("partner", "chats", "viewer")


@dataclass(frozen=True)
class Fn:
    key: str
    group: str
    label: str
    section: str = ""                    # the section of its endpoints (common.SECTION_OF), for the default of an action
    right: Optional[str] = None          # the right of its endpoints (common.NEEDS), for the default of an action
    endpoints: Tuple[str, ...] = ()      # the POST forms it opens (an action)
    always: bool = False                 # on by default for everybody who sees the page («Выгрузить», a column)
    of_right: Optional[str] = None       # on by default exactly for the roles holding this right (the money split of 2026-12-14)
    bases: Tuple[str, ...] = OFFICE_BASES
    requires: object = None              # a right (str) or several (a tuple): all must be held
    hint: str = ""
    owner_only: bool = False             # off by default for every role but the administrator (he gives it in «Роли и права»)


_KM_MARK = ("orders_km_mark_run", "orders_km_mark_ids", "orders_km_skip", "orders_km_unskip", "orders_km_unmark")
_KM_FILES = ("orders_km_file_make", "orders_km_file_now", "orders_km_answer_upload", "orders_km_file_layout", "orders_km_file_sent",
             "orders_km_file_unsend", "orders_km_file_delete", "orders_km_file_mail", "orders_km_mail", "orders_km_schedule_add",
             "orders_km_schedule_toggle", "orders_km_schedule_delete", "orders_km_settings", "orders_km_columns", "orders_km_brands",
             "orders_km_edited_upload", "orders_km_edited_confirm")
_PRICES = ("catalog_own_price", "catalog_own_price_bulk", "catalog_own_price_inline", "wheel_own_price", "prices_bulk_preview",
           "prices_bulk_apply", "supplier_sale_preview", "supplier_sale_apply", "supplier_sale_brands")


def _export(key, group, what, bases=OFFICE_BASES):
    return Fn(key, group, "«Выгрузить»: " + what, always=True, bases=bases)


FUNCS = (
    Fn("see_purchase", "Деньги", "Видеть закупку (цена и сумма MIM) — во всех разделах, отчётах и выгрузках", of_right="money"),
    Fn("see_profit", "Деньги", "Видеть прибыль, наценку и доли — во всех разделах, отчётах и выгрузках", of_right="money"),
    Fn("see_bonus", "Деньги", "Видеть бонус + ЕЖ поставщика и «Доходность по условиям» — во всех разделах, отчётах и выгрузках", of_right="money"),
    Fn("km_mark", "Заказы", "Списание КМ: «Отметить списание КМ», убрать из очереди, снять отметку", "orders", "supplier", _KM_MARK),
    Fn("km_files", "Заказы", "Списание КМ: файлы на списание, ответ MIM, расписание, письма", "orders", "supplier", _KM_FILES),
    Fn("km_bonus", "Заказы", "Списание КМ: видеть «Ожидаемый бонус ₽» (на странице и в «Выгрузить»)", always=True),
    Fn("purchase_edit", "Деньги", "Правка закупки в карточке заказа: своя закупка позиции, «Вернуть автоматическую», отметка «Распродажа»", "orders", "money",
       ("order_item_purchase", "order_item_purchase_reset", "order_item_sale_mark"), requires=("money", "see_purchase"),
       hint="только вместе с правом на деньги и «Видеть закупку»"),
    Fn("cash_handover", "Деньги", "Деньги: «Сдал в кассу» — отметить, что человек или точка сдали деньги в кассу, и отменить отметку",
       "analytics", "money", ("money_handover_add", "money_handover_cancel"), owner_only=True,
       hint="по умолчанию только администратор"),
    Fn("cash_refund", "Деньги", "Деньги: «Вернули клиенту» — деньги клиента на карте по отменённому, удалённому, переведённому на ОТХ или на возврат поставщику "
       "заказу вернули клиенту (гасит долг принявшего кассе), и отменить отметку",
       "analytics", "money", ("money_refund_add", "money_refund_cancel"), owner_only=True, hint="по умолчанию только администратор"),
    _export("export_orders", "Заказы", "заказы", OFFICE_BASES + ("point",)),
    _export("export_km", "Заказы", "Списание КМ"),
    _export("export_supplier", "Заказы", "адресаты писем поставщику («Работа с поставщиком → Адресаты»)"),
    Fn("price_edit", "Товар и фид", "Правка цен: своя цена, «Массовая правка цен», распродажа поставщика", "catalog", "money", _PRICES,
       requires="see_purchase", hint="только вместе с «Видеть закупку»: на этих страницах видна закупка"),
    _export("export_catalog", "Товар и фид", "каталог и сопоставления"),
    _export("export_prices", "Товар и фид", "цены («Изменения цен → Выгрузка», «Своя ниже»)"),
    _export("export_stock", "Товар и фид", "остатки по местам"),
    _export("export_clients", "Клиенты (CRM)", "клиенты CRM"),
    Fn("b2b_paid", "B2B", "B2B: «Оплачено» и «Получил наличные» в «Ждут оплаты»", "users", None, ("b2b_paid_mark", "b2b_cash_received",
                                                                                                  "b2b_cash_undo")),
    _export("export_b2b", "B2B", "B2B-клиенты и «Ждут оплаты»"),
    _export("export_finance", "Финансы и аналитика", "финансы (журнал, ДДС, раздел прибыли, продажи, отчёт)"),
    _export("export_analytics", "Финансы и аналитика", "«Продажи и воронка» и «Юнит-экономика» (таблицы)"),
    _export("export_dashboard", "Финансы и аналитика", "графики Дашборда"),
    _export("export_payouts", "Финансы и аналитика", "«Выплаты точкам»"),
    _export("export_ads", "Финансы и аналитика", "«Аналитика рекламы»"),
    _export("export_reviews", "Финансы и аналитика", "отзывы"),
    _export("export_shop", "Каталог для клиента", "свой каталог и «Мои заказы»", ("client",)),
    Fn("panel_news", "Сообщения", "Отправлять новости на панели точек, B2B-клиентов и водителей («Команда → Новости для панелей»)", "team", None,
       ("team_news_check", "team_news_save", "team_news_bulk"), owner_only=True, hint="по умолчанию только администратор"),
    Fn("tiktak_edit", "Настройка", "Тик-Так: создавать, менять, включать, выключать и удалять свои автодействия (и массово)", "setup", None,
       ("tiktak_save", "tiktak_switch", "tiktak_copy", "tiktak_delete", "tiktak_bulk"), always=True, bases=("partner",),
       requires=("send", "supplier"), hint="по умолчанию администратор и партнёр (владелец 2026-12-25); только с правами писать клиентам и работать с поставщиком"),
)
BY_KEY: Dict[str, Fn] = {f.key: f for f in FUNCS}

# the POST forms a function opens (check_access / can_post read the function instead of the level «менять» and common.NEEDS)
ENDPOINT_FN: Dict[str, str] = {e: f.key for f in FUNCS for e in f.endpoints}

# the files of «Выгрузить» (GET): check_access asks the function too (on by default)
EXPORT_ENDPOINT: Dict[str, str] = {
    "orders_export_file": "export_orders", "orders_km_export": "export_km", "orders_km_done_export": "export_km",
    "catalog_export_file": "export_catalog", "export_mappings": "export_catalog", "prices_export_page": "export_prices",
    "catalog_own_below_export": "export_prices", "stock_export_file": "export_stock", "clients_export_file": "export_clients",
    "b2b_export_file": "export_b2b", "b2b_waiting_export": "export_b2b", "finance_ledger_export": "export_finance",
    "finance_dds_export": "export_finance", "finance_split_export": "export_finance", "finance_split_act": "export_finance", "finance_report_act": "export_finance",
    "finance_report_saved_act": "export_finance", "economics_sales_export": "export_finance",
    "orders_report_export": "export_finance", "finance_dash_export": "export_dashboard", "points_payouts_export": "export_payouts",
    "points_analytics_export": "export_payouts", "analytics_export": "export_analytics", "economics_export": "export_analytics",
    "economics_funnel_export": "export_analytics",
    "ads_analytics_export": "export_ads", "reviews_export_file": "export_reviews", "shop_export_file": "export_shop",
    "shop_orders_export": "export_shop", "b2b_companies_export": "export_b2b", "supplier_recipients_export": "export_supplier",
    "team_news_export": "panel_news", "team_news_report_export": "panel_news"}

# the window «Выгрузить» of a page (export_view.window): the section of its export_any.Spec → the function (the first prefix that fits; none overlap)
SPEC_FN = (("orders", "export_orders"), ("km_", "export_km"), ("catalog", "export_catalog"), ("prices", "export_prices"),
           ("stock", "export_stock"), ("clients", "export_clients"), ("b2b_", "export_b2b"), ("fin_", "export_finance"), ("anl_", "export_analytics"),
           ("dash_", "export_dashboard"), ("payouts", "export_payouts"), ("ads", "export_ads"), ("reviews", "export_reviews"),
           ("shop_", "export_shop"), ("mail_recipients", "export_supplier"), ("panel_news", "panel_news"))


def of_spec(section: str) -> Optional[str]:
    found = [fn for prefix, fn in SPEC_FN if section.startswith(prefix)]
    return found[0] if found else None


# the rights of users.RIGHTS in the table «роль × функция»: their group (the order of the groups below)
RIGHT_GROUP = {"bulk": "Заказы", "delete": "Заказы", "supplier": "Заказы", "oth_return": "Заказы", "money": "Деньги",
               "send": "Чаты и звонки", "listen": "Чаты и звонки", "publish": "Товар и фид", "team": "Сообщения",
               "connections": "Настройка"}
GROUPS = ("Деньги", "Заказы", "Чаты и звонки", "Товар и фид", "Клиенты (CRM)", "B2B", "Финансы и аналитика", "Сообщения", "Каталог для клиента",
          "Настройка")


def applies(fn: Fn, base: str) -> bool:
    return base == "owner" or base in fn.bases


def default(fn: Fn, base: str, sections: dict, rights) -> bool:
    """The value of a function without a switch: what the code did before (module doc)."""
    from . import users
    if base == "owner":
        return True
    if not applies(fn, base):
        return False
    if fn.owner_only:
        return False
    if fn.always:
        return True
    if fn.of_right:
        return fn.of_right in rights
    return sections.get(fn.section, users.NONE) >= users.EDIT and (fn.right is None or fn.right in rights)


def allowed(fn: Fn, base: str, rights) -> bool:
    """A function may be on for this основа with these rights (the guards of roles.cap)."""
    need = (fn.requires,) if isinstance(fn.requires, str) else (fn.requires or ())
    return applies(fn, base) and all(r in rights for r in need)
