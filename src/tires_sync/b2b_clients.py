"""The section «B2B» of the panel (the owner 2026-12-07): the sales channel to workshops, masters and tyre services.

A B2B client is a panel login of the role «client». Its card is made of what already is — the login and the switch (panel_user /
panel_user_role.active), the name (display_name), the main phone (client_profile.phone, the same the client keeps in «Профиль»), the
conditions (client_terms, unchanged) — plus what is new here: the kind, the legal data, the manager, the status, the level, the source,
the tags, the notes, the start (b2b_client), the contacts with roles (b2b_contact), the addresses of delivery (b2b_address) and the
requests (b2b_request: the client asks for an address; later the site's requests). Nothing here counts a price or money: the orders tab
only reads the sums of the orders as they are. Every change goes to the journal (audit) with the client's login."""
from __future__ import annotations

import json
import re
import secrets
from datetime import date
from typing import List, Optional

from . import connections, users

KINDS = {"workshop": "Мастерская", "tire_service": "Шиномонтаж", "master": "Мастер", "other": "Другое"}
STATUSES = {"active": "Активен", "paused": "Приостановлен", "off": "Выключен"}
STATUS_HINTS = {"active": "входит и заказывает", "paused": "входит и смотрит каталог, заказать не может",
                "off": "не входит и не заказывает; данные и заказы сохраняются"}
CONTACT_ROLES = ("Владелец", "Директор", "Закупки", "Бухгалтерия", "Мастер", "Приёмка")      # suggestions; any role may be typed
REQUEST_KINDS = {"address": "Адрес доставки", "partner": "Стать партнёром"}       # «partner»: the form of the site (POST /api/site/v1/leads)
REQUEST_STATUSES = {"new": "На рассмотрении", "in_work": "В работе", "accepted": "Принята", "rejected": "Отклонена"}   # «in_work»: a lead only
# the formats of a lead of the site (its form «Стать партнёром», the owner 2026-12-07)
LEAD_FORMATS = {"sell": "Продаёт без склада", "pickup": "Пункт выдачи", "refer": "Передаёт клиентов"}
LEAD_TEXT_MAX = {"name": 80, "address": 200, "comment": 1000}
TEXT_MAX = {"legal_name": 120, "inn": 12, "legal_address": 200, "source": 60, "tags": 200, "notes": 2000, "contact": 80,
            "role": 40, "email": 80, "level": 40, "reason": 300}
ADDRESS_FIELDS = ("label", "city", "street", "house", "recipient", "recipient_phone", "driver_note")
ADDRESS_LIMITS = {"label": 60, "city": 60, "street": 120, "house": 30, "recipient": 60, "recipient_phone": 40, "driver_note": 200}
ADDRESS_NAMES = {"label": "Название", "city": "Город", "street": "Улица", "house": "Дом", "recipient": "Получатель",
                 "recipient_phone": "Телефон получателя", "driver_note": "Комментарий для водителя"}
ADDRESS_NEEDED = ("city", "street", "house")
MAX_ADDRESSES = 30
MAX_CONTACTS = 20
MAX_OPEN_REQUESTS = 5                                         # a client's requests waiting at once
JOURNAL_ACTIONS = ("user_added", "user_on", "user_off", "user_role", "user_password", "client_own_name", "client_pct_changed",
                   "client_warehouses_changed", "login_reset_created", "b2b_client_created", "b2b_client_saved", "b2b_status",
                   "b2b_contact_added", "b2b_contact_changed", "b2b_contact_removed", "b2b_address_added", "b2b_address_changed",
                   "b2b_address_removed", "b2b_address_default", "b2b_address_confirmed", "b2b_request_new", "b2b_request_accepted", "b2b_request_rejected", "b2b_lead_client",
                   "b2b_program_models", "b2b_program_tier", "b2b_program_pin", "client_pickup",
                   "b2b_money", "b2b_money_undo", "b2b_credit_limit", "client_brand_flag",
                   "b2b_referral_new", "b2b_referral_closed", "b2b_referral_level", "b2b_referral_paid", "b2b_referral_paid_undo",
                   "b2b_point_made", "b2b_cash_received", "b2b_cash_undone",
                   "b2b_kpi_award", "b2b_kpi_refuse", "b2b_kpi_award_undo", "b2b_kpi_writeoff", "b2b_kpi_writeoff_undo",
                   "b2b_point_joined", "b2b_point_left", "b2b_member_added", "b2b_member_saved", "b2b_member_off", "b2b_member_on",
                   "b2b_member_removed", "b2b_invite_applied", "b2b_invite_unfinished", "b2b_orders_switch", "b2b_look_changed", "b2b_nav_moved",
                   "b2b_look_reset")
ADDRESS_ACTIONS = ("b2b_address_added", "b2b_address_changed", "b2b_address_removed", "b2b_address_default", "b2b_address_confirmed", "b2b_request_new",
                   "b2b_request_accepted", "b2b_request_rejected")
_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_FIELDS = ("name", "kind", "legal_name", "inn", "legal_address", "phone", "manager", "manager_phone", "level_id", "source", "tags", "notes", "started_on")


class ClientError(ValueError):
    """The text is for the office (or the client, for its request); `field`: the field of the form it is about."""

    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    from .store import actor
    author = actor(author)                                    # «Работать как клиент»: never the client's own login
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, action, json.dumps(detail, ensure_ascii=False)))


def _tx(conn, work):
    """Run `work()` in one transaction: all or nothing."""
    try:
        out = work()
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return out


# ---- «B2B → Настройки»: the phone of the client's panel (the owner 2026-12-08) ---------------------------------------------------------

SUPPORT_PHONE_KEY = "shop.support_phone"     # app_state; not set: the line «При возникновении вопросов…» is not drawn
PHONE_MAX = 40


def phone_href(phone: str) -> str:
    """«tel:+7…» of a phone as typed («+7 900 000-00-00», «8 900 …», «900 …»); "" when it is no phone."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    return "tel:+" + digits if 10 <= len(digits) <= 15 else ""


def support_phone(conn) -> dict:
    """{"phone": as the owner typed it, "href": "tel:+7…"}; empty when not set."""
    from .store import get_state
    phone = " ".join((get_state(conn, SUPPORT_PHONE_KEY) or "").split())
    href = phone_href(phone)
    return {"phone": phone if href else "", "href": href}


def set_support_phone(conn, phone, now: str, author: str) -> str:
    """Empty clears it (the line is not drawn). Journal «b2b_support_phone»."""
    phone = " ".join(str(phone or "").split())[:PHONE_MAX]
    if phone and not phone_href(phone):
        raise ClientError("Телефон: впишите номер, например +7 900 000-00-00.", "support_phone")
    before = support_phone(conn)["phone"]

    def work():
        conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (SUPPORT_PHONE_KEY, phone))
        if phone != before:
            _audit(conn, now, author, "b2b_support_phone", {"was": before, "now": phone})
    _tx(conn, work)
    return phone


def is_client(conn, login: str) -> bool:
    login = users.normalize(login)
    return users.exists(conn, login) and users.get_role(conn, login)["role"] == "client" \
        and not conn.execute("SELECT 1 FROM b2b_member WHERE login = ?", (login,)).fetchone()     # a person of a company (b2b_groups) is no client


def _need_client(conn, login: str) -> str:
    login = users.normalize(login)
    if not is_client(conn, login):
        raise ClientError("Клиента «%s» нет." % login)
    return login


def generate_password() -> str:
    """12 signs without the look-alikes (0/O, 1/l/I): read aloud or typed from a screen once."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(12))


def staff(conn) -> List[dict]:
    """Who may be a client's manager: an active user of the office (never a client nor a point)."""
    return [u for u in users.list_users(conn) if u["active"] and u["role"] not in ("client", "point", "driver")]


def _check_manager(conn, login: str) -> str:
    login = users.normalize(login) if login else ""
    if login and (not users.exists(conn, login) or users.get_role(conn, login)["role"] in ("client", "point")):
        raise ClientError("Ответственный: выберите сотрудника панели.", "manager")
    return login


def manager_contact(conn, login: str) -> dict:
    """Whom the client calls: {"name", "phone", "href"} — the manager of its card and the phone typed there, else the phone for questions
    of «B2B → Настройки» (the owner 2026-12-26: «ответственный менеджер и его телефон меняются в админке»)."""
    card = info(conn, login)
    name = ""
    if card["manager"] and users.exists(conn, card["manager"]):
        name = users.get_role(conn, card["manager"])["display_name"] or card["manager"]
    phone = card["manager_phone"] or support_phone(conn)["phone"]
    return {"name": name, "phone": phone, "href": phone_href(phone) if phone else ""}


def manager_of(conn, login: str) -> str:
    """The client's own manager while that login is an active office user; "" otherwise (the general «Ответственный за заказы клиентов»)."""
    row = conn.execute("SELECT manager FROM b2b_client WHERE login = ?", (users.normalize(login),)).fetchone()
    who = row[0] if row else ""
    if who and users.exists(conn, who) and users.is_active(conn, who) and users.get_role(conn, who)["role"] not in ("client", "point"):
        return who
    return ""


def status_of(conn, login: str) -> str:
    """«off»: the login is switched off; else the card's status («active» / «paused»)."""
    login = users.normalize(login)
    if not users.is_active(conn, login):
        return "off"
    row = conn.execute("SELECT status FROM b2b_client WHERE login = ?", (login,)).fetchone()
    return row[0] if row and row[0] in ("active", "paused") else "active"


def may_order(conn, login: str) -> Optional[str]:
    """None: the client may order now; else the text why not (shop_cart.place refuses with it)."""
    status = status_of(conn, login)
    if status == "off":
        return "Вход клиента выключен: заказ не оформлен. Свяжитесь с менеджером."
    if status == "paused":
        return "Заказы приостановлены: свяжитесь с менеджером."
    return None


# ---- the levels (the office's list) -------------------------------------------------------------------------------------------------

def levels(conn, with_removed: bool = False) -> List[dict]:
    rows = conn.execute("SELECT id, name, removed_at FROM b2b_level %s ORDER BY name COLLATE NOCASE, id"
                        % ("" if with_removed else "WHERE removed_at = ''"))
    return [{"id": r[0], "name": r[1], "removed": bool(r[2])} for r in rows]


def add_level(conn, name, now: str, author: str) -> int:
    name = _text(name, TEXT_MAX["level"])
    if not name:
        raise ClientError("Метка: впишите название.", "level")
    if any(l["name"].casefold() == name.casefold() for l in levels(conn)):
        raise ClientError("Метка «%s» уже есть." % name, "level")

    def work():
        lid = conn.execute("INSERT INTO b2b_level (name, created_at) VALUES (?, ?)", (name, now)).lastrowid
        _audit(conn, now, author, "b2b_level_added", {"name": name})
        return lid
    return _tx(conn, work)


def remove_level(conn, level_id, now: str, author: str) -> None:
    """Off the list for new choices; the clients that have it keep it (shown as it was)."""
    row = conn.execute("SELECT name FROM b2b_level WHERE id = ? AND removed_at = ''", (level_id,)).fetchone()
    if row is None:
        raise ClientError("Этой группы нет.")

    def work():
        conn.execute("UPDATE b2b_level SET removed_at = ? WHERE id = ?", (now, level_id))
        _audit(conn, now, author, "b2b_level_removed", {"name": row[0]})
    _tx(conn, work)


def _level_name(conn, level_id) -> str:
    row = conn.execute("SELECT name FROM b2b_level WHERE id = ?", (level_id,)).fetchone() if level_id else None
    return row[0] if row else ""


# ---- the card -----------------------------------------------------------------------------------------------------------------------

def info(conn, login: str) -> dict:
    """«Основное» of the card."""
    login = users.normalize(login)
    role = users.get_role(conn, login)
    row = conn.execute("SELECT kind, legal_name, inn, legal_address, manager, level_id, source, tags, notes, started_on, manager_phone FROM b2b_client "
                       "WHERE login = ?", (login,)).fetchone()
    phone = conn.execute("SELECT phone FROM client_profile WHERE login = ?", (login,)).fetchone()
    out = dict(zip(("kind", "legal_name", "inn", "legal_address", "manager", "level_id", "source", "tags", "notes", "started_on", "manager_phone"),
                   row or ("", "", "", "", "", None, "", "", "", "", "")))
    out.update(login=login, name=role["display_name"], phone=phone[0] if phone else "", status=status_of(conn, login),
               level=_level_name(conn, out["level_id"]), tag_list=[t for t in (x.strip() for x in out["tags"].split(",")) if t])
    return out


def _clean_info(conn, form) -> dict:
    name = _text(form.get("name"), users.NAME_MAX)
    if not name:
        raise ClientError("Название: впишите название компании или имя.", "name")
    kind = form.get("kind", "") or ""
    if kind and kind not in KINDS:
        raise ClientError("Тип клиента: выберите из списка.", "kind")
    phone = str(form.get("phone", "") or "").strip()
    if phone:
        phone = connections.normalize_phone(phone)
        if not phone:
            raise ClientError("Телефон: российский номер, например +7 900 000-00-00.", "phone")
    inn = re.sub(r"\s+", "", str(form.get("inn", "") or ""))
    if inn and not re.fullmatch(r"\d{10}|\d{12}", inn):
        raise ClientError("ИНН: 10 или 12 цифр.", "inn")
    level_id = str(form.get("level_id", "") or "").strip()
    if level_id:
        if not level_id.isdigit() or not conn.execute("SELECT 1 FROM b2b_level WHERE id = ?", (int(level_id),)).fetchone():
            raise ClientError("Метка: выберите из списка.", "level_id")
        level_id = int(level_id)
    else:
        level_id = None
    started = str(form.get("started_on", "") or "").strip()
    if started:
        try:
            date.fromisoformat(started)
        except ValueError:
            raise ClientError("Дата начала работы: ДД.ММ.ГГГГ.", "started_on") from None
    manager_phone = str(form.get("manager_phone", "") or "").strip()
    if manager_phone:
        manager_phone = connections.normalize_phone(manager_phone)
        if not manager_phone:
            raise ClientError("Телефон менеджера: российский номер, например +7 900 000-00-00.", "manager_phone")
    tags = ", ".join(dict.fromkeys(t for t in (_text(x, 30) for x in str(form.get("tags", "") or "").split(",")) if t))[:TEXT_MAX["tags"]]
    notes = str(form.get("notes", "") or "").strip().replace("\r\n", "\n")[:TEXT_MAX["notes"]]
    return {"name": name, "kind": kind, "legal_name": _text(form.get("legal_name"), TEXT_MAX["legal_name"]), "inn": inn,
            "legal_address": _text(form.get("legal_address"), TEXT_MAX["legal_address"]), "phone": phone,
            "manager": _check_manager(conn, form.get("manager", "")), "manager_phone": manager_phone, "level_id": level_id,
            "source": _text(form.get("source"), TEXT_MAX["source"]), "tags": tags, "notes": notes, "started_on": started}


def _write_info(conn, login: str, data: dict, now: str, author: str) -> None:
    conn.execute("UPDATE panel_user_role SET display_name = ?, updated = ?, updated_by = ? WHERE login = ?", (data["name"], now, author, login))
    cols = ("kind", "legal_name", "inn", "legal_address", "manager", "manager_phone", "level_id", "source", "tags", "notes", "started_on")
    conn.execute("INSERT INTO b2b_client (login, %s, updated_at, updated_by) VALUES (?, %s, ?, ?) ON CONFLICT (login) DO UPDATE SET %s, "
                 "updated_at = excluded.updated_at, updated_by = excluded.updated_by"
                 % (", ".join(cols), ", ".join("?" * len(cols)), ", ".join("%s = excluded.%s" % (c, c) for c in cols)),
                 [login] + [data[c] for c in cols] + [now, author])
    conn.execute("INSERT INTO client_profile (login, phone, address, updated_at) VALUES (?, ?, '', ?) ON CONFLICT (login) DO UPDATE SET "
                 "phone = excluded.phone, updated_at = excluded.updated_at", (login, data["phone"], now))


def _shown(conn, key: str, value):
    if key == "level_id":
        return _level_name(conn, value)
    if key == "kind":
        return KINDS.get(value, value)
    return value


def save_info(conn, login: str, form, now: str, author: str) -> bool:
    """«Основное»: all checked before any is written; the journal gets «было → стало». False: nothing changed."""
    login = _need_client(conn, login)
    old = info(conn, login)
    data = _clean_info(conn, form)
    changes = {k: [_shown(conn, k, old[k]), _shown(conn, k, data[k])] for k in _FIELDS if old[k] != data[k]}
    if "notes" in changes:
        changes["notes"] = ["…", "…"]                         # the notes are long: the journal says they changed, not what
    if not changes:
        return False

    def work():
        _write_info(conn, login, data, now, author)
        _audit(conn, now, author, "b2b_client_saved", {"login": login, "changes": changes})
    _tx(conn, work)
    return True


def create(conn, form, now: str, author: str) -> dict:
    """A new client from the office: the login, the password (typed, or made here when left empty), the card's fields. One transaction:
    a refusal leaves nothing. Returns {"login", "password" (only when made here: shown once, never kept)}."""
    data = _clean_info(conn, form)
    login = users.normalize(form.get("login", ""))
    if not login:
        raise ClientError("Логин: впишите его.", "login")
    typed = str(form.get("password", "") or "")
    password = typed or generate_password()
    try:
        users.add_user(conn, login, password, now, role="client", display_name=data["name"], author=author, commit=False)
    except users.UserError as err:
        conn.rollback()
        text = str(err)
        raise ClientError(text, "password" if text.startswith("Пароль") else "login") from None

    def work():
        _write_info(conn, login, data, now, author)
        _audit(conn, now, author, "b2b_client_created", {"login": login, "name": data["name"]})
    _tx(conn, work)
    return {"login": login, "password": "" if typed else password}


def set_status(conn, login: str, status: str, now: str, author: str) -> bool:
    """«Активен» / «Приостановлен» (signs in, never orders) / «Выключен» (the login off: its sessions end). The data and the orders stay.
    False: nothing changed."""
    login = _need_client(conn, login)
    if status not in STATUSES:
        raise ClientError("Статус: выберите из списка.", "status")
    old = status_of(conn, login)
    if old == status:
        return False
    if status == "off":
        users.set_active(conn, login, False, now, author)
    elif old == "off":
        users.set_active(conn, login, True, now, author)

    def work():
        if status != "off":
            conn.execute("INSERT INTO b2b_client (login, status, updated_at, updated_by) VALUES (?, ?, ?, ?) ON CONFLICT (login) DO UPDATE "
                         "SET status = excluded.status, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                         (login, status, now, author))
        _audit(conn, now, author, "b2b_status", {"login": login, "from": STATUSES[old], "to": STATUSES[status]})
    _tx(conn, work)
    return True


# ---- the contacts -------------------------------------------------------------------------------------------------------------------

def contacts(conn, login: str) -> List[dict]:
    rows = conn.execute("SELECT id, name, role, phone, email FROM b2b_contact WHERE login = ? AND removed_at = '' ORDER BY id",
                        (users.normalize(login),))
    return [dict(zip(("id", "name", "role", "phone", "email"), r)) for r in rows]


def _clean_contact(form) -> dict:
    out = {"name": _text(form.get("name"), TEXT_MAX["contact"]), "role": _text(form.get("role"), TEXT_MAX["role"]),
           "phone": str(form.get("phone", "") or "").strip(), "email": _text(form.get("email"), TEXT_MAX["email"])}
    if not out["name"]:
        raise ClientError("Контакт: впишите имя.", "c_name")
    if out["phone"]:
        out["phone"] = connections.normalize_phone(out["phone"])
        if not out["phone"]:
            raise ClientError("Телефон контакта: российский номер, например +7 900 000-00-00.", "c_phone")
    if out["email"] and not _EMAIL.match(out["email"]):
        raise ClientError("Почта контакта: например name@example.com.", "c_email")
    return out


def _contact_text(c: dict) -> str:
    return "%s%s" % (c.get("name", ""), " (%s)" % c["role"] if c.get("role") else "")


def save_contact(conn, login: str, contact_id, form, now: str, author: str) -> int:
    login = _need_client(conn, login)
    data = _clean_contact(form)
    now_list = contacts(conn, login)

    def work():
        if contact_id:
            old = next((c for c in now_list if str(c["id"]) == str(contact_id)), None)
            if old is None:
                raise ClientError("Этого контакта нет.")
            conn.execute("UPDATE b2b_contact SET name = ?, role = ?, phone = ?, email = ? WHERE id = ?",
                         (data["name"], data["role"], data["phone"], data["email"], old["id"]))
            if any(old[k] != data[k] for k in data):
                _audit(conn, now, author, "b2b_contact_changed", {"login": login, "from": _contact_text(old), "to": _contact_text(data)})
            return old["id"]
        if len(now_list) >= MAX_CONTACTS:
            raise ClientError("Контактов не больше %d." % MAX_CONTACTS)
        cid = conn.execute("INSERT INTO b2b_contact (login, name, role, phone, email, created_at) VALUES (?,?,?,?,?,?)",
                           (login, data["name"], data["role"], data["phone"], data["email"], now)).lastrowid
        _audit(conn, now, author, "b2b_contact_added", {"login": login, "contact": _contact_text(data)})
        return cid
    return _tx(conn, work)


def remove_contact(conn, login: str, contact_id, now: str, author: str) -> None:
    login = _need_client(conn, login)
    old = next((c for c in contacts(conn, login) if str(c["id"]) == str(contact_id)), None)
    if old is None:
        raise ClientError("Этого контакта нет.")

    def work():
        conn.execute("UPDATE b2b_contact SET removed_at = ? WHERE id = ?", (now, old["id"]))
        _audit(conn, now, author, "b2b_contact_removed", {"login": login, "contact": _contact_text(old)})
    _tx(conn, work)


# ---- the addresses ------------------------------------------------------------------------------------------------------------------

def _address_line(a: dict) -> str:
    return ", ".join(p for p in (a.get("city"), a.get("street"), ("д. " + a["house"]) if a.get("house") else "") if p)


def _address_row(r) -> dict:
    out = dict(zip(("id",) + ADDRESS_FIELDS + ("is_default", "removed_at", "confirmed"), r))
    out["is_default"] = bool(out["is_default"])
    out["confirmed"] = bool(out["confirmed"])
    out["address"] = _address_line(out)
    return out


def addresses(conn, login: str, removed: bool = False, confirmed_only: bool = False) -> List[dict]:
    """The client's addresses now, «по умолчанию» first; `removed`: the removed ones instead (the history), the newest first;
    `confirmed_only`: only the ones the administrator confirmed — what the client is offered (the owner 2026-12-10)."""
    rows = conn.execute("SELECT id, %s, is_default, removed_at, confirmed FROM b2b_address WHERE login = ? AND removed_at %s%s ORDER BY %s"
                        % (", ".join(ADDRESS_FIELDS), "!= ''" if removed else "= ''", " AND confirmed = 1" if confirmed_only else "",
                           "removed_at DESC" if removed else "is_default DESC, id"),
                        (users.normalize(login),))
    return [_address_row(r) for r in rows]


def address(conn, login: str, address_id, confirmed_only: bool = False) -> Optional[dict]:
    """One address of this login (None: another's, removed or no such; `confirmed_only`: or not confirmed)."""
    try:
        aid = int(address_id)
    except (TypeError, ValueError):
        return None
    return next((a for a in addresses(conn, login, confirmed_only=confirmed_only) if a["id"] == aid), None)


def clean_address(form) -> dict:
    out = {k: _text(form.get(k), ADDRESS_LIMITS[k]) for k in ADDRESS_FIELDS}
    for key in ADDRESS_NEEDED:
        if not out[key]:
            raise ClientError("%s: впишите." % ADDRESS_NAMES[key], key)
    if out["recipient_phone"]:
        tel = connections.normalize_phone(out["recipient_phone"])
        if not tel:
            raise ClientError("Телефон получателя: российский номер, например +7 900 000-00-00.", "recipient_phone")
        out["recipient_phone"] = tel
    return out


def _text_of(a: dict) -> str:
    return (a.get("label") + ": " if a.get("label") else "") + _address_line(a)


def _add_address(conn, login: str, data: dict, make_default: bool, now: str, author: str, confirmed: bool = True) -> int:
    now_list = addresses(conn, login)
    if len(now_list) >= MAX_ADDRESSES:
        raise ClientError("Адресов не больше %d." % MAX_ADDRESSES)
    aid = conn.execute("INSERT INTO b2b_address (login, %s, is_default, created_at, updated_at, confirmed) VALUES (?, %s, 0, ?, ?, ?)"
                       % (", ".join(ADDRESS_FIELDS), ", ".join("?" * len(ADDRESS_FIELDS))),
                       [login] + [data[k] for k in ADDRESS_FIELDS] + [now, now, int(confirmed)]).lastrowid
    _audit(conn, now, author, "b2b_address_added", {"login": login, "address": _text_of(data), "confirmed": bool(confirmed)})
    if make_default or not now_list:
        _set_default(conn, login, aid, now, author)
    return aid


def save_address(conn, login: str, address_id, form, now: str, author: str) -> int:
    """Add (address_id empty) or change one address; the first one is «по умолчанию» by itself, a tick «по умолчанию» moves it here."""
    login = _need_client(conn, login)
    data = clean_address(form)
    make_default = form.get("is_default") == "1"
    # «Подтверждён» (the owner 2026-12-10): the form of the card sends `confirmed_field`; a form without it keeps the address as it is
    confirmed = (form.get("confirmed") == "1") if form.get("confirmed_field") == "1" else None

    def work():
        if not address_id:
            return _add_address(conn, login, data, make_default, now, author, True if confirmed is None else confirmed)
        old = address(conn, login, address_id)
        if old is None:
            raise ClientError("Этого адреса нет.")
        conn.execute("UPDATE b2b_address SET %s, updated_at = ? WHERE id = ?" % ", ".join("%s = ?" % k for k in ADDRESS_FIELDS),
                     [data[k] for k in ADDRESS_FIELDS] + [now, old["id"]])
        if any(old[k] != data[k] for k in ADDRESS_FIELDS):
            _audit(conn, now, author, "b2b_address_changed", {"login": login, "from": _text_of(old), "to": _text_of(data)})
        if make_default:
            _set_default(conn, login, old["id"], now, author)
        if confirmed is not None and confirmed != old["confirmed"]:
            _confirm(conn, login, old, confirmed, now, author)
        return old["id"]
    return _tx(conn, work)


def _confirm(conn, login: str, a: dict, on: bool, now: str, author: str) -> None:
    conn.execute("UPDATE b2b_address SET confirmed = ?, updated_at = ? WHERE id = ?", (int(on), now, a["id"]))
    _audit(conn, now, author, "b2b_address_confirmed", {"login": login, "address": _text_of(a), "on": bool(on)})


def set_confirmed(conn, login: str, address_id, on: bool, now: str, author: str) -> bool:
    """«Подтвердить» / «Снять подтверждение» of an address: only a confirmed one is offered to the client (its checkout, «Пункт B2B-партнёра
    по умолчанию»); the orders made before keep their address. True when it changed."""
    login = users.normalize(login)
    a = address(conn, login, address_id)
    if a is None:
        raise ClientError("Этого адреса нет.")
    if a["confirmed"] == bool(on):
        return False
    _tx(conn, lambda: _confirm(conn, login, a, bool(on), now, author))
    return True


def _set_default(conn, login: str, aid: int, now: str, author: str) -> None:
    was = next((a for a in addresses(conn, login) if a["is_default"]), None)
    if was is not None and was["id"] == aid:
        return
    conn.execute("UPDATE b2b_address SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END WHERE login = ? AND removed_at = ''", (aid, login))
    _audit(conn, now, author, "b2b_address_default", {"login": login, "address": _text_of(address(conn, login, aid) or {})})


def set_default(conn, login: str, address_id, now: str, author: str) -> None:
    login = users.normalize(login)
    a = address(conn, login, address_id)
    if a is None:
        raise ClientError("Этого адреса нет.")
    _tx(conn, lambda: _set_default(conn, login, a["id"], now, author))


def remove_address(conn, login: str, address_id, now: str, author: str) -> None:
    """The address is no longer offered (its row stays: the history); removing the default one makes the next one the default."""
    login = users.normalize(login)
    a = address(conn, login, address_id)
    if a is None:
        raise ClientError("Этого адреса нет.")

    def work():
        conn.execute("UPDATE b2b_address SET removed_at = ?, is_default = 0 WHERE id = ?", (now, a["id"]))
        _audit(conn, now, author, "b2b_address_removed", {"login": login, "address": _text_of(a)})
        rest = addresses(conn, login)
        if a["is_default"] and rest:
            conn.execute("UPDATE b2b_address SET is_default = 1 WHERE id = ?", (rest[0]["id"],))
    _tx(conn, work)


def delivery_of(conn, login: str, address_id, phone: str, name: str) -> Optional[dict]:
    """The fields of the checkout's delivery (shop_cart.DELIVERY) of a picked address; an empty recipient is the client (its first contact
    or name), an empty phone of the recipient the phone of the order. None: not this client's address."""
    a = address(conn, login, address_id, confirmed_only=True)
    if a is None:
        return None
    first = contacts(conn, login)[:1]
    return {"city": a["city"], "street": a["street"], "house": a["house"],
            "recipient": a["recipient"] or (first[0]["name"] if first else "") or name or login,
            "recipient_phone": a["recipient_phone"] or phone, "driver_note": a["driver_note"]}


# ---- the requests -------------------------------------------------------------------------------------------------------------------

def _request_row(r) -> dict:
    try:
        payload = json.loads(r[3])
    except (TypeError, ValueError):
        payload = {}
    out = dict(zip(("id", "kind", "login", "payload", "status", "reason", "created_at", "decided_at", "decided_by", "result_id"),
                   (r[0], r[1], r[2], payload) + tuple(r[4:])))
    out["kind_label"] = REQUEST_KINDS.get(out["kind"], out["kind"])
    out["status_label"] = REQUEST_STATUSES.get(out["status"], out["status"])
    out["text"] = _text_of(payload) if out["kind"] == "address" else str(payload.get("address") or payload.get("text", ""))
    if out["kind"] == "partner":
        out["format_labels"] = [LEAD_FORMATS.get(f, f) for f in payload.get("formats") or []]
    return out


def requests(conn, status: str = "", login: str = "", limit: int = 300) -> List[dict]:
    where, args = [], []
    if status:
        where.append("status = ?")
        args.append(status)
    if login:
        where.append("login = ?")
        args.append(users.normalize(login))
    rows = conn.execute("SELECT id, kind, login, payload, status, reason, created_at, decided_at, decided_by, result_id FROM b2b_request "
                        "%s ORDER BY (status = 'new') DESC, id DESC LIMIT ?" % ("WHERE " + " AND ".join(where) if where else ""), args + [limit])
    return [_request_row(r) for r in rows]


def pending_count(conn, login: str = "") -> int:
    if login:
        return conn.execute("SELECT COUNT(*) FROM b2b_request WHERE status = 'new' AND login = ?", (users.normalize(login),)).fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM b2b_request WHERE status = 'new'").fetchone()[0]


def request_address(conn, login: str, form, now: str) -> int:
    """The client asks for an address of delivery (its «Профиль»): checked as the office's form; the office accepts or rejects it."""
    login = _need_client(conn, login)
    data = clean_address(form)
    if pending_count(conn, login) >= MAX_OPEN_REQUESTS:
        raise ClientError("Заявок на рассмотрении не больше %d: дождитесь ответа менеджера." % MAX_OPEN_REQUESTS)

    def work():
        rid = conn.execute("INSERT INTO b2b_request (kind, login, payload, created_at) VALUES ('address', ?, ?, ?)",
                           (login, json.dumps(data, ensure_ascii=False), now)).lastrowid
        _audit(conn, now, login, "b2b_request_new", {"login": login, "address": _text_of(data), "id": rid})
        return rid
    return _tx(conn, work)


def request_by_id(conn, request_id) -> Optional[dict]:
    row = conn.execute("SELECT id, kind, login, payload, status, reason, created_at, decided_at, decided_by, result_id FROM b2b_request "
                       "WHERE id = ?", (int(request_id),)).fetchone() if str(request_id).isdigit() else None
    return _request_row(row) if row else None


def _open_request(conn, request_id) -> dict:
    found = request_by_id(conn, request_id)
    if found is None or found["status"] not in ("new", "in_work"):
        raise ClientError("Заявка уже рассмотрена или её нет.")
    return found


def accept(conn, request_id, now: str, author: str) -> dict:
    """«Принять»: an address request adds the address (the first one becomes the default)."""
    req = _open_request(conn, request_id)
    if req["kind"] != "address":
        raise ClientError("Эту заявку принимают в её разделе.")
    login = _need_client(conn, req["login"])
    data = clean_address(req["payload"])

    def work():
        aid = _add_address(conn, login, data, False, now, author)
        conn.execute("UPDATE b2b_request SET status = 'accepted', decided_at = ?, decided_by = ?, result_id = ? WHERE id = ? AND status = 'new'",
                     (now, author, aid, req["id"]))
        _audit(conn, now, author, "b2b_request_accepted", {"login": login, "address": _text_of(data), "id": req["id"]})
        return dict(req, result_id=aid)
    return _tx(conn, work)


def reject(conn, request_id, reason, now: str, author: str) -> dict:
    """«Отклонить»: with a reason the client reads beside its request."""
    req = _open_request(conn, request_id)
    reason = _text(reason, TEXT_MAX["reason"])
    if not reason:
        raise ClientError("Причина: впишите — её увидит клиент." if req["kind"] == "address" else "Причина: впишите её.", "reason")

    def work():
        if conn.execute("UPDATE b2b_request SET status = 'rejected', reason = ?, decided_at = ?, decided_by = ? WHERE id = ? AND status = ?",
                        (reason, now, author, req["id"], req["status"])).rowcount != 1:
            raise ClientError("Заявку уже изменили: обновите страницу.")
        if req["kind"] == "partner":
            _audit(conn, now, author, "b2b_lead_rejected", {"lead": req["id"], "reason": reason})
        else:
            _audit(conn, now, author, "b2b_request_rejected", {"login": req["login"], "address": req["text"], "reason": reason, "id": req["id"]})
        return dict(req, reason=reason)
    return _tx(conn, work)


# ---- the leads of the site («Стать партнёром») ----------------------------------------------------------------------------------------

def lead_id(conn, site_id: str) -> Optional[int]:
    row = conn.execute("SELECT request_id FROM site_lead WHERE site_id = ?", (site_id,)).fetchone()
    return row[0] if row else None


def add_lead(conn, data: dict, now: str) -> tuple:
    """A lead of the site: one request «Стать партнёром» per siteId. Returns (id, made): made False — a repeat (or another process was
    first), the same id. `data`: site_id, name, phone, address, formats, comment, created_at (site_api.parse_lead)."""
    found = lead_id(conn, data["site_id"])
    if found:
        return found, False
    payload = {k: data[k] for k in ("name", "phone", "address", "formats", "comment", "created_at")}
    payload["site_id"] = data["site_id"]
    try:
        rid = conn.execute("INSERT INTO b2b_request (kind, payload, created_at) VALUES ('partner', ?, ?)",
                           (json.dumps(payload, ensure_ascii=False), now)).lastrowid
        if conn.execute("INSERT OR IGNORE INTO site_lead (site_id, request_id, received_at) VALUES (?,?,?)",
                        (data["site_id"], rid, now)).rowcount != 1:
            conn.rollback()
            return lead_id(conn, data["site_id"]), False
        _audit(conn, now, "site", "b2b_lead_new", {"lead": rid, "site_id": data["site_id"],
                                                   "formats": [LEAD_FORMATS.get(f, f) for f in data["formats"]]})
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return rid, True


def lead(conn, request_id) -> Optional[dict]:
    found = request_by_id(conn, request_id)
    return found if found and found["kind"] == "partner" else None


def _open_lead(conn, request_id) -> dict:
    found = lead(conn, request_id)
    if found is None:
        raise ClientError("Такой заявки нет.")
    if found["status"] not in ("new", "in_work"):
        raise ClientError("Заявка уже рассмотрена.")
    return found


def lead_in_work(conn, request_id, now: str, author: str) -> dict:
    """«В работе»: the manager took the lead (it leaves the digit of «B2B»)."""
    req = _open_lead(conn, request_id)
    if req["status"] == "in_work":
        raise ClientError("Заявка уже в работе.")

    def work():
        if conn.execute("UPDATE b2b_request SET status = 'in_work', decided_at = ?, decided_by = ? WHERE id = ? AND status = 'new'",
                        (now, author, req["id"])).rowcount != 1:
            raise ClientError("Заявку уже изменили: обновите страницу.")
        _audit(conn, now, author, "b2b_lead_in_work", {"lead": req["id"]})
        return req
    return _tx(conn, work)


def lead_form(conn, request_id) -> dict:
    """The form «+ Новый клиент» filled from a lead: the name (the point and its address), the phone, the source «Сайт», the formats as
    tags, the notes (the contact, the address, the comment); the client's card has no formats of its own."""
    req = _open_lead(conn, request_id)
    p = req["payload"]
    notes = ["Заявка с сайта №%d «Стать партнёром»." % req["id"]]
    if p.get("name"):
        notes.append("Контакт: %s, %s." % (p["name"], p.get("phone", "")))
    if p.get("address"):
        notes.append("Точка и адрес: %s." % p["address"])
    if req.get("format_labels"):
        notes.append("Форматы: %s." % ", ".join(req["format_labels"]))
    if p.get("comment"):
        notes.append("Комментарий: %s" % p["comment"])
    return {"lead": str(req["id"]), "name": (p.get("address") or p.get("name") or "")[:users.NAME_MAX], "phone": p.get("phone", ""),
            "source": "Сайт", "tags": ", ".join(req.get("format_labels") or []), "notes": "\n".join(notes)[:TEXT_MAX["notes"]],
            "started_on": date.today().isoformat(), "contact_name": p.get("name", "")}


def lead_client_made(conn, request_id, login: str, now: str, author: str) -> None:
    """«Создать клиента» done: the lead is «Принята» with the client's login; the lead's person becomes the client's contact."""
    req = _open_lead(conn, request_id)
    login = _need_client(conn, login)
    p = req["payload"]
    if p.get("name"):
        try:
            save_contact(conn, login, None, {"name": p["name"], "phone": p.get("phone", "")}, now, author)
        except ClientError:
            pass

    def work():
        conn.execute("UPDATE b2b_request SET status = 'accepted', login = ?, decided_at = ?, decided_by = ? WHERE id = ? AND status IN "
                     "('new', 'in_work')", (login, now, author, req["id"]))
        _audit(conn, now, author, "b2b_lead_client", {"lead": req["id"], "login": login})
    _tx(conn, work)


def lead_journal(conn, request_id) -> List[dict]:
    rows = conn.execute("SELECT at, author, action, detail FROM audit WHERE action LIKE 'b2b_lead_%' AND detail LIKE ? ORDER BY id",
                        ('%%"lead": %d%%' % int(request_id),)).fetchall()
    out = []
    for at, who, action, detail in rows:
        try:
            d = json.loads(detail)
        except (TypeError, ValueError):
            continue
        if d.get("lead") == int(request_id):
            out.append({"at": at, "author": who, "action": action, "detail": d})
    return out


# ---- the list, the orders, the journal ----------------------------------------------------------------------------------------------

def list_clients(conn, q: str = "", status: str = "", kind: str = "", level: str = "", manager: str = "",
                 with_deleted: bool = False) -> List[dict]:
    """The clients with the filters of the list: the search looks in the name, the login, the legal name, the INN, the phones, the contacts
    and the tags. A client deleted from the list («Пользователи → Удалить») is not here (its money of the past stays in the reports)."""
    from .users_admin import deleted_logins
    dead = deleted_logins(conn)
    gone = frozenset() if with_deleted else dead                      # with_deleted: each card says «deleted» (a debt to show)
    counts = dict(conn.execute("SELECT login, COUNT(*) FROM b2b_address WHERE removed_at = '' GROUP BY login"))
    orders = dict(conn.execute("SELECT login, COUNT(*) FROM shop_order GROUP BY login"))
    pending = dict(conn.execute("SELECT login, COUNT(*) FROM b2b_request WHERE status = 'new' GROUP BY login"))
    needle = " ".join(str(q or "").split()).casefold()
    digits = re.sub(r"\D", "", needle)
    out = []
    from . import b2b_groups
    people_of_companies = b2b_groups.member_logins(conn)      # a person of a company (b2b_groups) is no client of its own
    company_hits = b2b_groups.search_hit(conn, needle) if needle else set()
    for u in users.list_users(conn):
        if u["role"] != "client" or u["login"] in people_of_companies:
            continue
        card = info(conn, u["login"])
        card["deleted"] = u["login"] in dead
        people = contacts(conn, u["login"])
        card.update(addresses=counts.get(u["login"], 0), orders=orders.get(u["login"], 0), pending=pending.get(u["login"], 0),
                    contacts=people)
        if u["login"] in gone or status and card["status"] != status or kind and card["kind"] != kind or manager and card["manager"] != manager:
            continue
        if level and str(card["level_id"] or "") != level:
            continue
        if needle:
            hay = " ".join([card["name"], card["login"], card["legal_name"], card["inn"], card["tags"], card["source"]]
                           + [c["name"] + " " + c["email"] for c in people]).casefold()
            phones = " ".join([card["phone"]] + [c["phone"] for c in people])
            if needle not in hay and not (len(digits) >= 4 and digits in re.sub(r"\D", "", phones)) and u["login"] not in company_hits:
                continue
        out.append(card)
    order = {"active": 0, "paused": 1, "off": 2}
    return sorted(out, key=lambda c: (0 if c["pending"] else 1, order[c["status"]], (c["name"] or c["login"]).casefold()))


def orders_of(conn, login: str, since: str = "", until: str = "", limit: int = 500) -> List[dict]:
    """The client's orders of the catalog, the newest first: number, date, stage, how received, the sum of the client's prices (read as
    they are). `since`/`until`: days (YYYY-MM-DD) of the order's date, both included."""
    where, args = ["so.login = ?"], [users.normalize(login)]
    if since:
        where.append("substr(so.created_at, 1, 10) >= ?")
        args.append(since)
    if until:
        where.append("substr(so.created_at, 1, 10) <= ?")
        args.append(until)
    rows = conn.execute(
        "SELECT so.order_id, so.created_at, so.way, so.place, c.id, COALESCE(s.name, ''), COALESCE(s.kind, ''), "
        "(SELECT COALESCE(SUM(i.qty * i.sale_unit), 0) FROM order_item i WHERE i.order_id = so.order_id), "
        "(SELECT COALESCE(SUM(i.qty), 0) FROM order_item i WHERE i.order_id = so.order_id) "
        "FROM shop_order so LEFT JOIN order_card c ON c.id = so.order_id LEFT JOIN order_stage s ON s.id = c.stage_id "
        "WHERE %s ORDER BY so.order_id DESC LIMIT ?" % " AND ".join(where), args + [limit])
    return [{"id": r[0], "created_at": r[1], "way": r[2], "place": r[3], "exists": r[4] is not None, "stage": r[5], "stage_kind": r[6],
             "sum": r[7], "qty": r[8]} for r in rows]


def orders_summary(rows: List[dict]) -> dict:
    """«Заказов, сумма, средний чек, последний заказ» of the rows shown; a cancelled or returned order (a stage of the kind «lost» / «closed») and a deleted one
    are counted apart and never in the sum."""
    live = [o for o in rows if o["exists"] and o["stage_kind"] not in ("lost", "closed")]
    total = sum(o["sum"] for o in live)
    return {"count": len(live), "sum": total, "avg": round(total / len(live)) if live else 0, "cancelled": len(rows) - len(live),
            "last": rows[0] if rows else None}


def journal(conn, login: str, actions=JOURNAL_ACTIONS, limit: int = 100) -> List[dict]:
    login = users.normalize(login)
    rows = conn.execute("SELECT at, author, action, detail FROM audit WHERE action IN (%s) AND (json_extract(detail, '$.login') = ? "
                        "OR json_extract(detail, '$.subject') = ?) ORDER BY id DESC LIMIT ?" % ",".join("?" * len(actions)),
                        list(actions) + [login, login, limit])
    out = []
    for at, author, action, detail in rows:
        try:
            d = json.loads(detail)
        except (TypeError, ValueError):
            d = {}
        out.append({"at": at, "author": author, "action": action, "detail": d if isinstance(d, dict) else {}})
    return out
