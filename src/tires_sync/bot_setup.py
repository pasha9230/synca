"""«Подключения → Боты → Ответы и заказ» (the owner 2026-12-25, the scenario of the bot): the switches of what the bot-seller does beyond the
search and the order of 2026-12-10, the texts it answers with and the zones of delivery. The admin panel is the head: every text, sum and
switch is here, the code keeps only the defaults (the words of the scenario). Every switch is OFF until the owner turns it on — then the bot
behaves exactly as before (but «staff», DEFAULT_ON).

- faq — the answers without a manager (addresses and hours, payment, the term, delivery, mounting, warranty, the year of make); a discount,
  an instalment, a company, an invoice — «подскажет менеджер» (and the question goes to the manager when «ask» is on);
- ask — a question of a buyer (after «Связаться», after two messages not understood) goes to the manager in Telegram (bot_ask.py);
- links — /start with a mark: size-205-55-r16 (the search of that size), kanal (the greeting of the channel); the mark is kept in the dialog
  and written to the order;
- delivery — the checkout asks «Заберу на точке» / «Нужна доставка» (a zone with its price), mounting at the point when picked up;
- partners — /start partner: the request of a partner (B2B → Заявки), never in the menu.
- contacts — the contacts «as in other bots» in Telegram (bot_contacts.py): the name of the profile, the own number by request_contact with
  the consent in the same step (kept with its version: consent_version, +1 at each change of its texts), a known buyer only confirms;
- staff — the new order and the partner's request of the bot → the people of the bot's requests in Telegram with «Открыть в панели» (bot_ask;
  the owner 2026-12-26: ON by default — a message to the staff, not to the buyers; the bell is there whatever the switch);
- orders_more — «Мои заказы»: «Маршрут», «Вопрос по заказу», «Отменить» (only a request to the manager); «Изменить кол-во / точку» in the
  summary of the order;
- photos — a photo of the buyer (Telegram) → the manager as a question (bot_ask, with «Ответить»);
- ahead — «на шаг впереди»: the price of a set (and «с монтажом» by mount_prices, only when set), «4 шт» first, the hours and «Маршрут»
  of the point, what is next after «Подтвердить», «на точке» with the route, the advice after the issue once, «Не знаю размер».

The notice of a cancelled order is a text of «Шаблонов сообщений» («Клиенту в бот: заказ отменён», off by default): this page shows its
switch too. Kept in app_state (one JSON); a change is in the journal of actions (what was → what became)."""
from __future__ import annotations

import json
import re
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
     "В Max — та же метка в ссылке на бота: …?start=size-205-55-r16. Метка пишется в комментарий заказа."),
    ("delivery", "Доставка и монтаж в заказе",
     "После количества: «Заберу на точке» или «Нужна доставка» (зона с ценой). При самовывозе — «Монтаж на точке: да / нет». В сумму шин не входит."),
    ("partners", "Заявки партнёров по ссылке /start partner",
     "Только по ссылке, в меню бота не показывается. Заявка попадает в «B2B → Заявки» с пометкой «Бот»."),
    ("contacts", "Контакты как в других ботах (Telegram)",
     "Имя берётся из профиля Telegram (нет имени — бот спросит), номер — кнопкой «Отправить мой номер» с согласием на обработку данных в том "
     "же шаге и кнопкой «Текст согласия»; согласие сохраняется с датой и версией текста. Постоянному покупателю: «Имя, телефон … Всё верно?». "
     "«Удалите мои данные» — задача ответственному. В Max номер берётся как раньше."),
    ("ahead", "На шаг впереди",
     "Цена комплекта (4 шт) в карточке шины и «с монтажом», если цена монтажа задана ниже; «4 шт» первой кнопкой; после выбора точки — часы "
     "и кнопка «Маршрут»; после «Подтвердить» — что дальше; «заказ на точке» — часы, маршрут, монтаж; после выдачи — один раз совет про болты "
     "и давление; «Не знаю размер» — где посмотреть размер."),
    ("catalog", "Каталог и поиск",
     "Меню внизу: «Каталог», «Поиск», «Мои заказы», «Связаться». Каталог кнопками: сезон → ширина → профиль → радиус, на кнопке — число "
     "вариантов; популярные размеры (список ниже), «Мой прошлый размер». Список по 5 с «Ещё 5», сортировка, фильтры (бренд, шипы, цена, "
     "наличие на точке), карточка с фото и ценой за 4 шт; кнопки меняют то же сообщение. Поиск словами: размер, бренд (с опечаткой), "
     "модель. Не нашёл или не понял — честно и сразу кнопки связи."),
    ("cars", "Подбор по машине",
     "В каталоге кнопка «Подбор по машине»: марка → модель → заводские размеры. Список машин — «Машины и размеры» (ссылка ниже). "
     "Работает вместе с «Каталог и поиск»."),
    ("staff", "Новый заказ и заявка партнёра — ответственному в Telegram",
     "Ответственному за заявки бота (выбирается на странице «Боты») приходит сообщение в Telegram с кнопкой «Открыть в панели»; "
     "колокольчик в панели — всегда. Нужен Telegram сотрудника в «Настройки → Уведомления». Включено по умолчанию: это сообщение "
     "сотрудникам, не покупателям."),
    ("orders_more", "«Мои заказы»: Маршрут, Вопрос по заказу, Отменить; «Изменить» в проверке заказа",
     "Под активным заказом: «Маршрут» (карта точки), «Вопрос по заказу» (следующий текст — менеджеру с номером заказа; работает при "
     "включённой передаче вопросов), «Отменить» — только просьба менеджеру, бот заказ не отменяет, повторно не передаётся. В проверке "
     "заказа до «Подтвердить» — «Изменить кол-во» и «Изменить точку» (или «Изменить получение» при доставке), остальное сохраняется."),
    ("photos", "Фото покупателя — менеджеру в Telegram",
     "Фото (с подписью) из Telegram-бота уходит ответственному за заявки бота как вопрос, с кнопкой «Ответить». Работает при включённой "
     "передаче вопросов менеджеру. В Max бот, как раньше, просит написать текстом."),
)
FLAG_KEYS = tuple(f[0] for f in FLAGS)
DEFAULT_ON = frozenset({"staff"})             # the owner 2026-12-26: a message to the staff, not to the buyers — on until switched off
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
    ("contact_ask", "Контакты: просьба номера с согласием",
     "Чтобы менеджер подтвердил заказ, нужен ваш номер. Используем его только для этого заказа. Кнопка «Отправить мой номер» означает "
     "согласие на обработку персональных данных."),
    ("consent", "Контакты: текст согласия (кнопка «Текст согласия»; при изменении меняется версия)",
     "Согласие на обработку персональных данных. Отправляя номер телефона, вы соглашаетесь, что ваши имя и номер телефона используются, "
     "чтобы подтвердить и выполнить ваш заказ и связаться с вами по нему. Отозвать согласие и удалить данные: напишите здесь «удалите мои данные»."),
    ("name_ask", "Контакты: имени нет в профиле", "Как к вам обращаться?"),
    ("known", "Контакты: постоянный покупатель ({name}, {phone} — последние цифры)", "Имя: {name}, телефон {phone}. Всё верно?"),
    ("foreign", "Контакты: прислан чужой номер", "Это номер другого человека, верно?"),
    ("forget_done", "Контакты: ответ на «удалите мои данные»", "Передал вашу просьбу ответственному сотруднику."),
    ("point_hours", "На шаг впереди: часы точки", "Работаем ежедневно с 9:00 до 20:00, живая очередь."),
    ("accepted_tail", "На шаг впереди: после «Подтвердить»", "Менеджер подтвердит. Обычно 1–2 дня. Напишем здесь. Оплата при получении."),
    ("ready_tail", "На шаг впереди: заказ на точке", "Можно приехать до 20:00. Монтаж сразу, живая очередь."),
    ("done_tip", "На шаг впереди: после выдачи (один раз)",
     "Через несколько десятков километров проверьте затяжку болтов. Давление смотрите на табличке в проёме двери."),
    ("size_help", "На шаг впереди: «Не знаю размер»", "Размер написан на боковине шины, например 205/55 R16. Напишите его сюда."),
    ("cat_greet", "Каталог: приветствие",
     "Здравствуйте! Помогу подобрать шины из наличия и оформить заказ. Нажмите «Каталог» внизу или напишите размер, бренд или модель, "
     "например «nokian 205/55 16 шипы»."),
    ("cat_season", "Каталог: первый шаг", "Подбор шин: выберите сезон. На кнопке — сколько вариантов в наличии."),
    ("cat_search", "Каталог: кнопка «Поиск»", "Напишите размер, бренд или модель, например «205/55 R16», «nokian 205 55 16 шипы»."),
    ("cat_none", "Каталог: ничего не нашлось", "Такого размера или модели сейчас нет в наличии."),
    ("cat_unclear", "Каталог: не понял запрос", "Не понял запрос. Напишите размер, например 205/55 R16, бренд или модель, или откройте «Каталог»."),
    ("cat_help", "Каталог: как связаться (под «нет» и «не понял»)", "Можно оставить заявку или заказать звонок — менеджер поможет подобрать."),
    ("cat_lead", "Каталог: «Оставить заявку»", "Напишите одним сообщением, что нужно: размер, сезон, машину. Передам менеджеру."),
    ("contact", "«Связаться», когда вопросы передаются менеджеру",
     "Напишите вопрос прямо сюда — менеджер ответит в этом чате. Или нажмите «Позвоните мне», и менеджер перезвонит."),
    ("contact_call", "«Связаться», когда вопросы менеджеру не передаются",
     "Чтобы связаться с менеджером, нажмите «Позвоните мне» — он перезвонит."),
    ("co_hello", "Приветствие во время оформления заказа (оформление не сбрасывается)",
     "Здравствуйте! Продолжим оформление заказа: ответьте на вопрос выше или нажмите «Отменить»."),
    ("qty_size", "«Другое» количество: вместо числа прислали размер",
     "Похоже на размер шины. Сейчас нужно количество — напишите число штук, например 4. Чтобы искать другой размер, нажмите «Отменить»."),
    ("points_head", "/adresa без «Частых вопросов»: заголовок списка точек", "Наши точки:"),
    ("points_none", "/adresa без «Частых вопросов»: точек нет", "Адреса подскажет менеджер. Нажмите «Позвоните мне»."),
    ("order_ask", "«Мои заказы → Вопрос по заказу»: просьба написать вопрос",
     "Напишите вопрос по заказу одним сообщением — передам менеджеру."),
    ("cancel_sure", "«Мои заказы → Отменить»: переспросить", "Передать менеджеру просьбу отменить заказ?"),
    ("cancel_done", "«Мои заказы → Отменить»: просьба передана", "Передал менеджеру."),
    ("cancel_again", "«Мои заказы → Отменить»: просьба уже передана", "Эту просьбу я уже передал менеджеру."),
)
TEXT_KEYS = tuple(t[0] for t in TEXTS)
DEFAULTS = {k: v for k, _l, v in TEXTS}
TEXT_MAX = 1000
ZONES_DEFAULT: List[Tuple[str, int]] = [("Зона 1", 990), ("Зона 2", 1290), ("Зона 3", 1490)]
ZONES_MAX = 6
ZONE_NAME_MAX = 60
ZONE_PRICE_MAX = 100000
CONSENT_TEXTS = ("contact_ask", "consent")        # a change of either is a new version of the consent (bot_consent.version)
MOUNT_RADII = tuple(range(13, 23))               # «Цена монтажа комплекта» by the radius: empty — not shown («с монтажом» only when set)
MOUNT_MAX = 100000


def _data(conn) -> dict:
    try:
        found = json.loads(store.get_state(conn, KEY) or "{}")
    except ValueError:
        found = {}
    return found if isinstance(found, dict) else {}


def on(conn, flag: str) -> bool:
    """The switch; every one is off until the owner turns it on, but those of DEFAULT_ON (on until switched off)."""
    return bool((_data(conn).get("on") or {}).get(flag, flag in DEFAULT_ON))


def flags(conn) -> Dict[str, bool]:
    got = _data(conn).get("on") or {}
    return {k: bool(got.get(k, k in DEFAULT_ON)) for k in FLAG_KEYS}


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


def consent_version(conn) -> int:
    """The version of the consent's texts: 1, +1 at each change of them in the panel."""
    raw = _data(conn).get("consent_version")
    return int(raw) if isinstance(raw, int) and raw > 0 else 1


def mount_prices(conn) -> Dict[int, int]:
    """{radius: the price of mounting a set} the owner set; nothing set — {} (the bot shows no «с монтажом»)."""
    got = _data(conn).get("mount") or {}
    out = {}
    for k, v in (got.items() if isinstance(got, dict) else ()):
        if str(k).isdigit() and isinstance(v, int) and v > 0:
            out[int(k)] = v
    return out


POPULAR_MAX = 12
PHONE = re.compile(r"^\+?[0-9][0-9 ()\-]{5,22}$")
LINK_MAX = 300


def popular_sizes(conn) -> List[str]:
    """«Популярные размеры» of the catalog, as the owner wrote them («205/55 R16»); none — no quick buttons."""
    got = _data(conn).get("popular")
    return [str(s) for s in got if isinstance(s, str)][:POPULAR_MAX] if isinstance(got, list) else []


def shop_phone(conn) -> str:
    """The phone to call shown under «нет» / «не понял»; '' — not shown."""
    return str(_data(conn).get("phone") or "")


def site_link(conn) -> str:
    """The link of the request on the site (https); '' — the button is not shown."""
    link = str(_data(conn).get("link") or "")
    return link if link.startswith("https://") else ""


def _popular_of(raw: str) -> List[str]:
    from . import bot_parse
    out = []
    for line in str(raw or "").replace(",", "\n").replace(";", "\n").splitlines():
        if not line.strip():
            continue
        got = bot_parse.size(line)
        if not (got.get("width") and got.get("profile") and got.get("diameter")):
            raise ValueError("Популярные размеры: «%s» — нужен полный размер, например 205/55 R16." % line.strip()[:30])
        text = "%d/%d R%d" % (got["width"], got["profile"], got["diameter"])
        if text not in out:
            out.append(text)
    if len(out) > POPULAR_MAX:
        raise ValueError("Популярных размеров — не больше %d." % POPULAR_MAX)
    return out


def money(value) -> str:
    return "{:,}".format(int(value)).replace(",", " ")


def _mount_line(prices: dict) -> str:
    return ", ".join("R%s — %s ₽" % (k, money(v)) for k, v in sorted(prices.items(), key=lambda kv: int(kv[0]))) or "не задана"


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
    new_mount = {}
    for r in MOUNT_RADII:
        price = str(form.get("mount_%d" % r) or "").replace(" ", "").strip()
        if not price:
            continue
        if not price.isdigit() or not 0 < int(price) <= MOUNT_MAX:
            raise ValueError("Цена монтажа R%d: целое число рублей до %s." % (r, money(MOUNT_MAX)))
        new_mount[str(r)] = int(price)
    new_popular = _popular_of(form.get("popular") or "")
    new_phone = " ".join(str(form.get("phone") or "").split())
    if new_phone and not PHONE.match(new_phone):
        raise ValueError("Телефон для звонка: цифры, например +7 900 000-00-00.")
    new_link = str(form.get("link") or "").strip()
    if new_link and (not new_link.startswith("https://") or len(new_link) > LINK_MAX or " " in new_link):
        raise ValueError("Ссылка на заявку на сайте: адрес, начинающийся с https://.")
    changed, detail = [], {}
    was_on = flags(conn)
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
    old_mount = {str(k): v for k, v in mount_prices(conn).items()}
    if old_mount != new_mount:
        changed.append("Цена монтажа комплекта")
        detail["mount"] = {"было": _mount_line(old_mount), "стало": _mount_line(new_mount)}
    for name, label, before, after in (("popular", "Популярные размеры", ", ".join(popular_sizes(conn)), ", ".join(new_popular)),
                                       ("phone", "Телефон для звонка", shop_phone(conn), new_phone),
                                       ("link", "Ссылка на заявку на сайте", str(old.get("link") or ""), new_link)):
        if before != after:
            changed.append(label)
            detail[name] = {"было": before or "—", "стало": after or "—"}
    version = consent_version(conn)
    if any(text(conn, k) != (new_texts.get(k) or DEFAULTS[k]) for k in CONSENT_TEXTS):
        version += 1
        detail["consent_version"] = "%d → %d" % (version - 1, version)
    if not changed:
        return []
    store.set_state(conn, KEY, json.dumps({"on": new_on, "texts": new_texts, "zones": new_zones, "mount": new_mount,
                                           "consent_version": version, "popular": new_popular, "phone": new_phone, "link": new_link}, ensure_ascii=False))
    store.write_audit(conn, now, author, "bot_setup", detail)
    return changed
