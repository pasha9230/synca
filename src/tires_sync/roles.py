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
Every change is in the journal (audit: ACTIONS; the role of a person: user_role).

Since 2026-12-26 (the owner: «кто есть кто» first, one role at a time): a built-in role may be renamed (panel_role.name of its row; the code
still knows it by its key) and hidden instead of removed (panel_role.removed: out of the lists while nobody has it; the code needs the row —
the pages of a point, a client, a driver); a role with people goes only together with the role they move to (remove, hide)."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Dict, List, Optional

from . import functions, store, users

BASES = ("partner", "chats", "viewer", "point", "client")      # what an own role may be based on: not «owner» (its rights are the code's)
NAME_MAX = 40
ACTIONS = ("role_created", "role_saved", "role_removed", "user_perms", "user_role", "role_funcs", "role_hidden", "role_shown")
LEVEL_NAMES = {users.NONE: "нет", users.VIEW: "смотреть", users.EDIT: "менять"}
OWNER_ONLY_RIGHTS = frozenset({"connections"})                 # never in an own role nor in own ticks


class RoleError(users.UserError):
    pass


def _name(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:NAME_MAX]


def builtin_names(conn) -> Dict[str, str]:
    """{key: name} of the built-in roles as the administrator named them (users.ROLES where he did not)."""
    named = {key: name for key, name in conn.execute("SELECT key, name FROM panel_role WHERE builtin = 1") if name}
    return {key: named.get(key, name) for key, name in users.ROLES.items()}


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
        if section == "driver" and base != "driver":
            lv = users.NONE                               # the panel of a driver is a driver's (his own runs)
        if section == "self":
            lv = users.EDIT                               # one's own password, always
        if lv:
            out[section] = lv
    office = base not in ("point", "client")              # «team» (the administrator of «Сообщения»): an office role only, never a point's
    kept = frozenset(r for r in rights if r in users.RIGHTS and r not in OWNER_ONLY_RIGHTS and (office or r != "team"))
    fns = frozenset(r for r in rights if r in functions.BY_KEY and functions.BY_KEY[r].requires is None
                    and functions.allowed(functions.BY_KEY[r], base, kept))
    fns |= frozenset(r for r in rights if r in functions.BY_KEY and functions.BY_KEY[r].requires is not None    # «Правка цен» needs
                     and functions.allowed(functions.BY_KEY[r], base, kept | fns))                              # «Видеть закупку»
    return {"sections": out, "rights": kept | fns}


KEYS = tuple(users.RIGHTS) + tuple(functions.BY_KEY)     # what a switch of «Роли и права» or a person's tick may name


def _switches(text) -> dict:
    """The administrator's switches of a role (panel_role.funcs, the table «роль × функция», 2026-12-11): {"s:<section>": level,
    "<right or function>": 0|1}. A built-in role: any of them over users.MATRIX; an own role: the functions only (its sections and rights
    are its own columns)."""
    data = _load(text, {})
    out = {}
    for key, value in data.items():
        if key.startswith("s:") and key[2:] in users.SECTIONS and str(value) in ("0", "1", "2"):
            out[key] = int(value)
        elif key in KEYS and value in (0, 1, True, False):
            out[key] = 1 if value else 0
    return out


def builtin_switches(conn, key: str) -> dict:
    if key == "owner":
        return {}
    row = conn.execute("SELECT funcs FROM panel_role WHERE builtin = 1 AND key = ?", (key,)).fetchone()
    return _switches(row[0]) if row else {}


def _with_functions(base: str, sections: dict, rights: set, role_sw: dict, own_rights: dict) -> set:
    """The rights plus the functions on: each function by its default (functions.default, what the code did before), then the
    role's switch, then the person's tick."""
    out = set(r for r in rights if r in users.RIGHTS)
    for fn in functions.FUNCS:
        on = functions.default(fn, base, sections, out)
        if fn.key in role_sw:
            on = bool(role_sw[fn.key])
        if fn.key in own_rights:
            on = bool(own_rights[fn.key])
        if on:
            out.add(fn.key)
    return out


def _builtin(key: str) -> dict:
    """A built-in role as the code has it (users.MATRIX) with its functions by default (the owner: every function)."""
    row = users.MATRIX.get(key)
    if row is None:
        return {"sections": {}, "rights": frozenset()}
    if key == "owner":
        return {"sections": dict(row["sections"]), "rights": frozenset(row["rights"]) | frozenset(functions.BY_KEY)}
    return {"sections": dict(row["sections"]), "rights": frozenset(_with_functions(key, row["sections"], set(row["rights"]), {}, {}))}


NOTHING = {"sections": {}, "rights": frozenset()}


def role_row(conn, role_id) -> Optional[dict]:
    """An own role (removed ones too, with "removed"); None: no such row or a built-in one."""
    try:
        role_id = int(role_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT id, name, base, sections, rights, created, created_by, updated, updated_by, removed, funcs FROM panel_role "
                       "WHERE id = ? AND builtin = 0", (role_id,)).fetchone()
    if row is None:
        return None
    sections = _load(row[3], {})
    rights = _load(row[4], [])
    return {"id": row[0], "name": row[1], "base": row[2], "perms": cap(row[2], sections, rights), "created": row[5], "created_by": row[6],
            "updated": row[7], "updated_by": row[8], "removed": row[9], "key": "r%d" % row[0],
            "switches": {k: v for k, v in _switches(row[10]).items() if k in functions.BY_KEY}}


def overrides(text) -> dict:
    """The person's own ticks over the role: {"sections": {section: level}, "rights": {right: 0|1}} (what is not named: as the role)."""
    data = _load(text, {})
    sections, rights = data.get("sections"), data.get("rights")
    sections = {s: int(v) for s, v in sections.items() if s in users.SECTIONS and str(v) in ("0", "1", "2")} if isinstance(sections, dict) else {}
    rights = {r: 1 if v else 0 for r, v in rights.items() if r in KEYS} if isinstance(rights, dict) else {}
    return {"sections": sections, "rights": rights}


def effective(conn, info: dict) -> dict:
    """{"sections": {section: level}, "rights": frozenset} of a person, from users.get_role(): the built-in role as the code has it (with
    the administrator's switches of «роль × функция», if any), or the own role; then the person's ticks; the functions on (functions.py)
    join the rights; then the guards. The built-in owner: exactly users.MATRIX and every function (no own role, no ticks, no switches).
    An own role that is gone or does not match the основа: nothing (closed rather than guessed)."""
    base = info.get("role", "")
    if base == "owner":
        return _builtin("owner")
    role_id = info.get("role_id")
    if role_id:
        row = role_row(conn, role_id)
        if row is None or row["removed"] or row["base"] != base:
            return dict(NOTHING)
        sections, rights = dict(row["perms"]["sections"]), set(r for r in row["perms"]["rights"] if r in users.RIGHTS)
        role_sw = row["switches"]
    else:
        if base not in users.MATRIX:
            return dict(NOTHING)
        sections, rights = dict(users.MATRIX[base]["sections"]), set(users.MATRIX[base]["rights"])
        role_sw = builtin_switches(conn, base)
        for key, value in role_sw.items():
            if key.startswith("s:"):
                sections[key[2:]] = value
            elif key in users.RIGHTS:
                (rights.add if value else rights.discard)(key)
    own = overrides(info.get("own_perms", ""))
    if not role_id and not role_sw and not own["sections"] and not own["rights"]:
        return _builtin(base)                                          # a built-in role as is: users.MATRIX, the functions by default
    sections.update(own["sections"])
    rights |= {r for r, on in own["rights"].items() if on and r in users.RIGHTS}
    rights -= {r for r, on in own["rights"].items() if not on and r in users.RIGHTS}
    sections = {s: lv for s, lv in sections.items() if lv}
    return cap(base, sections, _with_functions(base, sections, rights, role_sw, own["rights"]))


def perms_of(conn, login: str, main_login: str = "") -> dict:
    """The rights of a login (the shared owner login `main_login`: the owner's)."""
    if main_login and users.normalize(login) == users.normalize(main_login):
        return _builtin("owner")
    return effective(conn, users.get_role(conn, login))


def as_point(own: dict, conn=None) -> dict:
    """«Работать как точка»: the point's rights (the built-in «Менеджер точки» with the administrator's switches), never more than the
    person's own (the built-in owner and partner: the point's exactly)."""
    point = effective(conn, {"role": "point"}) if conn is not None else _builtin("point")
    sections = {s: min(lv, own["sections"].get(s, users.NONE)) for s, lv in point["sections"].items()}
    return {"sections": {s: lv for s, lv in sections.items() if lv}, "rights": frozenset(point["rights"]) & frozenset(own["rights"])}


def as_other(own: dict, conn, info: dict, section: str, under: str) -> dict:
    """«Работать как клиент / как водитель» (2026-12-20): the rights of that person (effective(info)), never more than one's own: `section`,
    the panel of a client or of a driver that nobody of the office has, is capped by one's own level of `under`, the office's section of
    the same things (the orders: common.AS_SECTION); the rights are the common ones only."""
    theirs = effective(conn, info)
    mine = dict(own["sections"])
    mine[section] = mine.get(under, users.NONE)
    sections = {s: min(lv, mine.get(s, users.NONE)) for s, lv in theirs["sections"].items()}
    return {"sections": {s: lv for s, lv in sections.items() if lv}, "rights": frozenset(theirs["rights"]) & frozenset(own["rights"])}


# ---- the list and the changes ------------------------------------------------------------------------------------------------------

def list_roles(conn, with_removed: bool = False) -> List[dict]:
    """The built-in roles (as users.ROLES, rights of the code) and then the own ones; each with the number of people."""
    counts, names = {}, builtin_names(conn)
    for role, role_id, n in conn.execute("SELECT COALESCE(r.role, 'owner'), r.role_id, COUNT(*) FROM panel_user u "
                                          "LEFT JOIN panel_user_role r ON r.login = u.login GROUP BY 1, 2"):
        key = "r%d" % role_id if role_id else role
        counts[key] = counts.get(key, 0) + n
    hidden = {row[0] for row in conn.execute("SELECT key FROM panel_role WHERE builtin = 1 AND removed != ''")}
    out = [{"key": key, "id": None, "name": name, "base": key, "builtin": True, "perms": _builtin(key), "people": counts.get(key, 0),
            "hidden": key in hidden and key != "owner" and not counts.get(key)} for key, name in names.items()]
    for (role_id,) in conn.execute("SELECT id FROM panel_role WHERE builtin = 0 ORDER BY id").fetchall():
        row = role_row(conn, role_id)
        if row["removed"] and not with_removed:
            continue
        out.append(dict(row, builtin=False, people=counts.get(row["key"], 0), hidden=False))
    return out


def choices(conn) -> Dict[str, str]:
    """{value: name} of the role select of «Пользователи»: the built-in keys (not the hidden ones) and «r<id>» of the own roles."""
    return {r["key"]: r["name"] for r in list_roles(conn) if not r["hidden"]}


def check_shown(conn, role: str, role_id=None) -> None:
    """A hidden built-in role is given to nobody (users.set_role, users.create_invite)."""
    if not role_id and role in users.ROLES and role not in choices(conn):
        raise RoleError("Роль «%s» скрыта: сначала верните её в «Настройки → Роли и права»." % name_of(conn, role))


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
    return builtin_names(conn).get(role, role)


def _name_free(conn, name: str, but=None) -> None:
    """`but`: the role being renamed (the id of an own role or the key of a built-in one)."""
    if not name:
        raise RoleError("Название роли: впишите его.")
    taken = [n for names in (users.ROLES, builtin_names(conn)) for key, n in names.items() if key != but]     # the system's names stay reserved
    if name.casefold() in {n.casefold() for n in taken}:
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
    perms = role_perms(conn, "r%d" % role_id if role_id else base)            # as the role is now, the administrator's switches too
    perms = cap(base, perms["sections"], perms["rights"])
    data = _describe(perms)
    cur = conn.execute("INSERT INTO panel_role (key, name, base, sections, rights, builtin, created, created_by, updated, updated_by) "
                       "VALUES (NULL,?,?,?,?,0,?,?,?,?)", (name, base, json.dumps(data["sections"]), json.dumps(data["rights"]), now, author,
                                                         now, author))
    new_id = cur.lastrowid
    _write(conn, "r%d" % new_id, perms)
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


def rename(conn, key: str, name: str, now: str, author: str) -> bool:
    """The name of a role, a built-in one too (its key, which the code reads, stays); never «Администратор»: the texts of the panel send to
    him by this name."""
    if key == "owner":
        raise RoleError("«Администратор» не переименовывается: на него ссылаются подсказки панели.")
    if key not in users.ROLES:
        if _base_of(conn, key) is None:
            raise RoleError("Нет такой роли.")
        row = role_row(conn, key[1:])
        return bool(save(conn, row["id"], name, row["perms"]["sections"], row["perms"]["rights"], now, author))
    name, old = _name(name), name_of(conn, key)
    _name_free(conn, name, but=key)
    if name == old:
        return False
    conn.execute("UPDATE panel_role SET name = ?, updated = ?, updated_by = ? WHERE builtin = 1 AND key = ?", (name, now, author, key))
    _audit(conn, now, author, "role_saved", {"key": key, "name": [old, name]})
    return True


def holders(conn, key: str) -> List[dict]:
    """The users with this very role (the switched-off and the deleted ones too: they come back with it)."""
    return [u for u in users.list_users(conn) if u["role_key"] == key]


def move_targets(conn, key: str) -> Dict[str, str]:
    """{key: name} of the roles the people of this role may move to, all at once: the same kind (a client never becomes the office by a
    removal of a role), never «Администратор»."""
    kind = kind_of(_base_of(conn, key) or "")
    return {r["key"]: r["name"] for r in list_roles(conn) if r["key"] not in (key, "owner") and not r["hidden"] and kind_of(r["base"]) == kind}


def _leave(conn, key: str, move_to: str, now: str, author: str) -> int:
    """Nobody has the role any more: no open invitation, its people moved to `move_to` (required when there are any).
    Not committed: the caller's journal row does it. Returns how many."""
    from . import client_terms, users_admin
    name, base = name_of(conn, _base_of(conn, key), None if key in users.ROLES else int(key[1:])), _base_of(conn, key)
    where, value = ("role_id IS NULL AND role = ?", key) if key in users.ROLES else ("role_id = ?", int(key[1:]))
    if conn.execute("SELECT COUNT(*) FROM panel_invite WHERE " + where + " AND used_at IS NULL AND revoked_at IS NULL AND expires > ?",
                    (value, now)).fetchone()[0]:
        raise RoleError("На роль «%s» есть открытое приглашение: сначала отзовите его в «Пользователи»." % name)
    people = holders(conn, key)
    if not people:
        return 0
    if not move_to:
        raise RoleError("У роли «%s» есть пользователи (%d): выберите, на какую роль их перевести." % (name, len(people)))
    if move_to not in move_targets(conn, key):
        raise RoleError("На эту роль перевести нельзя: выберите другую роль того же вида.")
    if base == "point":                                      # looked at before anybody moves; a deleted person never blocks the role
        alive = {row[0] for row in conn.execute("SELECT id FROM point")}
        for u in people:
            if u["point_id"] not in alive and not users_admin.deleted_at(conn, u["login"]):
                raise RoleError("У «%s» нет точки (не указана или удалена): сначала выберите её в карточке человека." % (u["display_name"] or u["login"]))
    to_base, to_id = resolve(conn, move_to)
    names = dict(users._role_name_detail(conn, "from", None if key in users.ROLES else int(key[1:])), **users._role_name_detail(conn, "to", to_id))
    for u in people:                                         # one transaction with the role itself: the caller's journal row commits
        conn.execute("UPDATE panel_user_role SET role = ?, role_id = ?, perms = '', updated = ?, updated_by = ? WHERE login = ?",
                     (to_base, to_id, now, author, u["login"]))
        detail = dict({"login": u["login"], "from": base, "to": to_base, "point_id": u["point_id"]}, **names)
        client_terms.audit(conn, now, store.actor(author), "user_role", dict(detail, own_dropped=True) if u["own_perms"] else detail, commit=False)
    return len(people)


def remove(conn, role_id, now: str, author: str, move_to: str = "") -> int:
    """An own role: its people go to `move_to` first (required when there are any); no open invitation. Kept as removed, for the journal.
    Returns how many people moved."""
    row = role_row(conn, role_id)
    if row is None or row["removed"]:
        raise RoleError("Встроенные роли не удаляются: их можно скрыть." if row is None else "Роль уже удалена.")
    moved = _leave(conn, row["key"], move_to, now, author)
    conn.execute("UPDATE panel_role SET removed = ?, updated = ?, updated_by = ? WHERE id = ?", (now, now, author, row["id"]))
    detail = {"id": row["id"], "name": row["name"]}
    _audit(conn, now, author, "role_removed", dict(detail, moved=moved, to=choices(conn).get(move_to, "")) if moved else detail)
    return moved


def hide_builtin(conn, key: str, now: str, author: str, move_to: str = "") -> int:
    """A built-in role out of the lists: the code needs it (the pages of a point, a client, a driver; the основа of own roles), so it is
    hidden, never removed. Returns how many people moved."""
    if key not in users.ROLES or key == "owner":
        raise RoleError("Скрыть можно только встроенную роль, и не «Администратор».")
    if any(r["key"] == key and r["hidden"] for r in list_roles(conn)):
        raise RoleError("Роль уже скрыта.")
    name = name_of(conn, key)
    moved = _leave(conn, key, move_to, now, author)
    conn.execute("UPDATE panel_role SET removed = ?, updated = ?, updated_by = ? WHERE builtin = 1 AND key = ?", (now, now, author, key))
    _audit(conn, now, author, "role_hidden", dict({"key": key, "name": name}, **({"moved": moved, "to": choices(conn).get(move_to, "")} if moved else {})))
    return moved


def show_builtin(conn, key: str, now: str, author: str) -> None:
    if key not in users.ROLES or not conn.execute("UPDATE panel_role SET removed = '', updated = ?, updated_by = ? WHERE builtin = 1 "
                                                  "AND key = ? AND removed != ''", (now, author, key)).rowcount:
        raise RoleError("Эта роль не скрыта.")
    _audit(conn, now, author, "role_shown", {"key": key, "name": name_of(conn, key)})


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
        if r in KEYS and r not in OWNER_ONLY_RIGHTS and on is not None:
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
    on = [r for r in KEYS if r in after["rights"] and r not in before["rights"]]
    off = [r for r in KEYS if r in before["rights"] and r not in after["rights"]]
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


# ---- the table «роль × функция» (the owner 2026-12-11): every role a column, the sections, the rights and the functions rows ------------

LABELS = dict(users.RIGHTS, **{f.key: f.label for f in functions.FUNCS})


def shown_sections(base: str) -> List[str]:
    """The sections a column of this основа offers: an office role all of them (not «Свой пароль», not «Каталог для клиента»); a point
    the sections of a point; a client its catalog; a driver his panel."""
    if base == "point":
        return [s for s in users.SECTIONS if s in users.MATRIX["point"]["sections"] and s != "self"]
    if base in ("client", "driver"):                      # their own panel only (common.CLIENT_PAGES, DRIVER_PAGES), whatever the ticks
        return ["shop" if base == "client" else "driver"]
    return [s for s in users.SECTIONS if s not in ("self", "shop", "driver")]


def shown_keys(base: str) -> List[str]:
    """The rights and the functions a column of this основа offers (never «менять подключения и ключи»: the built-in owner's only)."""
    office = base not in ("point", "client")
    out = []
    for r in users.RIGHTS:
        if r in OWNER_ONLY_RIGHTS:
            continue
        if base in ("client", "driver") or (base == "point" and r not in users.MATRIX["point"]["rights"]):
            continue
        if office or r != "team":
            out.append(r)
    return out + [f.key for f in functions.FUNCS if functions.applies(f, base)]


def rows() -> List[dict]:
    """The rows of the table by group: {"group", "items": [{"key", "label", "kind": "section"|"right", "hint"}]}."""
    groups = [{"group": "Разделы", "items": [{"key": s, "label": users.SECTIONS[s], "kind": "section", "hint": ""}
                                            for s in users.SECTIONS if s != "self"]}]
    by = {g: [] for g in functions.GROUPS}
    for r in users.RIGHTS:
        if r not in OWNER_ONLY_RIGHTS:
            by[functions.RIGHT_GROUP.get(r, "Настройка")].append({"key": r, "label": users.RIGHTS[r], "kind": "right", "hint": ""})
    for f in functions.FUNCS:
        by[f.group].append({"key": f.key, "label": f.label, "kind": "right", "hint": f.hint})
    return groups + [{"group": g, "items": items} for g, items in by.items() if items]


def role_perms(conn, key: str) -> Optional[dict]:
    """The rights of a role itself (without anybody's own ticks): a built-in key or «r<id>» of an own role."""
    if key in users.ROLES:
        return effective(conn, {"role": key})
    row = role_row(conn, key[1:]) if re.fullmatch(r"r\d+", key or "") else None
    if row is None or row["removed"]:
        return None
    return effective(conn, {"role": row["base"], "role_id": row["id"]})


def columns(conn) -> List[dict]:
    """The columns of the table: the built-in roles (the owner too, locked: everything) and the own ones; their rights and people."""
    out = []
    for r in list_roles(conn):
        perms = role_perms(conn, r["key"])
        switched = bool(builtin_switches(conn, r["key"])) if r["builtin"] else bool(r.get("switches"))
        out.append(dict(r, perms=perms, locked=r["key"] == "owner", sections_shown=shown_sections(r["base"]), keys_shown=shown_keys(r["base"]),
                        switched=switched))
    return out


def _diff(before: dict, after: dict) -> dict:
    out = {}
    sec = {s: [before["sections"].get(s, 0), after["sections"].get(s, 0)] for s in users.SECTIONS
           if before["sections"].get(s, 0) != after["sections"].get(s, 0)}
    if sec:
        out["sections"] = sec
    on = [k for k in KEYS if k in after["rights"] and k not in before["rights"]]
    off = [k for k in KEYS if k in before["rights"] and k not in after["rights"]]
    if on:
        out["rights_on"] = on
    if off:
        out["rights_off"] = off
    return out


def _write(conn, key: str, wanted: dict) -> None:
    """Store `wanted` (sections, rights and functions, already through cap) as the role's own: a built-in role — the switches over
    users.MATRIX and the functions' defaults; an own role — its columns and the switches of the functions."""
    if key in users.ROLES:
        base_s, base_r = users.MATRIX[key]["sections"], users.MATRIX[key]["rights"]
        sw = {}
        for s in users.SECTIONS:
            if wanted["sections"].get(s, 0) != base_s.get(s, 0):
                sw["s:" + s] = wanted["sections"].get(s, 0)
        rights = set(r for r in wanted["rights"] if r in users.RIGHTS)
        for r in users.RIGHTS:
            if r not in OWNER_ONLY_RIGHTS and (r in rights) != (r in base_r):
                sw[r] = 1 if r in rights else 0
        sections = {s: lv for s, lv in wanted["sections"].items() if lv}
        for f in functions.FUNCS:
            if (f.key in wanted["rights"]) != functions.default(f, key, sections, rights):
                sw[f.key] = 1 if f.key in wanted["rights"] else 0
        conn.execute("UPDATE panel_role SET funcs = ? WHERE builtin = 1 AND key = ?", (json.dumps(sw, sort_keys=True) if sw else "", key))
        return
    row = role_row(conn, key[1:])
    data = _describe(wanted)
    sections = {s: lv for s, lv in wanted["sections"].items() if lv}
    rights = set(data["rights"])
    sw = {f.key: 1 if f.key in wanted["rights"] else 0 for f in functions.FUNCS
          if (f.key in wanted["rights"]) != functions.default(f, row["base"], sections, rights)}
    conn.execute("UPDATE panel_role SET sections = ?, rights = ?, funcs = ? WHERE id = ?",
                 (json.dumps(data["sections"]), json.dumps(data["rights"]), json.dumps(sw, sort_keys=True) if sw else "", row["id"]))


def _base_of(conn, key: str) -> Optional[str]:
    if key in users.ROLES:
        return key
    row = role_row(conn, key[1:]) if re.fullmatch(r"r\d+", key or "") else None
    return row["base"] if row is not None and not row["removed"] else None


def set_role(conn, key: str, sections: dict, on, now: str, author: str, how: str = "") -> dict:
    """One column of the table: `sections` {section: level} of the sections the column shows, `on` the rights and functions ticked among
    the ones it shows (the rest of the role stays). Never «Администратор». Returns what changed (the journal «role_funcs»)."""
    if key == "owner":
        raise RoleError("«Администратор» не меняется: у него всегда все разделы и права.")
    base = _base_of(conn, key)
    if base is None:
        raise RoleError("Нет такой роли.")
    before = role_perms(conn, key)
    new_sections = dict(before["sections"])
    for s in shown_sections(base):
        if s in sections:
            try:
                new_sections[s] = min(max(int(sections[s]), users.NONE), users.EDIT)
            except (TypeError, ValueError):
                continue
    shown = set(shown_keys(base))
    on = set(on or ())
    new_rights = {r for r in before["rights"] if r not in shown} | {r for r in on if r in shown}
    wanted = cap(base, {s: lv for s, lv in new_sections.items() if lv}, new_rights)
    if wanted["sections"] == before["sections"] and set(wanted["rights"]) == set(before["rights"]):
        return {}
    _write(conn, key, wanted)
    after = role_perms(conn, key)
    detail = dict({"key": key, "name": name_of(conn, base, None if key in users.ROLES else int(key[1:]))}, **_diff(before, after))
    if how:
        detail["how"] = how
    conn.execute("UPDATE panel_role SET updated = ?, updated_by = ? WHERE %s" % ("builtin = 1 AND key = ?" if key in users.ROLES else "id = ?"),
                 (now, author, key if key in users.ROLES else int(key[1:])))
    _audit(conn, now, author, "role_funcs", detail)
    return detail


def kind_of(base: str) -> str:
    """«Как у роли …» copies within one kind: the office, a point, a client, a driver (their sections are not the same)."""
    return base if base in ("point", "client", "driver") else "office"


def copy_like(conn, key: str, source: str, now: str, author: str) -> dict:
    """«Как у роли …»: the column gets the sections, rights and functions of another role (what its основа allows)."""
    perms = role_perms(conn, source)
    if perms is None or source == key:
        raise RoleError("Нет такой роли.")
    base = _base_of(conn, key)
    if base is None:
        raise RoleError("Нет такой роли.")
    if kind_of(base) != kind_of(_base_of(conn, source)):
        raise RoleError("Права копируются только у роли того же вида: офис — с офиса, точка — с точки, клиент — с клиента.")
    return set_role(conn, key, {s: perms["sections"].get(s, 0) for s in shown_sections(base)}, perms["rights"], now, author,
                    how="как у роли «%s»" % name_of(conn, _base_of(conn, source) or source,
                                                      None if source in users.ROLES else int(source[1:])))


def reset_builtin(conn, key: str, now: str, author: str) -> dict:
    """A built-in role back to its rights of the system (users.MATRIX, the functions by default)."""
    if key not in users.ROLES or key == "owner":
        raise RoleError("Сбросить можно только встроенную роль (не «Администратор»).")
    before = role_perms(conn, key)
    conn.execute("UPDATE panel_role SET funcs = '', updated = ?, updated_by = ? WHERE builtin = 1 AND key = ?", (now, author, key))
    after = role_perms(conn, key)
    detail = dict({"key": key, "name": name_of(conn, key), "how": "как в системе"}, **_diff(before, after))
    if len(detail) > 3:
        _audit(conn, now, author, "role_funcs", detail)
    return detail


def last_change(conn, key: str) -> Optional[dict]:
    """The newest change of the rights of this role (the journal «role_funcs»), for «Вернуть как было»: {"id", "at", "author", "detail"}. None too when
    the newest one was made on the old page of an own role («role_saved» with rights, before 2026-12-26): never an older one over it."""
    for row in conn.execute("SELECT id, at, author, detail, action FROM audit WHERE action IN ('role_funcs', 'role_saved') ORDER BY id DESC"):
        detail = _load(row[3], {})
        if row[4] == "role_saved":
            if "r%s" % detail.get("id") == key and any(detail.get(k) for k in ("sections", "rights_on", "rights_off")):
                return None
        elif detail.get("key") == key:
            return {"id": row[0], "at": row[1], "author": row[2], "action": "role_funcs", "detail": detail}
    return None


def stamp(perms: dict) -> str:
    """A short mark of the rights a page showed: «Сохранить» of an old page never brings back a right taken away since."""
    text = json.dumps([sorted(perms["sections"].items()), sorted(perms["rights"])])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def undo_last(conn, key: str, entry: int, now: str, author: str) -> dict:
    """«Вернуть как было»: the last change of the role's rights the other way round. `entry`: the id of the change the page showed — another
    one since: refused. Pressed again, it brings the change back (it is a change too)."""
    last = last_change(conn, key)
    if last is None or last["id"] != entry:
        raise RoleError("Права этой роли с тех пор изменились: обновите страницу.")
    now_perms, d = role_perms(conn, key), last["detail"]
    if now_perms is None:
        raise RoleError("Нет такой роли.")
    sections = dict(now_perms["sections"], **{s: pair[0] for s, pair in d.get("sections", {}).items()})
    rights = (set(now_perms["rights"]) - set(d.get("rights_on", []))) | set(d.get("rights_off", []))
    return set_role(conn, key, sections, rights, now, author, how="вернули как было")
