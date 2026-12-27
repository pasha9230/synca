"""Plain-Russian wording for things the system stores as codes."""
from __future__ import annotations

import re

from .. import login_policy
from ..categories import words as _category_words

RUN_TEXT = {
    "publish": "к публикации", "update": "обновить цену", "keep": "без изменений", "remove": "снять",
    "hold": "на удержании", "skip": "пропущено", "defer": "ждут очереди",
}
DRAFT_STATUS = {"open": "Открыт", "confirmed": "Применён", "cancelled": "Отменён"}


def run_text(key: str) -> str:
    return RUN_TEXT.get(key, key)


def draft_status(status: str) -> str:
    return DRAFT_STATUS.get(status, status)


AUTHOR_NAMES = {"system": "Система", "cli": "Сервер", "server": "Сервер"}


def author_label(author: str) -> str:
    return AUTHOR_NAMES.get(author, author)


ORDER_RATES = {"point_fee": ("Выплата точке за заказ", "₽"), "owner_share": ("Доля собственника", "%"), "handoff_fee": ("За переданного клиента", "₽"),
               "oth_sale_fee": ("За шину, проданную с ОТХ", "₽"), "kpi_orders": ("KPI: заказов за месяц", "шт."),
               "kpi_tyres": ("KPI: шин за месяц", "шт."), "kpi_bonus": ("Премия KPI", "₽")}
INQUIRY_EVENTS = {"message": "сообщение", "call": "звонок", "handoff": "передача заказа"}


def _order_rate_text(d: dict) -> str:
    label, unit = ORDER_RATES.get(d.get("name"), (d.get("name", "?"), ""))

    def shown(value):
        if not isinstance(value, (int, float)):
            return "—"
        return ("%.2f" % (value * 100 if unit == "%" else value)).rstrip("0").rstrip(".")      # the share is a fraction, shown in per cent
    return "Ставка «%s» с %s: %s → %s %s" % (label, d.get("valid_from", "?"), shown(d.get("from")), shown(d.get("to")), unit)


def _own(value) -> str:
    """An own price as stored ({"price": n} / {"pct": x} / None) in plain words; a text (a press of «Своя цена выбранным») as it is."""
    if isinstance(value, str) and value:
        return value
    if not isinstance(value, dict) or not value:
        return "по настройкам фида"
    if "pct" in value:
        return ("%+g" % float(value["pct"])).replace(".", ",").replace("-", "−") + " % к закупке"
    if "price" in value:
        return "цена %s ₽" % "{:,}".format(int(value["price"])).replace(",", " ")
    return "?"


AS_STOP_WHY = {"exit": "", "switch": " (переключился на другую панель)", "password": " (сменил пароль)", "logout": " (вышел из панели)",
               "signed_out": " (вход закончился)", "login_reset": " (сброс входа)", "invalid": " (режим больше не действует)"}
# what a client does by itself says «Клиент X …»: working as the client («Работать как …») it was the person of the office, and it says so
CLIENT_DID = frozenset({"client_share_created", "client_pickup", "client_own_name", "shop_order_cancel", "b2b_request_new", "b2b_referral_new"})


# a sum in rubles; «R16 500 ₽», «№123 500 ₽», «205/55 500 ₽»: the size and the number are not its thousands. «своя цена N ₽» is our sale price
SUM = re.compile(r"(своя цена \d[\d \u00a0\u202f]*₽)|(?:(?<![\w№])(?<!№ )(?<!\w[-/])\d{1,3}(?:[ \u00a0\u202f]\d{3})+|(?<!\d)\d+)(?:[.,]\d+)?[ \u00a0\u202f]?₽")
SUM_WORDS = {"purchase": re.compile(r"\bзакуп(?:к|ок|оч)", re.I), "profit": re.compile(r"\bприбылью?\b", re.I)}
SYSTEM_TEXTS = frozenset({"alert", "notice", "staff_note"})    # the records whose «text» the panel wrote; any other «text» is a person's
PURCHASE_CHANGED = "Закупка у поставщика изменилась"           # purchase_alert.head: under it the prices of the positions, without «₽»


def without_sums(text, hidden) -> str:
    """A text the PANEL wrote (an alert, a record «webmim» of an order) for a person who may not see the money of `hidden` («purchase»,
    «profit»): in a line that names it every sum is «… ₽»; of «Закупка изменилась» only its first line stays. Never for what people type
    (notes, tasks, words of a client): the caller picks by the kind of the record, not by its words."""
    words = [SUM_WORDS[k] for k in hidden if k in SUM_WORDS]
    lines = str(text or "").split("\n")
    if "purchase" in hidden and PURCHASE_CHANGED in lines[0]:
        lines = lines[:1]
    return "\n".join(SUM.sub(lambda m: m.group(1) or "… ₽", line) if any(w.search(line) for w in words) else line for line in lines)


# the records of the journal with our purchase, profit or the supplier's bonus: action → (what it shows, the same record without the sums)
_MONEY_TEXTS = {
    "order_item_purchase": ("purchase", lambda d: "Заказ №%s: %s" % (
        _q(d.get("order")), "позиция перенесена объединением с закупкой вручную" if d.get("source") == "merge" else "изменена закупочная цена позиции")),
    "order_item_sale_mark": ("profit", lambda d: "Заказ №%s: %s" % (
        _q(d.get("order")), "отмечено «Распродажа» (без бонуса бренда)" if d.get("on") else "снята отметка «Распродажа»")),
    "oth_return_amount": ("purchase", lambda d: "Возврат поставщику: заказ №%s, записана сумма возврата" % d.get("order", "?")),
    "supplier_sale_applied": ("purchase", lambda d: "Распродажа поставщика с %s: позиций %s, своих цен %s" % (
        d.get("from") or "?", d.get("positions", "?"), d.get("prices", "?"))),
    "sales_terms_recount": ("profit", lambda d: "Пересчёт продаж с 01.12 (бренды со скидкой — только ЁЖ): продаж %s" % _count(d.get("rows") or [])),
    "sales_terms_recount_undo": ("profit", lambda d: "Отменён пересчёт продаж (запись журнала №%s): продаж %s, пропущено %s" % (
        d.get("audit_id", "?"), _count(d.get("rows") or []), _count(d.get("skipped") or []))),
    "points_late_counted": ("profit", lambda d: "Деление прибыли: %s" % (d.get("reason") or "?")),
    "points_late_undone": ("profit", lambda d: "Деление прибыли, корректировка отменена: %s" % (d.get("reason") or "?")),
    "calc_terms_general_ezh": ("bonus", lambda d: "ЕЖ для всех товаров: изменён, действует с %s" % d.get("с", "?")),
    "calc_terms_general_ezh_undo": ("bonus", lambda d: "Отменено: ЕЖ для всех товаров с %s" % d.get("с", "?")),
    "calc_term_added": ("bonus", lambda d: "Условия расчёта: %s, с %s" % (d.get("brand_key", "?"), d.get("valid_from", "?"))),
    # a markup or an own price «к закупке» with the sale price (public) gives the purchase back: without «Видеть закупку» no % (2026-12-27)
    "own_price_confirmed": ("purchase", lambda d: "Свои цены, черновик №%s: изменены" % d.get("draft", "?")),
    "own_price_ended": ("purchase", lambda d: "Своя цена закончилась: позиций %s" % _count(d.get("lines") or [])),
    "own_price_rollback": ("purchase", lambda d: "Свои цены при откате к версии %s: изменены" % d.get("to_copy_of", "?")),
    "own_price_draft": ("purchase", lambda d: "Своя цена в черновик №%s (%s)" % (d.get("draft") or "?", d.get("page") or "?")),
    "client_terms_changed": ("purchase", lambda d: "Условия %s: изменены" % (
        "роли «Клиент»" if d.get("subject") == "*" else "клиента %s" % _q(d.get("subject")))),
    "client_pct_changed": ("purchase", lambda d: "Свой %% клиента %s: изменён" % _q(d.get("subject"))),
    "client_pct_followed": ("purchase", lambda d: "Наш %% изменён — %% клиентов следом (клиентов %s)" % _q(d.get("clients"))),
    "brand_pct_planned": ("purchase", lambda d: "Наценки брендов запланированы с %s: %s" % (
        _q(d.get("valid_from")), ", ".join(_q(f[0]) for f in (d.get("fields") or [])[:20] if isinstance(f, (list, tuple)) and f) or "?")),
    "brand_pct_plan_cancelled": ("purchase", lambda d: "Отменён план наценки: %s с %s" % (_q(d.get("pkey")), _q(d.get("valid_from")))),
    "channel_markup": ("purchase", lambda d: "Каналы продаж · %s · %s %s: изменена наценка%s" % (
        "Сайт" if d.get("channel") == "site" else "аккаунт %s" % str(d.get("channel", "")).replace("avito:", ""),
        d.get("brand", "?"), d.get("season", ""), (" с %s" % d.get("from")) if d.get("planned") else "")),
    "channel_brand": ("purchase", lambda d: "Каналы продаж · %s · свой бренд %s: изменён" % (d.get("channel", "?"), d.get("brand", "?"))),
}


def audit_text(entry: dict, hidden=frozenset()) -> str:
    """A record of the journal in words. `hidden`: the money the reader may not see («purchase», «profit», «bonus»: common.sees) — such a
    record stays, without its sums."""
    from ..orders import acting
    d = entry.get("detail") if isinstance(entry.get("detail"), dict) else {}
    kind, words = _MONEY_TEXTS.get(entry["action"], (None, None))
    if kind in hidden and words:
        text = words(d)
    elif hidden and entry["action"] in SYSTEM_TEXTS and isinstance(d.get("text"), str):
        text = _audit_text(dict(entry, detail=dict(d, text=without_sums(d["text"], hidden))))
    else:
        text = _audit_text(entry)
    return "%s — сделал сотрудник: %s" % (text, entry["author"]) if entry["action"] in CLIENT_DID and acting(entry.get("author")) else text


def _limit_sums(d: dict, key: str) -> str:
    """«Старт 120000 ₽, …»: a level is named as in its settings (names in the record), else by the old names, else by its code."""
    names = d.get("names") or {}
    return ", ".join("%s %s ₽" % (_q(names[k]) if names.get(k) else PROGRAM_TIERS.get(k, _q(k)), _q(v)) for k, v in (d.get(key) or {}).items())


def _audit_text(entry: dict) -> str:
    action, d = entry["action"], entry.get("detail") or {}
    if not isinstance(d, dict):                                          # a record is a dict; anything else shows its fields as «?»
        d = {}
    if action == "settings_confirm":
        return "Применены настройки: черновик №%s, версия %s" % (d.get("draft", "?"), d.get("to", "?"))
    if action == "settings_cancel":
        return "Отменён черновик №%s" % d.get("draft", "?")
    if action == "own_price_confirmed":                                # «было → стало» of the own prices a «Применить» brought in
        lines = [str(x) for x in d.get("lines") or []]
        more = len(lines) - 5 + int(d.get("more") or 0)
        return "Свои цены, черновик №%s: %s%s" % (d.get("draft", "?"), "; ".join(lines[:5]) or "—", "; ещё %d" % more if more > 0 else "")
    if action == "own_price_ended":                                    # 2026-12-10: «Своя цена с окончанием»
        lines = [str(x) for x in d.get("lines") or []]
        return "Своя цена закончилась: %s%s" % ("; ".join(lines[:5]) or "—", "; ещё %d" % (len(lines) - 5) if len(lines) > 5 else "")
    if action == "own_price_auto":
        return "Свои цены изменены без черновика (%s): версия %s" % (d.get("note") or "?", d.get("to", "?"))
    if action == "supplier_sale_applied":
        lines = [str(x) for x in d.get("lines") or []]
        return "Распродажа поставщика с %s: позиций %s, своих цен %s. %s" % (d.get("from") or "?", d.get("positions", "?"), d.get("prices", "?"),
                                                                           "; ".join(lines[:5]))
    if action == "settings_rollback":
        return "Откат настроек к версии %s" % d.get("to_copy_of", "?")
    if action == "own_price_rollback":                                 # 2026-12-10: the own prices a rollback changed
        items = [x for x in d.get("changes") if isinstance(x, dict)] if isinstance(d.get("changes"), list) else []
        more = len(items) - 5 + (d.get("more") if isinstance(d.get("more"), int) else 0)
        return "Свои цены при откате к версии %s: %s%s" % (d.get("to_copy_of", "?"), "; ".join(
            "%s: %s → %s" % (x.get("key", "?"), _own(x.get("was")), _own(x.get("now"))) for x in items[:5]) or "—", "; ещё %d" % more if more > 0 else "")
    if action == "own_price_draft":                                    # 2026-12-10: who typed an own price into the draft
        count = d.get("count") if isinstance(d.get("count"), int) else 0
        goods = [str(g) for g in d.get("goods") or []] if isinstance(d.get("goods"), list) else []
        return "Своя цена в черновик №%s (%s): %s — %s%s" % (d.get("draft") or "?", d.get("page") or "?", _own(d.get("value")),
                                                            ", ".join(goods[:5]) or "—", " и ещё %d" % (count - 5) if count > 5 else "")
    if action == "account_created":
        return "Добавлен аккаунт Авито"
    if action == "account_live":
        return "Публикация аккаунта %s %s" % (d.get("account_id", "?"), "включена" if d.get("live") else "выключена")
    if action == "account_addresses":
        return "Изменены Авито адреса аккаунта %s" % d.get("account_id", "?")
    if action == "account_brands":
        return "Бренд %s в аккаунте %s: %s" % (d.get("brand", "?"), d.get("account_id", "?"), "выгружается" if d.get("on") else "не выгружается")
    if action == "account_addr_split":
        return "«Не повторять адрес на других аккаунтах» в аккаунте %s %s" % (d.get("account_id", "?"), "включено" if d.get("on") else "выключено")
    if action == "point_rule":
        what = "адрес %s" % d["address_id"] if d.get("address_id") else "правило снято"
        return "Правило адреса для %s · %s: %s" % (d.get("brand", "?"), d.get("season", "?"), what)
    if action == "mapping_confirm":
        return "Сопоставлена модель %s → %s" % (d.get("model_raw", "?"), d.get("avito_model", "?"))
    if action == "brand_mapping_confirm":
        return "Сопоставлен бренд %s → %s" % (d.get("brand_key", "?"), d.get("avito_brand", "?"))
    if action == "settings_init":
        return "Созданы начальные настройки"
    if action == "account_pricing":
        return "Изменены цены и остатки аккаунта %s" % d.get("account_id", "?")
    if action == "account_own_photos":
        return "Свои фото шин в аккаунте %s %s" % (d.get("account_id", "?"), "включены" if d.get("on") else "выключены")
    if action == "secret_set":
        return "Сохранён секрет: %s" % d.get("name", "?")
    if action == "sale_added":
        return "Записана продажа: %s шт. (%s)" % (d.get("pieces", "?"), d.get("day", "?"))
    if action == "sale_reversed":
        return "Сторнирована продажа №%s" % d.get("id", "?")
    if action == "term_saved":
        return "Условия поставщика: %s · %s · %s, с %s" % (d.get("brand_key", "?"), _pick(TERM_SEASONS, d.get("season")),
                                                           _pick(TERM_SIZES, d.get("size_class")), d.get("valid_from", "?"))
    if action == "finance_import_link":
        return "Повтор импорта: строка %s (%s, %s) → %s" % (d.get("line", "?"), d.get("day", "?"), d.get("size", "?"),
                                                           "заказ %s" % d["order"] if d.get("order") else "такого заказа нет в панели")
    if action == "finance_import_link_undo":
        return "Повтор импорта: выбор по строке %s отменён" % d.get("row", "?")
    if action == "calc_terms_general_ezh":
        return "ЕЖ для всех товаров: %s %% → %s %%, действует с %s" % (d.get("было", "—"), d.get("станет", "?"), d.get("с", "?"))
    if action == "calc_terms_general_ezh_undo":
        return "Отменено: ЕЖ для всех товаров %s %% с %s" % (d.get("pct", "?"), d.get("с", "?"))
    if action == "calc_terms_moved":
        return "Условия поставщика из «Юнит-экономики» перенесены в «Условия расчёта»: строк %s, записано %s" % (d.get("rows", "?"), d.get("written", "?"))
    if action in ("points_late_counted", "points_late_undone"):         # 2026-12-26: finance_split.count_points_late
        amount = d.get("amount") if isinstance(d.get("amount"), (int, float)) else 0
        return "%s: %s — %s%s ₽, корректировка от %s" % (
            "Деление прибыли" if action == "points_late_counted" else "Деление прибыли, корректировка отменена", d.get("reason") or "?",
            "−" if amount < 0 else "", ("{:,.2f}".format(abs(amount))).rstrip("0").rstrip(".").replace(",", " "),
            ".".join(reversed(str(d.get("day") or "?").split("-"))))
    if action == "sales_terms_recount":
        return "Пересчёт продаж с 01.12 (бренды со скидкой — только ЁЖ): продаж %d, прибыль %s → %s ₽" % (
            len(d.get("rows") or []), d.get("было", "?"), d.get("станет", "?"))
    if action == "sales_terms_recount_undo":
        return "Отменён пересчёт продаж (запись журнала №%s): продаж %d, прибыль %s → %s ₽, пропущено %d" % (
            d.get("audit_id", "?"), len(d.get("rows") or []), d.get("было", "?"), d.get("станет", "?"), len(d.get("skipped") or []))
    if action == "calc_term_added":
        return "Условия расчёта: %s · %s · %s, поставщик %s %% + ЁЖ %s %%, с %s" % (
            d.get("brand_key", "?"), {"": "все сезоны", "winter": "зима", "summer": "лето", "all": "всесезон"}.get(d.get("season"), "?"),
            "R%s" % d["radius"] if d.get("radius") else "все радиусы", d.get("supplier_pct", "?"), d.get("our_pct", "?"), d.get("valid_from", "?"))
    if action == "term_deleted":
        return "Удалены условия поставщика: %s · %s, с %s" % (d.get("brand_key", "?"), d.get("season", "?"), d.get("valid_from", "?"))
    if action == "terms_imported":
        return "Загружена таблица условий поставщика на %s: строк %s, ошибок %s" % (d.get("valid_from", "?"), d.get("rows", "?"), d.get("errors", 0))
    if action == "economics_params":
        return "Расходы Авито: комиссия %s %%, реклама %s %%" % (d.get("fee_pct", "?"), d.get("promo_pct", "?"))
    if action == "chat_assign":
        return "Чат Ч-%s: ответственный %s" % (d.get("chat", "?"), ("— " + d["to"]) if d.get("to") else "снят")
    if action == "chat_assign_default":
        return "Чат Ч-%s: ответственный по умолчанию — %s (ответственный аккаунта №%s)" % (d.get("chat", "?"), d.get("to", "?"), d.get("account", "?"))
    if action == "oth_detach":
        return "Заказ №%s на ОТХ: клиент №%s отвязан" % (d.get("order", "?"), d.get("client", "?"))
    if action == "order_partial_issue":
        return "Заказ №%s: частичная выдача, остаток выделен в заказ №%s на ОТХ" % (d.get("order", "?"), d.get("rest", "?"))
    if action == "order_partial_arrive":
        return "Заказ №%s: приехала часть шин, остаток в пути — заказ №%s" % (d.get("order", "?"), d.get("rest", "?"))
    if action == "oth_split":
        return "Заказ №%s: часть шин выделена в заказ №%s (%s)" % (d.get("order", "?"), d.get("new", "?"), "на возврат" if d.get("stage") == "return_given" else "остаток на ОТХ")
    if action == "oth_storage_split":
        return "Заказ №%s отменён (отказ клиента): шины на ОТХ, запись хранения №%s" % (d.get("order", "?"), d.get("record", "?"))
    if action == "oth_storage_take":
        return "ОТХ: заказ №%s взял запись хранения №%s целиком (%s шт.)" % (d.get("order", "?"), d.get("record", "?"), d.get("pieces", "?"))
    if action == "oth_point_sale":
        return "ОТХ: точка продала %s шт. записи хранения №%s, заказ №%s%s" % (d.get("sold", "?"), d.get("record", "?"), d.get("order", "?"),
                                                                          "" if d.get("client", True) else " (без имени и телефона)")
    if action == "oth_storage_reopen":
        return "ОТХ: запись хранения №%s снова на ОТХ (отмена была ошибкой)" % d.get("record", "?")
    if action == "oth_storage_back":
        return "ОТХ: заказ №%s возвращён клиенту, запись хранения №%s закрыта" % (d.get("order", "?"), d.get("record", "?"))
    if action == "reserve_words":
        return "Настройки заказов: слова ответа на напоминание о резерве. Забрал: %s. Продлить: %s. Отказ: %s" % (
            d.get("took") or "—", d.get("extend") or "—", d.get("refuse") or "—")
    if action == "callback_extend":
        return "Задача №%s продлена до %s" % (d.get("task", "?"), str(d.get("to") or "?").replace("T", " "))
    if action == "oth_client_swap":
        return "Заказ №%s с ОТХ: клиент сменён (было: клиент №%s, %s)%s" % (
            d.get("order", "?"), d.get("old_client") or "—", d.get("old_name") or "без имени",
            " — клиент из заказа №%s" % d["from_order"] if d.get("from_order") else "")
    if action == "oth_reattach":
        return "Заказ №%s ушёл с ОТХ: клиент №%s снова привязан" % (d.get("order", "?"), d.get("client", "?"))
    if action == "oth_return":
        return "ОТХ: заказ №%s, позиция возвращена поставщику (%s шт.)" % (d.get("order", "?"), d.get("qty", "?"))
    if action == "oth_return_undo":
        return "ОТХ: заказ №%s, отметка «возвращено поставщику» снята%s" % (d.get("order", "?"), " (%s шт.)" % d["qty"] if d.get("qty") else "")
    if action == "oth_return_agreed":
        return "ОТХ: заказ №%s, возврат согласован с поставщиком на %s" % (d.get("order", "?"), d.get("date", "?"))
    if action == "oth_return_unagreed":
        return "ОТХ: заказ №%s, согласование возврата с поставщиком отменено" % d.get("order", "?")
    if action in ("oth_act_file_added", "oth_act_file_replaced", "oth_act_file_deleted"):
        what = {"oth_act_file_added": "прикреплён", "oth_act_file_replaced": "заменён", "oth_act_file_deleted": "удалён"}[action]
        return "ОТХ: акт возврата %s — точка «%s», дата возврата %s, файл «%s»" % (
            what, d.get("point_name") or d.get("point", "?"), d.get("date", "?"), d.get("name", "?"))
    if action == "oth_buyer_found":
        return "ОТХ: заказ №%s, точка нашла покупателя — офису поставлена задача" % d.get("order", "?")
    if action == "oth_mim_check":
        return "ОТХ: заказ №%s, «Есть покупатель» — проверка в MIM: %s" % (
            d.get("order", "?"), "шины на складе точки, заказ снова на ОТХ" if d.get("ok") else "продажа не открыта")
    if action == "oth_mim_storage":
        return "Склад ОТХ точки «%s» в MIM: %s → %s" % (d.get("point_name") or d.get("point", "?"), d.get("was") or "не выбран", d.get("now") or "не выбран")
    if action == "oth_mim_storage_list":
        return "Склады MIM: список обновлён (%s)" % d.get("count", 0)
    if action == "oth_not_taken":
        return "ОТХ: водитель не забрал возврат %s — точка №%s, заказы %s" % (d.get("date", "?"), d.get("point", "?"),
                                                                            ", ".join("№%s" % i for i in d.get("orders") or []) or "?")
    if action == "oth_act_signed":
        return "ОТХ: заказ №%s, точка подписала акт МХ-3 и отдала шины поставщику" % d.get("order", "?")
    if action == "price_guard_accept":
        return "Цены поставщика: принята новая цена (%d поз.)" % len(d.get("goods") or [])
    if action == "price_guard_keep":
        return "Цены поставщика: оставлена прежняя цена (%d поз.)" % len(d.get("goods") or [])
    if action == "order_chain_link":
        return "Заказы связаны в цепочку клиента: %s" % ", ".join("№%s" % i for i in d.get("chain") or [])
    if action == "order_chain_unlink":
        return "Заказ №%s отвязан от цепочки клиента" % d.get("order", "?")
    if action == "order_merge":
        return "Заказы %s объединены в заказ №%s" % (", ".join("№%s" % i for i in d.get("orders") or []), d.get("into", "?"))
    if action == "order_unmerge":
        return "Заказ №%s разъединён: заказы %s вернулись" % (d.get("into", "?"), ", ".join("№%s" % i for i in d.get("orders") or []) or "—")
    if action == "oth_new_client":
        return "ОТХ: шины заказа №%s переданы новому клиенту, заказ №%s" % (d.get("from_order", "?"), d.get("order", "?"))
    if action == "oth_take":
        if d.get("manual"):
            return "ОТХ: заказ №%s взял %s шт. из своего остатка" % (d.get("order", "?"), d.get("qty", "?"))
        return "ОТХ: заказ №%s взял %s шт. с ОТХ заказа №%s" % (d.get("order", "?"), d.get("qty", "?"), d.get("from_order", "?"))
    if action == "inbox_dismiss":
        return "Входящие: строка %s закрыта без ответа («%s»)" % (d.get("id", "?"), d.get("text", ""))
    if action == "oth_untake":
        if d.get("manual"):
            return "ОТХ: заказ №%s вернул %s шт. в свой остаток" % (d.get("order", "?"), d.get("qty", "?"))
        return "ОТХ: заказ №%s вернул %s шт. на ОТХ заказа №%s" % (d.get("order", "?"), d.get("qty", "?"), d.get("from_order", "?"))
    if action == "oth_numbers" and d.get("typed"):
        return "ОТХ: заказ №%s, вместо скопированного записано: %s" % (d.get("order", "?"), ", ".join(
            "%s = %s" % ({"webmim_number": "номер", "transfer_number": "перемещение"}.get(k, k), v or "пусто") for k, v in (d.get("changes") or {}).items()))
    if action == "oth_numbers":
        return "ОТХ: заказ №%s, номера WebMIM и перемещения по заказу №%s: %s" % (d.get("order", "?"), d.get("from_order") or "—", ", ".join(
            "%s = %s" % ({"webmim_number": "номер", "transfer_number": "перемещение"}.get(k, k), v or "пусто") for k, v in (d.get("changes") or {}).items()))
    if action == "oth_manual":
        return "Свой остаток (ОТХ) %s, точка №%s: %s → %s шт." % (d.get("goods_id", "?"), d.get("point", "?"), d.get("before", "?"), d.get("after", "?"))
    if action == "oth_manual_no_id":
        return "Свой остаток (ОТХ) %s: в аккаунте №%s позиция раньше не публиковалась — новый Id не выдаём, %s шт. не ушли на Авито" % (
            d.get("goods_id", "?"), d.get("account", "?"), d.get("qty", "?"))
    if action == "oth_manual_no_price":
        return "Свой остаток (ОТХ) %s: аккаунт №%s без своей цены — %s шт. не ушли на Авито" % (d.get("goods_id", "?"), d.get("account", "?"), d.get("qty", "?"))
    if action == "point_action":
        from .. import point_log
        return "Точка %s: %s%s" % ("«%s»" % d["name"] if d.get("name") else "№%s" % d.get("point", "?"), point_log.NAMES.get(d.get("kind", ""), d.get("kind") or "действие"),
                                    ", заказ №%s" % d["order"] if d.get("order") else "")
    if action == "share_labels":
        to = d.get("to") if isinstance(d.get("to"), dict) else {}
        return "Подписи долей в отчёте по заказам: «%s» и «%s»" % (to.get("owner") or "по умолчанию", to.get("partner") or "по умолчанию")
    if action == "order_rate":
        return _order_rate_text(d)
    if action == "point_rate":
        text = _order_rate_text(d).replace("Ставка", "Ставка точки №%s" % d.get("point", "?"), 1)
        return text.replace("→ — ", "→ общая ") if d.get("to") is None else text
    if action == "point_paid":
        return "Расчёт с точками: отмечено «Рассчитан» %s поз. на %s ₽" % (d.get("count", "?"), d.get("amount", "?"))
    if action == "point_cash":
        return "Точка «%s» сняла с кассы %s ₽ (дата %s)%s" % (d.get("point_name", d.get("point", "?")), d.get("amount", "?"), d.get("day", "?"),
                                                           " — " + d["comment"] if d.get("comment") else "")
    if action == "point_cash_confirm":
        return "Снятие с кассы №%s подтверждено офисом" % d.get("id", "?")
    if action == "point_cash_cancel":
        return "Снятие с кассы №%s (точка №%s, %s ₽) отменено — %s" % (d.get("id", "?"), d.get("point", "?"), d.get("amount", "?"), d.get("reason") or "без причины")
    if action == "point_cash_over":
        return "Порог «Сняли с кассы» сверх «К выплате»: %s → %s ₽" % (d.get("from", "?"), d.get("to", "?"))
    if action == "point_close":
        return "Закрыт расчёт с точками по %s: «Рассчитан» %s поз. на %s ₽" % (d.get("upto", "?"), d.get("count", "?"), d.get("amount", "?"))
    if action == "point_close_cancel":
        return "Закрытие расчёта с точками по %s отменено: %s поз. на %s ₽ снова к выплате" % (d.get("upto", "?"), d.get("count", "?"), d.get("amount", "?"))
    if action == "point_paid_cancel":
        return "Расчёт с точкой №%s отменён: %s (%s ₽ снова к выплате)" % (d.get("point", "?"), d.get("item", "?"), d.get("amount", "?"))
    if action == "point_adjust":
        return "Корректировка выплаты точке №%s: %s ₽ — %s" % (d.get("point", "?"), d.get("amount", "?"), d.get("reason") or "без причины")
    if action == "point_adjust_cancel":
        return "Корректировка выплаты отменена (%s шт.) — %s" % (len(d.get("items") or []), d.get("reason") or "без причины")
    if action == "point_item_fix":
        return "Начисление точке №%s изменено: %s (%s) → %s ₽ — %s" % (d.get("point", "?"), d.get("item", "?"), d.get("part", "?"),
                                                                     d.get("amount", "?"), d.get("reason") or "без причины")
    if action == "point_item_fix_undone":
        return "Начисление точке №%s: %s снова по расчёту" % (d.get("point", "?"), d.get("item", "?"))
    if action == "order_no_arrival":
        return "Заказ №%s: шины физически не приезжали — начисление точке за выдачу снято" % d.get("order", "?")
    if action == "order_no_arrival_undone":
        return "Заказ №%s: отметка «шины не приезжали» снята" % d.get("order", "?")
    if action == "point_paid_request_closed":
        return "Запрос точки №%s «Вычли с кассы» закрыт офисом" % d.get("point", "?")
    if action == "point_paid_request":
        return "Точка №%s: «Вычли с кассы и получили бонусы» — %s ₽, запрос офису" % (d.get("point", "?"), d.get("amount", "?"))
    if action == "order_source_point":
        return "Заказ №%s: откуда клиент — точка %s" % (d.get("order", "?"), d.get("name") or "не указана")
    if action == "point_compare_shown":
        return "Вкладка «Другие точки» в «Сводках» точек: %s" % ("показывается" if d.get("on") else "скрыта")
    if action == "stock_own_module":
        return "Модуль «Свой склад»: %s" % ("включён" if d.get("on") else "выключен")
    if action == "stock_place_added":
        return "Свой склад: добавлен склад «%s»" % d.get("name", "?")
    if action == "stock_move":
        kinds = {"in": "приход", "out": "расход", "move": "перемещение", "count": "инвентаризация"}
        return "Свой склад: %s, позиция %s, %+d шт." % (kinds.get(d.get("kind"), d.get("kind") or "движение"), d.get("goods", "?"), int(d.get("delta") or 0))
    if action == "point_income_shown":
        return "Страница «Доход» у точек: %s" % ("показывается" if d.get("on") else "скрыта")
    if action == "review_autosend":
        return "Автозапрос отзывов: %s" % ("включён" if d.get("on") else "выключен")
    if action == "review_ask_settings":
        return "Просьба об отзыве: через %s ч после «Выполнено», окно %s–%s" % (d.get("hours", "?"), d.get("start", "?"), d.get("end", "?"))
    if action == "review_account":
        return "Отзывы, аккаунт №%s: загрузка %s, ответы %s, просьба об отзыве %s" % (
            d.get("account_id", "?"), *("вкл" if d.get(k) else "выкл" for k in ("load_on", "answer_on", "ask_on")))
    if action == "review_answer":
        return "Ответ на отзыв №%s (аккаунт №%s): «%s»" % (d.get("review", "?"), d.get("account_id", "?"), d.get("text", ""))
    if action == "review_answer_delete":
        return "Удалён ответ на отзыв №%s (аккаунт №%s): «%s»" % (d.get("review", "?"), d.get("account_id", "?"), d.get("text", ""))
    if action == "review_link":
        where = "Отзыв на Яндекс Картах" if d.get("source") == "yandex" else "Отзыв"
        if d.get("how") == "confirm":
            return "%s №%s: привязка к заказу №%s подтверждена" % (where, d.get("review", "?"), d.get("order", "?"))
        if d.get("how") == "reject":
            return "%s №%s: привязка к заказу №%s снята («не тот»)" % (where, d.get("review", "?"), d.get("was", "?"))
        return "%s №%s: %s" % (where, d.get("review", "?"), ("привязан к заказу №%s" % d["order"]) if d.get("order") else "привязка к заказу снята")
    if action == "yandex_review":
        what = {"add": "добавлен", "edit": "изменён", "delete": "удалён", "answer": "отмечен ответ", "unanswer": "снята отметка ответа"}
        return "Отзыв на Яндекс Картах №%s: %s%s" % (d.get("id", "?"), what.get(d.get("what"), d.get("what") or "?"),
                                                    " (★%s)" % d["score"] if d.get("score") else "")
    if action == "review_template":
        if d.get("deleted"):
            return "Шаблон ответа на отзыв удалён: «%s»" % d.get("from", "")
        return "Шаблон ответа на отзыв: «%s» → «%s»" % (d.get("from") or "—", d.get("to", ""))
    if action == "wait_autosend":
        return "Автоотправка предложений из листа ожидания: %s" % ("включена" if d.get("on") else "выключена")
    if action == "inquiry":
        from ..inquiry import STATUSES
        return "Обращение клиента №%s: %s → %s%s" % (d.get("client", "?"), STATUSES.get(d.get("from"), d.get("from") or "—"),
                                                    STATUSES.get(d.get("to"), d.get("to") or "?"), (" (%s)" % d["why"]) if d.get("why") else "")
    if action == "inquiry_failed":
        return "Обращение не обработано: %s, попыток %s (%s)" % (INQUIRY_EVENTS.get(d.get("event"), d.get("event", "?")), d.get("tries", "?"),
                                                                 d.get("why") or "без причины")
    if action == "vk_event_copy":                                   # order_vk_copy.save: the switches of the copy in the point's VK
        from ..order_vk_copy import describe
        return describe(d)
    if action in ("alert", "notice"):
        return d.get("text", "Сбой").replace("Tires Sync: ", "", 1).replace("\n", " ")
    if action == "staff_note":                                     # critical.note: an order's alert on the person's own bell
        return "Оповещение в колокольчик (%s): %s" % (", ".join(d.get("to") or []), (d.get("text") or "")[:200])
    if action == "critical":                                       # critical.py: the bell of a critical news, the text is in «alert»/«notice»
        return "Критичное в колокольчик (%s)" % ", ".join(d.get("to") or []) if d.get("to") else "Критичное в колокольчик"
    if action in ("health_fail", "health_ok"):                       # system_status.record: a check of /health turned red / green
        return d.get("text") or ("Сбой проверки" if action == "health_fail" else "Проверка снова в порядке")
    if action == "service_pause":
        return (d.get("text") or "Служба приостановлена").replace("Tires Sync: ", "", 1).replace("\n", " ")
    words = _MORE_TEXTS.get(action)
    return words(d) if words else action


def _task_kind(kind) -> str:
    """«Задачи» (tasks.KINDS, 2026-10-31): an entry before them has no kind — it was «перезвонить»."""
    from ..tasks import KINDS
    return KINDS.get(kind or "callback", _q(kind))


def _q(value) -> str:
    """A field of a record as it is shown: «?» when it is not there."""
    return "?" if value in (None, "") else str(value)


def _ru_day(value) -> str:
    """«2026-12-27» → «27.12.2026»; «?» when it is not there."""
    day = str(value or "")
    return "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if len(day) == 10 else "?"


def _count(value) -> str:
    """How many: a number as it is, a list or a dict by its length (a record keeps the codes, the journal names how many)."""
    if isinstance(value, bool):
        return "?"
    if isinstance(value, int):
        return "%d" % value
    if isinstance(value, float):
        return "%g" % value
    return str(len(value)) if isinstance(value, (list, dict, tuple)) else "?"


def _rub(value) -> str:
    return ("%.2f" % value).rstrip("0").rstrip(".") + " ₽" if isinstance(value, (int, float)) and not isinstance(value, bool) else "—"


def _pick(names: dict, key, default: str = "?") -> str:
    """names[key], the default for a missing key or for one that is no key at all (a list in an odd record)."""
    try:
        return names.get(key, default)
    except TypeError:
        return default


def _stopped(d: dict) -> str:
    return ", прервано (база занята)" if d.get("stopped") else ""


def _base(d: dict, key: str) -> str:
    """A base of the prices of a channel in words: the name kept with the record (channels.base_label), else — an older record — the words
    of «general»/«own» or «аккаунт Авито №N» (never «general → avito:2», the review of #223)."""
    name = d.get(key + "_name")
    if name:
        return str(name)
    value = str(d.get(key) or "")
    if value in ("general", "own"):
        return {"general": "как общие", "own": "своя наценка"}[value]
    if value.startswith("avito:") and value[6:].isdigit():
        return "аккаунт Авито №%s" % value[6:]
    return _q(value or None)


def _acc(d: dict) -> str:
    return "аккаунт №%s" % _q(d.get("account_id", d.get("account")))


def _bid_pair(bid, limit) -> str:
    def rub(v):
        return "—" if v in (None, "") else ("%.2f" % float(v)).replace(".", ",") + " ₽"
    return "%s, лимит %s" % (rub(bid), rub(limit))


def _ads_bid_text(d: dict) -> str:
    """«Изменить цену просмотра» (ads_bid_set): was → wanted, and what Avito showed after it."""
    was, want, got = d.get("was") or {}, d.get("want") or {}, d.get("got")
    text = "Цена просмотра%s, %s, объявление %s: %s → %s" % (
        " возвращена" if d.get("kind") == "undo" else "", _q(d.get("account")) if d.get("account") else _acc(d),
        _q(d.get("avito_id")), ("авто" if was.get("mode") == "auto" else _bid_pair(was.get("bid"), was.get("day_limit"))),
        _bid_pair(want.get("bid"), want.get("limit")))
    if isinstance(got, dict):
        return text + ("; Авито: %s" % _bid_pair(got.get("bid"), got.get("day_limit"))) + ("" if d.get("ok") else " — не совпало")
    return text + ("; не записано: %s" % _q(d.get("answer")) if d.get("ok") is False and d.get("answer") else "")


def _ui_group(key) -> str:
    from .routes_design import UI_GROUPS
    return _pick(UI_GROUPS, key, _q(key))


def _ui_state(key) -> str:
    from .routes_design import UI_STATES
    return _pick(UI_STATES, key, _q(key))


def _role(key, name=None) -> str:
    """A role of a record: an own role by the name it had then (roles.py, «<name>» на основе «<built-in>»), else the built-in one."""
    from .common import role_names
    ROLES = role_names()
    if name:
        return "«%s» (на основе «%s»)" % (name, _pick(ROLES, key, _q(key)))
    return _pick(ROLES, key, _q(key))


def _moved(d: dict) -> str:
    return "; люди переведены на «%s»: %s" % (_q(d.get("to")), _count(d.get("moved"))) if d.get("moved") else ""


def _level(value) -> str:
    return {0: "нет", 1: "смотреть", 2: "менять"}.get(value if isinstance(value, int) else -1, "?")


def _rights_change(d: dict) -> str:
    """What a change of the rights did: «Заказы: смотреть → менять; + удалять; − видеть закупку и прибыль» (roles.py)."""
    from ..roles import LABELS as RIGHTS
    from ..users import SECTIONS
    parts = []
    name = d.get("name")
    if isinstance(name, list) and len(name) == 2:
        parts.append("название «%s» → «%s»" % (_q(name[0]), _q(name[1])))
    sections = d.get("sections")
    if isinstance(sections, dict):
        for key, pair in sections.items():
            if isinstance(pair, list) and len(pair) == 2:
                parts.append("%s: %s → %s" % (SECTIONS.get(key, key), _level(pair[0]), _level(pair[1])))
    for key, sign in (("rights_on", "+"), ("rights_off", "−")):
        for right in d.get(key) or []:
            parts.append("%s %s" % (sign, RIGHTS.get(right, right)))
    return "; ".join(parts) or "без изменений"


def _on(value, on: str, off: str) -> str:
    return on if value else off


TERM_SEASONS = {"winter": "зима", "summer": "лето", "all": "всесезонные"}
TERM_SIZES = {"small": "до R17", "large": "выше R17", "all": "все радиусы"}
STOCK_MODES = {"off": "выключено", "list": "по списку", "all": "все позиции"}


def _stock_text(what: str, d: dict) -> str:
    return "%s, %s: отправлено %s, ошибок %s, неизвестно %s, не отправлено %s" % (
        what, _acc(d), _count(d.get("sent")), _count(d.get("failed")), _count(d.get("unknown")), _count(d.get("not_sent")))


def _feed_failed(d: dict) -> str:
    lines = d.get("lines") if isinstance(d.get("lines"), list) else []
    return "Ручное обновление фидов не удалось" + (": %s" % str(lines[0])[:200] if lines else "")


def _split_text(d: dict) -> str:
    what = "заказ №%s" % d["order"] if d.get("order") else ("чат Ч-%s" % d["chat"] if d.get("chat") else "часть данных")
    return "Из клиента №%s выделен клиент №%s (%s)" % (_q(d.get("from")), _q(d.get("to")), what)



B2B_FIELDS = {"name": "название", "kind": "тип", "legal_name": "юр. название", "inn": "ИНН", "legal_address": "юр. адрес", "phone": "телефон",
              "manager": "ответственный", "manager_phone": "телефон менеджера", "level_id": "уровень", "source": "источник", "tags": "теги", "notes": "заметки",
              "started_on": "начало работы"}


def _b2b_changes(changes) -> str:
    """«название A → B; телефон — → +7…» of b2b_clients.save_info."""
    if not isinstance(changes, dict):
        return "?"
    return "; ".join("%s %s → %s" % (B2B_FIELDS.get(k, _q(k)), _q(v[0] or "—"), _q(v[1] or "—"))
                     for k, v in changes.items() if isinstance(v, list) and len(v) == 2) or "?"

PROGRAM_MODELS = (("sells", "Продаёт"), ("issues", "Выдаёт"), ("hands", "Передаёт"))
PROGRAM_TIERS = {"start": "Старт", "partner": "Партнёр", "key": "Ключевой", "flagman": "Флагман"}


def _program_models(value) -> str:
    """«Продаёт, Выдаёт» of b2b_program.set_models; none ticked — «нет»."""
    if not isinstance(value, dict):
        return "?"
    return ", ".join(name for key, name in PROGRAM_MODELS if value.get(key)) or "нет"


def _tier_word(d: dict, key: str) -> str:
    """The name of a level in a journal row: the name written with it (a level added in «Программы», 2026-12-25), else the first four."""
    code = d.get(key)
    return _q(d.get(key + "_name")) if d.get(key + "_name") else PROGRAM_TIERS.get(code, _q(code))


def _program_tiers_text(now: dict) -> str:
    tiers = " · ".join("%s %s%s+ шин %s %%" % (_q(t.get("name")), ("%s+ зак. или " % _q(t.get("orders"))) if t.get("orders") else "",
                                               _q(t.get("from")), _q(t.get("pct")))
                       for t in now.get("tiers") or [] if isinstance(t, dict))
    first = next((t.get("name") for t in now.get("tiers") or [] if isinstance(t, dict) and t.get("code") == now.get("first")), None)
    return "%s; первый месяц — %s; предохранитель %s %% от закупки" % (
        tiers or "?", _q(first) if first else PROGRAM_TIERS.get(now.get("first"), _q(now.get("first"))), _q(now.get("guard_pct")))


def _program_undo_text(d: dict) -> str:
    """«Отменена версия уровней с 01.01.2027; снова действуют: …» of b2b_program.undo_version."""
    day = str(d.get("from") or "")
    return "B2B → Программы: отменена версия уровней с %s; снова действуют: %s" % (
        "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if len(day) == 10 else "начала", _program_tiers_text(d.get("now") if isinstance(d.get("now"), dict) else {}))


def _program_settings_text(d: dict) -> str:
    """«включено; Старт 0+ 2 % · Партнёр 12+ 3 % · …; предохранитель 3 %» of b2b_program.save_settings (the new settings)."""
    now = d.get("now") if isinstance(d.get("now"), dict) else {}
    day = str(d.get("from") or "")
    if day:
        return "%s; уровни с %s.%s.%s: %s" % ("включены" if now.get("on") else "выключены", day[8:10], day[5:7], day[:4], _program_tiers_text(now))
    tiers = " · ".join("%s %s%s+ шин %s %%" % (_q(t.get("name")), ("%s+ зак. или " % _q(t.get("orders"))) if t.get("orders") else "",
                                               _q(t.get("from")), _q(t.get("pct")))
                       for t in now.get("tiers") or [] if isinstance(t, dict))
    return "%s; %s; первый месяц — %s; предохранитель %s %% от закупки; бонус передачи %s" % (
        "включены" if now.get("on") else "выключены", tiers or "?", PROGRAM_TIERS.get(now.get("first"), _q(now.get("first"))),
        _q(now.get("guard_pct")), ("%s ₽" % _q(now.get("hand_bonus"))) if now.get("hand_bonus") not in ("", None) else "не задан")


def _client_terms_text(d: dict) -> str:
    """«Условия клиента ivan: до R17 10 → 12 %, бренды +2 −1»; the role's conditions are «роли «Клиент»». Only %s and brand keys."""
    pct = lambda v: "—" if v is None else "%g" % v if isinstance(v, (int, float)) else _q(v)
    was, now = (x if isinstance(x, dict) else {} for x in (d.get("from"), d.get("to")))
    parts = ["%s %s → %s %%" % (label, pct(was.get(k)), pct(now.get(k))) for k, label in (("small", "до R17"), ("large", "с R18"))
             if was.get(k) != now.get(k)]
    if was.get("mode") != now.get("mode"):
        parts.append("бренды %s" % ("свой список" if now.get("mode") == "own" else "как у роли"))
    added, removed, pcts = (x if isinstance(x, (list, dict)) else [] for x in (d.get("brands_added"), d.get("brands_removed"), d.get("brand_pct")))
    if added or removed:
        parts.append("бренды +%d −%d" % (len(added), len(removed)))
    if pcts:
        parts.append("свой %% у брендов: %d" % len(pcts))
    who = "роли «Клиент» (общий %)" if d.get("subject") == "*" else "клиента %s" % _q(d.get("subject"))
    return "Условия %s: %s" % (who, ", ".join(parts) or "без изменений")


def _client_pct_text(d: dict) -> str:
    """«Свой % клиента ivan: GISLAVED (до R17 как у нас, от R18 как у нас) → (до R17 +2 п. к нашему, …)» (the owner 2026-10-31)."""
    changes = d.get("changes") if isinstance(d.get("changes"), dict) else {}
    parts = ["%s: %s → %s" % (_q(str(k).upper()), _q(v[0]), _q(v[1])) for k, v in sorted(changes.items())
             if isinstance(v, (list, tuple)) and len(v) == 2]
    shown = "; ".join(parts[:10]) + (" и ещё %d" % (len(parts) - 10) if len(parts) > 10 else "")
    return "Свой %% клиента %s: %s" % (_q(d.get("subject")), shown or "без изменений")


def _wh_text(value) -> str:
    return ", ".join("Склад %d" % n for n in (1, 2) if isinstance(value, (list, tuple)) and n in value) or "—"


def _client_followed_text(d: dict) -> str:
    """«Наш % изменён — % клиентов следом (клиентов 3): buyer, GISLAVED (лето) до R17: 12 % → 15 %; …»."""
    lines = [str(x) for x in d.get("lines") or [] if isinstance(x, str)]
    more = d.get("more") if isinstance(d.get("more"), int) else 0
    return "Наш %% изменён — %% клиентов следом (клиентов %s): %s%s" % (_q(d.get("clients")), "; ".join(lines[:10]) or "—",
                                                                     " и ещё %d" % (len(lines) - 10 + more) if len(lines) > 10 or more else "")


def _template_text(d: dict) -> str:
    """«Шаблон «…»: «было» → «стало»», each text cut to 300 signs (the owner's texts, never a client's)."""
    def cut(value):
        value = str(value or "")
        return "«%s»" % (value[:300] + "…" if len(value) > 300 else value) if value else "—"
    head = ("Шаблон «%s» удалён" if d.get("deleted") else "Шаблону «%s» возвращён исходный текст" if d.get("reset")
            else "Шаблон «%s» добавлен" if d.get("added") else "Шаблон «%s» изменён") % _q(d.get("name"))
    if d.get("was_name"):
        head += " (было имя «%s»)" % _q(d["was_name"])
    if d.get("audience"):
        head += ", адресат: %s" % _q(d["audience"])
    return "%s: %s → %s" % (head, cut(d.get("from")), cut(d.get("to")))


# The journal of actions (owner's word 2026-10-25, run «match2»): every action the code writes has its text. No secret, no address of a
# subscription, no text of a client, no login typed at a failed sign-in (it may be a password typed in the wrong field) is shown.
_MORE_TEXTS = {
    "login": lambda d: "Вход в панель с адреса %s" % _q(d.get("ip")),
    "login_failed": lambda d: "Неудачная попытка входа с адреса %s" % _q(d.get("ip")),
    "owner_login": lambda d: "Логин администратора для уведомлений: %s → %s" % (_q(d.get("from")), _q(d.get("to"))),
    "user_added": lambda d: "Добавлен пользователь %s (%s)" % (_q(d.get("login")), _role(d.get("role"), d.get("role_name"))),
    "user_removed": lambda d: "Удалён пользователь %s" % _q(d.get("login")),
    "user_role": lambda d: "Роль пользователя %s: %s → %s%s" % (_q(d.get("login")), _role(d.get("from"), d.get("from_name")),
                                                               _role(d.get("to"), d.get("to_name")),
                                                               "; личные галочки сброшены" if d.get("own_dropped") else ""),
    "role_created": lambda d: "Создана роль «%s» копированием %s" % (_q(d.get("name")), _role(d.get("base"), None) if not d.get("from") else "«%s»" % d.get("from")),
    "role_saved": lambda d: "Роль «%s» изменена: %s" % (_q(d.get("name") if not isinstance(d.get("name"), list) else d["name"][1]), _rights_change(d)),
    "role_funcs": lambda d: "Права роли «%s»%s: %s" % (_q(d.get("name")), " (%s)" % d["how"] if d.get("how") else "", _rights_change(d)),
    "role_removed": lambda d: "Роль «%s» удалена%s" % (_q(d.get("name")), _moved(d)),
    "role_hidden": lambda d: "Роль «%s» скрыта%s" % (_q(d.get("name")), _moved(d)),
    "role_shown": lambda d: "Роль «%s» снова показана" % _q(d.get("name")),
    "user_perms": lambda d: "Личные права пользователя %s: %s" % (_q(d.get("login")), _rights_change(d) if (d.get("sections") or d.get("rights_on") or d.get("rights_off")) else "галочки изменены, итог тот же"),
    "user_on": lambda d: "Пользователь %s включён" % _q(d.get("login")),
    "user_off": lambda d: "Пользователь %s выключен" % _q(d.get("login")),
    "defaults_handed": lambda d: "Ответственный по умолчанию %s → %s: %s" % (_q(d.get("from")), _q(d.get("to")), "; ".join(d.get("places") or [])),
    "user_deleted": lambda d: "Пользователь %s удалён из списка%s" % (_q(d.get("login")), ("; заказы, задачи и чаты переданы %s" % _q(d.get("to"))) if d.get("to") else ""),
    "user_restored": lambda d: "Пользователь %s восстановлен (выключен)" % _q(d.get("login")),
    "login_policy": lambda d: "Безопасность и входы — %s" % (login_policy.told(d) or "без изменений"),
    "session_ended": lambda d: "Завершена сессия пользователя %s" % _q(d.get("login")),
    "sessions_ended": lambda d: "Завершены все сессии пользователя %s" % _q(d.get("login")),
    "tasks_handed": lambda d: "Задачи %s переданы %s" % (_q(d.get("from")), _q(d.get("to"))),
    "shop_responsible_backup": lambda d: "Запасной ответственный за заказы клиентов: %s" % (_q(d.get("login")) if d.get("login") else "не задан"),
    "user_password": lambda d: ("Пользователь %s сменил свой пароль" if d.get("self") else "Пароль пользователя %s изменён") % _q(d.get("login")),
    "invite_created": lambda d: "Создано приглашение: %s, действует до %s" % (_role(d.get("role"), d.get("role_name")), _q(d.get("expires"))),
    "invite_revoked": lambda d: "Приглашение №%s отозвано" % _q(d.get("id")),
    "links_revoked": lambda d: "Отозваны ссылки, выданные пользователем %s: приглашений %d, сбросов входа %d" % (
        _q(d.get("login")), int(d.get("invites") or 0), int(d.get("resets") or 0)),
    "login_reset_created": lambda d: "Сброс входа выдан для %s, действует до %s" % (_q(d.get("login")), _q(d.get("expires"))),
    "login_reset_revoked": lambda d: "Сброс входа №%s для %s отозван" % (_q(d.get("id")), _q(d.get("login"))),
    "login_reset_used": lambda d: "Вход сброшен: %s → %s" % (_q(d.get("from")), _q(d.get("to"))),
    "shop_responsible": lambda d: ("Ответственный за заказы клиентов: %s" % d["login"]) if d.get("login")
    else "Ответственный за заказы клиентов не выбран: по умолчанию",
    "alerts_clear_all": lambda d: "Уведомления почищены у всех: красных закрыто %s, прочитанными отмечено %s (людей %s)" % (d.get("red", 0), d.get("seen", 0), d.get("people", 0)),
    "alerts_resolve_done": lambda d: "Закрыты красные записи задач, выполненных до автозакрытия: %d (заказы: %s)" % (
        int(d.get("closed") or 0), ", ".join("№%s" % o for o in d.get("orders") or ()) or "—"),
    "orders_fill_responsible": lambda d: "Заказам без ответственного поставлен ответственный: %d (без ответственного осталось %d)" % (
        len(d.get("set") or {}), len(d.get("left") or [])),
    "shop_order_cancel": lambda d: "Клиент %s отменил свой заказ №%s из каталога (этап был %s)" % (_q(d.get("login")), d.get("order", "?"), _q(d.get("stage") or "—")),
    "stage_renamed": lambda d: "Этап переименован: «%s» → «%s»" % (d.get("from", "?"), d.get("to", "?")),
    "stage_names_templates": lambda d: "Шаблоны сообщений называют этапы по-старому (тексты не изменены, поправьте вручную): %s" % "; ".join(
        "№%s «%s» — %s" % (t.get("id", "?"), t.get("name", ""), ", ".join("«%s»" % n for n in t.get("stages") or ())) for t in d.get("templates") or ()),
    "return_flow_migrated": lambda d: ("Схема возврата 2026-11-03: закрыто в «Вернули поставщику» %s, ждут суммы %s, на «На возврат» %s, пропущено %s%s"
                                       % (d.get("closed", 0), d.get("waiting_amount", 0), d.get("to_return_given", 0), d.get("skipped", 0),
                                          ", этап переименован" if d.get("renamed") else "")),
    "oth_item_to_return": lambda d: "На возврат: позиция заказа №%s, %s шт." % (d.get("order", "?"), d.get("qty", "?")),
    "oth_back_on_sale": lambda d: ("Шины снова в продаже: заказ №%s, %s шт. (не возвращаем)" % (d.get("order", "?"), d.get("qty", "?")) if d.get("qty")
                                   else "Шины снова в продаже: заказ №%s снова на ОТХ (не возвращаем)" % d.get("order", "?")),
    "oth_sold_early": lambda d: "Продано до согласования возврата: заказ №%s, метка «На возврат» снята с %s шт." % (
        d.get("order", "?"), sum(int(v) for v in (d.get("items") or {}).values()) or "?"),
    "oth_issued_early": lambda d: "Заказ выдан, возврат не нужен: заказ №%s, метка «На возврат» снята с %s шт." % (
        d.get("order", "?"), sum(int(v) for v in (d.get("items") or {}).values()) or "?"),
    "oth_return_cancelled": lambda d: "Запрос на возврат отменён: заказ №%s, отметка снята с %s шт." % (
        d.get("order", "?"), sum(int(v) for v in (d.get("items") or {}).values()) or "?"),
    "oth_marks_back": lambda d: "Метка «На возврат» возвращена: заказ №%s, %s шт." % (
        d.get("order", "?"), sum(int(v) for v in (d.get("items") or {}).values()) or "?"),
    "oth_return_amount": lambda d: "Возврат поставщику: заказ №%s, сумма возврата %s ₽ — закупка шин" % (d.get("order", "?"), d.get("amount", "?")),
    "b2b_pipeline": lambda d: "Создана воронка «B2B» для заказов каталога клиента",
    "pipeline_created": lambda d: "Создана воронка заказов «%s» (все системные этапы)" % (d.get("name") or "?"),
    "stage_off_board": lambda d: "Этап «%s» убран с доски: его заказы — в «Списке», в поиске и в фильтре «Этап»" % (d.get("name") or d.get("stage", "?")),
    "b2b_stock_rules": lambda d: "Остатки в каталоге клиента: показывать от %s шт., границы слов %s" % ((d.get("now") or {}).get("min_show", "?"), ", ".join(str(x) for x in (d.get("now") or {}).get("bounds", []))),
    "b2b_made_rule": lambda d: "Страна производства для панели клиента: %s%s — %s%s" % (d.get("brand", "?"), (" " + d["model"]) if d.get("model") else "", d.get("country", "?"), " (убрано)" if d.get("removed") else ""),
    "b2b_rec_pct": lambda d: "Рекомендованная цена клиенту: наша цена + %s %% (было %s %%)" % (d.get("now", "?"), d.get("was", "?")),
    "client_share_created": lambda d: "Клиент %s создал подборку «Поделиться»: %s шин, цена %s" % (_q(d.get("login")), d.get("items", "?"), "показана" if d.get("price") else "скрыта"),
    "client_pickup": lambda d: "Клиент %s выбрал пункт выдачи по умолчанию: %s" % (_q(d.get("login")), _q(d.get("name") or "—")),
    "client_own_name": lambda d: "Клиент %s сменил своё имя: %s → %s" % (_q(d.get("login")), _q(d.get("from") or "—"), _q(d.get("to") or "—")),
    "user_sheet_label": lambda d: "Подпись в таблице заказов у «%s» изменена" % _q(d.get("login")),
    "main_display_name": lambda d: ("Имя основного входа: %s" % d["name"]) if d.get("name") else "Имя основного входа убрано: показывается логин",
    "client_terms_changed": lambda d: _client_terms_text(d),
    "ui_new": lambda d: "Новый вид, %s: %s → %s" % (_ui_group(d.get("group")), _ui_state(d.get("from")), _ui_state(d.get("to"))),
    "as_point_start": lambda d: "Начал работать как точка «%s»" % _q(d.get("name") or d.get("point")),
    "as_point_stop": lambda d: "Закончил работать как точка %s%s" % (
        "«%s»" % d["name"] if d.get("name") else "№%s" % _q(d.get("point")),
        AS_STOP_WHY.get(d.get("why"), "")),
    "as_client_start": lambda d: "Начал работать как клиент «%s»" % _q(d.get("name") or d.get("login")),
    "as_client_stop": lambda d: "Закончил работать как клиент «%s»%s" % (_q(d.get("name") or d.get("login")), AS_STOP_WHY.get(d.get("why"), "")),
    "as_driver_start": lambda d: "Начал работать как водитель «%s»" % _q(d.get("name") or d.get("login")),
    "as_driver_stop": lambda d: "Закончил работать как водитель «%s»%s" % (_q(d.get("name") or d.get("login")), AS_STOP_WHY.get(d.get("why"), "")),
    "message_template_changed": lambda d: _template_text(d),             # «Шаблоны сообщений» (message_texts, 2026-11-02)
    "message_template_switched": lambda d: "Сообщение «%s»: %s" % (_q(d.get("name")), "отправка включена" if d.get("on") else "выключено (никому не отправляется)"),
    "client_pct_changed": lambda d: _client_pct_text(d),
    "client_pct_followed": lambda d: _client_followed_text(d),
    # «Бренды и наценки» with dates (brand_history.py, the owner 2026-12-04)
    "brand_pct_planned": lambda d: "Наценки брендов запланированы с %s: %s" % (_q(d.get("valid_from")), ", ".join(
        "%s %s → %s %%" % (_q(f[0]), {"pct_small": "до R17", "pct_large": "от R18"}.get(f[1], _q(f[1])), _q(f[2]))
        for f in (d.get("fields") or [])[:20]) or "?"),
    "brand_pct_plan_cancelled": lambda d: "Отменён план наценки: %s, %s → %s %% с %s" % (
        _q(d.get("pkey")), {"pct_small": "до R17", "pct_large": "от R18"}.get(d.get("field"), _q(d.get("field"))), _q(d.get("value")),
        _q(d.get("valid_from"))),
    "brand_pct_plan_applied": lambda d: "Применены запланированные наценки брендов (%d): версия настроек %s → %s" % (
        len(d.get("rows") or []), _q(d.get("from")), _q(d.get("to"))),
    "client_warehouses_changed": lambda d: "Склады клиента %s: %s → %s" % (_q(d.get("subject")), _wh_text(d.get("was")), _wh_text(d.get("now"))),
    "b2b_client_created": lambda d: "Создан B2B-клиент %s (%s)" % (_q(d.get("login")), _q(d.get("name"))),
    "b2b_client_saved": lambda d: "Карточка клиента %s: %s" % (_q(d.get("login")), _b2b_changes(d.get("changes"))),
    "b2b_address_added": lambda d: "Клиент %s: добавлен адрес «%s»" % (_q(d.get("login")), _q(d.get("address"))),
    "b2b_address_changed": lambda d: "Клиент %s: адрес «%s» → «%s»" % (_q(d.get("login")), _q(d.get("from")), _q(d.get("to"))),
    "b2b_address_removed": lambda d: "Клиент %s: удалён адрес «%s»" % (_q(d.get("login")), _q(d.get("address"))),
    "b2b_address_default": lambda d: "Клиент %s: адрес по умолчанию «%s»" % (_q(d.get("login")), _q(d.get("address"))),
    "b2b_address_confirmed": lambda d: "Клиент %s: адрес «%s» %s" % (_q(d.get("login")), _q(d.get("address")),
                                                                    "подтверждён" if d.get("on") else "— подтверждение снято"),
    "b2b_cash_received": lambda d: "Клиент %s: получены наличные за выдачу %s ₽ (%s)" % (_q(d.get("login")), _q(d.get("amount")), _q(d.get("day"))),
    "b2b_cash_undone": lambda d: "Клиент %s: отменено «Получено» %s ₽ (%s)" % (_q(d.get("login")), _q(d.get("amount")), _q(d.get("day"))),
    "panel_news_sent": lambda d: "Новость для панелей %s отправлена: %s (%s чел.), %s — %s" % (_q(d.get("title")), d.get("whom") or "—", d.get("people", 0),
                                                                                              _ru_day(d.get("from")), _ru_day(d.get("to"))),
    "panel_news_saved": lambda d: "Новость для панелей %s изменена: %s%s" % (_q(d.get("title")), ", ".join(d.get("changed") or []) or "без правок",
                                                                            "; показана снова всем" if d.get("again") else ""),
    "panel_news_stopped": lambda d: "Новость для панелей %s снята" % _q(d.get("title")),
    "panel_news_resumed": lambda d: "Новость для панелей %s снова показывается" % _q(d.get("title")),
    "panel_news_extended": lambda d: "Новость для панелей %s продлена: по %s (было по %s)" % (_q(d.get("title")), _ru_day(d.get("to")), _ru_day(d.get("was"))),
    "panel_news_deleted": lambda d: "Новость для панелей %s удалена" % _q(d.get("title")),
    "b2b_company_created": lambda d: "Компания %s создана" % _q(d.get("name")),
    "b2b_company_saved": lambda d: "Компания %s изменена: %s" % (_q(d.get("name")), "; ".join("%s: %s → %s" % (k, _q(v[0]) if v[0] else "—", _q(v[1]) if v[1] else "—")
                                                                               for k, v in (d.get("changes") or {}).items())),
    "b2b_company_removed": lambda d: "Компания %s удалена (пустая)" % _q(d.get("name")),
    "b2b_point_joined": lambda d: "Клиент %s стал точкой компании %s%s" % (_q(d.get("login")), _q(d.get("name")), " (был в %s)" % _q(d.get("from")) if d.get("from") else ""),
    "b2b_point_left": lambda d: "Точка %s убрана из компании %s%s" % (_q(d.get("login")), _q(d.get("name")), " (перенесена в %s)" % _q(d.get("to")) if d.get("to") else ""),
    "b2b_member_added": lambda d: "Компания %s: добавлен пользователь %s (%s, %s)%s" % (_q(d.get("name")), _q(d.get("member_name")), _q(d.get("member")),
                                                                                     d.get("kind") or "", ", точка %s" % _q(d.get("login")) if d.get("login") else ""),
    "b2b_member_saved": lambda d: "Компания %s: пользователь %s изменён: %s" % (_q(d.get("name")), _q(d.get("member")), "; ".join(
        "%s: %s → %s" % (k, _q(v[0]) if v[0] else "—", _q(v[1]) if v[1] else "—") for k, v in (d.get("changes") or {}).items())),
    "b2b_member_off": lambda d: "Компания %s: пользователь %s отключён" % (_q(d.get("name")), _q(d.get("member"))),
    "b2b_member_on": lambda d: "Компания %s: пользователю %s возвращён вход" % (_q(d.get("name")), _q(d.get("member"))),
    "b2b_member_password": lambda d: "Компания %s: пользователю %s выдан новый пароль" % (_q(d.get("name")), _q(d.get("member"))),
    "b2b_member_removed": lambda d: "Компания %s: пользователь %s удалён (30 дней можно восстановить)" % (_q(d.get("name")), _q(d.get("member"))),
    "b2b_look_changed": lambda d: "Клиент %s: стиль кабинета «%s» → «%s»" % (_q(d.get("login")), d.get("was", ""), d.get("now", "")),
    "b2b_nav_moved": lambda d: "Клиент %s: раздел %s %s в меню кабинета" % (_q(d.get("login")), _q(d.get("label") or d.get("href")), "выше" if d.get("up") else "ниже"),
    "b2b_look_reset": lambda d: "Клиент %s: вид кабинета — как было (стиль и порядок разделов по умолчанию)" % _q(d.get("login")),
    "b2b_orders_switch": lambda d: "Клиент %s: «Заказывает у нас» %s" % (_q(d.get("login")), "включено" if d.get("on") else "выключено — вместо корзины «Свяжитесь с менеджером»"),
    "b2b_company_restored": lambda d: "Компания %s возвращена" % _q(d.get("name")),
    "b2b_invite_applied": lambda d: "Клиент %s принял приглашение: %s" % (_q(d.get("login")), d.get("words") or "без компании и направлений"),
    "b2b_invite_unfinished": lambda d: "Клиент %s принял приглашение, но не всё встало: %s" % (_q(d.get("login")), "; ".join(d.get("problems") or [])),
    "b2b_point_made": lambda d: "Клиент %s: создана точка «Пункт B2B-партнёра» №%s" % (_q(d.get("login")), _q(d.get("point"))),
    "b2b_status": lambda d: "Клиент %s: статус %s → %s" % (_q(d.get("login")), _q(d.get("from")), _q(d.get("to"))),
    "b2b_contact_added": lambda d: "Клиент %s: добавлен контакт %s" % (_q(d.get("login")), _q(d.get("contact"))),
    "b2b_contact_changed": lambda d: "Клиент %s: контакт %s → %s" % (_q(d.get("login")), _q(d.get("from")), _q(d.get("to"))),
    "b2b_contact_removed": lambda d: "Клиент %s: удалён контакт %s" % (_q(d.get("login")), _q(d.get("contact"))),
    "b2b_level_added": lambda d: "B2B: добавлен уровень клиентов «%s»" % _q(d.get("name")),
    "b2b_support_phone": lambda d: "B2B: телефон для вопросов в панели клиента: %s → %s" % (
        d.get("was") or "не задан", d.get("now") or "не задан"),
    "b2b_level_removed": lambda d: "B2B: убран уровень клиентов «%s»" % _q(d.get("name")),
    "b2b_request_new": lambda d: "Клиент %s: заявка на адрес «%s»" % (_q(d.get("login")), _q(d.get("address"))),
    "b2b_request_accepted": lambda d: "Клиент %s: заявка на адрес принята, «%s»" % (_q(d.get("login")), _q(d.get("address"))),
    "b2b_request_rejected": lambda d: "Клиент %s: заявка на адрес «%s» отклонена: %s" % (_q(d.get("login")), _q(d.get("address")), _q(d.get("reason"))),
    "b2b_lead_new": lambda d: "Заявка с сайта «Стать партнёром» №%s: %s" % (d.get("lead", "—"), ", ".join(str(x) for x in (d.get("formats") if isinstance(d.get("formats"), list) else [])) or "—"),
    "b2b_lead_in_work": lambda d: "Заявка «Стать партнёром» №%s: взята в работу" % d.get("lead", "—"),
    "b2b_lead_rejected": lambda d: "Заявка «Стать партнёром» №%s отклонена: %s" % (d.get("lead", "—"), _q(d.get("reason"))),
    "b2b_lead_client": lambda d: "Заявка «Стать партнёром» №%s: создан клиент %s" % (d.get("lead", "—"), _q(d.get("login"))),
    "site_lead": lambda d: "Заявка с сайта «Стать партнёром» №%s: уведомлены %s" % (d.get("lead", "—"), ", ".join(str(x) for x in (d.get("to") if isinstance(d.get("to"), list) else [])) or "—"),
    "b2b_program_settings": lambda d: "B2B → Программы: %s" % _program_settings_text(d),
    "b2b_kpi_version": lambda d: "Программа KPI «%s»: %s с %s" % (_q(d.get("name")), "создана" if d.get("was") is None else "новая версия",
                                                                    _q(d.get("since"))),
    "b2b_kpi_version_undo": lambda d: "Программа KPI «%s»: отменена версия с %s" % (_q(d.get("name")), _q(d.get("since"))),
    "b2b_kpi_award": lambda d: "Клиент %s: программа KPI «%s» за %s — начислено: %s" % (
        _q(d.get("login")), _q(d.get("name")), _q(d.get("period")), _q(d.get("words"))),
    "b2b_kpi_refuse": lambda d: "Клиент %s: программа KPI «%s» за %s — отказано, причина: %s" % (
        _q(d.get("login")), _q(d.get("name")), _q(d.get("period")), _q(d.get("reason"))),
    "b2b_kpi_award_undo": lambda d: "Клиент %s: программа KPI за %s — отменено %s, причина: %s" % (
        _q(d.get("login")), _q(d.get("period")), "начисление" if d.get("status") == "accrued" else "решение об отказе", _q(d.get("reason"))),
    "b2b_kpi_writeoff": lambda d: "Клиент %s: списан бонус %s ₽%s (%s)" % (
        _q(d.get("login")), _q(d.get("amount")), (" за заказ №%s" % d.get("order")) if d.get("order") else "", _q(d.get("comment"))),
    "b2b_kpi_writeoff_undo": lambda d: "Клиент %s: отменено списание бонуса %s ₽, причина: %s" % (
        _q(d.get("login")), _q(d.get("amount")), _q(d.get("reason"))),
    "b2b_program_settings_undo": _program_undo_text,
    "b2b_program_models": lambda d: "Клиент %s: форматы %s → %s" % (_q(d.get("login")), _program_models(d.get("was")), _program_models(d.get("now"))),
    "b2b_program_tier": lambda d: "Клиент %s: уровень за %s %s → %s вручную, причина: %s" % (
        _q(d.get("login")), _q(d.get("month")), _tier_word(d, "was"), _tier_word(d, "now"),
        _q(d.get("reason"))),
    "b2b_program_pin": lambda d: ("Клиент %s: уровень «%s» закреплён с %s, причина: %s" % (
        _q(d.get("login")), _tier_word(d, "now"), _q(d.get("month")), _q(d.get("reason"))) if d.get("now") else
        "Клиент %s: закрепление уровня «%s» снято (%s)" % (_q(d.get("login")), _tier_word(d, "was"), _q(d.get("month")))),
    "b2b_money": lambda d: "Клиент %s: %s %s ₽%s%s" % (
        _q(d.get("login")), {"deposit": "зачислен аванс", "withdraw": "списано с баланса", "balance_pay": "оплата с баланса", "bonus_pay": "оплата бонусом KPI",
                             "pay": "оплата заказа", "refund": "переплата возвращена на баланс"}.get(d.get("kind"), _q(d.get("kind"))), _q(d.get("amount")),
        (" за заказ №%s" % _q(d.get("order"))) if d.get("order") else "", (" (%s)" % _q(d.get("comment"))) if d.get("comment") else ""),
    "b2b_money_undo": lambda d: "Клиент %s: отменена запись «%s» на %s ₽%s, причина: %s" % (
        _q(d.get("login")), {"deposit": "аванс", "withdraw": "списание с баланса", "balance_pay": "оплата с баланса", "bonus_pay": "оплата бонусом KPI",
                             "pay": "оплата заказа", "refund": "возврат переплаты"}.get(d.get("kind"), _q(d.get("kind"))), _q(d.get("amount")),
        (" (заказ №%s)" % _q(d.get("order"))) if d.get("order") else "", _q(d.get("reason"))),
    "client_brand_flag": lambda d: "Клиент %s: бренды — %s" % (_q(d.get("login")), "; ".join(
        "%s: %s → %s" % (_q(k), _q((v or ["", ""])[0]), _q((v or ["", ""])[-1])) for k, v in (d.get("changes") or {}).items())),
    "b2b_credit_limit": lambda d: "Клиент %s: лимит долга %s → %s" % (
        _q(d.get("login")), "по уровню" if d.get("was") is None else "%s ₽" % _q(d.get("was")),
        "по уровню" if d.get("now") is None else "%s ₽" % _q(d.get("now"))),
    "b2b_credit_limits_undo": lambda d: "B2B → Лимит долга: отменены лимиты с %s (%s); снова действуют: %s" % (
        _q(d.get("from")) or "начала", _limit_sums(d, "was"), _limit_sums(d, "now")),
    "b2b_credit_settings": lambda d: ("; лимиты действуют с %s" % _q(d.get("from")) if d.get("from") else "").join(["B2B → Лимит долга: %s; %s; считать с %s" % (
        "включён" if (d.get("now") or {}).get("on") else "выключен",
        ", ".join("%s %s ₽" % (_q((d.get("names") or {}).get(k)) if (d.get("names") or {}).get(k) else PROGRAM_TIERS.get(k, _q(k)), _q(v))
                  for k, v in ((d.get("now") or {}).get("limits") or {}).items()),
        _q((d.get("now") or {}).get("since"))), ""]),
    "b2b_referral_new": lambda d: "Партнёр %s передал клиента %s (передача №%s)" % (_q(d.get("login")), _q(d.get("name")) or "без имени", _q(d.get("referral"))),
    "b2b_referral_closed": lambda d: "Передача №%s партнёра %s: %s" % (
        _q(d.get("referral")), _q(d.get("login")), ("заказ №%s" % _q(d.get("order"))) if d.get("status") == "order" else "нечего предложить"),
    "b2b_referral_level": lambda d: "Партнёр %s: уровень передачи за %s %s → %s, причина: %s" % (
        _q(d.get("login")), _q(d.get("month")), PROGRAM_TIERS.get(d.get("was"), "по шинам"), PROGRAM_TIERS.get(d.get("now"), "по шинам"),
        _q(d.get("reason"))),
    "b2b_referral_paid": lambda d: "Партнёр %s: выплачен бонус передачи %s ₽ за %s" % (_q(d.get("login")), _q(d.get("amount")), _q(d.get("month"))),
    "b2b_referral_paid_undo": lambda d: "Партнёр %s: отменена выплата бонуса %s ₽ за %s, причина: %s" % (
        _q(d.get("login")), _q(d.get("amount")), _q(d.get("month")), _q(d.get("reason"))),
    "b2b_referral_settings": lambda d: "B2B → Передачи: бонус за шину %s" % " · ".join(
        "%s от %s шин — %s ₽" % (_q(t.get("name")), _q(t.get("from")), _q(t.get("rub")))
        for t in ((d.get("now") or {}).get("tiers") or []) if isinstance(t, dict)),
    "shop_tochki_stale": lambda d: "Каталог клиента: «Склад 2» скрыт, снимок 4 Точек старше 6 часов (загружен %s)" % _q(d.get("fetched_at")),
    "supplier_created": lambda d: "Добавлен поставщик «%s»" % _q(d.get("name")),
    "supplier_switched": lambda d: "Поставщик «%s» %s" % (_q(d.get("name")), "включён" if d.get("on") else "выключен: его позиции нигде не используются"),
    "account_chats_send": lambda d: "Отправка сообщений из панели, %s: %s" % (_acc(d), _on(d.get("enabled"), "включена", "выключена")),
    "account_modes": lambda d: "Режимы, %s: чаты %s, фид %s" % (_acc(d), _on(d.get("chats"), "вкл.", "выкл."), _on(d.get("feed"), "вкл.", "выкл.")),
    "description_template_set": lambda d: "Шаблон описания, %s: %s" % (
        _acc(d), "по умолчанию" if d.get("default") else "свой (%s знаков)" % _count(d.get("length"))),
    "connection_config": lambda d: "Изменены настройки подключения «%s»" % _q(d.get("kind")),
    "market_token": lambda d: "Выпущен новый токен парсера цен (прежний больше не действует)",
    "market_switch": lambda d: "Приём снимков цен конкурентов " + ("остановлен" if d.get("stopped") else "включён"),
    "notify_channel": lambda d: "Канал уведомлений «%s»: %s, получателей %s%s" % ({"telegram": "Telegram-бот", "vk": "ВКонтакте", "max": "Max", "whatsapp": "WhatsApp"}.get(d.get("channel"), d.get("channel", "—")), "включён" if d.get("on") else "выключен", d.get("recipients", 0), ", новый ключ" if d.get("token") else ""),
    "telegram_news": lambda d: "Telegram «%s»: %s" % ({"handover": "Точка передала клиента", "b2b_order": "Новый B2B-заказ", "km": "Списание КМ"}.get(d.get("kind"), d.get("kind", "—")), "включено" if d.get("on") else "выключено"),
    # the site of the shop (site_api, 2026-12-07)
    "site_key": lambda d: "Выпущен новый ключ API сайта (прежний больше не действует)",
    "site_key_revoke": lambda d: "Ключ API сайта отозван",
    "site_settings": lambda d: "Настройки сайта: минимальный остаток %s шт., приём заявок %s%s%s%s" % (
        d.get("min_stock", "—"), "вкл." if d.get("callbacks") else "выкл.",
        "" if "limit_hour" not in d else ", заявок с сайта не больше %s за час и %s за сутки" % (d["limit_hour"], d.get("limit_day", "—")), (", ответственный " + str(d.get("to"))) if d.get("to") else "",
        "" if "hook" not in d else ", вебхук " + ("задан" if d.get("hook") else "не задан")),
    "site_filters": lambda d: "Что выгружать на сайт: %s%s" % (
        "; ".join(d.get("changes") or []) or "без изменений",
        "" if d.get("then") is None else " (было на сайте %s, станет %s)" % (d.get("now", "—"), d.get("then"))),
    "product_category": lambda d: _category_words(d),
    "channel_export": lambda d: "Каналы продаж · %s · %s: %s%s" % (
        "Сайт" if d.get("channel") == "site" else "аккаунт %s" % str(d.get("channel", "")).replace("avito:", ""), d.get("block", "?"),
        ("не выгружать " + ", ".join(d.get("off") or [])) if d.get("off") else "", (" вернуть " + ", ".join(d.get("on") or [])) if d.get("on") else ""),
    "channel_markup": lambda d: "Каналы продаж · %s · %s %s %s: %s → %s п. п.%s" % (
        "Сайт" if d.get("channel") == "site" else "аккаунт %s" % str(d.get("channel", "")).replace("avito:", ""),
        d.get("brand", "?"), d.get("season", ""), d.get("size", ""), d.get("was", 0), d.get("delta", 0),
        (" с %s" % d.get("from")) if d.get("planned") else ""),
    "channel_markup_cancel": lambda d: "Каналы продаж · отменён план %s %s %s с %s" % (d.get("brand", "?"), d.get("season", ""), d.get("size", ""), d.get("from", "")),
    "site_price_mode": lambda d: "Цена на сайте: %s → %s" % (_base(d, "was"), _base(d, "mode")),
    "b2b_price_base": lambda d: "Основа цены панели клиента: %s → %s" % (_base(d, "was"), _base(d, "mode")),
    "channel_brand": lambda d: ("Каналы продаж · %s · свой бренд %s: %s" % (d.get("channel", "?"), d.get("brand", "?"),
                                "добавлен без наценки (не выгружается)" if d["pending"] else "больше не ждёт наценку")) if "pending" in d else "Каналы продаж · %s · свой бренд %s %s: %s → %s" % (
        d.get("channel", "?"), d.get("brand", "?"), d.get("season", ""),
        ("%s / %s %%" % tuple((d.get("was") or [0, 0])[:2])) if d.get("was") else "нет", ("%s / %s %%" % tuple((d.get("now") or [0, 0])[:2])) if d.get("now") else "нет"),
    "sales_channel": lambda d: "Каналы продаж · %s · %s" % (d.get("channel", "?"), {
        "add": "добавлен «%s»" % d.get("name", ""), "rename": "название «%s» → «%s»" % (d.get("was", ""), d.get("name", "")),
        "on": "включён", "off": "выключен", "delete": "удалён «%s»" % d.get("name", "")}.get(d.get("action"), d.get("action", "?"))),
    "site_webhook_secret": lambda d: "Выпущен новый секрет вебхука сайта (прежний больше не действует)",
    "site_order": lambda d: "Заказ с сайта №%s (на сайте %s): %s ₽" % (d.get("order", "—"), d.get("site_order_id", "—"), d.get("total", "—")),
    "site_order_test": lambda d: "Тестовый заказ с сайта %s: %s ₽ (в панель не попадает)" % (d.get("site_order_id", "—"), d.get("total", "—")),
    "site_order_cancel": lambda d: "Клиент отменил заказ №%s на сайте%s" % (d.get("order", "—"), (": " + str(d.get("reason"))) if d.get("reason") else ""),
    "site_order_patch": lambda d: "Клиент изменил заказ №%s на сайте: %s" % (d.get("order", "—"), ", ".join(
        {"client_name": "имя", "client_phone": "телефон", "point_id": "точка", "comment": "комментарий"}.get(x, str(x))
        for x in (d.get("changed") if isinstance(d.get("changed"), list) else [])) or "пожелания"),
    "site_client": lambda d: "Сайт передал клиента №%s в CRM%s" % (d.get("client", "—"), " (новый)" if d.get("created") else ""),
    "site_offer_unavailable": lambda d: "Позиции пропали с сайта (%s): сайт и менеджер оповещены по заказам %s" % (
        ", ".join(str(x) for x in (d.get("ids") or []))[:200] or "—", ", ".join("№%s" % x for x in (d.get("orders") or [])) or "—"),
    "site_hook_failed": lambda d: "Вебхук сайта «%s» не дошёл за сутки повторов (%s)" % (d.get("type", "—"), d.get("error", "—")),
    "bot_callback": lambda d: "Бот: «Позвоните мне», задачи %s" % (", ".join(str(x) for x in (d.get("to") if isinstance(d.get("to"), list) else [])) or "—"),
    "bot_order": lambda d: "Бот: заказ №%s, %s шт" % (d.get("order", "—"), d.get("qty", "—")),
    "bot_lost": lambda d: "Бот: %s сообщ. покупателей остались без ответа (панель перезапускалась) — переданы ответственному%s" % (
        d.get("count", "—"), (", диалоги №" + ", №".join(str(x) for x in d.get("dialogs"))) if isinstance(d.get("dialogs"), list) and d.get("dialogs") else ""),
    "bot_redelivered": lambda d: "Бот: ответ на %s сообщ. покупателей отправлен с задержкой (после сбоя или перезапуска панели)" % d.get("count", "—"),
    "bot_reply": lambda d: "Ответ покупателю в «Чаты → Бот» (диалог №%s)" % d.get("dialog", "—"),
    "tg_route": lambda d: "Связь с Telegram: %s" % (", ".join(p for p in ("через ретранслятор" if d.get("relay") else "", "через прокси" if d.get("proxy") else "") if p) or "напрямую"),
    "bot_setup": lambda d: "Бот: ответы и заказ — изменены настройки",
    "bot_cars": lambda d: "Машины и размеры (%s): %s" % ("импорт" if d.get("how") == "import" else "таблица", ", ".join(
        "%s %d" % (w, len(d[k])) for k, w in (("added", "добавлено"), ("changed", "изменено"), ("removed", "удалено"), ("returned", "возвращено"))
        if isinstance(d.get(k), list) and d.get(k)) or "без изменений"),
    "bot_ask_sent": lambda d: "Бот: сообщения переданы ответственному в Telegram — вопросы, фото, заказы, заявки (%s)" % _q(d.get("questions")),
    "bot_cancel_ask": lambda d: "Бот: покупатель просит отменить заказ №%s — передано ответственному" % d.get("order", ""),
    "bot_consent": lambda d: "Бот: покупатель дал согласие на обработку данных (диалог №%s, версия текста %s)" % (d.get("dialog", ""), d.get("version", "")),
    "bot_forget": lambda d: "Бот: покупатель просит удалить его данные (диалог №%s) — задача ответственному" % d.get("dialog", ""),
    "bot_partner_lead": lambda d: "Бот: заявка партнёра → «B2B → Заявки» (№%s)" % d.get("lead", ""),
    "bot_settings": lambda d: "Настройки бота: %s" % ("свои настройки канала «Бот»" if d.get("mode") == "own" else "как сайт"),
    "site_callback": lambda d: "Заявка с сайта «Перезвоните мне» №%s: задачи %s" % (d.get("callback", "—"), ", ".join(str(x) for x in (d.get("to") if isinstance(d.get("to"), list) else [])) or "—"),
    "site_callback_status": lambda d: "Заявка с сайта №%s: %s" % (d.get("callback", "—"), {"called": "перезвонили", "no_answer": "не дозвонились",
                                                                                        "closed": "закрыта"}.get(d.get("status"), d.get("status") or "—")),
    "secret_cleared": lambda d: "Удалён секрет: %s" % _q(d.get("name")),
    "secrets_cleared": lambda d: "Удалены секреты подключения «%s»" % _q(d.get("kind")),
    "daily_summary": lambda d: "Ежедневная сводка %s" % _on(d.get("on"), "включена", "выключена"),
    "term_updated": lambda d: "Изменены условия поставщика: %s · %s · %s, с %s" % (
        _q(d.get("brand_key")), _pick(TERM_SEASONS, d.get("season")), _pick(TERM_SIZES, d.get("size_class")), _q(d.get("valid_from"))),
    "old_model_name": lambda d: "Старое название модели %s %s: «%s» → «%s»" % (
        _q(d.get("avito_brand")), _q(d.get("avito_model")), d.get("before") or "—", d.get("after") or "—"),
    "id_scheme": lambda d: "Схема Id, %s: %s" % (_acc(d), _pick({"alias": "псевдонимы", "code": "коды позиций"}, d.get("scheme"))),
    "mirror_adopt": lambda d: "%s: перенесены прежние Id (%s) и фото (%s)" % (_acc(d).capitalize(), _count(d.get("ids")), _count(d.get("images"))),
    "ids_bound": lambda d: "%s: позиции привязаны к Id из кабинета (%s)" % (_acc(d).capitalize(), _count(d.get("ids"))),
    "ids_rebound": lambda d: "%s: Id перепривязаны (%s, из них общих %s)" % (_acc(d).capitalize(), _count(d.get("count")), _count(d.get("shared") or [])),
    "mirror_reissue": lambda d: "%s: новые Id для удалённых объявлений (%s)" % (_acc(d).capitalize(), _count(d.get("ids"))),
    "mirror_reissue_own": lambda d: "%s: позиции переизданы под новыми Id (%s)" % (_acc(d).capitalize(), _count(d.get("ids"))),
    "mirror_unreissue_own": lambda d: "%s: переиздание отменено, прежние Id (%s)" % (_acc(d).capitalize(), _count(d.get("codes"))),
    "avito_stock_config": lambda d: "Остатки на Авито, %s: %s, позиций в списке %s, предел %s%s%s" % (
        _acc(d), _pick(STOCK_MODES, d.get("mode")), _count(d.get("codes")), d.get("cap") if d.get("cap") not in (None, "") else "нет",
        ", ступени %s" % ", ".join("больше %s → %s" % tuple(s) if isinstance(s, list) and len(s) == 2 else str(s) for s in d["steps"])
        if isinstance(d.get("steps"), list) and d.get("steps") else "",
        ", исключено %s" % _count(d.get("exclude")) if d.get("exclude") else ""),
    "avito_stock_check": lambda d: "Проверка остатков на Авито, %s: объявлений %s, расходится %s" % (_acc(d), _count(d.get("rows")), _count(d.get("differ"))),
    "avito_stock_job": lambda d: "Остатки на Авито, %s: %s%s" % (
        _acc(d), _pick({"check": "запущена проверка", "push": "запущена отправка выбранных", "push_all": "запущена отправка"}, d.get("kind")),
        " (объявлений %s)" % _count(d.get("ads")) if d.get("ads") else ""),
    "avito_stock_push": lambda d: _stock_text("Остатки отправлены на Авито", d),
    "avito_stock_restore": lambda d: _stock_text("Остатки на Авито возвращены", d),
    "avito_price_config": lambda d: "Цены сразу через API, %s: %s" % (_acc(d), _pick({"off": "выключено", "dry": "проверка", "on": "включено"}, d.get("mode"))),
    "avito_price_queued": lambda d: "Цены на Авито, %s: в очереди %s%s" % (_acc(d), _count(d.get("count")), " (проверка, не отправляются)" if d.get("mode") == "dry" else ""),
    "avito_price_push": lambda d: "Цены отправлены на Авито, %s: отправлено %s, ошибок %s, не отправлено %s, пропущено %s" % (
        _acc(d), _count(d.get("sent")), _count(d.get("failed")), _count(d.get("not_sent")), _count(d.get("skipped"))),
    "ads_bid_set": _ads_bid_text,
    "ads_bid_threshold": lambda d: "Порог дневного лимита цены просмотра для «Подтверждаю»: %s → %s ₽" % (_q(d.get("was")), _q(d.get("now"))),
    "feed_now_started": lambda d: "Запущен сбор фида по кнопке «Собрать фид сейчас»",
    "feed_now_refused": lambda d: "Сбор фида по кнопке не запущен: %s" % _q(d.get("why")),
    "avito_upload_started": lambda d: "Запущена загрузка на Авито, %s" % _acc(d),
    "avito_upload_refused": lambda d: "Загрузка на Авито не запущена, %s: %s" % (_acc(d), _q(d.get("text"))),
    "avito_webhook_subscribe": lambda d: "Подписка на уведомления Авито включена, %s (заменено прежних: %s)" % (_acc(d), _count(d.get("replaced") or 0)),
    "avito_webhook_unsubscribe": lambda d: "Подписка на уведомления Авито снята, %s (снято: %s)" % (_acc(d), _count(d.get("removed") or 0)),
    "feed_updated_manually": lambda d: "Фиды обновлены вручную",
    "feed_update_failed": _feed_failed,
    "vk_answer_failed": lambda d: "ВКонтакте: ответ клиенту не отправлен%s: %s" % (
        " (точка «%s»)" % d["point"] if d.get("point") else "", _q(d.get("reason"))),
    "vk_catchup": lambda d: "ВКонтакте: сообщение подобрано без уведомления%s, сообщение №%s" % (
        " (точка «%s»)" % d["point"] if d.get("point") else "", _q(d.get("message_id"))),
    "call_listened": lambda d: "Прослушана запись звонка №%s" % _q(d.get("call")),
    "callback": lambda d: "Задача №%s «%s»: %s, до %s, исполнитель %s" % (
        _q(d.get("task")), _task_kind(d.get("kind")), "заказ №%s" % d["order"] if d.get("order") else ("клиент №%s" % d["client"] if d.get("client")
        else ("чат Ч-%s" % d["chat"] if d.get("chat") else "без заказа")), _q(d.get("due")), _q(d.get("to"))),
    "callback_done": lambda d: "Задача №%s выполнена%s" % (_q(d.get("task")), (": " + str(d["result"])) if d.get("result") else ""),
    "sheet_resync": lambda d: "Google-таблица сверена с панелью: строк %s в %s заказ(ах), исправлено %s, создано заново %s" % (
        _q(d.get("rows")), _q(d.get("orders")), _q(d.get("fixed")), _q(d.get("created"))),
    "sheet_repair_blank": lambda d: "Google-таблица: строки, стёртые вручную, записаны заново — %s стр. в %s заказ(ах)%s" % (_q(d.get("rows")), _q(d.get("orders")),
        ", из них создано в конце листа (метки не было): %s" % d["remade"] if d.get("remade") else ""),
    "sheet_keep_from": lambda d: "Google-таблица: вести заказы, оформленные с %s (было %s)" % (_q(d.get("to") or "всех"), _q(d.get("from") or "всех")),
    "tiktak_add": lambda d: "Тик-Так: создано автодействие «%s»%s (выключено)" % (_q(d.get("name")), " — копия №%s" % d["copy_of"] if d.get("copy_of") else ""),
    "tiktak_update": lambda d: "Тик-Так: изменено автодействие «%s»" % _q(d.get("name")),
    "tiktak_switch": lambda d: "Тик-Так: автодействие «%s» %s" % (_q(d.get("name")), "включено" if d.get("on") else "выключено"),
    "tiktak_mail_hours": lambda d: "Тик-Так: часы писем поставщику %s (было %s)" % (_q(d.get("now")), _q(d.get("was"))),
    "tiktak_delete": lambda d: "Тик-Так: удалено автодействие «%s»" % _q(d.get("name")),
    "unsent_by_hand": lambda d: "Заказ №%s: сообщение клиенту отправлено вручную (не дошло из панели)" % _q(d.get("order")),
    "order_item_mim": lambda d: "Заказ №%s: номера WebMIM для строки с ОТХ — %s" % (_q(d.get("order")), (
        "№ %s, перемещение %s" % (d.get("number") or "—", d.get("transfer") or "—")) if d.get("number") or d.get("transfer") else "как у источника"),
    "order_mim_extra": lambda d: "Заказ №%s: второй заказ WebMIM для добавленных шин — № %s, перемещение %s" % (
        _q(d.get("order")), d.get("number") or "—", d.get("transfer") or "—"),
    "autosend_add": lambda d: "Заказ №%s: поставлено автосообщение клиенту на %s" % (_q(d.get("order")), _q(str(d.get("due") or "").replace("T", " "))),
    "autosend_update": lambda d: "Заказ №%s: автосообщение клиенту изменено, на %s" % (_q(d.get("order")), _q(str(d.get("due") or "").replace("T", " "))),
    "autosend_cancel": lambda d: "Заказ №%s: автосообщение клиенту отменено" % _q(d.get("order")),
    "supplier_mail": lambda d: "Заказ №%s: открыто письмо поставщику о возврате%s" % (_q(d.get("order")), (" (%s)" % d["to"]) if d.get("to") else " (без адреса)"),   # old audit rows: «Письмо поставщику» removed 2026-11-07
    "callback_cancel": lambda d: "Задача №%s отменена" % _q(d.get("task")),
    "chat_handover": lambda d: "Точка передала клиента из чата Ч-%s в офис (%s), задачи «Взять клиента»: %s" % (     # chat_handover.py
        _q(d.get("chat")), ", ".join(map(str, d.get("to") or [])) if isinstance(d.get("to"), list) else _q(d.get("to")), _count(d.get("tasks"))),
    "chat_handover_taken": lambda d: "Клиент из чата Ч-%s взят в работу (%s)" % (
        _q(d.get("chat")), {"take": "кнопкой в чате", "task": "закрыта задача №%s" % _q(d.get("task"))}.get(d.get("how"), _q(d.get("how")))),
    "chat_handover_nothing": lambda d: "Передача №%s закрыта: «Проверили, нечего предложить»" % _q(d.get("handover")),     # 2026-12-05
    "chat_handover_cancel": lambda d: "Точка отменила передачу №%s" % _q(d.get("handover")),
    "chat_handover_order": lambda d: "Заказ №%s — клиент, переданный точкой из чата Ч-%s (бонус передачи и KPI точки)" % (     # 2026-12-05
        _q(d.get("order")), _q(d.get("chat"))),
    "tasks_owner_reassigned": lambda d: "Открытые задачи логина «%s» переданы администратору %s: %s" % (
        _q(d.get("from")), _q(d.get("to")), _count(d.get("tasks"))),
    "client_saved": lambda d: "Изменена карточка клиента №%s" % _q(d.get("client")),
    "client_field": lambda d: "Клиент №%s: %s" % (_q(d.get("client")), _q(d.get("text"))),     # «Свои поля» (custom_fields, 2026-12-02)
    "custom_field": lambda d: "%s поле «%s» (%s)" % ("Добавлено" if d.get("new") else "Изменено", _q(d.get("name")),
                                                    "заказ" if d.get("entity") == "order" else "клиент"),
    "custom_field_order": lambda d: "Изменён порядок своих полей (%s)" % ("заказ" if d.get("entity") == "order" else "клиент"),
    "task_type": lambda d: "Вид задач «%s» сохранён" % _q(d.get("name") or d.get("kind")),
    "client_tagged": lambda d: "Клиент №%s: метка «%s» %s" % (_q(d.get("client")), _q(d.get("tag")), _on(d.get("on"), "поставлена", "снята")),
    "client_pair_skipped": lambda d: "Клиенты №%s и №%s отмечены как разные люди" % (_q(d.get("client")), _q(d.get("to"))),
    "client_merged": lambda d: "Клиент №%s объединён с клиентом №%s" % (_q(d.get("from")), _q(d.get("into"))),
    "client_unmerged": lambda d: "Объединение отменено: клиент №%s снова отдельно от №%s" % (_q(d.get("to")), _q(d.get("client"))),
    "match_pair_forget": lambda d: "Пара поставщиков забыта: %s | %s (память её больше не использует)" % (_q(d.get("code_a")), _q(d.get("code_b"))),
    "match_pair_unforget": lambda d: "Пара поставщиков возвращена: %s | %s (память снова её использует)" % (_q(d.get("code_a")), _q(d.get("code_b"))),
    "match_not_pair": lambda d: "Пары поставщиков: «это не пара» %s | %s (не склеиваются)" % (_q(d.get("code_a")), _q(d.get("code_b"))),
    "match_not_pair_undo": lambda d: "Запрет «это не пара» снят: %s | %s" % (_q(d.get("code_a")), _q(d.get("code_b"))),
    "client_split": _split_text,
    "clients_linked": lambda d: "Клиенты связаны с заказами и чатами: новых клиентов %s, заказов %s, чатов %s, спорных %s" % (
        _count(d.get("clients") or 0), _count(d.get("orders") or 0), _count(d.get("chats") or 0), _count(d.get("conflicts") or 0)),
    "inquiry_merged": lambda d: "Обращение клиента №%s перенесено к клиенту №%s" % (_q(d.get("from")), _q(d.get("into"))),
    "chat_delete": lambda d: "Чат Ч-%s удалён (в «Удалённых»)" % _q(d.get("chat")),
    "chat_restore": lambda d: "Чат Ч-%s восстановлен" % _q(d.get("chat")),
    "order_delete": lambda d: "Заказ №%s удалён (в «Удалённых»)" % _q(d.get("order")),
    "order_restore": lambda d: "Заказ №%s восстановлен" % _q(d.get("order")),
    "order_delete_arrived": lambda d: "Важно: заказ №%s удалён после приезда шин на точку%s%s — начисление точке по нему не считается" % (
        _q(d.get("order")), " «%s»" % d["point"] if d.get("point") else "", ", %s шт." % _q(d["pieces"]) if d.get("pieces") else ""),
    "order_done_empty": lambda d: "Конфликт: заказ №%s без позиций не переведён в «Выполнено». Комментарий: %s" % (_q(d.get("order")), _q(d.get("comment"))),
    "return_unagreed": lambda d: "Заказ №%s: «Вернули поставщику» без согласования (исключение, с этапа «%s»). Причина: %s" % (
        _q(d.get("order")), _q(d.get("from")), _q(d.get("reason"))),
    "oth_storage_unreturn": lambda d: "ОТХ: возврат поставщику записи хранения №%s отменён, запись снова на ОТХ%s" % (
        _q(d.get("record")), ". Причина: %s" % _q(d["reason"]) if d.get("reason") else ""),
    "order_chat_link": lambda d: "Чат Ч-%s привязан к заказу №%s" % (_q(d.get("chat")), _q(d.get("order"))),
    "order_chat_unlink": lambda d: "Чат Ч-%s отвязан от заказа №%s" % (_q(d.get("chat")), _q(d.get("order"))),
    "order_item_purchase": lambda d: ("Заказ №%s: позиция перенесена объединением с закупкой вручную %s (автоматическая была %s)" % (_q(d.get("order")), _rub(d.get("to")), _rub(d.get("from")))
                                      if d.get("source") == "merge" else
                                      "Заказ №%s: закупочная цена позиции %s → %s" % (_q(d.get("order")), _rub(d.get("from")), _rub(d.get("to")))),
    "order_item_sale_mark": lambda d: "Заказ №%s: %s, прибыль позиции %s → %s" % (
        _q(d.get("order")), "отмечено «Распродажа» (без бонуса бренда)" if d.get("on") else "снята отметка «Распродажа»", _rub(d.get("было")),
        _rub(d.get("станет"))),
    "orders_bulk_delete": lambda d: "Удаление разом (новый вид, «Список»): в «Удалённые» %d (№%s), не удалены %s%s" % (
        len(d.get("orders") or []), ", №".join(str(i) for i in (d.get("orders") or [])[:50]) or "—", _q(d.get("refused")),
        "; остановлено: база была занята" if d.get("stopped") else ""),
    "orders_bulk_move": lambda d: "Массовый перенос заказов: перенесено %s, пропущено %s, осталось %s%s" % (
        _count(d.get("moved") or 0), _count(d.get("skipped") or 0), _count(d.get("left") or 0), _stopped(d)),
    "orders_bulk_undo": lambda d: "Отмена массового переноса №%s: возвращено %s, пропущено %s, осталось %s%s" % (
        _q(d.get("run")), _count(d.get("back") or 0), _count(d.get("skipped") or 0), _count(d.get("left") or 0), _stopped(d)),
    "orders_cleanup_new": lambda d: "Очистка пустых новых заказов: удалено %s, пропущено %s, осталось %s%s" % (
        _count(d.get("removed") or 0), _count(d.get("skipped") or 0), _count(d.get("left") or 0), _stopped(d)),
    "orders_empty_delete": lambda d: "Удалены пустые заказы («Удалить пустые заказы»): удалено %s, пропущено %s, осталось %s%s" % (
        _count(d.get("removed") or 0), _count(d.get("skipped") or 0), _count(d.get("left") or 0), _stopped(d)),
    "orders_km_mark": lambda d: "Отмечено списание кодов маркировки («Отметить списание КМ»): заказов %s, уже были отмечены %s" % (
        _count(d.get("marked") or 0), _count(d.get("skipped") or 0)),
    "orders_km_file": lambda d: "Списание КМ: сформирован файл на списание №%s — заказов %s, шин %s" % (
        _q(d["no"] if "no" in d else d.get("file")), _count(d.get("orders") or 0), _count(d.get("pieces") or 0)),
    "orders_km_answer": lambda d: "Списание КМ: ответ на файл MIM №%s — списать %s шт, не списывать %s шт, не заказ ИМ %s шт" % (
        _q(d["no"] if "no" in d else d.get("file")), _count(d.get("sold") or 0), _count(d.get("keep") or 0), _count(d.get("left") or 0)),
    "orders_km_sent": lambda d: "Списание КМ: файл №%s отмечен отправленным — отмечено списание у %s из %s заказов" % (
        _q(d["no"] if "no" in d else d.get("file")), _count(d.get("marked") or 0), _count(d.get("orders") or 0)),
    "orders_km_unsent": lambda d: "Списание КМ: отменена отправка файла №%s — снята отметка у %s заказов, не тронуто %s" % (
        _q(d["no"] if "no" in d else d.get("file")), _count(d.get("removed") or 0), _count(d.get("kept") or 0)),
    "orders_km_unmark": lambda d: "Списание КМ: снята отметка «Списание» у %s заказов, причина: %s" % (
        _count(d.get("removed") or 0), _q(d.get("reason"))),
    "orders_km_file_delete": lambda d: "Списание КМ: удалён %s%s" % (
        "файл на списание" if d.get("kind") == "ours" else "ответ на файл MIM",
        " (черновик, без номера)" if "no" in d and d["no"] is None else " №%s" % _q(d["no"] if "no" in d else d.get("file"))),
    "orders_km_schedule": lambda d: "Списание КМ: расписание «%s» %s" % (
        _q(d.get("when")), {"add": "добавлено", "on": "включено", "off": "выключено", "delete": "удалено"}.get(d.get("do"), _q(d.get("do")))),
    "orders_km_brands": lambda d: "Списание КМ: написания брендов — было %s, стало %s%s" % (
        _count(d.get("from") or 0), _count(d.get("to") or 0), "; добавлены: " + ", ".join(map(str, d.get("added") or [])) if d.get("added") else ""),
    "orders_km_columns": lambda d: "Списание КМ: колонки файла на списание — было: %s; стало: %s" % (
        _q(", ".join(map(str, d.get("from") or []))), _q(", ".join(map(str, d.get("to") or [])))),
    "orders_km_auto": lambda d: ("Списание КМ по расписанию: сформирован файл на списание №%s — заказов %s" % (_q(d["no"] if "no" in d else d.get("file")), _count(d.get("orders") or 0))
                                 if d.get("file") else "Списание КМ по расписанию: новых заказов в очереди нет, файл не сформирован"),
    "share_created": lambda d: "Создана подборка №%s: позиций %s, %s" % (_q(d.get("link")), _count(d.get("items")), _on(d.get("price"), "с ценами", "без цен")),
    "share_price_toggled": lambda d: "Подборка №%s: цены %s" % (_q(d.get("link")), _on(d.get("show"), "показаны", "скрыты")),
    "supplier_mail_settings": lambda d: ("Почта для писем поставщику: пароль приложения удалён" if d.get("password") == "removed" else
                                         "Почта для писем поставщику: адрес %s, менеджер MIM %s, копия себе — %s" % (
                                             _q(d.get("address") or "—"), _q(d.get("to") or "—"), "да" if d.get("cc_self") else "нет")),
    "supplier_mail_template": lambda d: "Шаблон письма поставщику «%s»: %s" % (_q(d.get("name")), {
        "text": "изменён", "reset": "возвращён исходный текст", "on": "включён", "off": "выключен", "new": "создан",
        "delete": "удалён"}.get(d.get("do"), _q(d.get("do")))),
    "supplier_returns_schedule": lambda d: "Возвраты поставщику: черновики писем — %s (было: %s)" % (_q(d.get("to")), _q(d.get("from"))),
    "supplier_returns_draft": lambda d: ("Возвраты поставщику: собран черновик письма по точке №%s, заказы %s" % (
        d.get("point", ""), ", ".join("№%s" % i for i in d.get("orders") or [])) if d.get("do") == "make" else
        "Возвраты поставщику: черновик письма №%s убран" % d.get("id", "")),
    "mail_book": lambda d: "Почта для писем поставщику: %s" % ({
        "sender_add": "добавлен ящик %s", "sender_save": "ящик %s изменён", "sender_on": "ящик %s включён", "sender_off": "ящик %s выключен",
        "sender_password_removed": "у ящика %s удалён пароль приложения"}.get(d.get("do"), "") % _q(d.get("address"))
        if str(d.get("do", "")).startswith("sender") else {
        "recipient_save": "адресат %s сохранён", "recipient_on": "адресат %s включён", "recipient_off": "адресат %s выключен",
        "recipient_add": "добавлен адресат %s", "recipient_delete": "адресат %s удалён", "recipient_restore": "адресат %s возвращён"}.get(
            d.get("do"), "") % _q("%s <%s>" % (d.get("name"), d.get("email"))) if str(d.get("do", "")).startswith("recipient")
        else "по умолчанию для «%s» изменено" % _q(d.get("purpose"))),
    "delivery_assign": lambda d: "Доставки: в рейс водителю %s на %s — заказы %s" % (_q(d.get("driver")), d.get("day", ""),
                                                                                    ", ".join("№%s" % i for i in d.get("orders") or [])),
    "delivery_remove": lambda d: "Доставки: заказ №%s убран из рейса" % d.get("order", ""),
    "delivery_seen": lambda d: "Доставки: «Разобрался» по заказу №%s" % d.get("order", ""),
    "delivery_money": lambda d: "Водитель %s получил деньги: %s" % (_q(d.get("driver")), ", ".join(
        "№%s — %s ₽" % (p[0], p[1]) for p in d.get("parts") or [])),
    "delivery_collect": lambda d: "Водитель %s забрал у точки №%s %s ₽ (%s)" % (_q(d.get("driver")), d.get("point", ""), d.get("amount", ""),
                                                                              "наличные" if d.get("way") == "cash" else "перевод"),
    "delivery_expense": lambda d: "Водитель %s: расход рейса %s ₽ (%s)" % (_q(d.get("driver")), d.get("amount", ""),
                                                                      "из собранных" if d.get("source") == "collected" else "из своих"),
    "delivery_partial": lambda d: "Доставки: клиент взял часть заказа №%s, остаток №%s — %s" % (
        d.get("order", ""), d.get("rest", ""), "в машине" if d.get("dest") == "car" else "на ОТХ точки №%s" % d.get("point", "")),
    "delivery_drop": lambda d: "Доставки: остаток №%s (%s шт) оставлен на ОТХ точки №%s" % (d.get("order", ""), d.get("pieces", ""), d.get("point", "")),
    "b2b_cash_driver": lambda d: "Водитель %s забрал у клиента %s %s ₽ (%s)" % (_q(d.get("driver")), _q(d.get("login")), d.get("amount", ""),
                                                                           d.get("day", "")),
    "supplier_mail_sent": lambda d: "Письмо поставщику «%s»%s%s: %s" % (
        _q(d.get("name")), " по заказу №%s" % _q(d.get("order")) if d.get("order") else (
            " по заказам %s" % ", ".join("№%s" % i for i in d["orders"]) if d.get("orders") else ""),
        " (повтор)" if d.get("retry") else "", "отправлено" if d.get("ok") else "ошибка отправки"),
    "share_revoked": lambda d: "Подборка №%s отозвана" % _q(d.get("link")),
}
