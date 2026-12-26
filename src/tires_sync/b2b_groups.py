"""«B2B → Компании» (the owner 2026-12-25): a B2B client with two and more points of tyre service, each at its own address.

Three steps: the company (b2b_company: the owner of the points, its legal data) → its points (a point is a B2B client login as it always
was: b2b_client.company_id names its company; its money, its level, its limit, its bonuses and KPI, its addresses and orders stay by its
login, nothing of them moves) → the people (b2b_member: a login of its own with the role «client», bound to one point — «Пользователь
точки», a master or a manager — or to the whole company — «Владелец клиента»).

In the client's panel a person of a point works as that point (panel/common.current_user gives the point's login): sees and orders for
that point only. The owner of the client chooses the point he works as (session «b2b_point») and sees every point's money in «Мои точки».
Only the office adds and changes the points and the people. A client without a company works exactly as before. Every change goes to the
journal (audit, detail «company») — «кто и когда»; nothing here counts or moves money."""
from __future__ import annotations

import json
import re
from typing import Dict, List, Optional

from . import users

KINDS = {"point": "Пользователь точки", "owner": "Владелец клиента"}
KIND_HINTS = {"point": "видит и оформляет заказы только своей точки", "owner": "видит все точки, их долги и бонусы; выбирает, за какую точку работать"}
JOBS = ("Мастер", "Менеджер", "Директор", "Закупки")           # suggestions; any may be typed
TEXT_MAX = {"name": 80, "legal_name": 120, "inn": 12, "notes": 1000, "job": 40}
MAX_MEMBERS = 50
SESSION_KEY = "b2b_point"                                     # the point the owner of a client works as (panel/common.current_user)
ACTIONS = ("b2b_company_created", "b2b_company_saved", "b2b_company_removed", "b2b_point_joined", "b2b_point_left",
           "b2b_member_added", "b2b_member_saved", "b2b_member_off", "b2b_member_on", "b2b_member_password",
           "b2b_company_restored", "b2b_member_removed", "b2b_invite_applied")


class GroupError(ValueError):
    """The text is for the office; `field`: the field of the form it is about."""

    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    from .store import actor
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                 (now, actor(author), action, json.dumps(detail, ensure_ascii=False)))


def _tx(conn, work):
    try:
        out = work()
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return out


# ---- reading --------------------------------------------------------------------------------------------------------------------

def _company_row(r) -> dict:
    return dict(zip(("id", "name", "legal_name", "inn", "notes", "created_at", "created_by", "updated_at", "updated_by", "removed_at"), r))


_COMPANY_COLS = "id, name, legal_name, inn, notes, created_at, created_by, updated_at, updated_by, removed_at"


def company(conn, company_id) -> Optional[dict]:
    """The company (removed ones too: their journal stays); None — no such."""
    try:
        cid = int(company_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT %s FROM b2b_company WHERE id = ?" % _COMPANY_COLS, (cid,)).fetchone()
    return _company_row(row) if row else None


def companies(conn) -> List[dict]:
    """The companies not removed, by the name."""
    rows = conn.execute("SELECT %s FROM b2b_company WHERE removed_at = '' ORDER BY name COLLATE NOCASE, id" % _COMPANY_COLS)
    return [_company_row(r) for r in rows]


def company_of(conn, login: str) -> Optional[int]:
    """The company of a point (a B2B client login); None — the client is on its own."""
    row = conn.execute("SELECT company_id FROM b2b_client WHERE login = ?", (users.normalize(login),)).fetchone()
    return row[0] if row and row[0] else None


def companies_of(conn) -> Dict[str, int]:
    """{point login: company id} of every point in a company."""
    return dict(conn.execute("SELECT b.login, b.company_id FROM b2b_client b JOIN b2b_company c ON c.id = b.company_id "
                             "WHERE b.company_id IS NOT NULL AND c.removed_at = ''"))


def point_logins(conn, company_id) -> List[str]:
    """The points of a company (every status), by the name."""
    rows = conn.execute("SELECT b.login, COALESCE(r.display_name, '') FROM b2b_client b JOIN panel_user_role r ON r.login = b.login "
                        "WHERE b.company_id = ? AND r.role = 'client' AND COALESCE(r.deleted_at, '') = ''", (int(company_id),)).fetchall()
    return [r[0] for r in sorted(rows, key=lambda r: ((r[1] or r[0]).casefold(), r[0]))]


def member_logins(conn) -> frozenset:
    """Every login of a person of a company: not a client of its own (the lists of the clients leave them out)."""
    return frozenset(r[0] for r in conn.execute("SELECT login FROM b2b_member"))


def is_member(conn, login: str) -> bool:
    return conn.execute("SELECT 1 FROM b2b_member WHERE login = ?", (users.normalize(login),)).fetchone() is not None


def member(conn, login: str) -> Optional[dict]:
    login = users.normalize(login)
    row = conn.execute("SELECT m.login, m.company_id, m.point_login, m.job, m.created_at, m.created_by, COALESCE(r.display_name, ''), "
                       "COALESCE(r.active, 0) FROM b2b_member m LEFT JOIN panel_user_role r ON r.login = m.login WHERE m.login = ?",
                       (login,)).fetchone()
    if row is None:
        return None
    return {"login": row[0], "company_id": row[1], "point": row[2], "kind": "point" if row[2] else "owner", "job": row[3],
            "created_at": row[4], "created_by": row[5], "name": row[6], "active": bool(row[7])}


def members(conn, company_id) -> List[dict]:
    """The people of a company: the owners first, then by the point and the name."""
    from .users_admin import deleted_at
    rows = conn.execute("SELECT login FROM b2b_member WHERE company_id = ?", (int(company_id),)).fetchall()
    out = [member(conn, r[0]) for r in rows if not deleted_at(conn, r[0])]   # deleted («Удалить»): out of the list, back by «Восстановить»
    order = {p: i for i, p in enumerate(point_logins(conn, company_id))}        # the points in the order of their names
    return sorted((m for m in out if m), key=lambda m: (m["kind"] != "owner", order.get(m["point"], -1), not m["active"], (m["name"] or m["login"]).casefold()))


def _point_line(conn, login: str) -> dict:
    from . import b2b_clients
    card = b2b_clients.info(conn, login)
    default = next(iter(conn.execute("SELECT city, street, house FROM b2b_address WHERE login = ? AND removed_at = '' "
                                     "ORDER BY is_default DESC, id LIMIT 1", (login,)).fetchall()), None)
    count = conn.execute("SELECT COUNT(*) FROM b2b_address WHERE login = ? AND removed_at = ''", (login,)).fetchone()[0]
    return {"login": login, "name": card["name"] or login, "status": card["status"], "phone": card["phone"],
            "address": ", ".join(x for x in default if x) if default else "", "addresses": count}


def points(conn, company_id) -> List[dict]:
    return [_point_line(conn, login) for login in point_logins(conn, company_id)]


# ---- the client's panel: whom a person works as ---------------------------------------------------------------------------------

def resolve(conn, login: str, chosen: str = "") -> Optional[dict]:
    """The point a person of a company works as now: {"point", "kind", "company_id", "company", "points": [{"login", "name"}] (the
    owner's choice; a person of a point — its one point)}. None: `login` is no person of a company. {"blocked": True}: the person may not
    sign in now (the company removed, the point left the company, is switched off, or the owner has no point switched on)."""
    m = member(conn, login)
    if m is None:
        return None
    comp = company(conn, m["company_id"])
    if comp is None or comp["removed_at"]:
        return {"blocked": True}
    live = [p for p in point_logins(conn, comp["id"]) if users.is_active(conn, p)]
    if m["kind"] == "point":
        if m["point"] not in live:
            return {"blocked": True}
        shown = [m["point"]]
        point = m["point"]
    else:
        if not live:
            return {"blocked": True}
        shown = live
        point = chosen if chosen in live else live[0]
    names = {p: users.get_role(conn, p)["display_name"] or p for p in shown}
    return {"point": point, "kind": m["kind"], "company_id": comp["id"], "company": comp["name"], "member": m["login"],
            "member_name": m["name"] or m["login"], "points": [{"login": p, "name": names[p]} for p in shown]}


# ---- the company ----------------------------------------------------------------------------------------------------------------

def _clean_company(form) -> dict:
    name = _text(form.get("name"), TEXT_MAX["name"])
    if not name:
        raise GroupError("Название компании: впишите его.", "name")
    inn = re.sub(r"\s+", "", str(form.get("inn", "") or ""))
    if inn and not re.fullmatch(r"\d{10}|\d{12}", inn):
        raise GroupError("ИНН: 10 или 12 цифр.", "inn")
    notes = str(form.get("notes", "") or "").strip().replace("\r\n", "\n")[:TEXT_MAX["notes"]]
    return {"name": name, "legal_name": _text(form.get("legal_name"), TEXT_MAX["legal_name"]), "inn": inn, "notes": notes}


def create_company(conn, form, now: str, author: str) -> int:
    data = _clean_company(form)

    def work():
        cid = conn.execute("INSERT INTO b2b_company (name, legal_name, inn, notes, created_at, created_by, updated_at, updated_by) "
                           "VALUES (?,?,?,?,?,?,?,?)", (data["name"], data["legal_name"], data["inn"], data["notes"], now, author, now, author)).lastrowid
        _audit(conn, now, author, "b2b_company_created", {"company": cid, "name": data["name"]})
        return cid
    return _tx(conn, work)


def _need_company(conn, company_id) -> dict:
    comp = company(conn, company_id)
    if comp is None or comp["removed_at"]:
        raise GroupError("Такой компании нет: она удалена или не заведена.")
    return comp


def save_company(conn, company_id, form, now: str, author: str) -> bool:
    """«было → стало» in the journal; False — nothing changed."""
    comp = _need_company(conn, company_id)
    data = _clean_company(form)
    names = {"name": "Название", "legal_name": "Юр. название", "inn": "ИНН", "notes": "Заметки"}
    changes = {names[k]: (["…", "…"] if k == "notes" else [comp[k], data[k]]) for k in data if comp[k] != data[k]}
    if not changes:
        return False

    def work():
        conn.execute("UPDATE b2b_company SET name = ?, legal_name = ?, inn = ?, notes = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                     (data["name"], data["legal_name"], data["inn"], data["notes"], now, author, comp["id"]))
        _audit(conn, now, author, "b2b_company_saved", {"company": comp["id"], "name": data["name"], "changes": changes})
    _tx(conn, work)
    return True


def remove_company(conn, company_id, now: str, author: str) -> None:
    """Only an empty company (no point, no person): its row and journal stay (removed_at)."""
    comp = _need_company(conn, company_id)
    if point_logins(conn, comp["id"]) or any(m["active"] for m in members(conn, comp["id"])):
        raise GroupError("Удалить можно только компанию без точек и без включённых пользователей: сначала уберите точки и отключите пользователей.")

    def work():
        conn.execute("UPDATE b2b_company SET removed_at = ?, updated_at = ?, updated_by = ? WHERE id = ?", (now, now, author, comp["id"]))
        _audit(conn, now, author, "b2b_company_removed", {"company": comp["id"], "name": comp["name"]})
    _tx(conn, work)


def removed_companies(conn) -> List[dict]:
    """The companies removed, the last first: «Вернуть» brings one back (its journal and rows were never erased)."""
    rows = conn.execute("SELECT %s FROM b2b_company WHERE removed_at != '' ORDER BY removed_at DESC, id DESC LIMIT 50" % _COMPANY_COLS)
    return [_company_row(r) for r in rows]


def restore_company(conn, company_id, now: str, author: str) -> None:
    """«Вернуть» a removed company (empty, as it was removed)."""
    row = conn.execute("SELECT name FROM b2b_company WHERE id = ? AND removed_at != ''", (_int(company_id),)).fetchone()
    if row is None:
        raise GroupError("Такой удалённой компании нет.")

    def work():
        conn.execute("UPDATE b2b_company SET removed_at = '', updated_at = ?, updated_by = ? WHERE id = ?", (now, author, _int(company_id)))
        _audit(conn, now, author, "b2b_company_restored", {"company": _int(company_id), "name": row[0]})
    _tx(conn, work)


def _int(value) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


# ---- the points -----------------------------------------------------------------------------------------------------------------

def _need_point(conn, login: str) -> str:
    from . import b2b_clients
    login = users.normalize(login)
    if not b2b_clients.is_client(conn, login) or is_member(conn, login):
        raise GroupError("Такого клиента нет.", "point")
    return login


def join(conn, login: str, company_id, now: str, author: str) -> bool:
    """A client (an old one or a new one) becomes a point of the company; its money, level, limit and orders stay its own. A point of
    another company moves over only when no person of that company is bound to it. False: already there."""
    login = _need_point(conn, login)
    comp = _need_company(conn, company_id)
    was = company_of(conn, login)
    if was == comp["id"]:
        return False
    if was and _bound(conn, login):
        raise GroupError("У точки есть пользователи другой компании: сначала перенесите их на другую точку или удалите.", "point")
    old = company(conn, was) if was else None

    def work():
        conn.execute("INSERT INTO b2b_client (login, company_id, updated_at, updated_by) VALUES (?, ?, ?, ?) ON CONFLICT (login) DO UPDATE "
                     "SET company_id = excluded.company_id, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                     (login, comp["id"], now, author))
        if old:
            _audit(conn, now, author, "b2b_point_left", {"company": old["id"], "name": old["name"], "login": login, "to": comp["name"]})
        _audit(conn, now, author, "b2b_point_joined", {"company": comp["id"], "name": comp["name"], "login": login,
                                                       "from": old["name"] if old else ""})
    _tx(conn, work)
    return True


def _bound(conn, point: str) -> bool:
    """A person (not deleted) is bound to the point: it cannot leave nor move to another company."""
    from .users_admin import deleted_at
    return any(not deleted_at(conn, r[0]) for r in conn.execute("SELECT login FROM b2b_member WHERE point_login = ?", (point,)))


def leave(conn, login: str, now: str, author: str) -> bool:
    """The point is on its own again (works as before the company). Refused while a person of the company is bound to it."""
    login = _need_point(conn, login)
    was = company_of(conn, login)
    if not was:
        return False
    if _bound(conn, login):
        raise GroupError("У точки есть пользователи: сначала перенесите их на другую точку или удалите.", "point")
    old = company(conn, was)

    def work():
        conn.execute("UPDATE b2b_client SET company_id = NULL, updated_at = ?, updated_by = ? WHERE login = ?", (now, author, login))
        _audit(conn, now, author, "b2b_point_left", {"company": was, "name": old["name"] if old else "", "login": login, "to": ""})
    _tx(conn, work)
    return True


# ---- the people -----------------------------------------------------------------------------------------------------------------

def _clean_member(conn, comp: dict, form) -> dict:
    name = _text(form.get("name"), users.NAME_MAX)
    if not name:
        raise GroupError("Имя: впишите его.", "name")
    kind = str(form.get("kind", "") or "")
    if kind not in KINDS:
        raise GroupError("Кто это: выберите «Пользователь точки» или «Владелец клиента».", "kind")
    point = ""
    if kind == "point":
        point = users.normalize(str(form.get("point", "") or ""))
        if point not in point_logins(conn, comp["id"]):
            raise GroupError("Точка: выберите точку этой компании.", "point")
    return {"name": name, "kind": kind, "point": point, "job": _text(form.get("job"), TEXT_MAX["job"])}


def add_member(conn, company_id, form, now: str, author: str) -> dict:
    """A person with a login of its own; the password typed or made here (then shown once, never kept). Returns {"login", "password"}."""
    from . import b2b_clients
    comp = _need_company(conn, company_id)
    data = _clean_member(conn, comp, form)
    if len(members(conn, comp["id"])) >= MAX_MEMBERS:
        raise GroupError("Пользователей у компании не больше %d." % MAX_MEMBERS)
    login = users.normalize(form.get("login", ""))
    if not login:
        raise GroupError("Логин: впишите его.", "login")
    typed = str(form.get("password", "") or "")
    password = typed or b2b_clients.generate_password()
    try:
        users.add_user(conn, login, password, now, role="client", display_name=data["name"], author=author, commit=False)
    except users.UserError as err:
        conn.rollback()
        text = str(err)
        raise GroupError(text, "password" if text.startswith("Пароль") else "login") from None

    def work():
        conn.execute("INSERT INTO b2b_member (login, company_id, point_login, job, created_at, created_by) VALUES (?,?,?,?,?,?)",
                     (login, comp["id"], data["point"], data["job"], now, author))
        _audit(conn, now, author, "b2b_member_added", {"company": comp["id"], "name": comp["name"], "member": login, "member_name": data["name"],
                                                       "kind": KINDS[data["kind"]], "login": data["point"], "job": data["job"]})
    _tx(conn, work)
    return {"login": login, "password": "" if typed else password}


def _need_member(conn, company_id, login: str) -> dict:
    m = member(conn, login)
    if m is None or str(m["company_id"]) != str(company_id):
        raise GroupError("Такого пользователя у компании нет.")
    return m


def save_member(conn, company_id, login: str, form, now: str, author: str) -> bool:
    """The name, who (a point / the owner), the point, the job: «было → стало»; a change of who or of the point ends the person's open
    sessions (next time the panel opens the new point)."""
    comp = _need_company(conn, company_id)
    m = _need_member(conn, comp["id"], login)
    data = _clean_member(conn, comp, form)
    names = dict((p["login"], p["name"]) for p in points(conn, comp["id"]))
    changes = {}
    if m["name"] != data["name"]:
        changes["Имя"] = [m["name"], data["name"]]
    if m["kind"] != data["kind"]:
        changes["Кто"] = [KINDS[m["kind"]], KINDS[data["kind"]]]
    if m["point"] != data["point"]:
        changes["Точка"] = [names.get(m["point"], m["point"]) or "все", names.get(data["point"], data["point"]) or "все"]
    if m["job"] != data["job"]:
        changes["Должность"] = [m["job"], data["job"]]
    if not changes:
        return False

    def work():
        conn.execute("UPDATE panel_user_role SET display_name = ?, updated = ?, updated_by = ? WHERE login = ?", (data["name"], now, author, m["login"]))
        conn.execute("UPDATE b2b_member SET point_login = ?, job = ? WHERE login = ?", (data["point"], data["job"], m["login"]))
        _audit(conn, now, author, "b2b_member_saved", {"company": comp["id"], "name": comp["name"], "member": m["login"], "changes": changes,
                                                       "login": data["point"] or m["point"]})
    _tx(conn, work)
    if "Кто" in changes or "Точка" in changes:
        from . import store
        store.bump_session_epoch(conn, m["login"])
        conn.commit()
    return True


def set_member_active(conn, company_id, login: str, on: bool, now: str, author: str) -> bool:
    """«Отключить» (the login does not sign in; its sessions end) / «Вернуть». False — already so."""
    comp = _need_company(conn, company_id)
    m = _need_member(conn, comp["id"], login)
    if m["active"] == bool(on):
        return False
    users.set_active(conn, m["login"], bool(on), now, author)

    def work():
        _audit(conn, now, author, "b2b_member_on" if on else "b2b_member_off", {"company": comp["id"], "name": comp["name"], "member": m["login"],
                                                                               "member_name": m["name"], "login": m["point"]})
    _tx(conn, work)
    return True


def remove_member(conn, company_id, login: str, now: str, author: str) -> None:
    """«Удалить» a person: «Пользователи → Удалить» (the login is out of the list and signed out; 30 days «Восстановить» in «Удалённые»
    brings the person back to the same point). Nothing of the point (its orders, money) is touched."""
    from . import users_admin
    comp = _need_company(conn, company_id)
    m = _need_member(conn, comp["id"], login)
    try:
        users_admin.delete(conn, m["login"], "", now, author)
    except users_admin.AdminError as err:
        raise GroupError(str(err)) from None

    def work():
        _audit(conn, now, author, "b2b_member_removed", {"company": comp["id"], "name": comp["name"], "member": m["login"],
                                                         "member_name": m["name"], "login": m["point"]})
    _tx(conn, work)


def new_password(conn, company_id, login: str, now: str, author: str) -> str:
    """A new password made here (shown once, never kept): the person's open sessions end."""
    from . import b2b_clients
    comp = _need_company(conn, company_id)
    m = _need_member(conn, comp["id"], login)
    password = b2b_clients.generate_password()
    users.set_password(conn, m["login"], password, now)

    def work():
        _audit(conn, now, author, "b2b_member_password", {"company": comp["id"], "name": comp["name"], "member": m["login"], "member_name": m["name"]})
    _tx(conn, work)
    return password


# ---- the money of the points (read only) ----------------------------------------------------------------------------------------

def money(conn, logins: List[str], month: str) -> dict:
    """Each point's money as its own card counts it — the debt, the limit and what is left of it, the balance, the bonus balance, the
    level of «Продаёт» this month (only for a point of that program) — and the sums of the company. Nothing is written."""
    from . import b2b_kpi, b2b_money, b2b_program
    figures = b2b_money.figures(conn, list(logins), month)
    program_on = b2b_program.enabled(conn)
    rows = {}
    for login in logins:
        f = figures[login]
        level = None
        if program_on and b2b_program.sells(conn, login):
            t = b2b_program.tier_of(conn, login, month)
            level = {"name": t["name"], "pct": t["pct"]}
        rows[login] = {"debt": f["debt"], "limit": f["limit"], "left": f["left"], "balance": f["balance"], "used": f["used"],
                       "bonus": b2b_kpi.bonus_balance(conn, login), "level": level,
                       "orders": conn.execute("SELECT COUNT(*) FROM shop_order WHERE login = ? AND substr(created_at, 1, 7) = ?", (login, month)).fetchone()[0]}
    total = {k: round(sum(r[k] for r in rows.values()), 2) for k in ("debt", "limit", "left", "balance", "used", "bonus")}
    total["orders"] = sum(r["orders"] for r in rows.values())
    return {"rows": rows, "total": total}


# ---- the journal ----------------------------------------------------------------------------------------------------------------

def journal(conn, company_id, limit: int = 200) -> List[dict]:
    rows = conn.execute("SELECT at, author, action, detail FROM audit WHERE action IN (%s) AND json_extract(detail, '$.company') = ? "
                        "ORDER BY id DESC LIMIT ?" % ",".join("?" * len(ACTIONS)), list(ACTIONS) + [int(company_id), limit])
    out = []
    for at, who, action, detail in rows:
        try:
            d = json.loads(detail)
        except (TypeError, ValueError):
            d = {}
        out.append({"at": at, "author": who, "action": action, "detail": d if isinstance(d, dict) else {}})
    return out


# ---- the list of «B2B → Клиенты» ----------------------------------------------------------------------------------------------

def grouped(clients: List[dict], conn) -> List[dict]:
    """The rows of the list as the office reads them: a company (its points under it, in the order of `clients`) where one of its points
    is in `clients`, a client on its own as it was. [{"company": dict or None, "points": [client cards]}] in the order of `clients`."""
    of = companies_of(conn)
    out, seen = [], {}
    for c in clients:
        cid = of.get(c["login"])
        if cid is None:
            out.append({"company": None, "points": [c]})
            continue
        if cid not in seen:
            seen[cid] = {"company": company(conn, cid), "points": []}
            out.append(seen[cid])
        seen[cid]["points"].append(c)
    return out


def search_hit(conn, needle: str) -> set:
    """The point logins of the companies whose name, legal name, INN or person (name, login) matches the search of the list."""
    needle = " ".join(str(needle or "").split()).casefold()
    if not needle:
        return set()
    hits = set()
    for comp in companies(conn):
        people = members(conn, comp["id"])
        hay = " ".join([comp["name"], comp["legal_name"], comp["inn"]] + [m["name"] + " " + m["login"] for m in people]).casefold()
        if needle in hay:
            hits.update(point_logins(conn, comp["id"]))
    return hits


# ---- the invitation of a client («Пользователи → Приглашения», the owner 2026-12-26) --------------------------------------------
# The office sets everything at once: the ways of work (b2b_methods: «Покупает у нас», «Пункт B2B-партнёра», «Передаёт клиентов»), the
# company and who the person is in it — a new point of the company, a person of one of its points, or the owner of the client. It is
# kept with the link (panel_invite.b2b_setup, JSON) and put in place when the person accepts it (apply_invite); nothing to do after.

AS_POINT, AS_OWNER, AS_MEMBER = "point", "owner", "m:"


def invite_choices(conn) -> List[dict]:
    """The companies with their points, for the form of an invitation."""
    return [dict(c, points=[{"login": p["login"], "name": p["name"]} for p in points(conn, c["id"])]) for c in companies(conn)]


def invite_setup(conn, form, now: str, author: str) -> str:
    """The setup of a client's invitation from the form (checked); "" — nothing chosen. «+ Новая компания» makes the company now (the
    office sees it in «B2B → Компании» at once and may pick it for the next invitation)."""
    from . import b2b_methods
    known = [k for k, _n, _h in b2b_methods.METHODS]
    getlist = getattr(form, "getlist", None)
    ticked = getlist("inv_methods") if getlist else list(form.get("inv_methods") or [])
    ways = [k for k in known if k in ticked]
    choice = str(form.get("inv_company", "") or "").strip()
    role = str(form.get("inv_as", AS_POINT) or AS_POINT).strip()
    if not choice and not ways and role == AS_POINT:
        return ""
    company_id = None
    if choice == "new":
        same = next((c for c in companies(conn) if c["name"].casefold() == _text(form.get("inv_company_name"), TEXT_MAX["name"]).casefold()), None)
        if same and same["created_by"] == author and not point_logins(conn, same["id"]):
            choice = str(same["id"])                   # sent again after a refusal: the empty company this person just made, not a second one
        elif same:                                     # another firm of the same name: never put a new point into it silently
            raise GroupError("Компания «%s» уже есть: выберите её в списке «Компания» или назовите новую иначе." % same["name"], "inv_company_name")
    if choice == "new":
        if role != AS_POINT:
            raise GroupError("У новой компании ещё нет точек: приглашённый станет её первой точкой. Владельца и пользователей добавьте потом.", "inv_as")
        try:
            company_id = create_company(conn, {"name": form.get("inv_company_name", "")}, now, author)
        except GroupError as err:
            raise GroupError("Новая компания: " + str(err), "inv_company_name") from None
    elif choice:
        company_id = _need_company(conn, choice)["id"]
    if role == AS_OWNER or role.startswith(AS_MEMBER):
        if company_id is None:
            raise GroupError("Владелец и пользователь точки бывают только у компании: выберите компанию.", "inv_company")
        if ways:
            raise GroupError("Направления работы ставятся точке: у пользователя точки и владельца они те же, что у точек. Снимите галочки или "
                             "выберите «Новая точка компании».", "inv_methods")
        if role.startswith(AS_MEMBER) and users.normalize(role[len(AS_MEMBER):]) not in point_logins(conn, company_id):
            raise GroupError("Точка: выберите точку этой компании.", "inv_as")
    elif role != AS_POINT:
        raise GroupError("Кем будет: выберите из списка.", "inv_as")
    member_point = users.normalize(role[len(AS_MEMBER):]) if role.startswith(AS_MEMBER) else ""
    return json.dumps({"methods": ways, "company": company_id, "as": AS_MEMBER if member_point else role, "point": member_point},
                      ensure_ascii=False)


def _setup(text: str) -> dict:
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def invite_words(conn, text: str) -> str:
    """The setup of an invitation in words, for the list of the links."""
    from . import b2b_methods
    data = _setup(text)
    if not data:
        return ""
    names = dict((k, n) for k, n, _h in b2b_methods.METHODS)
    parts = []
    comp = company(conn, data.get("company")) if data.get("company") else None
    if comp:
        who = {"point": "новая точка", "owner": "владелец"}.get(data.get("as"), "")
        if data.get("as") == AS_MEMBER:
            who = "пользователь точки %s" % _point_line(conn, data.get("point", ""))["name"] if data.get("point") else "пользователь точки"
        parts.append("Компания «%s»: %s" % (comp["name"], who))
    if data.get("methods"):
        parts.append(", ".join(names.get(k, k) for k in data["methods"]))
    return " · ".join(parts)


def apply_invite(conn, login: str, text: str, now: str) -> List[str]:
    """Puts the setup in place for the person who accepted the link (by the person, as the office set it). Returns what was not done
    (a company removed or a point moved since): the login is made anyway, the office finishes by hand."""
    from . import b2b_methods
    data = _setup(text)
    if not data:
        return []
    login = users.normalize(login)
    problems = []
    company_id = data.get("company")
    comp = company(conn, company_id) if company_id else None
    if company_id and (comp is None or comp["removed_at"]):
        problems.append("компания удалена после приглашения: привяжите клиента в «B2B → Компании»")
        comp = None
        if data.get("as") in (AS_OWNER, AS_MEMBER):
            return problems
    if data.get("as") in (AS_OWNER, AS_MEMBER):
        if len(members(conn, comp["id"])) >= MAX_MEMBERS:
            return ["у компании уже %d пользователей: добавьте человека в «B2B → Компании», когда освободится место" % MAX_MEMBERS]
        point = users.normalize(data.get("point", "")) if data.get("as") == AS_MEMBER else ""
        if point and point not in point_logins(conn, comp["id"]):
            return ["точка ушла из компании после приглашения: выберите точку пользователю в «B2B → Компании»"]

        def work():
            conn.execute("INSERT INTO b2b_member (login, company_id, point_login, job, created_at, created_by) VALUES (?,?,?,?,?,?)",
                         (login, comp["id"], point, "", now, login))
            _audit(conn, now, login, "b2b_member_added", {"company": comp["id"], "name": comp["name"], "member": login, "member_name": "",
                                                          "kind": KINDS["point" if point else "owner"], "login": point, "job": "", "invite": True})
        _tx(conn, work)
        return problems
    if comp:
        try:
            join(conn, login, comp["id"], now, login)
        except GroupError as err:
            problems.append(str(err))
    if data.get("methods"):
        try:
            b2b_methods.save(conn, login, {k: "1" if k in data["methods"] else "" for k, _n, _h in b2b_methods.METHODS}, now[:10], now, login)
        except b2b_methods.MethodError as err:
            problems.append(str(err))
    _tx(conn, lambda: _audit(conn, now, login, "b2b_invite_applied", {"login": login, "company": comp["id"] if comp else None,
                                                                      "name": comp["name"] if comp else "", "words": invite_words(conn, text)}))
    return problems
