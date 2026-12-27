"""Panel users: a login and a password hash each, a role and an «on/off» switch. The old shared password (panel.env) stays valid for the owner.

The role (panel_user_role, a table of its own so that the old code keeps working after a revert) decides what a person sees and changes:
every section of the panel at a level «нет / смотреть / менять» plus the dangerous rights apart. A user without a row is an owner
(the users made before the roles). The table of rights is here; which page belongs to which section is in panel/common.py."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from werkzeug.security import check_password_hash, generate_password_hash

from . import client_terms, connections, store, user_prefs

RESERVED = frozenset({"owner", "server", "system", "cli"})      # names of the shared password and of server-side actions in the journal
LOGIN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")
MIN_PASSWORD = 10
HASH_METHOD = "pbkdf2:sha256:600000"      # portable (no scrypt needed); tests lower the cost
_dummy = {}


def _hash(password: str) -> str:
    return generate_password_hash(password, method=HASH_METHOD)


def warm() -> None:
    """Compute the dummy hash once at start, so that the first unknown login is not slower than the others."""
    _dummy_hash()


def _dummy_hash() -> str:
    """Checked for unknown logins too, so that the answer takes as long as for a wrong password."""
    if HASH_METHOD not in _dummy:
        _dummy[HASH_METHOD] = _hash("no-such-user-password")
    return _dummy[HASH_METHOD]

class UserError(ValueError):
    pass


class WrongPassword(UserError):
    """The current password did not match: the panel counts it as a failed sign-in (whatever the text of the message)."""


def normalize(login: str) -> str:
    return (login or "").strip().lower()


def _check_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise UserError("Пароль: не короче %d символов." % MIN_PASSWORD)


def add_user(conn, login: str, password: str, now: str, role: str = "owner", point_id: Optional[int] = None, display_name: str = "",
             author: str = "server", commit: bool = True, role_id: Optional[int] = None) -> str:
    """`commit=False`: inside the caller's transaction (accept_invite writes the user and a client's conditions at once). `role_id`: an
    own role (roles.py) on the основа `role`."""
    login = normalize(login)
    _check_role(None, role, point_id)
    role_id = _check_own_role(conn, role, role_id)
    if not LOGIN.match(login):
        raise UserError("Логин: 2–32 символа, латинские буквы, цифры, точка, дефис, подчёркивание.")
    if login in RESERVED:
        raise UserError("Логин «%s» зарезервирован." % login)
    _check_password(password)
    if conn.execute("SELECT 1 FROM panel_user WHERE login = ?", (login,)).fetchone():
        raise UserError("Пользователь «%s» уже есть." % login)
    conn.execute("INSERT INTO panel_user VALUES (?,?,?)", (login, _hash(password), now))
    conn.execute("INSERT OR REPLACE INTO panel_user_role (login, role, active, point_id, display_name, updated, updated_by, role_id, perms) "
                 "VALUES (?,?,1,?,?,?,?,?,'')", (login, role, point_id if role == "point" else None, _name(display_name), now, author, role_id))
    client_terms.audit(conn, now, author, "user_added", dict({"login": login, "role": role}, **_role_name_detail(conn, "role", role_id)), commit)
    return login


def set_password(conn, login: str, password: str, now: str) -> None:
    login = normalize(login)
    _check_password(password)
    if not conn.execute("SELECT 1 FROM panel_user WHERE login = ?", (login,)).fetchone():
        raise UserError("Пользователя «%s» нет." % login)
    conn.execute("UPDATE panel_user SET password_hash = ? WHERE login = ?", (_hash(password), login))
    store.write_audit(conn, now, "server", "user_password", {"login": login})
    store.bump_session_epoch(conn, login)          # every open session of this user ends


def remove_user(conn, login: str, now: str) -> None:
    login = normalize(login)
    if conn.execute("DELETE FROM panel_user WHERE login = ?", (login,)).rowcount == 0:
        raise UserError("Пользователя «%s» нет." % login)
    conn.execute("DELETE FROM panel_user_role WHERE login = ?", (login,))
    conn.execute("DELETE FROM client_terms WHERE subject = ?", (login,))           # a client's own conditions ('*' is the role's, never a login)
    conn.execute("DELETE FROM client_brand WHERE subject = ?", (login,))
    conn.execute("DELETE FROM client_brand_pct WHERE login = ?", (login,))        # the client's own % of the brands
    conn.execute("DELETE FROM user_pref WHERE login = ?", (login,))                  # the person's own settings (the columns of «Заказы»)
    conn.execute("UPDATE team_member SET removed_at = ?, removed_by = 'server' WHERE login = ? AND removed_at = ''", (now, login))   # «Сообщения»:
    conn.execute("DELETE FROM team_read WHERE login = ?", (login,))                  # a new user of this login never sees the old chats
    conn.execute("DELETE FROM panel_news_to WHERE login = ?", (login,))              # nor the news written to the one before (panel_news.py)
    conn.execute("DELETE FROM panel_news_mark WHERE login = ?", (login,))
    conn.execute("UPDATE panel_login_reset SET revoked_at = ? WHERE login = ? AND used_at IS NULL AND revoked_at IS NULL", (now, login))
    revoke_issued(conn, login, now, "server")
    store.write_audit(conn, now, "server", "user_removed", {"login": login})
    store.bump_session_epoch(conn, login)


def list_users(conn) -> List[dict]:
    """"role" is the built-in основа (what the code knows of the person); "role_id" the own role if any, "role_key" the choice of the select
    («r<id>» or the built-in key), "own_perms" the person's own ticks (roles.py)."""
    rows = conn.execute("SELECT u.login, u.created, COALESCE(r.role, 'owner'), COALESCE(r.active, 1), r.point_id, COALESCE(r.display_name, ''), "
                        "r.role_id, COALESCE(r.perms, '') FROM panel_user u LEFT JOIN panel_user_role r ON r.login = u.login ORDER BY u.login")
    return [{"login": r[0], "created": r[1], "role": r[2], "active": bool(r[3]), "point_id": r[4], "display_name": r[5], "role_id": r[6],
             "role_key": "r%d" % r[6] if r[6] else r[2], "own_perms": r[7]} for r in rows]


def exists(conn, login: str) -> bool:
    return conn.execute("SELECT 1 FROM panel_user WHERE login = ?", (normalize(login),)).fetchone() is not None


def verify(conn, login: str, password: str) -> Optional[str]:
    """The normalized login if the password is right, otherwise None."""
    login = normalize(login)
    row = conn.execute("SELECT password_hash FROM panel_user WHERE login = ?", (login,)).fetchone()
    stored = row[0] if row else _dummy_hash()
    ok = check_password_hash(stored, password or "")
    if not (row and ok and is_active(conn, login)):
        return None
    from . import b2b_groups                       # a person of a B2B company whose point or company is no more (b2b_groups, 2026-12-25)
    return None if (b2b_groups.resolve(conn, login) or {}).get("blocked") else login


# ---- roles and rights -------------------------------------------------------------------------------------------------------------

NONE, VIEW, EDIT = 0, 1, 2
ROLES = {"owner": "Администратор", "partner": "Партнёр", "chats": "Менеджер чатов", "point": "Менеджер точки", "viewer": "Наблюдатель",
         "client": "Клиент", "driver": "Водитель"}
SECTIONS = {"home": "Главная", "orders": "Заказы", "chats": "Чаты", "calls": "Звонки", "clients": "Клиенты (CRM)", "alerts": "Уведомления", "catalog": "Товар и фид",
            "analytics": "Аналитика (деньги)", "setup": "Настройка", "users": "Пользователи", "self": "Свой пароль",
            "mypoint": "Рабочее место", "shop": "Каталог для клиента", "team": "Команда",
            "driver": "Панель водителя"}
RIGHTS = {"money": "деньги: аналитика, финансы, расчёты", "delete": "удалять", "bulk": "массово закрывать", "publish": "публиковать и обновлять фид",
          "send": "отправлять клиенту", "connections": "менять подключения и ключи", "supplier": "оформлять заказ у поставщика",
          "listen": "слушать записи звонков", "oth_return": "согласовывать возврат поставщику",
          "team": "создавать группы и вести чаты команды"}
# «oth_return»: «Согласовано с поставщиком» and «Вернули поставщику» of a return from «На ОТХ» — the owner, the partner and the operator
# (the owner: the office takes the return to its end, the audit 2026-12-04); an own role copied before it keeps them by «supplier» (NEEDS).
# «team»: the administrator of «Сообщения» (team_chat.py, №82): makes the groups, their members and mutes — the owner and the partner.
# The partner looks at everything and changes the sales; never a key, never the connections nor the users (the owner 2026-10-21).
# «supplier»: «Оформить в WebMIM» — the owner and the partner only (the owner 2026-10-19).
# The manager of a point sees the communications, the orders and the alerts of the own point only, and works with the chats of the point's
# Avito account: answers the clients, makes and links the orders of the point (the owner 2026-10-21; panel/common.py narrows the pages,
# the cards, the chats and the alerts).
# «Звонки»: the recordings are for the operator, the admins and the owners; the manager of a point hears the calls of the point's account
# only; the observer sees the list and never the recordings (the owner 2026-10-21, the lead 2026-10-23).
# «CRM» is not the point's (the owner 2026-10-29; before, its own part of a client, 2026-10-26): the section is not in its row below, and the
# order's card, the chats and the calls show it no link to a client.
# «Рабочее место» (mypoint) is the point's start page; «История точки» is in «Пользователи»: the owner and the partner only.
# The client (a buyer, the owner 2026-10-29): «Каталог для клиента» (shop) with the own prices and the own password, nothing else
# (panel/common.CLIENT_PAGES); no other role has «shop»: the owner looks at a client's catalog through a preview in «Пользователи».
MATRIX: Dict[str, dict] = {
    "owner": {"sections": {s: EDIT for s in SECTIONS if s not in ("shop", "driver")}, "rights": set(RIGHTS)},
    "partner": {"sections": dict(home=VIEW, orders=EDIT, chats=EDIT, calls=EDIT, clients=EDIT, alerts=EDIT, catalog=VIEW, analytics=VIEW, setup=VIEW, users=VIEW,
                                 self=EDIT, mypoint=EDIT, team=EDIT),
                "rights": {"money", "delete", "bulk", "send", "supplier", "listen", "oth_return", "team"}},
    "chats": {"sections": dict(home=VIEW, orders=EDIT, chats=EDIT, calls=EDIT, clients=EDIT, alerts=EDIT, catalog=VIEW, self=EDIT, team=EDIT),
              "rights": {"send", "listen", "oth_return"}},
    "point": {"sections": dict(orders=EDIT, chats=EDIT, calls=EDIT, alerts=EDIT, self=EDIT, mypoint=EDIT, team=EDIT), "rights": {"send", "listen"}},
    "viewer": {"sections": dict(home=VIEW, orders=VIEW, chats=VIEW, calls=VIEW, clients=VIEW, alerts=EDIT, catalog=VIEW, self=EDIT, team=VIEW), "rights": set()},
    "client": {"sections": dict(shop=EDIT, self=EDIT), "rights": set()},          # EDIT: the own cart and orders (the owner 2026-10-30)
    # the driver (the owner 2026-12-17, the mockup 5): his own panel /driver (his runs, his money) and the own password, nothing else
    # (panel/common.DRIVER_PAGES); the office's «Доставки» are of «Заказы»
    "driver": {"sections": dict(driver=EDIT, self=EDIT), "rights": set()},
}
INVITE_HOURS = 48
NAME_MAX = 60


def _perms(role) -> dict:
    """`role`: a built-in key (its row of MATRIX) or the rights of a person as roles.effective() gives them (an own role, own ticks)."""
    if isinstance(role, dict):
        return role
    if role in MATRIX:
        from . import roles                        # a built-in key: its row with the functions by default (roles.py, 2026-12-11)
        return roles._builtin(role)
    return {"sections": {}, "rights": set()}


def level(role, section: str) -> int:
    return _perms(role)["sections"].get(section, NONE)


def has_right(role, right) -> bool:
    """`right`: one right, or a tuple — any of them (common.NEEDS of a route two rights open)."""
    rights = _perms(role)["rights"]
    if isinstance(right, tuple):
        return any(r in rights for r in right)
    return right in rights


def _check_own_role(conn, role: str, role_id) -> Optional[int]:
    """An own role (roles.py) on the основа `role`: there, not removed, of this основа; never on «owner». None: the built-in role."""
    if role_id in (None, "", 0):
        return None
    from . import roles
    row = roles.role_row(conn, role_id) if conn is not None else None
    if role == "owner" or row is None or row["removed"] or row["base"] != role:
        raise UserError("Нет такой роли.")
    return row["id"]


def _role_name_detail(conn, field: str, role_id) -> dict:
    """{"<field>_name": the own role's name} for the journal (the built-in ones are named by their key, texts._role)."""
    if not role_id:
        return {}
    from . import roles
    return {field + "_name": roles.name_of(conn, "", role_id)}


def _choice(conn, role, role_id=None):
    """(основа, role_id) of `role`: a built-in key, or «r<id>» of an own role (the select of «Пользователи»)."""
    if role_id is None and isinstance(role, str) and role.startswith("r") and role[1:].isdigit():
        from . import roles
        try:
            return roles.resolve(conn, role)
        except roles.RoleError:
            raise UserError("Нет такой роли.")
    return role, role_id


def _check_role(conn, role: str, point_id) -> None:
    """The role is known; a manager of a point gets a point, and with `conn` a point that is there (an invitation, accepting it and a
    change of the role: a deleted point is refused, the owner 2026-10-26; the server's own add_user does not look)."""
    if role not in ROLES:
        raise UserError("Нет такой роли.")
    if role == "point" and not point_id:
        raise UserError("Менеджеру точки нужна точка.")
    if role == "point" and conn is not None and not conn.execute("SELECT 1 FROM point WHERE id = ?", (point_id,)).fetchone():
        raise UserError("Такой точки нет: она удалена или не заведена.")


def _name(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:NAME_MAX]


MAIN_NAME_KEY = "main_display_name"      # app_state: the name of the owner's main login (the shared password; not a panel user)


def main_name(conn) -> str:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (MAIN_NAME_KEY,)).fetchone()
    return _name(row[0]) if row else ""


def set_main_name(conn, name: str, now: str, author: str) -> None:
    """The name the owner's main login is shown by (the owner 2026-10-30: «Пользователи → Имя основного входа»); empty: its login."""
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (MAIN_NAME_KEY, _name(name)))
    store.write_audit(conn, now, author, "main_display_name", {"name": _name(name)})
    conn.commit()


def person_name(conn, login: str, main_login: str = "") -> str:
    """How a person is shown (the journal, the history, the responsible, «Рабочее место»): the display name of the panel user; the owner's
    main login (`main_login`, the panel's AUTHOR) by main_name; else the login."""
    login = str(login or "")
    if not login:
        return ""
    shown = get_role(conn, login)["display_name"]
    if not shown and main_login and login == main_login:
        shown = main_name(conn)
    return shown or login


SHEET_LABEL_PREF = "sheet.label"          # user_pref: rename_login and remove_user take it along with the person's other settings
UNSIGNED = ("point", "client")


def get_sheet_label(conn, login: str) -> str:
    """«Подпись в таблице заказов» of a person (the owner 2026-11-05): what the column «Аккаунт» says for the orders this person answers
    for (order_sheet.account_label); empty: the label of the order's account. Never the display name: only the people the owner signs.
    A manager of a point or a client has none (UNSIGNED), whatever was typed before the role changed."""
    if get_role(conn, login)["role"] in UNSIGNED:
        return ""
    return str(user_prefs.get(conn, normalize(login), SHEET_LABEL_PREF, "") or "")


def set_sheet_label(conn, login: str, label: str, now: str, author: str, main_login: str = "") -> None:
    """The owner signs a panel user, or the main login (`main_login`, the panel's AUTHOR: not a panel user). The label stays out of the
    audit: the partner reads the history, and the label is a name for the table only."""
    login = normalize(login)
    if not exists(conn, login) and login != normalize(main_login):
        raise UserError("Пользователя «%s» нет." % login)
    if get_role(conn, login)["role"] in UNSIGNED:
        raise UserError("Подпись в таблице заказов: только у сотрудников, не у менеджера точки и не у клиента.")
    try:
        label = connections.check_sheet_label(label)
    except ValueError as err:
        raise UserError(str(err))
    if label == get_sheet_label(conn, login):
        return
    store.write_audit(conn, now, author, "user_sheet_label", {"login": login})
    if label:
        user_prefs.put(conn, login, SHEET_LABEL_PREF, label, now)
    else:
        user_prefs.drop(conn, login, SHEET_LABEL_PREF)


def get_role(conn, login: str) -> dict:
    """{"role", "active", "point_id", "display_name", "role_id", "own_perms"} of a panel user; a user made before the roles is an active
    owner. "role" is the built-in основа; "role_id" an own role, "own_perms" the person's own ticks (roles.effective reads them)."""
    row = conn.execute("SELECT role, active, point_id, display_name, role_id, perms FROM panel_user_role WHERE login = ?",
                       (normalize(login),)).fetchone()
    if row is None:
        return {"role": "owner", "active": True, "point_id": None, "display_name": "", "role_id": None, "own_perms": ""}
    return {"role": row[0], "active": bool(row[1]), "point_id": row[2], "display_name": row[3], "role_id": row[4], "own_perms": row[5] or ""}


def is_active(conn, login: str) -> bool:
    return get_role(conn, login)["active"]


def set_own_name(conn, login: str, name: str, now: str) -> None:
    """A client names itself in «Профиль» (the owner 2026-10-30): the name of its orders; nothing else of the user changes."""
    name = _name(name)
    if not name:
        raise UserError("Название или имя: впишите его.")
    old = get_role(conn, login)
    if old["role"] != "client":
        raise UserError("Имя меняет администратор.")
    if name != old["display_name"] and conn.execute("SELECT 1 FROM b2b_client WHERE login = ? AND company_id IS NOT NULL", (normalize(login),)).fetchone():
        raise UserError("Название точки меняет менеджер: напишите ему.")       # «B2B → Компании»: the points are the office's (2026-12-25)
    conn.execute("UPDATE panel_user_role SET display_name = ?, updated = ?, updated_by = ? WHERE login = ?", (name, now, store.actor(normalize(login)), normalize(login)))
    store.write_audit(conn, now, normalize(login), "client_own_name", {"login": normalize(login), "from": old["display_name"], "to": name})
    conn.commit()


def _keep_an_owner(conn, login: str) -> None:
    """The last working administrator never loses the role nor is switched off (2026-12-26; users_admin.delete asks the same)."""
    from . import users_admin
    if users_admin._active_owners(conn) == [login]:
        raise UserError("Это последний администратор: сначала назначьте другого администратора.")


def set_role(conn, login: str, role: str, point_id, display_name: str, now: str, author: str) -> None:
    """`role`: a built-in key or «r<id>» of an own role (roles.py). A new role drops the person's own ticks (they were over the old one)."""
    login = normalize(login)
    if not exists(conn, login):
        raise UserError("Пользователя «%s» нет." % login)
    role, role_id = _choice(conn, role)
    _check_role(conn, role, point_id)
    role_id = _check_own_role(conn, role, role_id)
    old = get_role(conn, login)
    changed = role != old["role"] or role_id != old["role_id"]
    if login == normalize(author) and changed:
        raise UserError("Свою роль поменять нельзя: попросите другого администратора или войдите общим паролем.")
    if changed:
        from . import roles
        roles.check_shown(conn, role, role_id)
        _keep_an_owner(conn, login)
    conn.execute("INSERT INTO panel_user_role (login, role, active, point_id, display_name, updated, updated_by, role_id, perms) "
                 "VALUES (?,?,?,?,?,?,?,?,'') "
                 "ON CONFLICT(login) DO UPDATE SET role = excluded.role, point_id = excluded.point_id, display_name = excluded.display_name, "
                 "updated = excluded.updated, updated_by = excluded.updated_by, role_id = excluded.role_id, "
                 "perms = CASE WHEN ? THEN '' ELSE panel_user_role.perms END",
                 (login, role, int(old["active"]), point_id if role == "point" else None, _name(display_name), now, author, role_id, int(changed)))
    detail = {"login": login, "from": old["role"], "to": role, "point_id": point_id if role == "point" else None}
    detail.update(_role_name_detail(conn, "from", old["role_id"]))
    detail.update(_role_name_detail(conn, "to", role_id))
    if changed and old["own_perms"]:
        detail["own_dropped"] = True
    if changed and not (role == "owner" and role_id is None):        # only an administrator gives out links: any other role loses them
        revoke_issued(conn, login, now, author)
    store.write_audit(conn, now, author, "user_role", detail)


def set_active(conn, login: str, active: bool, now: str, author: str) -> None:
    """Switch a user off (the history stays, the sessions end at once) or back on."""
    login = normalize(login)
    if not exists(conn, login):
        raise UserError("Пользователя «%s» нет." % login)
    if login == normalize(author) and not active:
        raise UserError("Себя выключить нельзя.")
    if not active:
        _keep_an_owner(conn, login)
    old = get_role(conn, login)
    conn.execute("INSERT INTO panel_user_role (login, role, active, point_id, display_name, updated, updated_by) VALUES (?,?,?,?,?,?,?) "
                 "ON CONFLICT(login) DO UPDATE SET active = excluded.active, updated = excluded.updated, updated_by = excluded.updated_by",
                 (login, old["role"], int(bool(active)), old["point_id"], old["display_name"], now, author))      # role_id, perms: kept
    store.write_audit(conn, now, author, "user_on" if active else "user_off", {"login": login})
    if not active:
        conn.execute("UPDATE panel_login_reset SET revoked_at = ? WHERE login = ? AND used_at IS NULL AND revoked_at IS NULL", (now, login))
        revoke_issued(conn, login, now, author)
        store.bump_session_epoch(conn, login)          # the open link «Сбросить вход» ends too: switching on again never brings it back


def change_own_password(conn, login: str, old_password: str, new_password: str, now: str) -> None:
    login = normalize(login)
    if verify(conn, login, old_password) is None:
        raise WrongPassword("Текущий пароль не подошёл.")
    _check_password(new_password)
    conn.execute("UPDATE panel_user SET password_hash = ? WHERE login = ?", (_hash(new_password), login))
    store.write_audit(conn, now, login, "user_password", {"login": login, "self": True})
    store.bump_session_epoch(conn, login)          # the other open sessions end; the caller signs this one in again


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_invite(conn, role: str, point_id, display_name: str, now: str, author: str, terms: str = "", b2b_setup: str = "") -> str:
    """A one-time link for 48 hours; only its hash is kept. Returns the token (shown once, the panel sends nothing). `terms`: a client's
    conditions as client_terms.invite_terms made them (checked there); kept for a client's invitation only. `role`: a built-in key or
    «r<id>» of an own role."""
    role, role_id = _choice(conn, role)
    _check_role(conn, role, point_id)
    role_id = _check_own_role(conn, role, role_id)
    from . import roles
    roles.check_shown(conn, role, role_id)
    terms = terms if role == "client" else ""
    b2b_setup = b2b_setup if role == "client" else ""
    if terms:
        client_terms.from_invite(terms)
    token = secrets.token_urlsafe(32)
    expires = (datetime.fromisoformat(now) + timedelta(hours=INVITE_HOURS)).isoformat(timespec="seconds")
    conn.execute("INSERT INTO panel_invite (token_hash, role, point_id, display_name, created, expires, created_by, client_terms, role_id, "
                 "b2b_setup) VALUES (?,?,?,?,?,?,?,?,?,?)", (_token_hash(token), role, point_id if role == "point" else None, _name(display_name),
                                                            now, expires, author, terms, role_id, b2b_setup))
    store.write_audit(conn, now, author, "invite_created", dict({"role": role, "expires": expires}, **_role_name_detail(conn, "role", role_id)))
    return token


def find_invite(conn, token: str, now: str) -> Optional[dict]:
    """The invitation if the link is still good (not used, not revoked, not expired)."""
    row = conn.execute("SELECT role, point_id, display_name, expires, client_terms, role_id, b2b_setup FROM panel_invite WHERE token_hash = ? "
                       "AND used_at IS NULL AND revoked_at IS NULL AND expires > ?", (_token_hash(str(token or "")), now)).fetchone()
    return None if row is None else {"role": row[0], "point_id": row[1], "display_name": row[2], "expires": row[3], "client_terms": row[4],
                                     "role_id": row[5], "b2b_setup": row[6]}


def accept_invite(conn, token: str, login: str, password: str, now: str) -> str:
    """The person sets their own login and password. The link works once: the claim is atomic. One transaction: the claim, the user and
    a client's conditions (client_terms); a failure of any step rolls everything back (the link stays good, no user, no conditions)."""
    invite = find_invite(conn, token, now)
    if invite is None:
        raise UserError("Ссылка недействительна: она уже использована, отозвана или истекла.")
    _check_role(conn, invite["role"], invite["point_id"])            # the point was deleted after the invitation: refused, the link stays
    _check_own_role(conn, invite["role"], invite["role_id"])         # the own role was removed since: refused, the link stays
    try:
        terms = client_terms.from_invite(invite["client_terms"]) if invite["role"] == "client" else None
        if terms is not None and invite["b2b_setup"] and json.loads(invite["b2b_setup"]).get("as", "point") != "point":
            terms = None            # a person of a point / the owner of a client (b2b_groups): no conditions of its own — the point's are used
    except client_terms.TermsError as err:
        raise UserError(str(err)) from err
    login = normalize(login)
    if not LOGIN.match(login) or login in RESERVED or exists(conn, login):
        raise UserError("Логин занят или не подходит: 2–32 символа, латинские буквы, цифры, точка, дефис, подчёркивание.")
    _check_password(password)
    claim = conn.execute("UPDATE panel_invite SET used_at = ?, used_by = ? WHERE token_hash = ? AND used_at IS NULL AND revoked_at IS NULL "
                         "AND expires > ?", (now, login, _token_hash(token), now))
    if claim.rowcount != 1:
        conn.rollback()
        raise UserError("Ссылка недействительна: она уже использована, отозвана или истекла.")
    try:
        add_user(conn, login, password, now, role=invite["role"], point_id=invite["point_id"], display_name=invite["display_name"],
                 author=login, commit=False, role_id=invite["role_id"])
        if terms is not None:
            try:
                client_terms.save_rows(conn, login, terms["rows"], now, login, commit=False, whole=True)
            except client_terms.TermsError as err:   # our % changed since: a client's % would leave −50…300
                raise client_terms.TermsError("Условия приглашения устарели: попросите новую ссылку.") from err
            client_terms.set_warehouses(conn, login, terms["warehouses"], now, login, commit=False)
        conn.commit()
    except sqlite3.IntegrityError:                        # the same login taken by another invitation a moment ago
        conn.rollback()
        raise UserError("Логин занят: выберите другой.")
    except client_terms.TermsError as err:
        conn.rollback()
        raise UserError(str(err)) from err
    except Exception:
        conn.rollback()
        raise
    if invite["b2b_setup"]:                                # the company, the point, the ways of work the office set (b2b_groups)
        from . import b2b_groups
        try:
            problems = b2b_groups.apply_invite(conn, login, invite["b2b_setup"], now)
        except Exception as err:                           # the login is made: never a failure of the sign-up for a step of the office
            conn.rollback()
            problems = ["не удалось поставить компанию и направления (%s): поставьте их в карточке клиента" % type(err).__name__]
        if problems:
            store.write_audit(conn, now, login, "b2b_invite_unfinished", {"login": login, "problems": problems})
            conn.commit()
    return login


def list_invites(conn, now: str) -> List[dict]:
    rows = conn.execute("SELECT rowid, role, point_id, display_name, created, expires, created_by, client_terms, role_id, b2b_setup FROM panel_invite "
                        "WHERE used_at IS NULL AND revoked_at IS NULL AND expires > ? ORDER BY created DESC", (now,)).fetchall()
    out = []
    for r in rows:
        item = dict(zip(("id", "role", "point_id", "display_name", "created", "expires", "created_by"), r[:7]))
        item["role_id"] = r[8]
        item["role_key"] = "r%d" % r[8] if r[8] else r[1]
        item["b2b_setup"] = r[9] if r[1] == "client" else ""
        try:
            item["terms"] = client_terms.from_invite(r[7]) if r[1] == "client" else None
        except client_terms.TermsError:
            item["terms"] = None
        out.append(item)
    return out


def revoke_invite(conn, invite_id: int, now: str, author: str) -> None:
    if conn.execute("UPDATE panel_invite SET revoked_at = ? WHERE rowid = ? AND used_at IS NULL AND revoked_at IS NULL",
                    (now, int(invite_id))).rowcount != 1:
        raise UserError("Приглашение уже использовано или отозвано.")
    store.write_audit(conn, now, author, "invite_revoked", {"id": int(invite_id)})


def revoke_issued(conn, login: str, now: str, author: str) -> None:
    """The person is switched off, deleted or no longer an administrator: the unused links they gave out (invitations, password resets of
    others) end too, else a dismissed administrator comes back by an own invitation. Nothing open: nothing written to the journal."""
    login = normalize(login)
    counts = [conn.execute("UPDATE %s SET revoked_at = ? WHERE created_by = ? AND used_at IS NULL AND revoked_at IS NULL AND expires > ?" % table,
                           (now, login, now)).rowcount for table in ("panel_invite", "panel_login_reset")]
    if any(counts):
        store.write_audit(conn, now, author, "links_revoked", {"login": login, "invites": counts[0], "resets": counts[1]})


# ---- «Сбросить вход» -------------------------------------------------------------------------------------------------------------

RESET_HOURS = 24
RESET_BAD = "Ссылка недействительна: она уже использована, отозвана или истекла."


def create_login_reset(conn, login: str, now: str, author: str, main_login: str) -> str:
    """«Сбросить вход» (the owner 2026-11-03): a one-time link for 24 hours to set a new password and, if wanted, a new login; only its
    hash is kept, the token is shown once. The open sessions of the user stay until the link is used; an earlier link of the user ends.
    Never for the shared owner login (`main_login`, the panel's AUTHOR): its password is in panel.env."""
    login = normalize(login)
    if login == normalize(main_login) or login in RESERVED:
        raise UserError("Общий вход администратора меняется на сервере (panel.env), не здесь.")
    if not exists(conn, login):
        raise UserError("Пользователя «%s» нет." % login)
    if not is_active(conn, login):
        raise UserError("Пользователь «%s» выключен: сначала включите его." % login)
    token = secrets.token_urlsafe(32)
    expires = (datetime.fromisoformat(now) + timedelta(hours=RESET_HOURS)).isoformat(timespec="seconds")
    conn.execute("UPDATE panel_login_reset SET revoked_at = ? WHERE login = ? AND used_at IS NULL AND revoked_at IS NULL", (now, login))
    conn.execute("INSERT INTO panel_login_reset (token_hash, login, created, expires, created_by) VALUES (?,?,?,?,?)",
                 (_token_hash(token), login, now, expires, author))
    store.write_audit(conn, now, author, "login_reset_created", {"login": login, "expires": expires})
    return token


def find_login_reset(conn, token: str, now: str) -> Optional[dict]:
    """The reset if the link is still good (not used, not revoked, not expired) and its user is there and switched on."""
    row = conn.execute("SELECT r.login, r.expires FROM panel_login_reset r JOIN panel_user u ON u.login = r.login WHERE r.token_hash = ? "
                       "AND r.used_at IS NULL AND r.revoked_at IS NULL AND r.expires > ?", (_token_hash(str(token or "")), now)).fetchone()
    return None if row is None or not is_active(conn, row[0]) else {"login": row[0], "expires": row[1]}


def list_login_resets(conn, now: str) -> List[dict]:
    rows = conn.execute("SELECT rowid, login, created, expires, created_by FROM panel_login_reset WHERE used_at IS NULL AND revoked_at IS NULL "
                        "AND expires > ? ORDER BY created DESC", (now,))
    return [dict(zip(("id", "login", "created", "expires", "created_by"), r)) for r in rows]


def revoke_login_reset(conn, reset_id: int, now: str, author: str) -> None:
    row = conn.execute("SELECT login FROM panel_login_reset WHERE rowid = ? AND used_at IS NULL AND revoked_at IS NULL", (int(reset_id),)).fetchone()
    if row is None or conn.execute("UPDATE panel_login_reset SET revoked_at = ? WHERE rowid = ? AND used_at IS NULL AND revoked_at IS NULL",
                                   (now, int(reset_id))).rowcount != 1:
        raise UserError("Сброс входа уже использован или отозван.")
    store.write_audit(conn, now, author, "login_reset_revoked", {"id": int(reset_id), "login": row[0]})


def use_login_reset(conn, token: str, new_login: str, password: str, now: str, main_login: str) -> str:
    """The person sets a new password and, if typed, a new login. One transaction: the claim of the link (atomic: it works once), the
    password, the rename of the login everywhere it is a key (rename_login; the journal and the history keep the old login as written),
    the end of every open session of the user and the journal. Returns the login to sign in with."""
    reset = find_login_reset(conn, token, now)
    if reset is None:
        raise UserError(RESET_BAD)
    old = reset["login"]
    new = normalize(new_login) or old
    if new != old and (not LOGIN.match(new) or new in RESERVED or new == normalize(main_login) or login_taken(conn, new)):
        raise UserError("Логин занят или не подходит: 2–32 символа, латинские буквы, цифры, точка, дефис, подчёркивание.")
    _check_password(password)
    try:
        claim = conn.execute("UPDATE panel_login_reset SET used_at = ?, used_as = ? WHERE token_hash = ? AND used_at IS NULL "
                             "AND revoked_at IS NULL AND expires > ?", (now, new, _token_hash(token), now))
        if claim.rowcount != 1:
            raise UserError(RESET_BAD)
        conn.execute("UPDATE panel_user SET password_hash = ? WHERE login = ?", (_hash(password), old))
        if new != old:
            rename_login(conn, old, new)
        conn.execute("UPDATE panel_login_reset SET revoked_at = ? WHERE login IN (?, ?) AND used_at IS NULL AND revoked_at IS NULL",
                     (now, old, new))                      # an open link of a removed user of the new name never opens this one
        _end_sessions(conn, old, new)
        client_terms.audit(conn, now, new, "login_reset_used", {"from": old, "to": new}, commit=False)
        conn.commit()
    except sqlite3.IntegrityError:                         # the new login taken a moment ago (an invitation, another reset)
        conn.rollback()
        raise UserError("Логин занят: выберите другой.")
    except Exception:
        conn.rollback()
        raise
    return new


# Every place a login is a key (the lane «login-reset» 2026-11-03: a grep of src for login, author, *_by, assignee, responsible and the
# app_state keys). The journal and the history (audit.author, order_event.author, the *_by of the records, deleted_record) keep the old
# login as written. The literals are the modules' own (users is imported by them); tests/test_login_reset.py holds them equal.
LOGIN_COLUMNS = (("panel_user", "login"), ("panel_user_role", "login"), ("user_pref", "login"),     # user_pref: «Колонки», whatsnew, the tour
                 ("shop_cart", "login"), ("client_profile", "login"), ("shop_order", "login"), ("client_brand_pct", "login"),
                 ("client_terms", "subject"), ("client_brand", "subject"),                       # '*' is the role's: never a login
                 ("order_event_seen", "login"), ("order_event_ack", "login"),                   # the alerts read; '*' is «for everybody»
                 ("order_card", "responsible"), ("order_card", "created_by"),                   # created_by: the responsible when none (orders.py)
                 ("avito_chat", "responsible"), ("callback_task", "assignee"), ("callback_task", "created_by"),   # «Мне», «Поставил я»
                 ("callback_task", "done_by"),                                                  # «Выполнил» (the owner 2026-11-05)
                 ("panel_invite", "created_by"), ("panel_login_reset", "created_by"),          # revoke_issued finds the links by it
                 ("chat_handover", "taken_by"),                                                 # order_points.office_taken
                 ("finance_card_receipt", "receiver"),                                          # «Получено на карту»: who got it (finance.py)
                 ("money_recipient", "key"), ("money_recipient", "merged_into"),               # «Получатели денег» (finance_recipients.py)
                 ("team_member", "login"), ("team_message", "author"), ("team_read", "login"),   # «Сообщения» (team_chat.py)
                 ("team_member", "added_by"), ("team_member", "removed_by"), ("team_member", "muted_by"), ("team_chat", "created_by"),
                 ("team_log", "author"), ("team_log", "target"), ("team_file", "uploaded_by"),
                 ("panel_news_to", "login"), ("panel_news_mark", "login"),                      # «Новости для панелей» (panel_news.py)
                 ("b2b_member", "login"), ("b2b_member", "point_login"))                       # «B2B → Компании» (b2b_groups, 2026-12-25)
LOGIN_STATE_KEYS = ("orders_default_responsible", "shop_orders_responsible", "shop_orders_responsible_backup")   # orders.DEFAULT_RESPONSIBLE_KEY, shop_cart.RESPONSIBLE_KEY, .BACKUP_KEY
DUTY_KEY, DUTY_TODAY_KEY = "handoff_duty", "handoff_duty_today"               # order_manager: {"0".."6": login}, {"date", "login"}
TELEGRAM_KIND = "telegram_users"                                              # order_notify.KIND: {"chats": {login: chat}, "owner_login"}
RESPONSIBLE_MARK = "Ответственный: "                                          # orders.LABELS["responsible"]: the record office_taken reads


def _json(text, default):
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _json_places(conn, old: str, new: Optional[str]) -> int:
    """The JSON settings that hold a login: how many name `old`; with `new`, they are written with `new` instead."""
    found = 0
    for key in LOGIN_STATE_KEYS:
        row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
        if row and row[0] == old:
            found += 1
            if new:
                conn.execute("UPDATE app_state SET value = ? WHERE key = ?", (new, key))
    for key, field in ((DUTY_KEY, None), (DUTY_TODAY_KEY, "login")):
        row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
        value = _json(row[0], {}) if row else {}
        names = [k for k, v in value.items() if v == old and (field is None or k == field)]
        if names:
            found += len(names)
            if new:
                value.update({k: new for k in names})
                conn.execute("UPDATE app_state SET value = ? WHERE key = ?", (json.dumps(value, ensure_ascii=False), key))
    for kind, owner_id, config in conn.execute("SELECT kind, owner_id, config FROM connection WHERE kind IN ('avito', ?)", (TELEGRAM_KIND,)).fetchall():
        value, hits = _json(config, {}), 0
        fields = ("problems_to", "responsible") if kind == "avito" else ("owner_login",)
        for field in fields:
            if value.get(field) == old:
                hits += 1
                if new:
                    value[field] = new
        for field in (("chats", "vk_peers") if kind == TELEGRAM_KIND else ()):    # vk_peers: critical.py, the VK page of the person
            mapping = value.get(field)
            if isinstance(mapping, dict) and old in mapping:
                hits += 1
                if new:
                    value[field] = {(new if k == old else k): v for k, v in mapping.items()}
        found += hits
        if hits and new:
            conn.execute("UPDATE connection SET config = ? WHERE kind = ? AND owner_id = ?", (json.dumps(value, ensure_ascii=False), kind, owner_id))
    return found


def login_taken(conn, login: str) -> bool:
    """A login is free for a rename when nothing names it: no user, and no leftover of a removed user (an order answered for, a read mark,
    a setting), which a rename would hand to another person."""
    login = normalize(login)
    for table, column in LOGIN_COLUMNS:
        if conn.execute("SELECT 1 FROM %s WHERE %s = ? LIMIT 1" % (table, column), (login,)).fetchone():
            return True
    if conn.execute("SELECT 1 FROM order_event WHERE kind = 'field' AND text = ? LIMIT 1", (RESPONSIBLE_MARK + login,)).fetchone():
        return True
    from . import critical, finance_split
    return _json_places(conn, login, None) > 0 or critical.names_login(conn, login) or finance_split.names_login(conn, login)


def rename_login(conn, old: str, new: str) -> None:
    """Inside the caller's transaction: `old` becomes `new` in every place it is a key (LOGIN_COLUMNS, the JSON settings, the record
    «Ответственный: <login>» office_taken matches with the order's responsible)."""
    for table, column in LOGIN_COLUMNS:
        conn.execute("UPDATE %s SET %s = ? WHERE %s = ?" % (table, column, column), (new, old))
    conn.execute("UPDATE order_event SET text = ? WHERE kind = 'field' AND text = ?", (RESPONSIBLE_MARK + new, RESPONSIBLE_MARK + old))
    _json_places(conn, old, new)
    from . import critical, finance_split
    critical.rename_login(conn, old, new)
    finance_split.rename_login(conn, old, new)                 # «Раздел прибыли»: the logins of a participant («на руках»)


def _end_sessions(conn, old: str, new: str) -> None:
    """Every session of the old login ends: both counters go above every number either login ever had, so that no session kept from a
    removed user of the new name comes back, and a user made later under the old name starts above the old sessions too."""
    epoch = max(store.get_session_epoch(conn, old), store.get_session_epoch(conn, new)) + 1
    for login in {old, new}:                               # inside the caller's transaction: the reset and the end of the sessions at once
        conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (store._epoch_key(login), str(epoch)))
