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
# «Работа с поставщиком → Адресаты» (the owner 2026-12-25): what a recipient is for and for which point. A letter of that kind (and of
# that point) gets the matching recipients ticked in «Кому» by itself; the person still sees them and sends only by the button.
USES = {"order": "Заявки и вопросы по заказу", "returns": "Возвраты", "km": "Списание КМ", "general": "Общее (любые письма)"}
GENERAL = "general"
TEMPLATE_USE = {"return": "returns", "returns": "returns", "km": "km"}       # a template key → its use; any other key: «order»
BULK = {"on": "Включить", "off": "Выключить", "delete": "Удалить", "restore": "Вернуть"}


def use_of(template_key) -> str:
    return TEMPLATE_USE.get(str(template_key or ""), "order")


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

def recipients(conn, active_only: bool = False, deleted: bool = False) -> List[dict]:
    """The book (deleted rows only with deleted=True: «Удалённые», they can be brought back). uses: what for; point_id None — all points."""
    migrate_legacy(conn)
    names = {pid: name for pid, name in conn.execute("SELECT id, name FROM point")}
    out = []
    for rid, name, email, role, active, uses, point_id, gone in conn.execute(
            "SELECT id, name, email, role, active, uses, point_id, deleted FROM mail_recipient ORDER BY active DESC, name, id"):
        if bool(gone) != deleted or (active_only and not active):
            continue
        uses = [u for u in str(uses or "").split(",") if u in USES]
        point = names.get(point_id, "точка №%s" % point_id) if point_id else ""
        out.append({"id": rid, "name": name, "email": email, "role": role, "active": bool(active), "uses": uses, "point_id": point_id,
                    "point": point, "deleted": bool(gone), "title": "%s%s — %s" % (name, " (%s)" % role if role else "", email),
                    "uses_text": ", ".join(USES[u] for u in uses) or "не задано", "point_text": point or "все точки"})
    return out


def recipient(conn, recipient_id, deleted: Optional[bool] = False) -> Optional[dict]:
    try:
        recipient_id = int(recipient_id)
    except (TypeError, ValueError):
        return None
    rows = recipients(conn) + (recipients(conn, deleted=True) if deleted is None else [])
    return next((r for r in rows if r["id"] == recipient_id), None)


def _uses(form) -> List[str]:
    return [u for u in USES if u in {str(v) for v in _list(form, "uses")}]


def _point(conn, value) -> Optional[int]:
    value = str(value or "").strip()
    if not value or value == "0":
        return None
    if not (value.isascii() and value.isdigit()) or not conn.execute("SELECT 1 FROM point WHERE id = ?", (int(value),)).fetchone():
        raise BookError("Такой точки нет: выберите из списка.")
    return int(value)


def _shown(r: dict) -> dict:
    """What the history keeps of a recipient (words, as the person saw them)."""
    return {"name": r["name"], "email": r["email"], "role": r["role"], "uses": r["uses_text"], "point": r["point_text"]}


def save_recipient(conn, form, now: str, author: str, recipient_id=None) -> int:
    name = _name(form.get("name"), "Имя адресата")
    email = _email(form.get("email"), "Почта адресата")
    role = _name(form.get("role"), "Роль", False)
    old = None
    if recipient_id:
        old = recipient(conn, recipient_id)
        if old is None:
            raise BookError("Такого адресата нет.")
    # the forms of before #367 had no «Для чего» / «Точка»: what the form does not carry stays as it was
    uses = _uses(form) if "uses_shown" in form else (old["uses"] if old else [])
    point_id = _point(conn, form.get("point")) if "point" in form else (old["point_id"] if old else None)
    if old:
        conn.execute("UPDATE mail_recipient SET name = ?, email = ?, role = ?, uses = ?, point_id = ? WHERE id = ?",
                     (name, email, role, ",".join(uses), point_id, old["id"]))
        rid = old["id"]
    else:
        rid = conn.execute("INSERT INTO mail_recipient (name, email, role, uses, point_id, created_at, created_by) VALUES (?,?,?,?,?,?,?)",
                           (name, email, role, ",".join(uses), point_id, now, author)).lastrowid
    new = recipient(conn, rid)
    detail = {"do": "recipient_save" if old else "recipient_add", "name": name, "email": email, "role": role, "id": rid, "now": _shown(new)}
    if old:
        detail["was"] = _shown(old)
    _audit(conn, now, author, detail)
    conn.commit()
    return rid


def _set(conn, r: dict, how: str, now: str, author: str) -> bool:
    """One recipient on / off / deleted / back; False — nothing to change. No commit."""
    if how == "restore":
        if not r["deleted"]:
            return False
        conn.execute("UPDATE mail_recipient SET deleted = 0 WHERE id = ?", (r["id"],))
    elif r["deleted"]:
        return False
    elif how == "delete":
        conn.execute("UPDATE mail_recipient SET deleted = 1 WHERE id = ?", (r["id"],))
    elif how in ("on", "off"):
        if r["active"] == (how == "on"):
            return False
        conn.execute("UPDATE mail_recipient SET active = ? WHERE id = ?", (1 if how == "on" else 0, r["id"]))
    else:
        raise BookError("Такого действия нет.")
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, store.actor(author), ACTION, json.dumps(
        {"do": "recipient_" + how, "name": r["name"], "email": r["email"], "id": r["id"]}, ensure_ascii=False)))
    return True


def switch_recipient(conn, recipient_id, on: bool, now: str, author: str) -> None:
    r = recipient(conn, recipient_id)
    if r is None:
        raise BookError("Такого адресата нет.")
    _set(conn, r, "on" if on else "off", now, author)
    conn.commit()


def bulk(conn, ids, how: str, now: str, author: str) -> int:
    """«Включить / Выключить / Удалить / Вернуть» of the ticked recipients, in one go. Returns how many changed. Deleted ones are hidden
    everywhere (the letters keep their addresses) and come back by «Вернуть»."""
    if how not in BULK:
        raise BookError("Такого действия нет.")
    wanted = _ids(ids)
    if not wanted:
        raise BookError("Отметьте адресатов галочками.")
    rows = {r["id"]: r for r in recipients(conn) + recipients(conn, deleted=True)}
    done = sum(1 for i in wanted if i in rows and _set(conn, rows[i], how, now, author))
    conn.commit()
    return done


HISTORY_WORDS = {"recipient_add": "Добавлен", "recipient_save": "Изменён", "recipient_on": "Включён", "recipient_off": "Выключен",
                 "recipient_delete": "Удалён", "recipient_restore": "Возвращён"}
FIELD_WORDS = (("name", "имя"), ("email", "почта"), ("role", "роль"), ("uses", "для чего"), ("point", "точка"))


def history(conn, limit: int = 100) -> List[dict]:
    """The changes of the book, newest first: who, when, what (was → became for an edit)."""
    out = []
    for at, who, detail in conn.execute("SELECT at, author, detail FROM audit WHERE action = ? AND detail LIKE '%\"recipient_%' "
                                        "ORDER BY id DESC LIMIT ?", (ACTION, limit)):
        try:
            d = json.loads(detail)
        except ValueError:
            continue
        word = HISTORY_WORDS.get(d.get("do"))
        if not word:
            continue
        changes = []
        was, now_ = d.get("was") or {}, d.get("now") or {}
        if was and now_:
            changes = ["%s: «%s» → «%s»" % (label, was.get(k, ""), now_.get(k, "")) for k, label in FIELD_WORDS if was.get(k) != now_.get(k)]
        elif now_ and d.get("do") == "recipient_add":
            changes = ["для чего: %s" % now_.get("uses", ""), "точка: %s" % now_.get("point", "")]
        out.append({"at": at, "author": who, "word": word, "who": "%s — %s" % (d.get("name", ""), d.get("email", "")), "changes": changes})
    return out


def matching_any(conn, use: str) -> Optional[int]:
    """A point that has its own recipients for `use` (None — none has): «Возвраты» asks whether a letter of a point could go."""
    return next((r["point_id"] for r in recipients(conn, active_only=True) if use in r["uses"] and r["point_id"]), None)


def matching(conn, use: Optional[str], point_id=None) -> List[dict]:
    """The recipients a letter of `use` (for `point_id`) goes to by itself: the closest match wins — this use and this point, then this
    use for all points, then «Общее» of this point, then «Общее» for all points. Empty: nobody is set for it (the defaults stay)."""
    if not use:
        return []
    people = recipients(conn, active_only=True)
    try:
        point_id = int(point_id) if point_id else None
    except (TypeError, ValueError):
        point_id = None
    for want_use in (use, GENERAL) if use != GENERAL else (GENERAL,):
        for want_point in ((point_id, None) if point_id else (None,)):
            found = [r for r in people if want_use in r["uses"] and r["point_id"] == want_point]
            if found:
                return found
    return []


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


def _picked(conn, purpose: str, form, use, point_id) -> dict:
    """The form's choice; else the defaults of `purpose` with «Кому» of the recipients set for this letter (`use`, `point_id`) when any
    is (matching): they are ticked in the picker, the person sees and can change them before «Отправить»."""
    if form is not None and form.get(PICK):
        return dict(_read(conn, form), auto=[])
    got = defaults(conn, purpose)
    auto = [r["id"] for r in matching(conn, use, point_id)]
    if auto:
        got = dict(got, to=auto, cc=[i for i in got["cc"] if i not in auto])
    return dict(got, auto=auto)


def choice(conn, purpose: str, form=None, use: Optional[str] = None, point_id=None) -> dict:
    """THE choice of every section: what the person picked in `_mail_pick.html` (the form carries PICK), else the defaults of `purpose`
    (with the recipients set for `use` / `point_id`: _picked).
    Returns {"sender": dict|None, "to": [recipient], "cc": [recipient], "cc_self", "problems": [why it cannot go], "to_addr": [e-mails],
    "cc_addr": [e-mails, the copy to the sender included]}. Switched-off rows are left out."""
    picked = _picked(conn, purpose, form, use, point_id)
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


def pick_view(conn, purpose: str, form=None, use: Optional[str] = None, point_id=None) -> dict:
    """What `_mail_pick.html` draws: the lists and the ids chosen now (the form's, else the defaults / the recipients set for the letter);
    the recipients set for this letter first, `auto_text` says why they are ticked."""
    picked = _picked(conn, purpose, form, use, point_id)
    people = recipients(conn, active_only=True)
    people.sort(key=lambda r: r["id"] not in picked["auto"])
    auto_text = ""
    if picked["auto"]:
        first = next(r for r in people if r["id"] in picked["auto"])
        auto_text = "Отмечены адресаты, заданные для таких писем (%s, %s) в «Работа с поставщиком → Адресаты»." % (
            ", ".join(USES[u] for u in first["uses"] if u in (use, GENERAL)) or USES.get(use, ""), first["point_text"])
    return {"purpose": purpose, "senders": senders(conn, active_only=True), "recipients": people,
            "sender": picked["sender"], "to": picked["to"], "cc": picked["cc"], "cc_self": cc_self(conn), "auto_text": auto_text}


def defaults_text(conn, purpose: str) -> str:
    c = choice(conn, purpose)
    if c["problems"]:
        return "не настроено: " + ", ".join(c["problems"])
    return "с %s на %s%s" % (c["sender"]["address"], ", ".join(c["to_addr"]), " (копия: %s)" % ", ".join(c["cc_addr"]) if c["cc_addr"] else "")


def dumps(c: dict) -> str:
    return json.dumps({"sender": c["sender_id"], "to": c["to_addr"], "cc": c["cc_addr"]}, ensure_ascii=False)
