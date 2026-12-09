"""Письма поставщику MIM с почты администратора (Gmail) — владелец 2026-12-08, п. 10.

«Подключения → Почта»: адрес Gmail и пароль приложения Gmail (вводит администратор сам; пароль — секрет панели, зашифрован, как ключи
Авито), адрес менеджера MIM, «копия себе». «Проверить» — только вход на smtp.gmail.com:587 (STARTTLS), без письма. Без настройки
письма не уходят никуда.

«Настройки заказов → Письма поставщику»: шаблоны (тема + текст с переменными заказа, «Отправлять / Выключено»): заявка на заказ,
корректировка заказа, возврат / согласование возврата, вопрос по позиции; письмо «Списание КМ» — тот же шаблон, что в «Списание КМ →
Расписание и отправка» (km_auto: одно место правки), с файлом вложением.

Отправка — только человеком: из карточки заказа «Написать поставщику» (шаблон → предпросмотр, текст можно поправить → «Отправить») и из
«Списание КМ → файл» «Отправить файл письмом» (окно подтверждения). Каждое письмо — строка `supplier_mail` (раздел «Письма поставщику»:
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

from . import connections, store
from .secretbox import SecretKeyError

KIND = "mail"                                   # connection / secret kind, owner 0
SECRET = "app_password"
HOST, PORT, TIMEOUT = "smtp.gmail.com", 587, 20
SMTP = smtplib.SMTP                             # tests put a fake here: no real mail ever leaves a test
MAIL_MAX, SUBJECT_MAX, BODY_MAX = 120, 200, 5000
EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+")
SENT, ERROR = "sent", "error"
STATUS_NAMES = {SENT: "отправлено", ERROR: "ошибка"}
EVENT_KIND = "supplier_mail"                    # the kind of the order's journal record (alert_view.TITLES: «Письмо поставщику»)
ACTION_SETTINGS = "supplier_mail_settings"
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
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


class MailError(ValueError):
    """A refused setting or letter; the text is for the person."""


# ---- «Подключения → Почта» --------------------------------------------------------------------------------------------------------------

def _email(value, what: str, need: bool) -> str:
    value = " ".join(str(value or "").split())
    if not value:
        if need:
            raise MailError("%s: впишите адрес почты." % what)
        return ""
    if len(value) > MAIL_MAX or not value.isascii() or not EMAIL.fullmatch(value):
        raise MailError("%s: «%s» не похоже на адрес почты." % (what, value[:40]))
    return value


def config(conn) -> dict:
    got = connections.get_config(conn, KIND, 0)
    return {"address": str(got.get("address") or ""), "to": str(got.get("to") or ""), "cc_self": got.get("cc_self") is True}


def save_config(conn, box, form, now: str, author: str) -> dict:
    """The addresses, «копия себе» and (when typed) the app password. Gmail shows the password in groups «abcd efgh …»: spaces are dropped."""
    out = {"address": _email(form.get("address"), "Ваш адрес Gmail", False), "to": _email(form.get("to"), "Почта менеджера MIM", False),
           "cc_self": str(form.get("cc_self") or "") in ("1", "on", "yes")}
    password = "".join(str(form.get("password") or "").split())
    if password:
        if len(password) > 64 or not (password.isascii() and password.isalnum()):
            raise MailError("Пароль приложения: латинские буквы и цифры (16 знаков из Google), не длиннее 64.")
        connections.set_secret(conn, box, KIND, 0, SECRET, password, now, author)       # SecretKeyError: no master key — nothing kept
    if out != config(conn):
        connections.set_config(conn, KIND, 0, {**connections.get_config(conn, KIND, 0), **out}, now, author)
        store.write_audit(conn, now, author, ACTION_SETTINGS, {"address": out["address"], "to": out["to"], "cc_self": out["cc_self"]})
    conn.commit()
    return out


def forget_password(conn, now: str, author: str) -> None:
    conn.execute("DELETE FROM secret WHERE kind = ? AND owner_id = 0 AND name = ?", (KIND, SECRET))
    store.write_audit(conn, now, author, ACTION_SETTINGS, {"password": "removed"})
    conn.commit()


def has_password(conn) -> bool:
    return conn.execute("SELECT 1 FROM secret WHERE kind = ? AND owner_id = 0 AND name = ?", (KIND, SECRET)).fetchone() is not None


def lacking(conn) -> List[str]:
    """What the mail still needs before a letter can go (empty: ready)."""
    c = config(conn)
    return ([] if c["address"] else ["ваш адрес Gmail"]) + ([] if has_password(conn) else ["пароль приложения Gmail"]) + \
        ([] if c["to"] else ["почта менеджера MIM"])


def ready(conn) -> bool:
    return not lacking(conn)


def _password(conn, box) -> str:
    try:
        value = connections.get_secret(conn, box, KIND, 0, SECRET) if box is not None else None
    except SecretKeyError:
        value = None
    if not value:
        raise MailError("Пароль приложения Gmail не читается: впишите его заново в «Подключения → Почта».")
    return value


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
        raise MailError("Gmail не принял адрес или пароль приложения. Проверьте адрес и создайте новый пароль приложения "
                        "(аккаунт Google → Безопасность → Пароли приложений).") from None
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


def check(conn, box) -> str:
    """«Проверить»: only the sign-in (no letter). Returns the words of success; MailError otherwise."""
    c = config(conn)
    if not c["address"] or not has_password(conn):
        raise MailError("Сначала впишите адрес Gmail и пароль приложения и нажмите «Сохранить».")
    _close(_open(c["address"], _password(conn, box)))
    return "вход в Gmail выполнен (письмо не отправлялось)"


# ---- the templates ----------------------------------------------------------------------------------------------------------------------

def _row(conn, key: str):
    return conn.execute("SELECT subject, body, enabled FROM supplier_mail_template WHERE key = ?", (key,)).fetchone()


def enabled(conn, key: str) -> bool:
    row = _row(conn, key)
    return row is None or bool(row[2])


def template(conn, key: str) -> dict:
    """The template as it goes now: the owner's subject and text, else the default; KM — those of «Списание КМ» (km_auto)."""
    if key == KM:
        from . import km_auto
        s = km_auto.settings(conn)
        return {"key": KM, "name": KM_NAME, "when": "«Списание КМ → файл» → «Отправить файл письмом».", "subject": s["mail_subject"],
                "body": s["mail_body"], "enabled": enabled(conn, KM), "changed": False, "km": True, "variables": {v: "" for v in km_auto.VARS}}
    item = BY_KEY.get(str(key or ""))
    if item is None:
        raise MailError("Такого шаблона письма нет.")
    row = _row(conn, key)
    subject = row[0] if row and row[0] else item["subject"]
    body = row[1] if row and row[1] else item["body"]
    return dict(item, subject=subject, body=body, enabled=row is None or bool(row[2]), default_subject=item["subject"], default_body=item["body"],
                changed=(subject, body) != (item["subject"], item["body"]), km=False, variables=VARIABLES)


def listing(conn) -> List[dict]:
    return [template(conn, t["key"]) for t in TEMPLATES] + [template(conn, KM)]


def _clean(subject, body) -> Tuple[str, str]:
    subject = " ".join(str(subject or "").split())
    body = str(body or "").replace("\r\n", "\n").strip()
    if not subject or len(subject) > SUBJECT_MAX:
        raise MailError("Тема письма: от 1 до %d знаков." % SUBJECT_MAX)
    if not body or len(body) > BODY_MAX:
        raise MailError("Текст письма: от 1 до %d знаков." % BODY_MAX)
    return subject, body


def save_template(conn, key: str, subject, body, now: str, author: str) -> bool:
    """The owner's subject and text; an unknown {variable} is refused. False when nothing changed."""
    item = template(conn, key)
    if item["km"]:
        raise MailError("Шаблон «Списание КМ» меняется в «Списание КМ → Расписание и отправка».")
    subject, body = _clean(subject, body)
    unknown = sorted({m for m in PLACEHOLDER.findall(subject + body) if m not in VARIABLES})
    if unknown:
        raise MailError("Неизвестная подстановка: %s. Можно: %s." % (", ".join("{%s}" % u for u in unknown),
                                                                     ", ".join("{%s}" % v for v in VARIABLES)))
    if (subject, body) == (item["subject"], item["body"]):
        return False
    conn.execute("INSERT INTO supplier_mail_template (key, subject, body, enabled, updated_at, updated_by) VALUES (?,?,?,?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET subject = excluded.subject, body = excluded.body, updated_at = excluded.updated_at, "
                 "updated_by = excluded.updated_by", (key, subject, body, 1 if item["enabled"] else 0, now, author))
    store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": item["name"], "do": "text", "from": item["subject"], "to": subject})
    conn.commit()
    return True


def reset_template(conn, key: str, now: str, author: str) -> bool:
    item = template(conn, key)
    if item["km"] or not item["changed"]:
        return False
    conn.execute("UPDATE supplier_mail_template SET subject = '', body = '', updated_at = ?, updated_by = ? WHERE key = ?", (now, author, key))
    store.write_audit(conn, now, author, ACTION_TEMPLATE, {"name": item["name"], "do": "reset"})
    conn.commit()
    return True


def switch(conn, key: str, on: bool, now: str, author: str) -> bool:
    item = template(conn, key)
    if item["enabled"] == bool(on):
        return False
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
    return [label for label in VARIABLES.values() if "[%s]" % label in str(text or "")]


def draft(conn, key: str, card: dict, now: Optional[str] = None) -> dict:
    """The letter of the template for the order: {"subject", "body", "missing", "template"}."""
    item = template(conn, key)
    if item["km"]:
        raise MailError("Письмо «Списание КМ» отправляется из «Списание КМ → файл».")
    data = values(conn, card, now)
    subject, miss1 = fill(item["subject"], data)
    body, miss2 = fill(item["body"], data)
    return {"subject": subject, "body": body, "missing": list(dict.fromkeys(miss1 + miss2)), "template": item}


def km_draft(conn, file_id: int) -> dict:
    """The letter «Списание КМ» of a file: the subject and text of km_auto with the file's values, the recipients, the attachment."""
    from . import km_auto, km_files
    f = km_files.get_file(conn, file_id)
    if f is None or f["status"] == km_files.DRAFT:
        raise MailError("Файла нет или он ещё не готов.")
    got = km_files.file_data(conn, file_id)
    if not got:
        raise MailError("У файла нет данных: сформируйте его заново.")
    s, vals = km_auto.settings(conn), km_auto.values_of(f)
    c = config(conn)
    return {"file": f, "subject": km_auto.fill(s["mail_subject"], vals), "body": km_auto.fill(s["mail_body"], vals),
            "to": s["mail_to"] or c["to"], "cc": s["mail_cc"], "attachment": got[0]}


def recipients(conn, to: str = "", cc: str = "") -> Tuple[str, List[str]]:
    c = config(conn)
    copies = [a for a in (cc, c["address"] if c["cc_self"] else "") if a]
    return to or c["to"], list(dict.fromkeys(copies))


# ---- sending ----------------------------------------------------------------------------------------------------------------------------

def _message(sender: str, to: str, cc: List[str], subject: str, body: str, attachment: Optional[Tuple[str, bytes]]) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1])
    msg.set_content(body)
    if attachment:
        msg.add_attachment(attachment[1], maintype=XLSX[0], subtype=XLSX[1], filename=attachment[0])
    return msg


def _deliver(conn, box, to: str, cc: List[str], subject: str, body: str, attachment=None) -> None:
    gaps = lacking(conn)
    if gaps:
        raise MailError("Почта не настроена: не хватает — %s («Подключения → Почта»)." % ", ".join(gaps))
    sender = config(conn)["address"]
    smtp = _open(sender, _password(conn, box))
    try:
        refused = smtp.send_message(_message(sender, to, cc, subject, body, attachment))
    except smtplib.SMTPRecipientsRefused:
        raise MailError("Gmail не принял адрес получателя «%s»." % to) from None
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


def _journal(conn, order_id, now: str, author: str, name: str, ok: bool, to: str, error: str) -> None:
    if not order_id:
        return
    from . import orders
    text = ("Письмо поставщику «%s» отправлено на %s" % (name, to)) if ok else ("Письмо поставщику «%s» не отправлено: %s" % (name, error))
    orders.add_event(conn, int(order_id), now, author, EVENT_KIND, text, "green" if ok else "grey")


def send(conn, box, *, key: str, subject, body, now: str, author: str, order_id: Optional[int] = None, km_file_id: Optional[int] = None,
         to: str = "", cc: str = "", auto: bool = False) -> dict:
    """One letter: delivered by Gmail, kept in `supplier_mail` (sent / error) and in the order's journal. A refusal before sending (the mail
    not set up, the template off, an empty or unfilled text) raises MailError and keeps nothing. Returns {"id", "ok", "error"}. Commits."""
    item = template(conn, key)
    if not item["enabled"]:
        raise MailError("Шаблон «%s» выключен в «Письма поставщику»: письмо не отправляется." % item["name"])
    subject, body = _clean(subject, body)
    left = unfilled(subject + "\n" + body)
    if left:
        raise MailError("В письме остались пустые места: %s. Впишите значения." % ", ".join("[%s]" % x for x in left))
    gaps = lacking(conn)
    if gaps:
        raise MailError("Почта не настроена: не хватает — %s («Подключения → Почта»)." % ", ".join(gaps))
    attachment = _attachment(conn, km_file_id)
    to, copies = recipients(conn, to, cc)
    error = ""
    try:
        _deliver(conn, box, to, copies, subject, body, attachment)
    except MailError as err:
        error = str(err)
    ok = not error
    try:
        mail_id = _record(conn, now, author, key, order_id, km_file_id, to, copies, subject, body, attachment, ok, error, auto, item["name"])
    except sqlite3.Error:
        conn.rollback()
        if ok:
            raise MailError(GONE_UNSAVED % to) from None
        raise
    return {"id": mail_id, "ok": ok, "error": error}


GONE_UNSAVED = ("Письмо УШЛО на %s, но не записалось в панель (база была занята). Не отправляйте его ещё раз — проверьте "
                "папку «Отправленные» в Gmail.")


def _record(conn, now, author, key, order_id, km_file_id, to, copies, subject, body, attachment, ok, error, auto, name) -> int:
    mail_id = conn.execute(
        "INSERT INTO supplier_mail (created_at, author, template, order_id, km_file_id, to_addr, cc_addr, subject, body, attachment, status, "
        "error, sent_at, tries, auto) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
        (now, author, key, order_id, km_file_id, to, ", ".join(copies), subject, body, attachment[0] if attachment else "", SENT if ok else ERROR,
         error, now if ok else "", 1 if auto else 0)).lastrowid
    _journal(conn, order_id, now, author, name, ok, to, error)
    store.write_audit(conn, now, author, ACTION_SENT, {"id": mail_id, "name": name, "order": order_id, "file": km_file_id, "ok": ok})
    conn.commit()
    return mail_id


def retry(conn, box, mail_id: int, now: str, author: str) -> dict:
    """«Повторить» a letter that failed: the same recipients, subject, text and file."""
    row = get(conn, mail_id)
    if row is None:
        raise MailError("Такого письма нет.")
    if row["status"] == SENT:
        raise MailError("Это письмо уже отправлено.")
    attachment = _attachment(conn, row["km_file_id"])
    copies = [a.strip() for a in row["cc_addr"].split(",") if a.strip()]
    error = ""
    try:
        _deliver(conn, box, row["to_addr"], copies, row["subject"], row["body"], attachment)
    except MailError as err:
        error = str(err)
    ok = not error
    try:
        conn.execute("UPDATE supplier_mail SET status = ?, error = ?, sent_at = ?, tries = tries + 1 WHERE id = ?",
                     (SENT if ok else ERROR, error, now if ok else "", mail_id))
        _journal(conn, row["order_id"], now, author, row["template_name"], ok, row["to_addr"], error)
        store.write_audit(conn, now, author, ACTION_SENT, {"id": mail_id, "name": row["template_name"], "order": row["order_id"],
                                                           "file": row["km_file_id"], "ok": ok, "retry": True})
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        if ok:
            raise MailError(GONE_UNSAVED % row["to_addr"]) from None
        raise
    return {"id": mail_id, "ok": ok, "error": error}


def send_supplier_mail(conn, box, template_key: str, order: dict, now: str, author: str = AUTO) -> dict:
    """For the automatic actions («Тик-Так»): the letter of the template for the order, as it is (no edit), marked «авто». Refused
    (MailError, nothing sent) while the mail is not set up, the template is off or the order lacks a value of the text. Not called by
    anything yet: the panel sends no letter by itself."""
    got = draft(conn, template_key, order, now)
    if got["missing"]:
        raise MailError("У заказа нет: %s — письмо не отправлено." % ", ".join(got["missing"]))
    return send(conn, box, key=template_key, subject=got["subject"], body=got["body"], now=now, author=author, order_id=order["id"], auto=True)


# ---- the list ---------------------------------------------------------------------------------------------------------------------------

_FIELDS = ("id", "created_at", "author", "template", "order_id", "km_file_id", "to_addr", "cc_addr", "subject", "body", "attachment", "status",
           "error", "sent_at", "tries", "auto")


def _name(key: str) -> str:
    return KM_NAME if key == KM else BY_KEY.get(key, {}).get("name", key)


def _view(row) -> dict:
    m = dict(zip(_FIELDS, row))
    m.update(template_name=_name(m["template"]), status_name=STATUS_NAMES.get(m["status"], m["status"]))
    return m


def get(conn, mail_id) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM supplier_mail WHERE id = ?" % ", ".join(_FIELDS), (int(mail_id),)).fetchone()
    return _view(row) if row else None


def listing_mails(conn, status: str = "", order_id: Optional[int] = None, limit: int = 300) -> List[dict]:
    where, args = [], []
    if status in STATUS_NAMES:
        where.append("status = ?")
        args.append(status)
    if order_id:
        where.append("order_id = ?")
        args.append(int(order_id))
    sql = "SELECT %s FROM supplier_mail%s ORDER BY id DESC LIMIT ?" % (", ".join(_FIELDS), " WHERE " + " AND ".join(where) if where else "")
    return [_view(r) for r in conn.execute(sql, args + [limit])]


def errors_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM supplier_mail WHERE status = ?", (ERROR,)).fetchone()[0]
