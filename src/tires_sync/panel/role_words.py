"""The words of «Настройки → Роли и права» (the owner 2026-12-26: «простыми словами»): the subjects the rights of a role are grouped by, and a
plain name (and a hint) of every section, right and function. What the keys do is in users.py, functions.py and common.py; a key without words
here is shown by the label it has there, in the group of functions.GROUPS."""
from __future__ import annotations

from typing import List

from .. import functions, roles, users

# (key, title, what it is about); a group a role has nothing in is not shown
GROUPS = (("orders", "Заказы и доставка", "заказы, поставщик, списание КМ"),
          ("talk", "Чаты и звонки", "переписка с клиентами, записи звонков"),
          ("people", "Клиенты и B2B", "клиентская база, B2B-кабинеты, список пользователей"),
          ("goods", "Товар и цены", "каталог, цены, объявления"),
          ("money", "Деньги и отчёты", "закупка, прибыль, касса, отчёты"),
          ("team", "Команда", "сообщения сотрудников, уведомления, главная"),
          ("own", "Своя панель", "страницы точки, клиента или водителя"),
          ("setup", "Настройки панели", "правила и автодействия"))

SECTIONS = {
    "orders": ("orders", "Заказы и доставки", "список заказов, карточка, доставки"),
    "chats": ("talk", "Чаты с клиентами", ""),
    "calls": ("talk", "Звонки", "список звонков"),
    "clients": ("people", "Клиенты (CRM)", "карточки клиентов, история, дубли"),
    "users": ("people", "Пользователи и B2B-клиенты", "видеть список людей, B2B-клиентов и их условия; менять может только администратор"),
    "catalog": ("goods", "Товар, цены и фид", "каталог шин и дисков, цены, выгрузка на Авито, «На ОТХ»"),
    "analytics": ("money", "Аналитика и финансы", "только вместе с «Работать с деньгами»; раздел «Финансы» — только у «Партнёра» и ролей по его образцу"),
    "home": ("team", "Главная страница", ""),
    "alerts": ("team", "Уведомления (колокольчик)", ""),
    "team": ("team", "Сообщения команды", "переписка сотрудников между собой"),
    "mypoint": ("own", "Рабочее место точки", ""),
    "shop": ("own", "Каталог и заказы клиента", ""),
    "driver": ("own", "Панель водителя", "свои рейсы и свои деньги"),
    "setup": ("setup", "Настройки", "правила цен, заказов, уведомлений; ключи и подключения меняет только администратор"),
}

RIGHTS = {
    "bulk": ("orders", "Менять много заказов сразу", "закрыть, поставить метку или ответственного, перенести в воронку; объединять чаты"),
    "delete": ("orders", "Удалять", "заказы и другие записи"),
    "supplier": ("orders", "Работать с поставщиком", "оформлять заказы, письма поставщику; ещё шаблоны сообщений, ответы на отзывы и «Собрать фид сейчас»"),
    "oth_return": ("orders", "Согласовывать возврат поставщику", ""),
    "km_mark": ("orders", "Списание КМ: отмечать", "отметить списание, убрать из очереди, снять отметку"),
    "km_files": ("orders", "Списание КМ: файлы и письма", "файлы на списание, ответ поставщика, расписание"),
    "km_bonus": ("orders", "Списание КМ: видеть ожидаемый бонус в рублях", ""),
    "export_orders": ("orders", "Скачивать заказы файлом", ""),
    "export_km": ("orders", "Скачивать списание КМ файлом", ""),
    "export_supplier": ("orders", "Скачивать адресатов писем поставщику", ""),
    "send": ("talk", "Писать клиентам", "отправлять сообщения от имени магазина"),
    "listen": ("talk", "Слушать записи звонков", ""),
    "export_clients": ("people", "Скачивать клиентов файлом", ""),
    "b2b_paid": ("people", "B2B: отмечать оплату", "«Оплачено» и «Получил наличные»"),
    "export_b2b": ("people", "Скачивать B2B-клиентов и ожидающих оплаты", ""),
    "publish": ("goods", "Публиковать и обновлять объявления", "обновление фида Авито"),
    "price_edit": ("goods", "Менять цены", "своя цена, массовая правка, распродажа; только вместе с «Видеть закупку»"),
    "export_catalog": ("goods", "Скачивать каталог файлом", ""),
    "export_prices": ("goods", "Скачивать цены файлом", ""),
    "export_stock": ("goods", "Скачивать остатки файлом", ""),
    "money": ("money", "Работать с деньгами", "деньги в отчётах и расчётах; без этого права аналитика не откроется"),
    "see_purchase": ("money", "Видеть закупку", "цена и сумма MIM — во всех разделах, отчётах и выгрузках"),
    "see_profit": ("money", "Видеть прибыль, наценку и доли", "во всех разделах, отчётах и выгрузках"),
    "see_bonus": ("money", "Видеть бонус + ЕЖ поставщика", "и «Доходность по условиям» — во всех разделах, отчётах и выгрузках"),
    "purchase_edit": ("money", "Менять закупку в заказе", "только вместе с «Работать с деньгами» и «Видеть закупку»"),
    "cash_handover": ("money", "Отмечать «Сдал в кассу»", "человек или точка сдали деньги; отмена отметки"),
    "cash_refund": ("money", "Отмечать «Вернули клиенту»", "деньги клиента по отменённому заказу; отмена отметки"),
    "export_finance": ("money", "Скачивать финансы файлом", "журнал, движение денег, раздел прибыли, продажи"),
    "export_analytics": ("money", "Скачивать таблицы продаж и воронки", ""),
    "export_dashboard": ("money", "Скачивать графики Дашборда", ""),
    "export_payouts": ("money", "Скачивать выплаты точкам", ""),
    "export_ads": ("money", "Скачивать аналитику рекламы", ""),
    "export_reviews": ("money", "Скачивать отзывы", ""),
    "team": ("team", "Создавать группы и вести чаты команды", ""),
    "panel_news": ("team", "Отправлять новости", "на панели точек, B2B-клиентов и водителей («Команда → Новости для панелей»)"),
    "export_shop": ("own", "Скачивать каталог и «Мои заказы»", ""),
    "tiktak_edit": ("setup", "Менять автодействия «Тик-Так»", "только вместе с «Писать клиентам» и «Работать с поставщиком»"),
}
_GROUP_OF = {"Деньги": "money", "Заказы": "orders", "Чаты и звонки": "talk", "Товар и фид": "goods", "Клиенты (CRM)": "people", "B2B": "people",
             "Финансы и аналитика": "money", "Сообщения": "team", "Каталог для клиента": "own"}      # functions.GROUPS, for a key without words


def _words(row: dict) -> tuple:
    if row["kind"] == "section":
        return SECTIONS.get(row["key"], ("setup", row["label"], row["hint"]))
    return RIGHTS.get(row["key"], (_GROUP_OF.get(row["group"], "setup"), row["label"], row["hint"]))


def title(key: str) -> str:
    """The plain name of a right or a function."""
    return RIGHTS[key][1] if key in RIGHTS else roles.LABELS.get(key, key)


def changes(d: dict) -> str:
    """What a change of the rights did (the detail of «role_funcs»), in the words of the page: «Заказы и доставки: смотреть → менять»."""
    out = ["%s: %s → %s" % (SECTIONS.get(s, ("", users.SECTIONS.get(s, s)))[1], roles.LEVEL_NAMES.get(a, "?"), roles.LEVEL_NAMES.get(b, "?"))
           for s, (a, b) in d.get("sections", {}).items()]
    out += ["%s: %s" % (title(k), word) for key, word in (("rights_on", "включено"), ("rights_off", "выключено")) for k in d.get(key, [])]
    return "; ".join(out)


def groups(base: str = "") -> List[dict]:
    """[{"key", "title", "about", "items": [{"key", "kind": "section"|"right", "title", "hint", "text"}]}] of what a role of this основа may have
    ("": every row, the comparison): the sections first. `text`: what the search looks in (the old label too)."""
    by = {key: [] for key, _t, _a in GROUPS}
    sections = set(roles.shown_sections(base)) if base else set(users.SECTIONS)
    keys = set(roles.shown_keys(base)) if base else set(roles.KEYS)
    for g in roles.rows():
        for it in g["items"]:
            if it["key"] not in (sections if it["kind"] == "section" else keys):
                continue
            group, name, hint = _words(dict(it, group=g["group"]))
            by[group].append({"key": it["key"], "kind": it["kind"], "title": name, "hint": hint,
                              "text": " ".join((name, hint, it["label"], it["hint"])).lower()})
    return [{"key": key, "title": name, "about": about, "items": by[key]} for key, name, about in GROUPS if by[key]]
