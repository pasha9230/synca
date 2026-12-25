"""Письма поставщику MIM с почты администратора (Gmail) — владелец 2026-12-08, п. 10.

«Подключения → Почта» (mail_book, владелец 2026-12-09): несколько ящиков Gmail (у каждого свой пароль приложения — секрет панели,
зашифрован), справочник адресатов, значения по умолчанию для каждого раздела. «Проверить» — только вход на smtp.gmail.com:587
(STARTTLS), без письма. Отправитель и получатели выбираются везде одной функцией mail_book.choice. Без настройки письма не уходят.

«Настройки заказов → Письма поставщику»: шаблоны (тема + текст с переменными заказа, «Отправлять / Выключено»): заявка на заказ,
корректировка заказа, возврат / согласование возврата, вопрос по позиции; письмо «Списание КМ» — тот же шаблон, что в «Списание КМ →
Расписание и отправка» (km_auto: одно место правки), с файлом вложением.

Отправка — только человеком: из карточки заказа «Написать поставщику» (шаблон → предпросмотр, текст можно поправить → «Отправить») и из
«Списание КМ → файл» «Отправить файл письмом» (окно подтверждения); после письма с файлом КМ файл сам получает «Отправил»
(send_km_file; так же — автоотправка по расписанию, если её включили в «Списание КМ»). Каждое письмо — строка `supplier_mail` (раздел «Письма поставщику»:
отправлено / ошибка, «Повторить») и запись в журнале заказа. `send_supplier_mail` — для автодействий («Тик-Так»): здесь ни к чему не
подключена, сама писем не шлёт.

Входящие ответы MIM (IMAP) — следующий шаг, здесь нет.
"""
from __future__ import annotations

import re
import smtplib
import socket
import sqlite3
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Dict, List, Optional, Tuple

from . import mail_book, store

KIND = "mail"                                   # connection / secret kind, owner 0
SECRET = "app_password"
HOST, PORT, TIMEOUT = "smtp.gmail.com", 587, 20
SMTP = smtplib.SMTP                             # tests put a fake here: no real mail ever leaves a test
MAIL_MAX, SUBJECT_MAX, BODY_MAX = 120, 200, 5000
EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+")
SENT, ERROR = "sent", "error"
STATUS_NAMES = {SENT: "отправлено", ERROR: "ошибка"}
EVENT_KIND = "supplier_mail"                    # the kind of the order's journal record (alert_view.TITLES: «Письмо поставщику»)
ACTION_TEMPLATE = "supplier_mail_template"
ACTION_SENT = "supplier_mail_sent"
AUTO = "авто"
XLSX = ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
KM = "km"

ITEMS_VAR = "items_supplier"
VARIABLES: Dict[str, str] = {
    "order_label": "Номер заказа: WebMIM, если есть, иначе панели", "webmim_number": "Номер заказа WebMIM", "order_no": "Номер заказа панели",
    "transfer_number": "Номер перемещения", ITEMS_VAR: "Позиции для поставщика (код, кол-во, без цен)", "point": "Точка",
    "point_address": "Адрес точки", "delivery_date": "Дата доставки", "order_date": "Дата оформления", "client_name": "Клиент",
    "client_phone": "Телефон клиента"}
TEMPLATES = (
    {"key": "order", "name": "Заявка на заказ", "when": "Новый заказ поставщику.",
     "subject": "Заявка на заказ {order_label}",
     "body": "Добрый день!\n\nПрошу оформить заказ {order_label}:\n\n{items_supplier}\n\nПункт выдачи: {point}, {point_address}.\n\nСпасибо!"},
    {"key": "correction", "name": "Корректировка заказа", "when": "Изменился состав или данные заказа.",
     "subject": "Корректировка заказа {order_label}",
     "body": "Добрый день!\n\nПо заказу {order_label} нужна корректировка. Актуальный состав:\n\n{items_supplier}\n\nСпасибо!"},
    {"key": "return", "name": "Возврат / согласование возврата", "when": "Нужно согласовать возврат шин поставщику.",
     "subject": "Согласование возврата по заказу {order_label}",
     "body": "Добрый день!\n\nПрошу согласовать возврат по заказу {order_label}:\n\n{items_supplier}\n\nТочка: {point}, {point_address}.\n\nСпасибо!"},
    {"key": "question", "name": "Вопрос по позиции", "when": "Вопрос по позиции заказа (перед отправкой допишите вопрос).",
     "subject": "Вопрос по заказу {order_label}",
     "body": "Добрый день!\n\nВопрос по заказу {order_label}:\n\n{items_supplier}\n\nВопрос: "},
)
BY_KEY = {t["key"]: t for t in TEMPLATES}
KM_NAME = "Списание КМ (файл вложением)"
# «Работа с поставщиком → Возвраты» (supplier_returns, the owner 2026-12-24): ONE letter of a point about all its returns — the agreement and
# the day the supplier takes the tyres. Its own words: the point and the list of the orders, not one order's.
RETURNS = "returns"
RETURNS_VARS: Dict[str, str] = {
    "point": "Точка", "point_address": "Адрес точки", "orders_list": "Заказы на возврат с позициями (без цен)",
    "orders_count": "Сколько заказов", "pickup_date": "Ближайший день забора (пн, ср, пт)"}
RETURNS_ITEM = {"key": RETURNS, "name": "Возвраты точки: согласование и забор", "when": "«Работа с поставщиком → Возвраты»: одно письмо по точке "
                "о всех её возвратах (черновик собирается сам, отправляете вы).",
                "subject": "Согласование возврата и забора: точка {point}",
                "body": "Добрый день!\n\nПрошу согласовать возврат и забор шин с точки {point} ({point_address}), заказов: {orders_count}.\n\n"
                        "{orders_list}\n\nЗабор удобен {pickup_date}. Подтвердите, пожалуйста, дату.\n\nСпасибо!"}
CUSTOM_PREFIX = "c"                                 # the key of an own template: c1, c2… (never given again)
NAME_MAX = 80
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


class MailError(ValueError):
    """A refused setting or letter; the text is for the person."""


# ---- «Подключения → Почта» (the boxes and the book: mail_book) -----------------------------------------------------------------------

def lacking(conn, purpose: str = "order", use: Optional[str] = None, point_id=None) -> List[str]:
    """Why a letter of this section cannot go with its defaults (empty: ready)."""
    return mail_book.choice(conn, purpose, use=use, point_id=point_id)["problems"]


def ready(conn, purpose: str = "order") -> bool:
    return not lacking(conn, purpose)


def _open(address: str, password: str):
    """A logged-in SMTP session of Gmail (STARTTLS); MailError with the person's words on any failure."""
    try:
        smtp = SMTP(HOST, PORT, timeout=TIMEOUT)
    except (OSError, smtplib.SMTPException) as err:
        raise MailError("Нет связи с Gmail (%s). Попробуйте позже." % type(err).__name__) from None
    try:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(address, password)
    except smtplib.SMTPAuthenticationError:
        _close(smtp)
        raise MailError("Gmail не принял ящик %s или пароль приложения. Создайте новый пароль приложения (подсказка под полем пароля) "
                        "и впишите его." % address) from None
    except (OSError, smtplib.SMTPException, socket.timeout, UnicodeError) as err:
        _close(smtp)
        raise MailError("Gmail не ответил на вход (%s). Попробуйте позже." % type(err).__name__) from None
    return smtp


def _close(smtp) -> None:
    try:
        smtp.quit()
    except Exception:                                   # noqa: BLE001 — the session is over anyway
        try:
            smtp.close()
        except Exception:                               # noqa: BLE001
            pass


def _password(conn, box, sender_id) -> str:
    try:
        return mail_book.password(conn, box, sender_id)
    except mail_book.BookError as err:
        raise MailError(str(err)) from None


def check(conn, box, sender_id) -> str:
    """«Проверить» of a box: only the sign-in (no letter). Returns the words of success; MailError otherwise."""
    s = mail_book.sender(conn, sender_id)
    if s is None:
        raise MailError("Такого ящика нет.")
    if not s["has_password"]:
        raise MailError("Сначала впишите пароль приложения ящика %s и нажмите «Сохранить»." % s["address"])
    _close(_open(s["address"], _password(conn, box, s["id"])))
    return "%s: вход в Gmail выполнен (письмо не отправлялось)" % s["address"]


# ---- the templates ----------------------------------------------------------------------------------------------------------------------

def _row(conn, key: str):
    return conn.execute("SELECT subject, body, enabled FROM supplier_mail_template WHERE key = ?", (key,)).fetchone()


def enabled(conn, key: str) -> bool:
    key = str(key or "")
    if key not in BY_KEY and key not in (KM, RETURNS):
        own = _own_row(conn, key)
        return own is not None and bool(own[3])
    row = _row(conn, key)
    return row is None or bool(row[2])


def template(conn, key: str) -> dict:
    """The template as it goes now: the owner's subject and text, else the default; KM — those of «Списание КМ» (km_auto)."""
    if key == KM:
        from . import km_auto
        s = km_auto.settings(conn)
        return {"key": KM, "name": KM_NAME, "when": "«Списание КМ → файл» → «Отправить файл письмом».", "subject": s["mail_subject"],
                "body": s["mail_body"], "enabled": enabled(conn, KM), "changed": False, "km": True, "group": False, "custom": False,
                "variables": {v: "" for v in km_auto.VARS}}
    key = str(key or "")
    item = BY_KEY.get(key) or (RETURNS_ITEM if key == RETURNS else None)
    if item is None:
        own = _own_row(conn, key)
        if own is None:
            raise MailError("Такого шаблона письма нет.")
        return {"key": key, "name": own[0], "when": "Свой шаблон.", "subject": own[1], "body": own[2], "enabled": bool(own[3]),
                "default_subject": own[1], "default_body": own[2], "changed": False, "km": False, "group": False, "custom": True,
                "variables": VARIABLES}
    row = _row(conn, key)
    subject = row[0] if row and row[0] else item["subject"]
    body = row[1] if row and row[1] else item["body"]
    return dict(item, subject=subject, body=body, enabled=row is None or bool(row[2]), default_subject=item["subject"], default_body=item["body"],
                changed=(subject, body) != (item["subject"], item["body"]), km=False, group=key == RETURNS, custom=False,
                variables=RETURNS_VARS if key == RETURNS else VARIABLES)


def _own_row(conn, key: str):
    """(name, subject, body, enabled) of an own template not deleted; None otherwise."""
    if not key.startswith(CUSTOM_PREFIX) or not key[1:].isdigit():
        return None
    return conn.execute("SELECT name, subject, body, enabled FROM supplier_mail_template WHERE key = ? AND custom = 1 AND deleted = 0",
                        (key,)).fetchone()


def own_keys(conn) -> List[str]:
    return [r[0] for r in conn.execute("SELECT key FROM supplier_mail_template WHERE custom = 1 AND deleted = 0 ORDER BY CAST(SUBSTR(key, 2) AS INTEGER)")]


def order_listing(conn) -> List[dict]:
    """The templates of ONE order (the card's «Написать поставщику», the action «Письмо поставщику» of «Тик-Так»): the built-in and the own ones."""
    return [template(conn, t["key"]) for t in TEMPLATES] + [template(conn, k) for k in own_keys(conn)]


def is_order_template(conn, key) -> bool:
    key = str(key or "")
    return key in BY_KEY or _own_row(conn, key) is not None


def listing(conn) -> List[dict]:
    return order_listing(conn) + [template(conn, RETURNS), template(conn, KM)]


def names(conn) -> Dict[str, str]:
    """key → name of every template ever (the deleted own ones too: the list of letters and the automatic actions keep their names)."""
    out = {t["key"]: t["name"] for t in TEMPLATES}
    out.update({RETURNS: RETURNS_ITEM["name"], KM: KM_NAME})
    out.update({r[0]: (r[1] or r[0]) + (" (удалён)" if r[2] else "") for r in conn.execute(
        "SELECT key, name, deleted FROM supplier_mail_template WHERE custom = 1")})
    return out


def _clean(subject, body) -> Tuple[str, str]:
    subject = " ".join(str(subject or "").split())
    body = str(body or "").replace("\r\n", "\n").strip()
    if not subject or len(subject) > SUBJECT_MAX:
        raise MailError("Тема письма: от 1 до %d знаков." % SUBJECT_MAX)
    if not body or len(body) > BODY_MAX:
        raise MailError("Текст письма: от 1 до %d знаков." % BODY_MAX)
    return subject, body


def _check_vars(subject: str, body: str, allowed: Dict[str, str]) -> None:
    unknown = sorted({m for m in PLACEHOLDER.findall(subject + body) if m not in allowed})
    if unknown:
        raise MailError("Неизвестная подстановка: %s. Можно: %s." % (", ".join("{%s}" % u for u in unknown),
                                                                     ", ".join("{%s}" % v for v in allowed)))


def _clean_name(name) -> str:
    name = " ".join(str(name or "").split())
    if not name or len(name) > NAME_MAX:
        raise MailError("Название шаблона: от 1 до %d знаков." % NAME_MAX)
    return name


def save_template(conn, key: str, subject, body, now: str, author: str, name=None) -> bool:
    """The owner's subject and text (and the name of an own template); an unknown {variable} is refused. False when nothing changed."""
    item = template(conn, key)
    if item["km"]:
        raise MailError("Шаблон «Списание КМ» меняется в «Списание КМ → Расписание и отправка».")
    subject, body = _clean(subject, body)
    _check_vars(subject, body, item["variables"])
    if item["custom"]:
        name = item["name"] if name is None else _clean_name(name)
        if (name, subject, body) == (item["name"], item["subject"], item["body"]):
            return False
        conn.execute("UPDATE supplier_mail_template SET name = ?, subject = ?, body = ?, updated_at = ?, updated_by = ? WHERE key = ?",
                     (name, subject, body, now, author, key))
        store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": name, "do": "text", "from": item["subject"], "to": subject})
        conn.commit()
        return True
    if (subject, body) == (item["subject"], item["body"]):
        return False
    conn.execute("INSERT INTO supplier_mail_template (key, subject, body, enabled, updated_at, updated_by) VALUES (?,?,?,?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET subject = excluded.subject, body = excluded.body, updated_at = excluded.updated_at, "
                 "updated_by = excluded.updated_by", (key, subject, body, 1 if item["enabled"] else 0, now, author))
    store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": item["name"], "do": "text", "from": item["subject"], "to": subject})
    conn.commit()
    return True


def create_template(conn, name, subject, body, on: bool, now: str, author: str) -> str:
    """An own template of a letter about one order (the owner 2026-12-24): the name, the subject and the text with the variables of the
    order; it is offered in the card and in «Тик-Так» (the action «Письмо поставщику»). Returns its key."""
    name = _clean_name(name)
    subject, body = _clean(subject, body)
    _check_vars(subject, body, VARIABLES)
    if any(t["name"].lower() == name.lower() for t in listing(conn)):
        raise MailError("Шаблон «%s» уже есть: выберите другое название." % name)
    top = conn.execute("SELECT MAX(CAST(SUBSTR(key, 2) AS INTEGER)) FROM supplier_mail_template WHERE custom = 1").fetchone()[0] or 0
    key = "%s%d" % (CUSTOM_PREFIX, int(top) + 1)
    conn.execute("INSERT INTO supplier_mail_template (key, subject, body, enabled, updated_at, updated_by, name, custom, deleted) "
                 "VALUES (?,?,?,?,?,?,?,1,0)", (key, subject, body, 1 if on else 0, now, author, name))
    store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": name, "do": "new"})
    conn.commit()
    return key


def delete_template(conn, key: str, now: str, author: str) -> bool:
    """Only an own template; the built-in ones are changed or reset, never deleted. The letters sent keep its name."""
    item = template(conn, key)
    if not item["custom"]:
        raise MailError("Встроенный шаблон не удаляется: его можно выключить или вернуть исходный текст.")
    conn.execute("UPDATE supplier_mail_template SET deleted = 1, enabled = 0, updated_at = ?, updated_by = ? WHERE key = ?", (now, author, key))
    store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": item["name"], "do": "delete"})
    conn.commit()
    return True


def reset_template(conn, key: str, now: str, author: str) -> bool:
    item = template(conn, key)
    if item["km"] or item["custom"] or not item["changed"]:
        return False
    conn.execute("UPDATE supplier_mail_template SET subject = '', body = '', updated_at = ?, updated_by = ? WHERE key = ?", (now, author, key))
    store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": item["name"], "do": "reset"})
    conn.commit()
    return True


def switch(conn, key: str, on: bool, now: str, author: str) -> bool:
    item = template(conn, key)
    if item["enabled"] == bool(on):
        return False
    if item["custom"]:
        conn.execute("UPDATE supplier_mail_template SET enabled = ?, updated_at = ?, updated_by = ? WHERE key = ?", (1 if on else 0, now, author, key))
        store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": item["name"], "do": "on" if on else "off"})
        conn.commit()
        return True
    conn.execute("INSERT INTO supplier_mail_template (key, subject, body, enabled, updated_at, updated_by) VALUES (?,'','',?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                 (key, 1 if on else 0, now, author))
    store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": item["name"], "do": "on" if on else "off"})
    conn.commit()
    return True


# ---- the text of a letter ---------------------------------------------------------------------------------------------------------------

def _items(card: dict) -> str:
    from .orders import POINT_GOODS
    lines = []
    for i in card.get("items") or []:
        if int(i.get("qty") or 0) < 1:
            continue
        code = "" if i.get("goods_id") == POINT_GOODS else (i.get("code") or i.get("goods_id") or "")
        lines.append("%d. %s%s — %d шт" % (len(lines) + 1, i.get("name") or "", " (код %s)" % code if code else "", int(i["qty"])))
    return "\n".join(lines)


def values(conn, card: dict, now: Optional[str] = None) -> Dict[str, str]:
    from . import order_templates
    data = order_templates.values(conn, card, now)
    out = {k: str(data.get(k) or "") for k in VARIABLES if k != ITEMS_VAR}
    out[ITEMS_VAR] = _items(card)
    return out


def fill(text: str, data: Dict[str, str]) -> Tuple[str, List[str]]:
    """The text with the order's values; a value the order lacks becomes «[what it is]» (such a letter is not sent: `unfilled`)."""
    missing: List[str] = []

    def put(match):
        name = match.group(1)
        if name not in VARIABLES:
            return match.group(0)
        if data.get(name):
            return data[name]
        if VARIABLES[name] not in missing:
            missing.append(VARIABLES[name])
        return "[%s]" % VARIABLES[name]
    return PLACEHOLDER.sub(put, text), missing


def unfilled(text: str) -> List[str]:
    return [label for label in list(VARIABLES.values()) + list(RETURNS_VARS.values()) if "[%s]" % label in str(text or "")]


def fill_with(text: str, data: Dict[str, str], allowed: Dict[str, str]) -> Tuple[str, List[str]]:
    """fill() for another set of variables (the returns letter)."""
    missing: List[str] = []

    def put(match):
        name = match.group(1)
        if name not in allowed:
            return match.group(0)
        if data.get(name):
            return data[name]
        if allowed[name] not in missing:
            missing.append(allowed[name])
        return "[%s]" % allowed[name]
    return PLACEHOLDER.sub(put, text), missing


def draft(conn, key: str, card: dict, now: Optional[str] = None) -> dict:
    """The letter of the template for the order: {"subject", "body", "missing", "template"}."""
    item = template(conn, key)
    if item["km"]:
        raise MailError("Письмо «Списание КМ» отправляется из «Списание КМ → файл».")
    if item["group"]:
        raise MailError("Письмо о возвратах точки отправляется из «Работа с поставщиком → Возвраты».")
    data = values(conn, card, now)
    subject, miss1 = fill(item["subject"], data)
    body, miss2 = fill(item["body"], data)
    return {"subject": subject, "body": body, "missing": list(dict.fromkeys(miss1 + miss2)), "template": item}


def km_draft(conn, file_id: int) -> dict:
    """The letter «Списание КМ» of a file: the subject and text of km_auto with the file's values and the attachment."""
    from . import km_auto, km_files
    f = km_files.get_file(conn, file_id)
    if f is None or f["status"] not in (km_files.NEW, km_files.SENT):
        raise MailError("Файла нет или он ещё не готов.")
    got = km_files.file_data(conn, file_id)
    if not got:
        raise MailError("У файла нет данных: сформируйте его заново.")
    s, vals = km_auto.settings(conn), km_auto.values_of(f)
    return {"file": f, "subject": km_auto.fill(s["mail_subject"], vals), "body": km_auto.fill(s["mail_body"], vals), "attachment": got[0]}


# ---- sending ----------------------------------------------------------------------------------------------------------------------------

def _message(sender: str, to: List[str], cc: List[str], subject: str, body: str, attachment: Optional[Tuple[str, bytes]]) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1])
    msg.set_content(body)
    if attachment:
        msg.add_attachment(attachment[1], maintype=XLSX[0], subtype=XLSX[1], filename=attachment[0])
    return msg


def _deliver(conn, box, sender: dict, to: List[str], cc: List[str], subject: str, body: str, attachment=None) -> None:
    smtp = _open(sender["address"], _password(conn, box, sender["id"]))
    try:
        refused = smtp.send_message(_message(sender["address"], to, cc, subject, body, attachment))
    except smtplib.SMTPRecipientsRefused:
        raise MailError("Gmail не принял адреса получателей: %s." % ", ".join(to)) from None
    except (OSError, smtplib.SMTPException, UnicodeError) as err:
        raise MailError("Письмо не ушло: Gmail ответил ошибкой (%s)." % type(err).__name__) from None
    finally:
        _close(smtp)
    if refused:
        raise MailError("Gmail не принял адреса: %s." % ", ".join(sorted(refused)))


def _attachment(conn, km_file_id) -> Optional[Tuple[str, bytes]]:
    if not km_file_id:
        return None
    from . import km_files
    got = km_files.file_data(conn, int(km_file_id))
    if not got:
        raise MailError("Файл списания КМ больше не хранится: сформируйте его заново.")
    return got


def _journal(conn, order_id, now: str, author: str, name: str, ok: bool, to: str, error: str, mail_id: Optional[int] = None) -> None:
    """The letter in the journal of its order — and of every order a letter of a point names (supplier_mail_link)."""
    from . import orders
    ids = [int(order_id)] if order_id else []
    if mail_id:
        ids += [r[0] for r in conn.execute("SELECT order_id FROM supplier_mail_link WHERE mail_id = ? ORDER BY order_id", (mail_id,))
                if r[0] not in ids]
    text = ("Письмо поставщику «%s» отправлено на %s" % (name, to)) if ok else ("Письмо поставщику «%s» не отправлено: %s" % (name, error))
    for one in ids:
        orders.add_event(conn, one, now, author, EVENT_KIND, text, "green" if ok else "grey")


def send(conn, box, *, key: str, subject, body, now: str, author: str, purpose: str = "order", form=None, order_id: Optional[int] = None,
         km_file_id: Optional[int] = None, auto: bool = False, order_ids: Optional[List[int]] = None, point_id=None) -> dict:
    """One letter: the sender and the recipients by mail_book.choice (the form's choice, else the defaults of `purpose`), delivered by
    Gmail, kept in `supplier_mail` (sent / error) and in the order's journal. A refusal before sending (no box / recipient, the template
    off, an empty or unfilled text) raises MailError and keeps nothing. Returns {"id", "ok", "error", "to"}. Commits."""
    item = template(conn, key)
    if not item["enabled"]:
        raise MailError("Шаблон «%s» выключен в «Письма поставщику»: письмо не отправляется." % item["name"])
    subject, body = _clean(subject, body)
    left = unfilled(subject + "\n" + body)
    if left:
        raise MailError("В письме остались пустые места: %s. Впишите значения." % ", ".join("[%s]" % x for x in left))
    # a letter sent by itself (the KM schedule, «Тик-Так») keeps the defaults: the recipients set for a kind are ticked for a person only
    c = mail_book.choice(conn, purpose, form, use=None if auto else mail_book.use_of(key), point_id=point_id)
    if c["problems"]:
        raise MailError("Письмо не отправлено: %s." % ", ".join(c["problems"]))
    attachment = _attachment(conn, km_file_id)
    error = ""
    try:
        _deliver(conn, box, c["sender"], c["to_addr"], c["cc_addr"], subject, body, attachment)
    except MailError as err:
        error = str(err)
    ok = not error
    to = ", ".join(c["to_addr"])
    try:
        mail_id = _record(conn, now, author, key, order_id, km_file_id, c, subject, body, attachment, ok, error, auto, item["name"], order_ids)
    except sqlite3.Error:
        conn.rollback()
        if ok:
            raise MailError(GONE_UNSAVED % to) from None
        raise
    return {"id": mail_id, "ok": ok, "error": error, "to": to}


GONE_UNSAVED = ("Письмо УШЛО на %s, но не записалось в панель (база была занята). Не отправляйте его ещё раз — проверьте "
                "папку «Отправленные» в Gmail.")


def _record(conn, now, author, key, order_id, km_file_id, c, subject, body, attachment, ok, error, auto, name, order_ids=None) -> int:
    to = ", ".join(c["to_addr"])
    mail_id = conn.execute(
        "INSERT INTO supplier_mail (created_at, author, template, order_id, km_file_id, to_addr, cc_addr, subject, body, attachment, status, "
        "error, sent_at, tries, auto, from_addr, sender_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?)",
        (now, author, key, order_id, km_file_id, to, ", ".join(c["cc_addr"]), subject, body, attachment[0] if attachment else "",
         SENT if ok else ERROR, error, now if ok else "", 1 if auto else 0, c["sender"]["address"], c["sender"]["id"])).lastrowid
    for one in sorted({int(i) for i in order_ids or ()}):
        conn.execute("INSERT OR IGNORE INTO supplier_mail_link (mail_id, order_id) VALUES (?, ?)", (mail_id, one))
    _journal(conn, order_id, now, author, name, ok, to, error, mail_id)
    store.write_audit(conn, now, author, ACTION_SENT, {"id": mail_id, "name": name, "order": order_id, "file": km_file_id, "ok": ok,
                                                       "orders": sorted({int(i) for i in order_ids or ()})})
    conn.commit()
    return mail_id


def _split(text: str) -> List[str]:
    return [a.strip() for a in str(text or "").split(",") if a.strip()]


def retry(conn, box, mail_id: int, now: str, author: str) -> dict:
    """«Повторить» a letter that failed: the same box, recipients, subject, text and file. A KM file still «не отправлен» gets «Отправил»
    when it goes."""
    row = get(conn, mail_id)
    if row is None:
        raise MailError("Такого письма нет.")
    if row["status"] == SENT:
        raise MailError("Это письмо уже отправлено.")
    s = mail_book.sender(conn, row["sender_id"]) if row["sender_id"] else None
    if s is None or not s["active"]:
        raise MailError("Ящик, с которого шло письмо, удалён или выключен: отправьте письмо заново.")
    attachment = _attachment(conn, row["km_file_id"])
    error = ""
    try:
        _deliver(conn, box, s, _split(row["to_addr"]), _split(row["cc_addr"]), row["subject"], row["body"], attachment)
    except MailError as err:
        error = str(err)
    ok = not error
    try:
        conn.execute("UPDATE supplier_mail SET status = ?, error = ?, sent_at = ?, tries = tries + 1 WHERE id = ?",
                     (SENT if ok else ERROR, error, now if ok else "", mail_id))
        _journal(conn, row["order_id"], now, author, row["template_name"], ok, row["to_addr"], error, mail_id)
        store.write_audit(conn, now, author, ACTION_SENT, {"id": mail_id, "name": row["template_name"], "order": row["order_id"],
                                                           "file": row["km_file_id"], "ok": ok, "retry": True})
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        if ok:
            raise MailError(GONE_UNSAVED % row["to_addr"]) from None
        raise
    out = {"id": mail_id, "ok": ok, "error": error, "to": row["to_addr"], "marked": None, "mark_error": ""}
    if ok and row["km_file_id"]:
        out.update(_mark_sent(conn, row["km_file_id"], now, author))
    return out


def _mark_sent(conn, file_id: int, now: str, author: str) -> dict:
    """«Отправил» of a KM file after its letter went (the owner 2026-12-09). Only a file still «не отправлен»; a refusal is told, the letter
    stays sent."""
    from . import km_files
    f = km_files.get_file(conn, file_id)
    if f is None or f["status"] != km_files.NEW:
        return {"marked": None, "mark_error": ""}
    try:
        return {"marked": km_files.send(conn, file_id, now[:10], now, author), "mark_error": ""}
    except km_files.FileError as err:
        return {"marked": None, "mark_error": str(err)}
    except sqlite3.Error:
        conn.rollback()
        return {"marked": None, "mark_error": "база была занята — нажмите «Отправил» у файла сами"}


def send_km_file(conn, box, file_id: int, now: str, author: str, form=None, subject=None, body=None, auto: bool = False) -> dict:
    """The KM file by letter (its subject and text: the form's, else the template of «Списание КМ»); the sender and the recipients by
    mail_book.choice of «km». Sent — the file gets «Отправил» (km_files.send: the orders of «Списать» get today's mark). Returns send's
    dict + {"marked": what km_files.send returned or None, "mark_error"}."""
    km = km_draft(conn, file_id)
    got = send(conn, box, key=KM, subject=km["subject"] if subject is None else subject, body=km["body"] if body is None else body,
               now=now, author=author, purpose="km", form=form, km_file_id=file_id, auto=auto)
    got.update(marked=None, mark_error="")
    if got["ok"]:
        got.update(_mark_sent(conn, file_id, now, author))
    return got


def send_supplier_mail(conn, box, template_key: str, order: dict, now: str, author: str = AUTO, purpose: str = "order") -> dict:
    """For the automatic actions («Тик-Так»): the letter of the template for the order, as it is (no edit), marked «авто», from the box
    and to the recipients of the defaults of `purpose` (mail_book.choice). Refused (MailError, nothing sent) while nothing is chosen, the
    template is off or the order lacks a value of the text. Not called by anything yet: the panel sends no order letter by itself."""
    got = draft(conn, template_key, order, now)
    if got["missing"]:
        raise MailError("У заказа нет: %s — письмо не отправлено." % ", ".join(got["missing"]))
    return send(conn, box, key=template_key, subject=got["subject"], body=got["body"], now=now, author=author, purpose=purpose,
                order_id=order["id"], auto=True, point_id=order.get("point_id"))


# ---- the list ---------------------------------------------------------------------------------------------------------------------------

_FIELDS = ("id", "created_at", "author", "template", "order_id", "km_file_id", "to_addr", "cc_addr", "subject", "body", "attachment", "status",
           "error", "sent_at", "tries", "auto", "from_addr", "sender_id")


def _view(row, known: Dict[str, str], links: Dict[int, List[int]]) -> dict:
    m = dict(zip(_FIELDS, row))
    m.update(template_name=known.get(m["template"], m["template"]), status_name=STATUS_NAMES.get(m["status"], m["status"]),
             orders=links.get(m["id"], []))
    return m


def _links(conn, ids: List[int]) -> Dict[int, List[int]]:
    out: Dict[int, List[int]] = {}
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        for mail_id, order_id in conn.execute("SELECT mail_id, order_id FROM supplier_mail_link WHERE mail_id IN (%s) ORDER BY order_id" %
                                              ",".join("?" * len(part)), part):
            out.setdefault(mail_id, []).append(order_id)
    return out


def get(conn, mail_id) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM supplier_mail WHERE id = ?" % ", ".join(_FIELDS), (int(mail_id),)).fetchone()
    return _view(row, names(conn), _links(conn, [int(mail_id)])) if row else None


def listing_mails(conn, status: str = "", order_id: Optional[int] = None, limit: int = 300) -> List[dict]:
    where, args = [], []
    if status in STATUS_NAMES:
        where.append("status = ?")
        args.append(status)
    if order_id:
        where.append("(order_id = ? OR id IN (SELECT mail_id FROM supplier_mail_link WHERE order_id = ?))")
        args += [int(order_id), int(order_id)]
    sql = "SELECT %s FROM supplier_mail%s ORDER BY id DESC LIMIT ?" % (", ".join(_FIELDS), " WHERE " + " AND ".join(where) if where else "")
    rows = conn.execute(sql, args + [limit]).fetchall()
    known, links = names(conn), _links(conn, [r[0] for r in rows])
    return [_view(r, known, links) for r in rows]


def errors_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM supplier_mail WHERE status = ?", (ERROR,)).fetchone()[0]
