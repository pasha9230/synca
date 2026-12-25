"""«Подключения → Боты → Ответы и заказ» (the owner 2026-12-25, the scenario of the bot): the switches of what the bot-seller does beyond the
search and the order of 2026-12-10, the texts it answers with and the zones of delivery. The admin panel is the head: every text, sum and
switch is here, the code keeps only the defaults (the words of the scenario). Every switch is OFF until the owner turns it on — then the bot
behaves exactly as before.

- faq — the answers without a manager (addresses and hours, payment, the term, delivery, mounting, warranty, the year of make); a discount,
  an instalment, a company, an invoice — «подскажет менеджер» (and the question goes to the manager when «ask» is on);
- ask — a question of a buyer (after «Связаться», after two messages not understood) goes to the manager in Telegram (bot_ask.py);
- links — /start with a mark: size-205-55-r16 (the search of that size), kanal (the greeting of the channel); the mark is kept in the dialog
  and written to the order;
- delivery — the checkout asks «Заберу на точке» / «Нужна доставка» (a zone with its price), mounting at the point when picked up;
- partners — /start partner: the request of a partner (B2B → Заявки), never in the menu.

The notice of a cancelled order is a text of «Шаблонов сообщений» («Клиенту в бот: заказ отменён», off by default): this page shows its
switch too. Kept in app_state (one JSON); a change is in the journal of actions (what was → what became)."""
from __future__ import annotations

import json
from typing import Dict, List, Tuple

from . import store

KEY = "bot_setup"
FLAGS: Tuple[Tuple[str, str, str], ...] = (
    ("faq", "Отвечать на частые вопросы без менеджера",
     "Адреса и часы, оплата, сроки, доставка, монтаж, гарантия, год выпуска — текстами ниже. Скидку, рассрочку, юрлицо и счёт подскажет менеджер."),
    ("ask", "Передавать вопросы покупателей менеджеру в Telegram",
     "После «Связаться» или двух непонятых сообщений следующий текст покупателя уходит ответственному за заявки бота с кнопкой «Ответить»; "
     "его ответ приходит покупателю в бот. Нужен Telegram сотрудника в «Настройки → Уведомления»."),
    ("links", "Ссылки с меткой: /start size-…, /start kanal",
     "Ссылка t.me/бот?start=size-205-55-r16 сразу подбирает этот размер, ?start=kanal — приветствие для пришедших из канала. "
     "Метка пишется в комментарий заказа."),
    ("delivery", "Доставка и монтаж в заказе",
     "После количества: «Заберу на точке» или «Нужна доставка» (зона с ценой). При самовывозе — «Монтаж на точке: да / нет». В сумму шин не входит."),
    ("partners", "Заявки партнёров по ссылке /start partner",
     "Только по ссылке, в меню бота не показывается. Заявка попадает в «B2B → Заявки» с пометкой «Бот»."),
)
FLAG_KEYS = tuple(f[0] for f in FLAGS)
GREETING_SCENARIO = ("Здравствуйте! Подберу шины из наличия и оформлю заказ. Напишите размер, например 205/55 R16 зима, или нажмите "
                     "«Подобрать шины».")
TEXTS: Tuple[Tuple[str, str, str], ...] = (
    ("greet_kanal", "Приветствие для пришедших из канала (/start kanal)", GREETING_SCENARIO),
    ("ask_done", "Покупателю: вопрос передан менеджеру", "Передал менеджеру, ответит здесь. Отвечаем с 9:00 до 20:00."),
    ("ask_again", "Покупателю: бот дважды не понял сообщение",
     "Не понял размер. Если у вас вопрос, напишите его следующим сообщением — передам менеджеру."),
    ("faq_points", "Адреса и часы ({points} — точки с адресами)", "Наши точки:\n{points}\nРаботаем ежедневно с 9:00 до 20:00, живая очередь."),
    ("faq_pay", "Оплата", "Оплата при получении."),
    ("faq_term", "Сроки", "Со склада готовим 1–2 дня, на точку привозим бесплатно. О готовности сообщим здесь."),
    ("faq_delivery", "Доставка ({zones} — зоны и цены)", "Доставка: {zones}. Самовывоз с точки бесплатный."),
    ("faq_mount", "Монтаж и балансировка",
     "Монтаж и балансировка на точке: цена за комплект зависит от радиуса. Свои шины — по той же цене. Цену для вашего радиуса подскажет менеджер."),
    ("faq_warranty", "Гарантия, возврат, брак", "Брак решаем сами: замена на такую же шину или возврат денег."),
    ("faq_year", "Год выпуска",
     "Склад большой, шины не залёживаются, даты, как правило, свежие. Год выпуска конкретной шины заранее не обещаем."),
    ("faq_manager", "Скидка, рассрочка, юрлицо, счёт", "Это подскажет менеджер."),
    ("partner_hello", "Заявка партнёра: первый вопрос",
     "Заявка партнёра. Выберите, как хотите работать (можно несколько), и нажмите «Дальше»."),
    ("partner_done", "Заявка партнёра принята", "Заявка принята. Менеджер перезвонит и расскажет условия."),
)
TEXT_KEYS = tuple(t[0] for t in TEXTS)
DEFAULTS = {k: v for k, _l, v in TEXTS}
TEXT_MAX = 1000
ZONES_DEFAULT: List[Tuple[str, int]] = [("Зона 1", 990), ("Зона 2", 1290), ("Зона 3", 1490)]
ZONES_MAX = 6
ZONE_NAME_MAX = 60
ZONE_PRICE_MAX = 100000


def _data(conn) -> dict:
    try:
        found = json.loads(store.get_state(conn, KEY) or "{}")
    except ValueError:
        found = {}
    return found if isinstance(found, dict) else {}


def on(conn, flag: str) -> bool:
    """The switch; every one is off until the owner turns it on."""
    return bool((_data(conn).get("on") or {}).get(flag))


def flags(conn) -> Dict[str, bool]:
    got = _data(conn).get("on") or {}
    return {k: bool(got.get(k)) for k in FLAG_KEYS}


def text(conn, key: str) -> str:
    """The owner's text, else the default of the scenario."""
    own = (_data(conn).get("texts") or {}).get(key)
    return own if isinstance(own, str) and own.strip() else DEFAULTS[key]


def texts(conn) -> Dict[str, str]:
    return {k: text(conn, k) for k in TEXT_KEYS}


def zones(conn) -> List[Tuple[str, int]]:
    got = _data(conn).get("zones")
    if not isinstance(got, list) or not got:
        return list(ZONES_DEFAULT)
    out = []
    for z in got:
        if isinstance(z, (list, tuple)) and len(z) == 2 and str(z[0]).strip() and str(z[1]).isdigit():
            out.append((str(z[0]), int(z[1])))
    return out or list(ZONES_DEFAULT)


def money(value) -> str:
    return "{:,}".format(int(value)).replace(",", " ")


def zones_line(conn) -> str:
    return ", ".join("%s — %s ₽" % (n, money(p)) for n, p in zones(conn))


def save(conn, form, now: str, author: str) -> List[str]:
    """One «Сохранить» of the whole form (`form.get(name)`). Returns the names of what changed; a wrong value raises ValueError (nothing
    saved)."""
    old = _data(conn)
    new_on = {k: form.get("on_" + k) == "1" for k in FLAG_KEYS}
    new_texts = {}
    for key, label, default in TEXTS:
        value = str(form.get("t_" + key) or "").replace("\r\n", "\n").strip()
        if len(value) > TEXT_MAX:
            raise ValueError("«%s»: не длиннее %d знаков." % (label, TEXT_MAX))
        if value and value != default:
            new_texts[key] = value
    new_zones = []
    for i in range(ZONES_MAX):
        name = " ".join(str(form.get("zone_name_%d" % i) or "").split())[:ZONE_NAME_MAX]
        price = str(form.get("zone_price_%d" % i) or "").replace(" ", "").strip()
        if not name and not price:
            continue
        if not name or not price.isdigit() or not 0 < int(price) <= ZONE_PRICE_MAX:
            raise ValueError("Зона доставки: название и цена в рублях (целое число до %s)." % money(ZONE_PRICE_MAX))
        new_zones.append([name, int(price)])
    if not new_zones:
        raise ValueError("Нужна хотя бы одна зона доставки.")
    changed, detail = [], {}
    was_on = {k: bool((old.get("on") or {}).get(k)) for k in FLAG_KEYS}
    for key, label, _hint in FLAGS:
        if was_on[key] != new_on[key]:
            changed.append(label)
            detail[key] = "%s → %s" % ("вкл" if was_on[key] else "выкл", "вкл" if new_on[key] else "выкл")
    for key, label, _d in TEXTS:
        before, after = text(conn, key), new_texts.get(key) or DEFAULTS[key]
        if before != after:
            changed.append(label)
            detail["t_" + key] = {"было": before[:300], "стало": after[:300]}
    if [list(z) for z in zones(conn)] != new_zones:
        changed.append("Зоны доставки")
        detail["zones"] = {"было": zones_line(conn), "стало": ", ".join("%s — %s ₽" % (n, money(p)) for n, p in new_zones)}
    if not changed:
        return []
    store.set_state(conn, KEY, json.dumps({"on": new_on, "texts": new_texts, "zones": new_zones}, ensure_ascii=False))
    store.write_audit(conn, now, author, "bot_setup", detail)
    return changed
