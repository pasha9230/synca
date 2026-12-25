"""«Шаблоны сообщений» (the owner 2026-11-02: «вывести шаблоны сообщений в раздел настроек с возможностью корректировки»): every text the
system sends by itself to a client, a point or a manager, in one list.

Two kinds. «template»: a sample of order_templates (the owner's row of `order_template` by that name, the sample as the default; the order's
variables of order_templates.VARIABLES). «code»: a text the code wrote by itself until now; the owner's version is kept in `order_template` by
the same name the same way, the text here stays the default, the variables are the entry's own (the caller gives their values to `text`).
A text whose answer the code reads back (the point's «выдал N» / «на точке N») warns when the words of the answer are gone: the parser
still looks for them.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from . import order_templates as templates, store
from .orders import OrderError

TO = {"client": "клиент", "point": "точка", "manager": "менеджер"}
CHANGED = "message_template_changed"              # the audit action of a change (panel/texts.py has its words)
SWITCHED = "message_template_switched"            # the audit action of «Отправлять / Выключено» (panel/texts.py has its words)
OFF_KEY = "message_off:%s"                        # app_state: "1" while the text of that key is off (no row: it goes, as before)


def _sample(key: str, sample: tuple, to: str, when: str, keep=(), needs_row: bool = False) -> dict:
    """`needs_row`: the sender goes only by the owner's row of that name (order_placed: no row, no message), the sample is not its fallback."""
    name, audience, body = sample
    return {"key": key, "name": name, "audience": audience, "to": to, "when": when, "default": body, "kind": "template",
            "variables": dict(templates.VARIABLES), "keep": tuple(keep), "needs_row": needs_row}


def _code(key: str, name: str, audience: str, to: str, when: str, default: str, variables: Dict[str, str], keep=(), needs=()) -> dict:
    """`needs`: the variables without which the sender does not send this text (a warning when they are left out)."""
    return {"key": key, "name": name, "audience": audience, "to": to, "when": when, "default": default, "kind": "code",
            "variables": variables, "keep": tuple(keep), "needs_row": False, "needs": tuple(needs)}


PLACED_CLIENT, PLACED_MANAGER = templates.SAMPLES[0], templates.SAMPLES[1]
RESERVE_ASK = "reserve_ask"
ASK_NUMBER = "ask_number"
MOVED_NOTE = "moved_note"
UNAGREED = "unagreed"
CALL_CLIENT = "call_client"
AGREE_DUE = "agree_due"
HANDOVER_REMIND = "handover_remind"
RETURN_STATUS = "return_status"
RETURN_ASK = "return_ask"
RETURN_AGREED = "return_agreed"
UNTOLD_POINT = "untold_point"
WAIT_FOUND = "wait_found"
WAIT_ANALOG = "wait_analog"
RESERVE_CLARIFY = "reserve_clarify"
REVIEW_ASK = "review_ask"
BOT_ACCEPTED, BOT_PLACED, BOT_ARRIVED, BOT_DONE = "bot_accepted", "bot_placed", "bot_arrived", "bot_done"
BOT_CANCELLED = "bot_cancelled"
# the texts that are OFF until switched on (the owner 2026-12-20: a new message to clients is off by default); their app_state is "0" while on
DEFAULT_OFF = frozenset({BOT_CANCELLED})
ON_AT_KEY = "message_on_at:%s"                     # app_state: when a text of DEFAULT_OFF was switched on (what happened before is never told)
_LABEL = {"order_label": "Номер заказа для точки (WebMIM, иначе панели)"}
TEXTS = (
    _sample("placed_client", PLACED_CLIENT, "client", "Сам, после «Оформить в WebMIM» в панели, в чат Авито заказа (и по правилу этапа «Заказ оформлен»).",
            needs_row=True),
    _sample("placed_manager", PLACED_MANAGER, "point", "Сам, после «Оформить в WebMIM» в панели, точке в ВК (и по правилу этапа «Заказ оформлен»).",
            needs_row=True),
    _sample("intercity_placed", templates.INTERCITY_PLACED_SAMPLE, "client", "Сам, после «Оформить в WebMIM» в панели, вместо «Клиенту: заказ "
            "оформлен», если в заказе отмечено «Доставка в другой город»; в чат Авито заказа."),
    _sample("intercity_shipped", templates.INTERCITY_SHIPPED_SAMPLE, "client", "Сам, когда заказ в другой город передан курьеру ТК (точка нажала "
            "«Передал курьеру ТК» или написала «отправил N», или офис перевёл заказ в «Отправлен в ТК»); в чат Авито заказа."),
    _sample("arrived", templates.ARRIVED_SAMPLE, "client", "Сам, когда точка отметила «приехал»: товар на точке."),
    _sample("reserve_client", templates.RESERVE_SAMPLE, "client", "Сам, в последний день резерва с 12:30, в чат Авито заказа."),
    _sample("autosend_ask", templates.AUTOSEND_ASK_SAMPLE, "client", "Текст по умолчанию автосообщения «Спросить, решил ли брать»: менеджер "
            "ставит его в заказе или в чате на дату и время и может изменить; уходит само в чат Авито заказа, если клиент не ответил и заказ не закрыт."),
    _sample("autosend_deal", templates.AUTOSEND_DEAL_SAMPLE, "client", "Текст по умолчанию автосообщения «Договорённость»: менеджер ставит его "
            "в заказе или в чате на дату и время и может изменить; уходит само в чат Авито заказа, если заказ не закрыт."),
    _sample("oth_point", templates.OTH_POINT_SAMPLE, "point", "Когда все шины заказа взяты с ОТХ и заказ переведён сразу на «На точке, ждём клиента»."),
    _sample("oth_ask", templates.OTH_ASK_SAMPLE, "point", "На 7-й день заказа на «На ОТХ», вопросом на «Рабочем месте» точки."),
    _code(WAIT_FOUND, "Клиенту: ожидаемые шины появились в наличии", "client", "client",
          "Сам, когда на этапе «Ожидает наличие» все нужные шины есть в полном количестве: один раз за пребывание на этапе, в рабочие часы, "
          "в чат Авито заказа — сам, только если включена «Автоотправка предложений из листа ожидания», иначе менеджеру задача с этим "
          "текстом и кнопкой «Отправить». Без {name} или {price} текст не уходит: менеджеру ставится задача.",
          "Добрый день. Ранее вас добавляли в лист ожидания, «{name}» появилось в наличии у нас на складе. Цена: {price} за штуку. Актуально ещё? "
          "Это авто-сообщение. Можете ответить: Да — тогда позову менеджера. Нет — тогда закрою это ожидание и не будем вас беспокоить.",
          dict({"name": "Наименование шины", "price": "Цена за штуку"}, **templates.VARIABLES), needs=("{name}", "{price}")),
    _code(WAIT_ANALOG, "Клиенту: появился аналог ожидаемых шин", "client", "client",
          "Когда на этапе «Ожидает наличие» нужных шин нет, но есть аналог (в заказе «можно другие бренды» или «можно другие размеры»): "
          "один раз за пребывание на этапе, в рабочие часы, в чат Авито заказа — сам, только если включена «Автоотправка предложений из листа "
          "ожидания», иначе менеджеру задача с этим текстом. Без {name} или {price} текст не уходит.",
          "Добрый день. Ранее вас добавляли в лист ожидания: у нас на складе появился аналог — «{name}». Цена: {price} за штуку. Актуально ещё? "
          "Это авто-сообщение. Можете ответить: Да — тогда позову менеджера. Нет — тогда закрою это ожидание и не будем вас беспокоить.",
          dict({"name": "Наименование шины (аналог)", "price": "Цена за штуку"}, **templates.VARIABLES), needs=("{name}", "{price}")),
    _code(RESERVE_CLARIFY, "Клиенту: уточнить ответ на напоминание о резерве", "client", "client",
          "Сам, один раз за пребывание на точке, если в 8 часов после напоминания о сроке резерва клиент ответил неясно: слово из списков "
          "ответов стоит после «не» или в сообщении слова двух разных ответов; в чат Авито заказа. Ответ читается по тем же спискам слов.",
          "Уточните, пожалуйста: вы уже забрали заказ? Напишите «забрал», если забрали, или «продлить», если нужно ещё два дня.",
          dict(templates.VARIABLES)),
    _code(REVIEW_ASK, "Клиенту: просьба оставить отзыв", "client", "client",
          "Через несколько часов после перехода заказа в «Выполнено» (настройка в «Отзывах», по умолчанию 2 ч), в рабочее окно, один раз на "
          "цепочку заказов, в чат Авито заказа — только по аккаунтам с включённым «Просить отзыв»; сам, только если включён «Автозапрос "
          "отзывов», иначе менеджеру задача с этим текстом. Не уходит, если клиент уже оставил отзыв или заказ ушёл из «Выполнено».",
          "Здравствуйте! Спасибо за покупку ({order_label}). Если всё понравилось, будем благодарны за отзыв на Авито.",
          dict(templates.VARIABLES)),
    _code(BOT_ACCEPTED, "Клиенту в бот: заказ принят", "client", "client",
          "Сам, сразу после «Подтвердить» в боте Telegram или Max — ответ покупателю. Выключено: бот отвечает только «Заказ №… оформлен».",
          "Заказ №{order_no} принят: {items}.\nСумма: {total} ₽\nПункт выдачи: {point}, {point_address}\n"
          "Менеджер свяжется с вами и подтвердит наличие, цену и срок.", dict(templates.VARIABLES)),
    _code(BOT_PLACED, "Клиенту в бот: заказ оформлен у поставщика", "client", "client",
          "Сам, в бот покупателю (заказ из бота), когда заказ перешёл на «Заказ оформлен» или «Едет на точку»; один раз.",
          "Заказ №{order_no} оформлен у поставщика. Когда шины приедут в пункт выдачи, напишем здесь.", dict(templates.VARIABLES)),
    _code(BOT_ARRIVED, "Клиенту в бот: заказ на точке, можно забирать", "client", "client",
          "Сам, в бот покупателю (заказ из бота), когда заказ перешёл на «На точке»; один раз.",
          "Заказ №{order_no} приехал в пункт выдачи, можно забирать.\nАдрес: {point}, {point_address}\n{point_map}", dict(templates.VARIABLES)),
    _code(BOT_DONE, "Клиенту в бот: заказ выдан", "client", "client",
          "Сам, в бот покупателю (заказ из бота), когда заказ перешёл на «Выполнено»; один раз.",
          "Заказ №{order_no} выдан. Спасибо за покупку!", dict(templates.VARIABLES)),
    _code(BOT_CANCELLED, "Клиенту в бот: заказ отменён", "client", "client",
          "Сам, в бот покупателю (заказ из бота), когда заказ перешёл на «Отмена» после включения этого текста; один раз. По умолчанию выключено "
          "(включить здесь или в «Подключения → Боты → Ответы и заказ»).",
          "Заказ №{order_no} отменён. Если это ошибка или нужны другие шины, напишите сюда.", dict(templates.VARIABLES)),
    _code(RESERVE_ASK, "Точке: заказ ещё на точке? (последний день резерва)", "manager", "point",
          "В последний день резерва, в начале рабочего дня, в ВК точки. Ответ точки читается: «выдал N» или «на точке N». "
          "Точке в панели вопрос показывается на «Рабочем месте» своими словами, этот текст туда не идёт.",
          "Заказ №{order_label} ({order_summary}) ещё на точке? Ответьте «выдал {order_label}» или «на точке {order_label}».",
          dict(_LABEL, order_summary="Клиент и размеры шин"), keep=("выдал {order_label}", "на точке {order_label}")),
    _code(ASK_NUMBER, "Менеджеру: нет номера заказа WebMIM", "manager", "manager",
          "В последний день резерва, если у заказа нет номера WebMIM, один раз ответственному.",
          "Укажите номер заказа WebMIM по заказу {order_no} ({client})",
          {"order_no": "Номер заказа в панели", "client": "Клиент (имя, иначе телефон)"}),
    _code(MOVED_NOTE, "Точке и офису: заказ переведён на «На ОТХ»", "manager", "point",
          "Не отправляется с 10.11.2026: точке о переводе на «На ОТХ» не пишем (решение администратора).",
          "Заказ №{order_label} переведён на «На ОТХ»: клиент не ответил на напоминание о сроке резерва", dict(_LABEL)),
    _code(CALL_CLIENT, "Ответственному: позвонить клиенту (заказ ушёл на ОТХ)", "manager", "manager",
          "Сам, когда за 8 часов после напоминания о сроке резерва клиент не написал «забрал», «продлить» или «отказ» и заказ перешёл на «На ОТХ»; ответственному заказа.",
          "Позвонить клиенту: заказ №{order_label} переведён на «На ОТХ», клиент не ответил на напоминание о сроке резерва. {line} — {link}",
          dict(_LABEL, line="Позиции и количество, сумма, дата заказа, резерв до, точка, теги", link="Ссылка на заказ в панели")),
    _code(AGREE_DUE, "Ответственному: нужно согласовать на возврат (6 дней 12 часов на ОТХ)", "manager", "manager",
          "Сам, один раз за пребывание на ОТХ: через 6 дней 12 часов или при переходе на «Согласование возврата» на 7-й день, что раньше; ответственному заказа.",
          "Нужно согласовать на возврат: заказ №{order_label} (точка «{point}») на ОТХ с {since} — {link}",
          dict(_LABEL, point="Точка", since="Дата входа на ОТХ", link="Ссылка на заказ в панели")),
    _code(HANDOVER_REMIND, "Точке: передать шины на возврат (дата прошла)", "manager", "point",
          "Сам, с 08:59 в каждый следующий понедельник, среду и пятницу, пока точка не отметит передачу; один раз в день.",
          "Заказ №{order_label}: шины нужно передать поставщику (водителю), дата возврата была {date}. Когда отдадите, нажмите «Подписал акт и отдал» на «Рабочем месте» (в ВК напишите: №{order_label} возврат отдал подтверждаю).",
          dict(_LABEL, date="Согласованная дата возврата")),
    _code(RETURN_STATUS, "Точке в ВК: заказ на возврат", "manager", "point",
          "Сам, когда заказ перешёл на «Согласование возврата»; только точке в ВК (в панели это видно на «Рабочем месте»).",
          "Заказ №{order_label}: статус «Согласование возврата». Шины сняты с продажи, поставщику пока не отдавайте.", dict(_LABEL)),
    _code(RETURN_ASK, "Точке в ВК: вопрос 7-го дня", "manager", "point",
          "Вместе со статусом на 7-й день на ОТХ, только точке в ВК. Ответ точки читается: «выдал N» или «на точке N».",
          "Заказ выдали или он на точке? Ответьте «выдал {order_label}» или «на точке {order_label}».", dict(_LABEL),
          keep=("выдал {order_label}", "на точке {order_label}")),
    _code(RETURN_AGREED, "Точке в ВК: возврат согласован", "manager", "point",
          "Сам, когда офис согласовал возврат и указал дату; только точке в ВК.",
          "Заказ №{order_label}: Согласовано на возврат, передать поставщику (водителю) {date}. Когда отдадите, напишите: №{order_label} возврат отдал подтверждаю.",
          dict(_LABEL, date="Дата возврата"), keep=("№{order_label} возврат отдал подтверждаю",)),
    _code(UNAGREED, "Точке: возврат поставщику отменён", "manager", "point",
          "Когда администратор или партнёр нажал «Отменить согласование» возврата в заказе.",
          "Возврат по заказу №{order_label} поставщику отменён, шины остаются на точке", dict(_LABEL)),
    _code(UNTOLD_POINT, "Точке: клиенту не сообщили, что шины на точке", "manager", "point",
          "Раз в сутки, если «можно забирать» не ушло клиенту за 30 минут; только точке по заказу её собственного аккаунта Авито.",
          "Заказ №{order_label}: клиенту не сообщили, что шины на точке — {why}. Напишите клиенту в чате Авито.",
          dict(_LABEL, why="Причина (почему не ушло)")),
)
BY_KEY = {t["key"]: t for t in TEXTS}
NAMES = frozenset(t["name"] for t in TEXTS)
CODE_NAMES = frozenset(t["name"] for t in TEXTS if t["kind"] == "code")       # their rows are not templates of the rules


def enabled(conn, key: str) -> bool:
    """«Отправлять / Выключено» (the owner 2026-12-04, ТЗ 108): False while the owner switched the text off — it then goes to nobody (no VK,
    no Avito, no task with its text); the work of the order (stages, marks, money, the reading of the point's answers) stays as it is.
    Every text is on until switched off, except DEFAULT_OFF (off until switched on)."""
    item = entry(key)
    value = store.get_state(conn, OFF_KEY % item["key"])
    if item["key"] in DEFAULT_OFF:
        return value == "0"
    return value != "1"


def enabled_name(conn, name) -> bool:
    """`enabled` of the text of that template name (a rule's message, a task's title); a name that is not one of the texts here is on."""
    found = next((t for t in TEXTS if t["name"] == str(name or "").strip()), None)
    return found is None or enabled(conn, found["key"])


OFF_RESULT = "сообщение выключено в «Шаблонах сообщений»"     # the line of a task skipped / a send refused because of it


def switch(conn, key: str, on: bool, who: str, now: str) -> bool:
    """Turns the text on or off; the journal of actions gets who, which and on/off. False when it already was so. Commits."""
    item = entry(key)
    if enabled(conn, key) == bool(on):
        return False
    if on and item["key"] in DEFAULT_OFF:
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (OFF_KEY % item["key"], "0"))
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (ON_AT_KEY % item["key"], str(now)[:19]))
    elif on:
        conn.execute("DELETE FROM app_state WHERE key = ?", (OFF_KEY % item["key"],))
    else:
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (OFF_KEY % item["key"], "1"))
    store.write_audit(conn, now, who, SWITCHED, {"name": item["name"], "on": bool(on)})
    return True


def taken(name) -> bool:
    """The name is one of the texts here: a template of the rules may not take it (it would become the system's text)."""
    return str(name or "").strip() in NAMES


def entry(key: str) -> dict:
    found = BY_KEY.get(str(key or ""))
    if found is None:
        raise OrderError("Такого шаблона нет.")
    return found


def _row(conn, item: dict):
    return conn.execute("SELECT id, body FROM order_template WHERE name = ? AND audience = ? ORDER BY id LIMIT 1",
                        (item["name"], item["audience"])).fetchone()


def body(conn, key: str) -> str:
    """The text as it goes now: the owner's version if there is one (not a retired sample kept word for word), else the default."""
    item = entry(key)
    row = _row(conn, item)
    return row[1] if row and row[1] not in templates.RETIRED.get(item["name"], ()) else item["default"]


def text(conn, key: str, **values) -> str:
    """A «code» text filled with the values the caller gives (a variable without a value becomes empty)."""
    return templates.PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), "")), body(conn, key))


def listing(conn) -> List[dict]:
    """Every entry with the text it has now and whether the owner changed it."""
    shown = []
    for item in TEXTS:
        now = body(conn, item["key"])
        off = item["needs_row"] and _row(conn, item) is None             # the sender has no row of that name: nothing goes
        shown.append(dict(item, body=now, changed=now != item["default"], to_name=TO[item["to"]], off=off, enabled=enabled(conn, item["key"])))
    return shown


def check(item: dict, value) -> tuple:
    """(the cleaned text, warnings). Refused (OrderError): empty, too long, a variable the text cannot have."""
    value = str(value or "").replace("\r\n", "\n").strip()
    if not value or len(value) > templates.MAX_BODY:
        raise OrderError("Текст шаблона: от 1 до %d знаков." % templates.MAX_BODY)
    unknown = sorted({m for m in templates.PLACEHOLDER.findall(value) if m not in item["variables"]})
    if unknown:
        raise OrderError("Неизвестная подстановка: %s. В этом шаблоне можно: %s." % (
            ", ".join("{%s}" % u for u in unknown), ", ".join("{%s}" % v for v in item["variables"])))
    lost = [w for w in item["keep"] if w.lower() not in value.lower()]
    warnings = ["В тексте нет «%s»: ответ точки читается по этим словам, без них точка может ответить не так." % "», «".join(lost)] if lost else []
    gone = [w for w in item.get("needs", ()) if w not in value]
    if gone:
        warnings.append("В тексте нет %s: такой текст клиенту не уйдёт, менеджеру будет ставиться задача." % ", ".join(gone))
    return value, warnings


def save(conn, key: str, value, who: str, now: str) -> List[str]:
    """The owner's text of the entry (its row of order_template is made when there is none). Returns the warnings; the journal of actions
    gets who, which and before → after."""
    item = entry(key)
    value, warnings = check(item, value)
    was, row = body(conn, key), _row(conn, item)
    if value == was and (row is not None or not item["needs_row"]):      # «Сохранить» of a missing row makes it: the message goes again
        return warnings
    if row is None:
        conn.execute("INSERT INTO order_template (name, audience, body) VALUES (?,?,?)", (item["name"], item["audience"], value))
    else:
        conn.execute("UPDATE order_template SET body = ? WHERE id = ?", (value, row[0]))
    audit(conn, who, now, {"name": item["name"], "from": was, "to": value, "added": row is None and item["needs_row"]})
    return warnings


def reset(conn, key: str, who: str, now: str) -> bool:
    """«Вернуть исходный текст»: the default again (the row stays, a rule may use it). False when it already was."""
    item = entry(key)
    was, row = body(conn, key), _row(conn, item)
    if row is None or row[1] == item["default"]:
        return False
    conn.execute("UPDATE order_template SET body = ? WHERE id = ?", (item["default"], row[0]))
    audit(conn, who, now, {"name": item["name"], "from": was, "to": item["default"], "reset": True})
    return True


def audit(conn, who: str, now: str, detail: dict) -> None:
    """A change of a text in the journal of actions: {"name", "from", "to"} (+ "reset" / "deleted"); commits."""
    store.write_audit(conn, now, who, CHANGED, detail)


def example_order(conn, order_id=None) -> Optional[dict]:
    """The order the preview fills the text with: the one asked for (OrderError when there is none), else the newest with a position."""
    from . import orders
    if order_id is None:
        row = conn.execute("SELECT id FROM order_card WHERE id IN (SELECT order_id FROM order_item WHERE qty >= 1) ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        order_id = row[0]
    return orders.get_card(conn, order_id)


def preview(conn, key: str, value, card: Optional[dict], now: Optional[str] = None) -> dict:
    """«Предпросмотр» (the owner 2026-12-01): the text as it would read for the order `card`, never sent. The order's variables get its values;
    a value of the sender's own (a price, a link, the why of a point's text) is shown as «[what it is]». Returns {"text", "unknown": variables
    the text cannot have, "missing": the order's values it lacks (such a message does not go by itself), "order": its number or ""}."""
    item = entry(key)
    body_now = str(value if value is not None else body(conn, key)).replace("\r\n", "\n")
    used = list(dict.fromkeys(templates.PLACEHOLDER.findall(body_now)))
    unknown = [u for u in used if u not in item["variables"]]
    data = templates.values(conn, card, now) if card is not None else {}
    missing: List[str] = []

    def put(match):
        name = match.group(1)
        if name not in item["variables"]:
            return match.group(0)
        if name in templates.VARIABLES and card is not None:
            if data.get(name) or name in templates.OPTIONAL:
                return data.get(name) or ""
            label = templates.VARIABLES[name]
            if label not in missing:
                missing.append(label)
            return "[%s]" % label
        return "[%s]" % item["variables"][name]
    return {"text": templates.PLACEHOLDER.sub(put, body_now), "unknown": unknown, "missing": missing,
            "order": str(card["id"]) if card is not None else ""}
