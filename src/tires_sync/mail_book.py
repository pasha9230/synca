"""Отправители и адресаты писем (владелец 2026-12-09): «Подключения → Почта» держит несколько ящиков Gmail (у каждого свой пароль
приложения — секрет панели, зашифрован) и справочник адресатов (имя, e-mail, роль: менеджер MIM, бухгалтерия…). Для каждого раздела
(«назначения»: письма по заказу, «Списание КМ», позже «Тик-Так») — свои значения по умолчанию: отправитель, «Кому», «Копия».

`choice(conn, purpose, form)` — ОДНА функция выбора для всех разделов: что выбрал человек в форме (`_mail_pick.html`), иначе значения по
умолчанию; плюс понятные причины, почему письмо уйти не может. Ящик и адресат не удаляются, а выключаются: письма хранят свои адреса.
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Dict, List, Optional

from . import connections, store
from .secretbox import SecretKeyError

CONFIG_KIND = "mail"                          # the connection row of the defaults (owner 0); its old keys address/to/cc_self: migrate_legacy
SENDER_KIND = "mail_sender"                   # the secret of a box: kind, owner = the sender's id
SECRET = "app_password"
PURPOSES = {"order": "Письма по заказу («Написать поставщику»)", "km": "Списание КМ (файл письмом, расписание)"}
ROLES = ("Менеджер MIM", "Бухгалтерия", "Склад", "Руководитель")
EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+")
MAIL_MAX, NAME_MAX = 120, 80
ACTION = "mail_book"
PICK = "mail_pick"                            # the hidden field of the picker: the form says what it chose (an empty «Копия» too)
MIGRATED = "mail_book_migrated"


class BookError(ValueError):
    """A refused setting; the text is for the person."""


def _email(value, what: str) -> str:
    value = " ".join(str(value or "").split())
    if not value:
        raise BookError("%s: впишите адрес почты." % what)
    if len(value) > MAIL_MAX or not value.isascii() or not EMAIL.fullmatch(value):
        raise BookError("%s: «%s» не похоже на адрес почты." % (what, value[:40]))
    return value.lower() if what.startswith("Ящик") else value


def _name(value, what: str, need: bool = True) -> str:
    value = " ".join(str(value or "").split())[:NAME_MAX]
    if need and not value:
        raise BookError("%s: впишите." % what)
    return value


def _password(value) -> str:
    """Gmail shows the app password in groups «abcd efgh …»: spaces are dropped; only Latin letters and digits."""
    value = "".join(str(value or "").split())
    if value and (len(value) > 64 or not (value.isascii() and value.isalnum())):
        raise BookError("Пароль приложения: 16 латинских букв из Google (пробелы можно оставить).")
    return value


def _audit(conn, now, author, detail) -> None:
    store.write_audit(conn, now, author, ACTION, detail)


# ---- the old single box of #226 ---------------------------------------------------------------------------------------------------------

def migrate_legacy(conn) -> None:
    """Two processes at once: the second one's write fails on the first one's rows — it rolls back and reads what the first wrote."""
    if store.get_state(conn, MIGRATED) == "1":
        return
    try:
        _migrate_legacy(conn)
    except sqlite3.Error:
        conn.rollback()


def _migrate_legacy(conn) -> None:
    """Once: the one box of the first version (config address + secret «mail/app_password») becomes a sender, its manager MIM and the KM
    fields «Кому / Копия» become recipients and the defaults. Nothing is lost; runs on the first reading."""
    if store.get_state(conn, MIGRATED) == "1":
        return
    cfg = connections.get_config(conn, CONFIG_KIND, 0)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")   # as the other connections: UTC
    sid = None
    address = str(cfg.get("address") or "").strip().lower()
    if address and EMAIL.fullmatch(address):
        row = conn.execute("SELECT id FROM mail_sender WHERE address = ?", (address,)).fetchone()
        sid = row[0] if row else conn.execute("INSERT INTO mail_sender (address, label, created_at, created_by) VALUES (?,?,?,?)",
                                               (address, "", now, "система")).lastrowid
        conn.execute("UPDATE secret SET kind = ?, owner_id = ? WHERE kind = ? AND owner_id = 0 AND name = ?", (SENDER_KIND, sid, CONFIG_KIND, SECRET))

    def recipient(email, name):
        email = str(email or "").strip()
        if not email or not EMAIL.fullmatch(email):
            return None
        row = conn.execute("SELECT id FROM mail_recipient WHERE lower(email) = lower(?)", (email,)).fetchone()
        return row[0] if row else conn.execute("INSERT INTO mail_recipient (name, email, role, created_at, created_by) VALUES (?,?,?,?,?)",
                                               (name, email, ROLES[0] if name == "Менеджер MIM" else "", now, "система")).lastrowid
    manager = recipient(cfg.get("to"), "Менеджер MIM")
    km = connections.get_config(conn, "km_auto", 0)
    km_to, km_cc = recipient(km.get("mail_to"), "Менеджер MIM"), recipient(km.get("mail_cc"), "Копия (Списание КМ)")
    defaults = dict(cfg.get("defaults") or {})
    if "order" not in defaults:
        defaults["order"] = {"sender": sid, "to": [manager] if manager else [], "cc": []}
    if "km" not in defaults:
        to = km_to or manager
        defaults["km"] = {"sender": sid, "to": [to] if to else [], "cc": [km_cc] if km_cc else []}
    keep = {k: v for k, v in cfg.items() if k not in ("address", "to")}
    connections.set_config(conn, CONFIG_KIND, 0, dict(keep, defaults=defaults, cc_self=cfg.get("cc_self") is True), now, "система")
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, '1')", (MIGRATED,))
    conn.commit()


# ---- the senders ------------------------------------------------------------------------------------------------------------------------

def senders(conn, active_only: bool = False) -> List[dict]:
    migrate_legacy(conn)
    keyed = {r[0] for r in conn.execute("SELECT owner_id FROM secret WHERE kind = ? AND name = ?", (SENDER_KIND, SECRET))}
    out = []
    for sid, address, label, active, created_at in conn.execute(
            "SELECT id, address, label, active, created_at FROM mail_sender ORDER BY id"):
        if active_only and not active:
            continue
        out.append({"id": sid, "address": address, "label": label, "active": bool(active), "has_password": sid in keyed,
                    "title": "%s (%s)" % (label, address) if label else address, "created_at": created_at})
    return out


def sender(conn, sender_id) -> Optional[dict]:
    try:
        sender_id = int(sender_id)
    except (TypeError, ValueError):
        return None
    return next((s for s in senders(conn) if s["id"] == sender_id), None)


def add_sender(conn, box, form, now: str, author: str) -> int:
    address = _email(form.get("address"), "Ящик Gmail")
    password = _password(form.get("password"))
    if conn.execute("SELECT 1 FROM mail_sender WHERE address = ?", (address,)).fetchone():
        raise BookError("Ящик %s уже есть в списке." % address)
    sid = conn.execute("INSERT INTO mail_sender (address, label, created_at, created_by) VALUES (?,?,?,?)",
                       (address, _name(form.get("label"), "Подпись", False), now, author)).lastrowid
    if password:
        connections.set_secret(conn, box, SENDER_KIND, sid, SECRET, password, now, author)     # SecretKeyError: the caller rolls back
    _audit(conn, now, author, {"do": "sender_add", "address": address})
    conn.commit()
    return sid


def save_sender(conn, box, sender_id, form, now: str, author: str) -> None:
    """The label and (typed) a new app password of a box; its address is never changed (the letters keep it)."""
    s = sender(conn, sender_id)
    if s is None:
        raise BookError("Такого ящика нет.")
    password = _password(form.get("password"))
    label = _name(form.get("label"), "Подпись", False)
    if label != s["label"]:
        conn.execute("UPDATE mail_sender SET label = ? WHERE id = ?", (label, s["id"]))
    if password:
        connections.set_secret(conn, box, SENDER_KIND, s["id"], SECRET, password, now, author)
    _audit(conn, now, author, {"do": "sender_save", "address": s["address"], "password": bool(password)})
    conn.commit()


def switch_sender(conn, sender_id, on: bool, now: str, author: str) -> None:
    s = sender(conn, sender_id)
    if s is None:
        raise BookError("Такого ящика нет.")
    conn.execute("UPDATE mail_sender SET active = ? WHERE id = ?", (1 if on else 0, s["id"]))
    _audit(conn, now, author, {"do": "sender_on" if on else "sender_off", "address": s["address"]})
    conn.commit()


def forget_password(conn, sender_id, now: str, author: str) -> None:
    s = sender(conn, sender_id)
    if s is None:
        raise BookError("Такого ящика нет.")
    conn.execute("DELETE FROM secret WHERE kind = ? AND owner_id = ? AND name = ?", (SENDER_KIND, s["id"], SECRET))
    _audit(conn, now, author, {"do": "sender_password_removed", "address": s["address"]})
    conn.commit()


def password(conn, box, sender_id) -> str:
    try:
        value = connections.get_secret(conn, box, SENDER_KIND, int(sender_id), SECRET) if box is not None else None
    except SecretKeyError:
        value = None
    if not value:
        raise BookError("Пароль приложения ящика не читается: впишите его заново в «Подключения → Почта».")
    return value


def secret_updated(conn, sender_id) -> str:
    row = conn.execute("SELECT updated FROM secret WHERE kind = ? AND owner_id = ? AND name = ?", (SENDER_KIND, int(sender_id), SECRET)).fetchone()
    return row[0] if row else ""


# ---- the recipients ---------------------------------------------------------------------------------------------------------------------

def recipients(conn, active_only: bool = False) -> List[dict]:
    migrate_legacy(conn)
    out = []
    for rid, name, email, role, active in conn.execute("SELECT id, name, email, role, active FROM mail_recipient ORDER BY active DESC, name, id"):
        if active_only and not active:
            continue
        out.append({"id": rid, "name": name, "email": email, "role": role, "active": bool(active),
                    "title": "%s%s — %s" % (name, " (%s)" % role if role else "", email)})
    return out


def recipient(conn, recipient_id) -> Optional[dict]:
    try:
        recipient_id = int(recipient_id)
    except (TypeError, ValueError):
        return None
    return next((r for r in recipients(conn) if r["id"] == recipient_id), None)


def save_recipient(conn, form, now: str, author: str, recipient_id=None) -> int:
    name = _name(form.get("name"), "Имя адресата")
    email = _email(form.get("email"), "Почта адресата")
    role = _name(form.get("role"), "Роль", False)
    if recipient_id:
        r = recipient(conn, recipient_id)
        if r is None:
            raise BookError("Такого адресата нет.")
        conn.execute("UPDATE mail_recipient SET name = ?, email = ?, role = ? WHERE id = ?", (name, email, role, r["id"]))
        rid = r["id"]
    else:
        rid = conn.execute("INSERT INTO mail_recipient (name, email, role, created_at, created_by) VALUES (?,?,?,?,?)",
                           (name, email, role, now, author)).lastrowid
    _audit(conn, now, author, {"do": "recipient_save", "name": name, "email": email, "role": role})
    conn.commit()
    return rid


def switch_recipient(conn, recipient_id, on: bool, now: str, author: str) -> None:
    r = recipient(conn, recipient_id)
    if r is None:
        raise BookError("Такого адресата нет.")
    conn.execute("UPDATE mail_recipient SET active = ? WHERE id = ?", (1 if on else 0, r["id"]))
    _audit(conn, now, author, {"do": "recipient_on" if on else "recipient_off", "name": r["name"], "email": r["email"]})
    conn.commit()


# ---- the defaults and THE choice ----------------------------------------------------------------------------------------------------------

def _ids(values) -> List[int]:
    out = []
    for v in values or []:
        v = str(v).strip()
        if v.isascii() and v.isdigit() and int(v) not in out:
            out.append(int(v))
    return out


def _list(form, name) -> list:
    if hasattr(form, "getlist"):
        return form.getlist(name)
    value = form.get(name)
    return value if isinstance(value, (list, tuple)) else ([value] if value not in (None, "") else [])


def cc_self(conn) -> bool:
    migrate_legacy(conn)
    return connections.get_config(conn, CONFIG_KIND, 0).get("cc_self") is True


def defaults(conn, purpose: str) -> dict:
    migrate_legacy(conn)
    got = (connections.get_config(conn, CONFIG_KIND, 0).get("defaults") or {}).get(purpose) or {}
    sid = got.get("sender")
    return {"sender": sid if isinstance(sid, int) else None, "to": _ids(got.get("to")), "cc": _ids(got.get("cc"))}


def save_defaults(conn, purpose: str, form, now: str, author: str) -> dict:
    """The defaults of one purpose from the picker form; «копия себе» (all purposes) when the form has it."""
    if purpose not in PURPOSES:
        raise BookError("Такого раздела нет.")
    got = _read(conn, form)
    cfg = connections.get_config(conn, CONFIG_KIND, 0)
    all_defaults = dict(cfg.get("defaults") or {})
    all_defaults[purpose] = {"sender": got["sender"], "to": got["to"], "cc": got["cc"]}
    new = dict(cfg, defaults=all_defaults)
    if "cc_self" in form or form.get("cc_self_shown"):
        new["cc_self"] = str(form.get("cc_self") or "") in ("1", "on", "yes")
    connections.set_config(conn, CONFIG_KIND, 0, new, now, author)
    _audit(conn, now, author, {"do": "defaults", "purpose": PURPOSES[purpose]})
    conn.commit()
    return all_defaults[purpose]


def _read(conn, form) -> dict:
    """The ids the picker form sent, only of known rows (a stale id is dropped, never an error)."""
    known_s = {s["id"] for s in senders(conn)}
    known_r = {r["id"] for r in recipients(conn)}
    sid = _ids([form.get("mail_sender")])
    return {"sender": sid[0] if sid and sid[0] in known_s else None, "to": [i for i in _ids(_list(form, "mail_to")) if i in known_r],
            "cc": [i for i in _ids(_list(form, "mail_cc")) if i in known_r]}


def choice(conn, purpose: str, form=None) -> dict:
    """THE choice of every section: what the person picked in `_mail_pick.html` (the form carries PICK), else the defaults of `purpose`.
    Returns {"sender": dict|None, "to": [recipient], "cc": [recipient], "cc_self", "problems": [why it cannot go], "to_addr": [e-mails],
    "cc_addr": [e-mails, the copy to the sender included]}. Switched-off rows are left out."""
    picked = _read(conn, form) if form is not None and form.get(PICK) else defaults(conn, purpose)
    by_s = {s["id"]: s for s in senders(conn, active_only=True)}
    by_r = {r["id"]: r for r in recipients(conn, active_only=True)}
    s = by_s.get(picked["sender"])
    to = [by_r[i] for i in picked["to"] if i in by_r]
    cc = [by_r[i] for i in picked["cc"] if i in by_r and i not in picked["to"]]
    problems = []
    if not by_s:
        problems.append("нет ни одного ящика Gmail («Подключения → Почта»)")
    elif s is None:
        problems.append("не выбран отправитель")
    elif not s["has_password"]:
        problems.append("у ящика %s нет пароля приложения" % s["address"])
    if not to:
        problems.append("не выбран получатель («Кому»)")
    self_copy = cc_self(conn)
    cc_addr = [r["email"] for r in cc] + ([s["address"]] if s and self_copy else [])
    to_addr = list(dict.fromkeys(r["email"] for r in to))
    cc_addr = [a for a in dict.fromkeys(cc_addr) if a not in to_addr]
    return {"purpose": purpose, "sender": s, "to": to, "cc": cc, "cc_self": self_copy, "problems": problems, "to_addr": to_addr,
            "cc_addr": cc_addr, "sender_id": s["id"] if s else None}


def pick_view(conn, purpose: str, form=None) -> dict:
    """What `_mail_pick.html` draws: the lists and the ids chosen now (the form's, else the defaults)."""
    picked = _read(conn, form) if form is not None and form.get(PICK) else defaults(conn, purpose)
    return {"purpose": purpose, "senders": senders(conn, active_only=True), "recipients": recipients(conn, active_only=True),
            "sender": picked["sender"], "to": picked["to"], "cc": picked["cc"], "cc_self": cc_self(conn)}


def defaults_text(conn, purpose: str) -> str:
    c = choice(conn, purpose)
    if c["problems"]:
        return "не настроено: " + ", ".join(c["problems"])
    return "с %s на %s%s" % (c["sender"]["address"], ", ".join(c["to_addr"]), " (копия: %s)" % ", ".join(c["cc_addr"]) if c["cc_addr"] else "")


def dumps(c: dict) -> str:
    return json.dumps({"sender": c["sender_id"], "to": c["to_addr"], "cc": c["cc_addr"]}, ensure_ascii=False)
