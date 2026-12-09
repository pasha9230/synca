"""How a row of the bell and of «Уведомления» reads (the owner 2026-12-04): a plain title of the event, its details (the order, the client,
the point, the date), a short «что сделать» and a link that opens exactly that event in the order (its record of the journal lit, the
part of the card it is about opened). Only the showing: the records of the journal keep their text with its service marks («[резерв:…]»,
the logins the alert went to), which the logic needs (order_reserve._done looks them up); nothing here writes, nothing decides when a
record is made. A text this module does not know is still shown, cleaned of the marks, under a title by its kind."""
from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional
from urllib.parse import quote

MARK = re.compile(r"\s*\[резерв:[^\]\n]*\]")                      # «[резерв:before:2026-12-04]», «[резерв:нет-номера]» (order_reserve, order_merge): never shown
SERVICE_KINDS = ("reserve", "notify", "handoff", "point", "rule")    # the system writes the logins an alert went to there; a person's note, a
                                                                   # client's words and the rest are shown as written (the review 04.12)
RESERVE_END = re.compile(r"\[резерв:(before|due):(\d{4}-\d{2}-\d{2})\]")
QUOTED = re.compile(r"^Менеджеру: «(.*)»: .*$", re.S)               # order_reserve._ask_number: the text, then where it went
SPACES = re.compile(r"[ \t]+")
LOGINS = re.compile(r"\s*\((?:[a-z][a-z0-9_.@-]*(?:; повтор [а-я ]+)?(?:,\s*)?)+\)")   # «(zmanager7, demo1)»: the logins an alert went to
UNSEEN = re.compile(r"(не открыла оповещение за \d+ минут):.*$", re.S)    # order_notify: then where the alert went instead, not for the person
FOCUS = ("reserve", "items", "wants", "webmim", "intercity")        # the parts of the card a link may open (order_card.html: data-focus)

# (kind, the start of the text or a regex) -> (title, what to do, the part of the card); the first one that fits wins
RULES = [
    ("reserve", "Нужно согласовать на возврат", "Нужно согласовать возврат с поставщиком",
     "Согласуйте возврат с поставщиком и отметьте дату в заказе.", ""),
    ("reserve", "7-й день на ОТХ", "7-й день на ОТХ: заказ не переведён на возврат",
     "Переведите заказ на согласование возврата вручную.", ""),
    ("reserve", "Задача возврата не поставлена", "Задача возврата не поставлена", "Поставьте задачу возврата вручную.", ""),
    ("reserve", "Менеджеру:", "Нет номера заказа WebMIM", "Впишите номер заказа WebMIM в карточку заказа.", "webmim"),
    ("reserve", "Точку не спросить", "Точку не удалось спросить о заказе", "Узнайте у точки, забрал ли клиент заказ.", "reserve"),
    ("reserve", re.compile(r"^Точка «.*» не ответила до конца рабочего дня"), "Точка не ответила, забрал ли клиент заказ",
     "Узнайте у точки, забрал ли клиент заказ.", "reserve"),
    ("reserve", "Неизвестно, ушёл ли вопрос точке", "Вопрос точке мог не дойти", "Узнайте у точки, забрал ли клиент заказ.", "reserve"),
    ("reserve", "Позвонить клиенту", "Позвоните клиенту", "Позвоните клиенту и отметьте итог в заказе.", "reserve"),
    ("reserve", "Клиенту «", "Напоминание о резерве не отправлено", "Клиент недавно писал в чат: ответьте ему сами.", "reserve"),
    ("reserve", re.compile(r"^Клиент .* ответил на напоминание о сроке резерва"), "Резерв не продлён автоматически",
     "Поставьте новую крайнюю дату резерва в заказе.", "reserve"),
    ("reserve", re.compile(r"на «.*» заказ не перевести"), "Заказ не переведён на ОТХ", "Переведите заказ вручную.", ""),
    ("reserve", "Чаты аккаунта Авито не читаются", "Не видно ответа клиента о резерве", "Свяжитесь с клиентом: продлить резерв или отказ.",
     "reserve"),
    ("point", ("Точка отдала шины поставщику (возврат)", "Точка отдала шины с ОТХ поставщику по акту МХ-3"), "Точка вернула шины поставщику",
     "Заполните сумму возврата и переведите заказ на этап возврата.", ""),
    ("point", re.compile(r"^Точка «.*» отметила отказ клиента"), "Отказ клиента: заказ не переведён", "Переведите заказ вручную.", ""),
    ("point", "Отказ клиента на точке", "Клиент отказался от заказа на точке", "Проверьте заказ и нажмите «Разобрался».", ""),
    ("point", "Клиент не пришёл за заказом", "Клиент не пришёл за заказом",
     "Свяжитесь с клиентом: продлить резерв (новая дата в заказе) или отказ.", "reserve"),
    ("point", "Точка ответила после конца рабочего дня", "Точка ответила поздно: заказ ещё на точке", "Проверьте срок резерва.", "reserve"),
    ("point", re.compile(r"^Точка «.*» отменила отметку"), "Точка отменила свою отметку", "Проверьте этап заказа.", ""),
    ("point", re.compile(r"курьеру ТК.*трек-номер не внесён"), "Нет трек-номера отправки", "Внесите трек-номер в заказ.", "intercity"),
    ("handoff", "Клиент хочет заказать шины", "Точка передала клиента", "Возьмите клиента в работу: проверьте и предложите шины.", ""),
    ("handoff", re.compile(r"отменила передачу клиента"), "Точка отменила передачу клиента", "Брать клиента в работу не нужно.", ""),
    ("handoff", "Клиента с точки не взяли в работу", "Клиента с точки не взяли в работу вовремя", "Возьмите клиента в работу сейчас.", ""),
    ("handoff", "Проверьте телефон", "Проверьте телефон клиента", "Сверьте телефон и впишите его в заказ.", ""),
    ("handoff", "Точка передала телефон", "Похоже, этот клиент уже есть в заказах", "Проверьте, не тот же ли это клиент.", ""),
    ("notify", "Оповещение не отправлено", "Оповещение сотруднику не доставлено", "Проверьте заказ и подключения сотрудника.", ""),
    ("notify", re.compile(r"^Точка «.*» не открыла оповещение"), "Точка не открыла оповещение", "Позвоните точке.", ""),
    ("notify", "Клиенту не сообщили, что шины на точке", "Клиенту не сообщили, что шины на точке",
     "Напишите или позвоните клиенту: шины можно забирать.", ""),
    ("rule", "Задача не подготовлена", "Автодействие не выполнено", "Проверьте правило этапа и сделайте шаг вручную.", ""),
    ("rule", "Просьба об отзыве", "Просьба об отзыве не отправлена", "При желании попросите отзыв вручную.", ""),
    ("rule", re.compile(r": ошибка"), "Автодействие не выполнено", "Сделайте шаг вручную.", ""),
    ("sale", "Продажа не записана автоматически", "Продажа не записана", "Запишите продажу в заказе вручную.", ""),
    ("sale", "Продажа сторнирована", "Продажа отменена (сторно)", "Проверьте, верно ли заказ ушёл с этапа.", ""),
    ("refused", "Перевод не выполнен", "Этап заказа не сменён", "Исправьте причину и переведите заказ снова.", ""),
    (("chat", "autosend"), "Позиция не", "Позиция не отправлена клиенту", "Отправьте клиенту вручную в чате.", "items"),
    (("chat", "autosend"), "Фото клиенту не", "Фото не отправлено клиенту", "Отправьте фото вручную в чате.", ""),
    (("chat", "autosend"), ("Сообщение клиенту не", "Автосообщение клиенту не"), "Сообщение клиенту не отправлено",
     "Напишите клиенту вручную.", ""),
    ("chat", re.compile(r"^Сообщение клиенту «[^»]*» не отправлено"), "Сообщение клиенту не отправлено", "Напишите клиенту вручную.", ""),
    ("chat", re.compile(r"^Сообщение точке «[^»]*» не отправлено"), "Сообщение точке не отправлено", "Напишите точке вручную.", ""),
    (("chat", "autosend"), "Автосообщение клиенту", "Автосообщение клиенту ждёт", "Проверьте задачу по автосообщению.", ""),
    (("chat", "autosend"), "Клиент написал после закрытия", "Клиент написал после закрытия заказа", "Ответьте клиенту в чате.", ""),
    ("field", "Конфликт: «Выполнено» без позиций", "«Выполнено» без позиций не поставлено", "Добавьте позиции и переведите заказ.", "items"),
    ("field", "Вернули поставщику без согласования", "Возврат без согласования", "Проверьте причину возврата.", ""),
    ("field", "Создавший user удален", "Ответственный заменён", "Проверьте, кто ведёт заказ.", ""),
    ("field", "Возврат поставщику отменён", "Возврат поставщику отменён", "Проверьте остаток шин.", ""),
    ("field", "Заказ удалён после приезда шин", "Удалён заказ, шины которого приехали", "Решите судьбу шин: возврат или продажа с ОТХ.", ""),
    ("field", "Шины с ОТХ взяты не полностью", "Шины с ОТХ взяты не полностью", "Проверьте заказ, не оформляйте его в WebMIM.", "items"),
    ("field", "Задача возврата закрыта", "Шины не вернулись в продажу", "Верните шины в продажу вручную.", ""),
    ("sheet", "Нужно действие", "Заказ не записан в Google-таблицу", "Проверьте «Подключения → Google-таблица».", ""),
    ("webmim", "", "WebMIM: нужно сверить", "Сверьте заказ с WebMIM.", "webmim"),
]
TITLES = {"reserve": "Резерв", "point": "Сообщение точки", "handoff": "Передача клиента", "notify": "Оповещение", "rule": "Автодействие",
          "sale": "Продажа", "refused": "Этап заказа не сменён", "chat": "Чат с клиентом", "autosend": "Автосообщение клиенту",
          "field": "Заказ", "item": "Позиции заказа", "sheet": "Google-таблица", "webmim": "WebMIM", "inbox": "Заказ точки не найден в панели",
          "question": "Вопрос точке", "return": "Возврат", "return_day": "Сегодня возврат",
          "chat_handover": "Точка передала клиента", "supplier_mail": "Письмо поставщику"}
ACTIONS = {"red": "Разберитесь и нажмите «Разобрался».", "yellow": "Откройте заказ и проверьте."}
INBOX_ACTION = "Добавьте заказ в панель или отметьте, что он не нужен."
CHAT_ACTION = "Ответьте клиенту в чате."
HANDOVER_ACTION = "Откройте чат и нажмите «Взять клиента»."
B2B_ACTION = "Откройте заказ и возьмите его в работу: переведите на следующий этап."


def _fits(rule, kind: str, text: str) -> bool:
    kinds, test = rule[0], rule[1]
    if kind not in ((kinds,) if isinstance(kinds, str) else kinds):
        return False
    if isinstance(test, re.Pattern):
        return bool(test.search(text))
    return text.startswith(test)


def _ru(day: str) -> str:
    try:
        return date.fromisoformat(day[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return day


def clean(text, names: Optional[Dict[str, str]] = None, kind: str = "") -> str:
    """The text for a person: no service marks «[резерв:…]»; in the records the system writes with logins (SERVICE_KINDS) the logins of the
    panel's people by their names (`names`: {login: name}) and the bare lists of logins left out. A note keeps its words (journal_text)."""
    text = MARK.sub("", str(text or ""))
    if kind not in SERVICE_KINDS:
        return SPACES.sub(" ", text).strip()
    for login, name in (names or {}).items():
        if login and name and login != name and len(login) >= 3:
            text = re.sub(r"(?<![\w@.-])%s(?![\w@-])" % re.escape(login), name, text)
    text = LOGINS.sub("", text)
    return SPACES.sub(" ", text).strip()


def journal_text(event: dict, names: Optional[Dict[str, str]] = None) -> str:
    """A record of the order journal as the card shows it: «Оповещение о конце резерва» by what happened (not where the alert went), the
    others cleaned (clean). The client's words (a chat record) are shown as written."""
    text = str(event.get("text") or "")
    if event.get("kind") in ("chat", "note"):                           # the client's words, a person's note: as written
        return text
    if event.get("kind") == "reserve":
        end = _reserve_end(text, str(event.get("at") or ""))
        if end:
            return "%s. %s Сотрудникам отправлено оповещение." % (end["title"], end["text"])
    return clean(text, names, str(event.get("kind") or ""))


def _reserve_end(text: str, at: str) -> Optional[dict]:
    """«Оповещение о конце резерва: <where it went> [резерв:before|due:<date>]» (order_reserve.check_reserves): the text after the colon is
    where the alert went (the logins, Telegram), never for the person; the mark says what happened."""
    if not text.startswith("Оповещение о конце резерва"):
        return None
    found = RESERVE_END.search(text)
    action = "Свяжитесь с клиентом: продлить резерв (новая дата в заказе) или отказ."
    if not found:
        return {"title": "Срок резерва подходит к концу", "text": "Проверьте крайнюю дату резерва.", "action": action, "focus": "reserve"}
    kind, until = found.groups()
    if kind == "before":
        return {"title": "Резерв заканчивается завтра", "text": "Крайняя дата резерва — %s." % _ru(until), "action": action, "focus": "reserve"}
    if until < (at or "")[:10]:
        return {"title": "Срок резерва истёк", "text": "Резерв закончился %s." % _ru(until), "action": action, "focus": "reserve"}
    return {"title": "Резерв заканчивается сегодня", "text": "Крайняя дата резерва — %s." % _ru(until), "action": action, "focus": "reserve"}


def describe(row: dict, names: Optional[Dict[str, str]] = None) -> dict:
    """{title, text, action, focus[, plain]} of one record (or computed row) of the bell. `text` is the record's own words without the marks; a row
    that already reads for a person (a point's question, «Входящие», a chat) keeps its title and text."""
    kind, raw, level = str(row.get("kind") or ""), str(row.get("text") or ""), row.get("level") or ""
    end = _reserve_end(raw, str(row.get("at") or "")) if kind == "reserve" else None
    if end:
        return end
    stored = raw                                                   # the rules read the record as written
    if kind == "reserve":
        quoted = QUOTED.match(raw)
        if quoted:
            raw = quoted.group(1)
    if kind == "notify":
        raw = UNSEEN.sub(r"\1.", raw)
    text = clean(raw, names, kind)
    if kind == "inbox":
        return {"title": TITLES["inbox"], "text": text, "action": INBOX_ACTION, "focus": ""}
    if kind == "b2b_new":                                          # b2b_orders.bell_rows
        return {"title": str(row.get("title") or "Новый B2B-заказ"), "text": text, "action": B2B_ACTION, "focus": ""}
    if kind == "chat_handover":                                    # order_alerts.handover_rows
        return {"title": TITLES["chat_handover"], "text": text, "action": HANDOVER_ACTION, "focus": ""}
    if row.get("chat_row") and not isinstance(row.get("id"), int) or kind == "chat" and row.get("urgent"):
        return {"title": row.get("title") or "Клиент ждёт ответа", "text": text, "action": CHAT_ACTION, "focus": ""}
    if kind in ("question", "return", "return_day"):
        return {"title": str(row.get("title") or TITLES[kind]), "text": text, "action": "", "focus": ""}
    for rule in RULES:
        if _fits(rule, kind, stored):
            return {"title": rule[2], "text": text, "action": rule[3], "focus": rule[4]}
    if kind == "chat":
        return {"title": row.get("title") or "Клиент написал", "text": text, "action": CHAT_ACTION, "focus": "", "plain": True}
    return {"title": TITLES.get(kind) or str(row.get("title") or "Событие заказа"), "text": text, "action": ACTIONS.get(level, ""), "focus": "",
            "plain": True}


def people_names(conn) -> Dict[str, str]:
    """{login: the name it is shown by} of the panel's people with a name (users.person_name), for clean()."""
    try:
        return {r[0]: r[1] for r in conn.execute("SELECT login, display_name FROM panel_user_role WHERE display_name != ''")}
    except Exception:                                                            # noqa: BLE001 - a name is never worth the bell
        return {}


def order_href(order_id: int, event_id=None, focus: str = "") -> str:
    """The order opened on this event: `ev` lights its record of the journal, `focus` opens the part of the card it is about (app.js)."""
    args = []
    if isinstance(event_id, int):
        args.append("ev=%d" % event_id)
    if focus in FOCUS:
        args.append("focus=%s" % quote(focus))
    return "/orders/%d%s%s" % (order_id, "?" + "&".join(args) if args else "", "#ev-%d" % event_id if isinstance(event_id, int) else "")


def details(order: Optional[dict], at: str) -> str:
    """«Заказ № 123 · Иван · точка «Юнона» · 04.12.2026»: what the row is about, never a login nor an account."""
    parts = []
    order = order or {}
    if order.get("label"):
        parts.append("Заказ № %s" % order["label"])
    if order.get("client"):
        parts.append(str(order["client"]))
    if order.get("point"):
        parts.append("точка «%s»" % order["point"])
    if at:
        parts.append(_ru(at))
    return " · ".join(parts)


def view(row: dict, names: Optional[Dict[str, str]] = None) -> dict:
    """The row of the bell / «Уведомления» as it reads: the description of its most important record (a group of one order: the first of
    its `rows`, red first), the texts of the others joined, its details and the link to the event. `row["order"]` (routes_alerts.with_orders)
    gives the details."""
    members: List[dict] = row.get("rows") or [row]
    first = describe(members[0], names)
    texts = []
    for member in members:
        shown = describe(member, names)
        named = shown["title"] != first["title"] and not shown.get("plain")      # a title by the kind only says nothing more than the text
        line = "%s: %s" % (shown["title"], shown["text"]) if named and shown["text"] else shown["title"] if named else shown["text"]
        if line and line not in texts:
            texts.append(line)
    more = sum(int(m.get("more") or 0) for m in members)       # by_order's «ещё N» counts its cut texts too: counted here once
    if len(texts) > 3:
        more += len(texts) - 3
        texts = texts[:3]
    href = row.get("href") or ""
    order_id = row.get("order_id")
    if order_id is not None and (not href or href == "/orders/%d" % order_id):
        href = order_href(order_id, members[0].get("id"), first["focus"])
    return {"title": first["title"], "text": " · ".join(texts), "action": first["action"], "more": more, "href": href,
            "details": details(row.get("order"), str(row.get("at") or "")), "need": row.get("level") in ("red", "yellow")}
