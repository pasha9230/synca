"""Roles as data (the owner 2026-12-01, system map §4 step 5): «Настройки → Роли и права».

Table panel_role: the six built-in roles (key owner/partner/chats/point/viewer/client, builtin=1: their rights stay users.MATRIX, so they never
drift from the code) and the owner's own roles (builtin=0: a copy of a built-in or of another own role, its sections and rights as JSON).
A person (panel_user_role): `role` is always a built-in key (the «основа»: what the code knows of the person — a point's pages, a client's
catalog, «Работать как точка», who hears what), `role_id` the own role if any, `perms` the person's own ticks over the role.

What a person may open = the sections and the rights below (effective()); the checks of the code that name a built-in role keep naming the
«основа», so an own role never opens more than its ticks AND its основа allow. Guards (here, whatever the form sent):
- the built-in roles are not changed nor removed; «Администратор» is never an основа of an own role and never gets own ticks;
- «Пользователи → менять» (who changes the users, the roles and the rights) and «менять подключения и ключи» (the keys of Avito,
  Telegram, WebMIM…) are the built-in owner's only (OWNER_ONLY_RIGHTS);
- «Каталог для клиента» only with the основа «Клиент»; «Свой пароль» always.
Every change is in the journal (audit: role_created, role_saved, role_removed, user_perms; the role of a person: user_role)."""
from __future__ import annotations

import json
import re
from typing import Dict, List, Optional

from . import store, users

BASES = ("partner", "chats", "viewer", "point", "client")      # what an own role may be based on: not «owner» (its rights are the code's)
NAME_MAX = 40
ACTIONS = ("role_created", "role_saved", "role_removed", "user_perms", "user_role")
LEVEL_NAMES = {users.NONE: "нет", users.VIEW: "смотреть", users.EDIT: "менять"}
OWNER_ONLY_RIGHTS = frozenset({"connections"})                 # never in an own role nor in own ticks


class RoleError(users.UserError):
    pass


def _name(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:NAME_MAX]


def _load(text, default):
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def cap(base: str, sections: dict, rights) -> dict:
    """The guards of a role that is not the built-in owner: `sections` {section: level} and `rights` cut to what such a role may hold."""
    out = {}
    for section in users.SECTIONS:
        try:
            lv = int(sections.get(section, users.NONE))
        except (TypeError, ValueError):
            lv = users.NONE
        lv = min(max(lv, users.NONE), users.EDIT)
        if section == "users":
            lv = min(lv, users.VIEW)                      # who changes the users and the rights: the built-in owner only
        if section == "shop" and base != "client":
            lv = users.NONE                               # the catalog of a client is a client's (its own prices)
        if section == "self":
            lv = users.EDIT                               # one's own password, always
        if lv:
            out[section] = lv
    office = base not in ("point", "client")              # «team» (the administrator of «Сообщения»): an office role only, never a point's
    return {"sections": out, "rights": frozenset(r for r in rights if r in users.RIGHTS and r not in OWNER_ONLY_RIGHTS
                                                 and (office or r != "team"))}


def _builtin(key: str) -> dict:
    row = users.MATRIX.get(key)
    if row is None:
        return {"sections": {}, "rights": frozenset()}
    return {"sections": dict(row["sections"]), "rights": frozenset(row["rights"])}


NOTHING = {"sections": {}, "rights": frozenset()}


def role_row(conn, role_id) -> Optional[dict]:
    """An own role (removed ones too, with "removed"); None: no such row or a built-in one."""
    try:
        role_id = int(role_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT id, name, base, sections, rights, created, created_by, updated, updated_by, removed FROM panel_role "
                       "WHERE id = ? AND builtin = 0", (role_id,)).fetchone()
    if row is None:
        return None
    sections = _load(row[3], {})
    rights = _load(row[4], [])
    return {"id": row[0], "name": row[1], "base": row[2], "perms": cap(row[2], sections, rights), "created": row[5], "created_by": row[6],
            "updated": row[7], "updated_by": row[8], "removed": row[9], "key": "r%d" % row[0]}


def overrides(text) -> dict:
    """The person's own ticks over the role: {"sections": {section: level}, "rights": {right: 0|1}} (what is not named: as the role)."""
    data = _load(text, {})
    sections, rights = data.get("sections"), data.get("rights")
    sections = {s: int(v) for s, v in sections.items() if s in users.SECTIONS and str(v) in ("0", "1", "2")} if isinstance(sections, dict) else {}
    rights = {r: 1 if v else 0 for r, v in rights.items() if r in users.RIGHTS} if isinstance(rights, dict) else {}
    return {"sections": sections, "rights": rights}


def effective(conn, info: dict) -> dict:
    """{"sections": {section: level}, "rights": frozenset} of a person, from users.get_role(): the built-in role as the code has it, or the
    own role; then the person's ticks; then the guards. The built-in owner: exactly users.MATRIX (no own role, no ticks). An own role that
    is gone or does not match the основа: nothing (closed rather than guessed)."""
    base = info.get("role", "")
    if base == "owner":
        return _builtin("owner")
    role_id = info.get("role_id")
    if role_id:
        row = role_row(conn, role_id)
        if row is None or row["removed"] or row["base"] != base:
            return dict(NOTHING)
        perms = {"sections": dict(row["perms"]["sections"]), "rights": set(row["perms"]["rights"])}
    else:
        if base not in users.MATRIX:
            return dict(NOTHING)
        perms = {"sections": dict(users.MATRIX[base]["sections"]), "rights": set(users.MATRIX[base]["rights"])}
    own = overrides(info.get("own_perms", ""))
    if not role_id and not own["sections"] and not own["rights"]:
        return {"sections": perms["sections"], "rights": frozenset(perms["rights"])}     # a built-in role as is: users.MATRIX
    perms["sections"].update(own["sections"])
    perms["rights"] |= {r for r, on in own["rights"].items() if on}
    perms["rights"] -= {r for r, on in own["rights"].items() if not on}
    return cap(base, perms["sections"], perms["rights"])


def perms_of(conn, login: str, main_login: str = "") -> dict:
    """The rights of a login (the shared owner login `main_login`: the owner's)."""
    if main_login and users.normalize(login) == users.normalize(main_login):
        return _builtin("owner")
    return effective(conn, users.get_role(conn, login))


def as_point(own: dict) -> dict:
    """«Работать как точка»: the point's rights, never more than the person's own (the built-in owner and partner: the point's exactly)."""
    point = users.MATRIX["point"]
    sections = {s: min(lv, own["sections"].get(s, users.NONE)) for s, lv in point["sections"].items()}
    return {"sections": {s: lv for s, lv in sections.items() if lv}, "rights": frozenset(point["rights"]) & frozenset(own["rights"])}


# ---- the list and the changes ------------------------------------------------------------------------------------------------------

def list_roles(conn, with_removed: bool = False) -> List[dict]:
    """The built-in roles (as users.ROLES, rights of the code) and then the own ones; each with the number of people."""
    counts = {}
    for role, role_id, n in conn.execute("SELECT COALESCE(r.role, 'owner'), r.role_id, COUNT(*) FROM panel_user u "
                                          "LEFT JOIN panel_user_role r ON r.login = u.login GROUP BY 1, 2"):
        key = "r%d" % role_id if role_id else role
        counts[key] = counts.get(key, 0) + n
    out = [{"key": key, "id": None, "name": name, "base": key, "builtin": True, "perms": _builtin(key), "people": counts.get(key, 0)}
           for key, name in users.ROLES.items()]
    for (role_id,) in conn.execute("SELECT id FROM panel_role WHERE builtin = 0 ORDER BY id").fetchall():
        row = role_row(conn, role_id)
        if row["removed"] and not with_removed:
            continue
        out.append(dict(row, builtin=False, people=counts.get(row["key"], 0)))
    return out


def choices(conn) -> Dict[str, str]:
    """{value: name} of the role select of «Пользователи»: the built-in keys and «r<id>» of the own roles."""
    return {r["key"]: r["name"] for r in list_roles(conn)}


def resolve(conn, value: str):
    """(основа, role_id) of a choice of the select: a built-in key → (key, None); «r<id>» of an own role → (its основа, id)."""
    value = str(value or "").strip()
    if value in users.ROLES:
        return value, None
    match = re.fullmatch(r"r(\d+)", value)
    row = role_row(conn, match.group(1)) if match else None
    if row is None or row["removed"]:
        raise RoleError("Нет такой роли.")
    return row["base"], row["id"]


def name_of(conn, role: str, role_id=None) -> str:
    if role_id:
        row = role_row(conn, role_id)
        if row is not None:
            return row["name"]
    return users.ROLES.get(role, role)


def _name_free(conn, name: str, but=None) -> None:
    if not name:
        raise RoleError("Название роли: впишите его.")
    if name.casefold() in {n.casefold() for n in users.ROLES.values()}:
        raise RoleError("Так называется встроенная роль: выберите другое название.")
    for role_id, other in conn.execute("SELECT id, name FROM panel_role WHERE builtin = 0 AND removed = ''"):
        if role_id != but and other.casefold() == name.casefold():
            raise RoleError("Роль «%s» уже есть." % other)


def _audit(conn, now, author, action, detail) -> None:
    store.write_audit(conn, now, author, action, detail)


def _describe(perms: dict) -> dict:
    return {"sections": {s: perms["sections"][s] for s in users.SECTIONS if s in perms["sections"]},
            "rights": [r for r in users.RIGHTS if r in perms["rights"]]}


def create(conn, name: str, copy_from: str, now: str, author: str) -> int:
    """A new own role, a copy of a built-in role (not «Администратор») or of another own role: the same основа, sections and rights."""
    name = _name(name)
    _name_free(conn, name)
    source = str(copy_from or "")
    if source == "owner":
        raise RoleError("«Администратор» не копируется: его права — только у встроенной роли. Скопируйте «Партнёр» и добавьте галочки.")
    base, role_id = resolve(conn, source)
    perms = role_row(conn, role_id)["perms"] if role_id else cap(base, _builtin(base)["sections"], _builtin(base)["rights"])
    data = _describe(perms)
    cur = conn.execute("INSERT INTO panel_role (key, name, base, sections, rights, builtin, created, created_by, updated, updated_by) "
                       "VALUES (NULL,?,?,?,?,0,?,?,?,?)", (name, base, json.dumps(data["sections"]), json.dumps(data["rights"]), now, author,
                                                         now, author))
    new_id = cur.lastrowid
    _audit(conn, now, author, "role_created", {"id": new_id, "name": name, "base": base, "from": name_of(conn, base, role_id),
                                                **data})
    return new_id


def save(conn, role_id, name: str, sections: dict, rights, now: str, author: str) -> dict:
    """The name, the sections and the rights of an own role (the built-in ones are not changed). Returns what changed, for the message."""
    row = role_row(conn, role_id)
    if row is None or row["removed"]:
        raise RoleError("Встроенные роли не меняются: создайте свою роль копированием." if row is None else "Роль удалена.")
    name = _name(name)
    _name_free(conn, name, but=row["id"])
    new = cap(row["base"], sections, rights)
    old_d, new_d = _describe(row["perms"]), _describe(new)
    changes = {}
    if name != row["name"]:
        changes["name"] = [row["name"], name]
    sec = {s: [old_d["sections"].get(s, 0), new_d["sections"].get(s, 0)] for s in users.SECTIONS
           if old_d["sections"].get(s, 0) != new_d["sections"].get(s, 0)}
    if sec:
        changes["sections"] = sec
    added = [r for r in new_d["rights"] if r not in old_d["rights"]]
    taken = [r for r in old_d["rights"] if r not in new_d["rights"]]
    if added:
        changes["rights_on"] = added
    if taken:
        changes["rights_off"] = taken
    if not changes:
        return {}
    conn.execute("UPDATE panel_role SET name = ?, sections = ?, rights = ?, updated = ?, updated_by = ? WHERE id = ?",
                 (name, json.dumps(new_d["sections"]), json.dumps(new_d["rights"]), now, author, row["id"]))
    _audit(conn, now, author, "role_saved", dict({"id": row["id"], "name": name}, **changes))
    return changes


def remove(conn, role_id, now: str, author: str) -> None:
    """An own role nobody has (nor an open invitation): kept as removed, for the journal."""
    row = role_row(conn, role_id)
    if row is None or row["removed"]:
        raise RoleError("Встроенные роли не удаляются." if row is None else "Роль уже удалена.")
    people = conn.execute("SELECT COUNT(*) FROM panel_user_role WHERE role_id = ?", (row["id"],)).fetchone()[0]
    if people:
        raise RoleError("У роли «%s» есть пользователи (%d): сначала смените им роль в «Пользователи»." % (row["name"], people))
    invites = conn.execute("SELECT COUNT(*) FROM panel_invite WHERE role_id = ? AND used_at IS NULL AND revoked_at IS NULL AND expires > ?",
                           (row["id"], now)).fetchone()[0]
    if invites:
        raise RoleError("На роль «%s» есть открытое приглашение: сначала отзовите его в «Пользователи»." % row["name"])
    conn.execute("UPDATE panel_role SET removed = ?, updated = ?, updated_by = ? WHERE id = ?", (now, now, author, row["id"]))
    _audit(conn, now, author, "role_removed", {"id": row["id"], "name": row["name"]})


def set_user_perms(conn, login: str, sections: dict, rights: dict, now: str, author: str) -> dict:
    """The person's own ticks over the role: `sections` {section: level or None (as the role)}, `rights` {right: True/False/None}. Never
    for the built-in owner; the guards of cap() hold for the result. Returns what changed."""
    login = users.normalize(login)
    if not users.exists(conn, login):
        raise RoleError("Пользователя «%s» нет." % login)
    info = users.get_role(conn, login)
    if info["role"] == "owner":
        raise RoleError("У администратора все права: личные галочки ему не ставятся.")
    if login == users.normalize(author):
        raise RoleError("Свои права поменять нельзя: попросите другого администратора или войдите общим паролем.")
    own = {"sections": {}, "rights": {}}
    for s, lv in (sections or {}).items():
        if s in users.SECTIONS and lv is not None and str(lv) in ("0", "1", "2") and s != "self":
            own["sections"][s] = min(int(lv), users.VIEW) if s == "users" else int(lv)
    for r, on in (rights or {}).items():
        if r in users.RIGHTS and r not in OWNER_ONLY_RIGHTS and on is not None:
            own["rights"][r] = 1 if on else 0
    old = overrides(info.get("own_perms", ""))
    if old == own:
        return {}
    before = effective(conn, info)
    text = json.dumps(own, sort_keys=True) if own["sections"] or own["rights"] else ""
    conn.execute("UPDATE panel_user_role SET perms = ?, updated = ?, updated_by = ? WHERE login = ?", (text, now, author, login))
    after = effective(conn, dict(info, own_perms=text))
    detail = {"login": login, "own": own}
    sec = {s: [before["sections"].get(s, 0), after["sections"].get(s, 0)] for s in users.SECTIONS
           if before["sections"].get(s, 0) != after["sections"].get(s, 0)}
    if sec:
        detail["sections"] = sec
    on = [r for r in users.RIGHTS if r in after["rights"] and r not in before["rights"]]
    off = [r for r in users.RIGHTS if r in before["rights"] and r not in after["rights"]]
    if on:
        detail["rights_on"] = on
    if off:
        detail["rights_off"] = off
    _audit(conn, now, author, "user_perms", detail)                 # the rights are read on every request: they act at once
    return detail


def journal(conn, limit: int = 100) -> List[dict]:
    """The journal of the rights: who, when, what (the roles, the persons' roles and ticks)."""
    marks = ",".join("?" * len(ACTIONS))
    rows = conn.execute("SELECT at, author, action, detail FROM audit WHERE action IN (%s) ORDER BY id DESC LIMIT ?" % marks,
                        ACTIONS + (int(limit),)).fetchall()
    return [{"at": r[0], "author": r[1], "action": r[2], "detail": _load(r[3], {})} for r in rows]
