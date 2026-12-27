"""«Настройки → Пользователи» (the owner 2026-12-17, the mockup 2): the journal of sign-ins and the sessions, «Удалить» with the open work
handed to another person, «Восстановить» for 30 days.

- A sign-in (ok or a wrong password) is a row of panel_login_log: the time, the login as typed, the address and the browser as the request
  gave them. No outside service: the city of an address is not shown (the owner: only if it needs no outside service).
- A session: a random mark `sid` in the person's cookie and a row of panel_session; «Завершить» ends that one session (common.session_valid
  reads it), «Завершить все» ends every session of the person (the counter of users, as a new password does). A session made before this
  change has no mark: it lives until the person signs in again or «Завершить все».
- A session without an action of the person for the days of «Сколько держать вход открытым» (login_policy) is over too: `acted` is the last
  action, `seen` the last request at all (the polls of an open tab too: «в сети»).
- Old rows go with a new sign-in (_prune): the journal of sign-ins over LOG_DAYS, a session whose cookie cannot be read any more
  (SESSION_KEEP_DAYS). The last good sign-in and the last open session of each login stay; the journal of actions is never touched.
- «Удалить»: out of the list, the sign-in closed at once (active = 0 too: every place that skips a switched-off user skips a deleted one);
  the person's open orders, tasks and chats go to the person named (required when there are any); the history, the journal and the money
  keep the login (nothing is erased: a name in old orders stays). 30 days «Восстановить» brings the person back switched off. Never oneself,
  never the last administrator."""
from __future__ import annotations

import ipaddress
import re
import secrets
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from . import login_policy, store, users

RESTORE_DAYS = 30
ONLINE_MINUTES = 5            # a session seen this recently is «в сети»
TOUCH_MINUTES = 5             # how often a session writes its «last seen» (not on every page)
IDLE_DAYS = 14                # «Не входил 14+ дней»
FAILED_ALERT = 3              # wrong passwords of one existing login in FAILED_WINDOW: a row of the administrators' bell
FAILED_WINDOW = timedelta(minutes=30)
LOG_DAYS = 180                # the journal of sign-ins («Входы») is kept this long; the last good sign-in of each login for good
# A row of a session is taken out only when no cookie can carry its mark any more. The cookie is signed with the time of the last request
# it was given at (not later than `seen` + TOUCH_MINUTES, never after `ended`) and the panel reads it for the days of the setting +
# GRACE_DAYS at most (panel/__init__.py), so: the longest term the setting allows + GRACE_DAYS + a day to spare. A row that goes sooner
# would sign a living person out: a mark whose row is gone opens nothing (common.session_valid), so an ended session never comes back
# either, whatever kept its cookie fresh (a page open to everybody signs the cookie anew without looking at the session)
SESSION_KEEP_DAYS = login_policy.FIELDS["days"][2] + login_policy.GRACE_DAYS + 1
STAFF_EXCLUDED = ("point", "client")


class AdminError(ValueError):
    """A refusal; the text is for the person."""


# ---- the address and the browser --------------------------------------------------------------------------------------------------

def mask_ip(ip: str) -> str:
    """A part of the address hidden: «85.140.*.*», IPv6 «2a02:6b8:*»."""
    try:
        address = ipaddress.ip_address(str(ip or "").strip())
    except ValueError:
        return ""
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.version == 4:
        parts = str(address).split(".")
        return "%s.%s.*.*" % (parts[0], parts[1])
    return ":".join(address.exploded.split(":")[:2]).replace(":0000", ":0") + ":*"


_OS = (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"), ("Mac OS X", "macOS"), ("Macintosh", "macOS"),
       ("CrOS", "ChromeOS"), ("Linux", "Linux"))
_BROWSER = (("YaBrowser", "Яндекс Браузер"), ("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("CriOS", "Chrome"),
            ("Chrome/", "Chrome"), ("Safari/", "Safari"))


def device(agent: str) -> str:
    """«Windows · Chrome» from the browser's own line; "" when nothing is known."""
    agent = str(agent or "")
    system = next((name for mark, name in _OS if mark in agent), "")
    browser = next((name for mark, name in _BROWSER if mark in agent), "")
    return " · ".join(x for x in (system, browser) if x)


def _clip(text, size: int) -> str:
    return re.sub(r"[\x00-\x1f]", " ", str(text or ""))[:size]


# ---- sign-ins and sessions ---------------------------------------------------------------------------------------------------------

def new_sid() -> str:
    return secrets.token_urlsafe(18)


def _prune(conn, now: str) -> None:
    """Old technical rows go with a new sign-in (as store.add_login_failure does with its own). Does not commit.
    - Sign-ins over LOG_DAYS; the last good one of each login stays: «Последний вход» is read from it (last_seen).
    - Sessions nothing happened to for SESSION_KEEP_DAYS (started, seen, the last action and the end, all of them that old): ended or
      not, the cookie of such a one is not read any more. The last open session of each login stays (last_seen)."""
    conn.execute("DELETE FROM panel_login_log WHERE at < ? AND id NOT IN (SELECT MAX(id) FROM panel_login_log WHERE ok = 1 GROUP BY login)",
                 (_since(now, days=LOG_DAYS),))
    border = _since(now, days=SESSION_KEEP_DAYS)
    conn.execute("DELETE FROM panel_session WHERE started < ? AND seen < ? AND acted < ? AND ended < ? AND NOT (ended = '' AND seen = "
                 "(SELECT MAX(n.seen) FROM panel_session n WHERE n.login = panel_session.login AND n.ended = ''))", (border,) * 4)


def signed_in(conn, login: str, ip: str, agent: str, now: str) -> str:
    """A good sign-in: its row and a new session; returns the session's mark. Commits."""
    sid = new_sid()
    conn.execute("INSERT INTO panel_login_log (at, login, ok, ip, agent, sid) VALUES (?,?,1,?,?,?)", (now, _clip(login, 60), _clip(ip, 64), _clip(agent, 300), sid))
    conn.execute("INSERT INTO panel_session (sid, login, started, seen, acted, ip, agent) VALUES (?,?,?,?,?,?,?)",
                 (sid, _clip(login, 60), now, now, now, _clip(ip, 64), _clip(agent, 300)))
    _prune(conn, now)
    conn.commit()
    return sid


def failed(conn, typed: str, ip: str, agent: str, now: str, main_login: str = "") -> int:
    """A wrong password: its row (the login as typed, never the password). Returns how many wrong passwords this existing login had in
    FAILED_WINDOW (0 for a login nobody has). `main_login`: the shared login of the owner, no row of panel_user. Commits."""
    login = _clip(str(typed or "").strip().lower(), 60)
    conn.execute("INSERT INTO panel_login_log (at, login, ok, ip, agent) VALUES (?,?,0,?,?)", (now, login, _clip(ip, 64), _clip(agent, 300)))
    conn.commit()
    if not login or not (login == users.normalize(main_login) or users.exists(conn, login)):
        return 0
    since = (datetime.fromisoformat(now[:19]) - FAILED_WINDOW).isoformat(timespec="seconds")
    return conn.execute("SELECT COUNT(*) FROM panel_login_log WHERE login = ? AND ok = 0 AND at >= ?", (login, since)).fetchone()[0]


def session_ended(conn, sid: str) -> bool:
    if not sid:
        return False
    row = conn.execute("SELECT ended FROM panel_session WHERE sid = ?", (sid,)).fetchone()
    return row is not None and bool(row[0])


IDLE = "idle"                 # ended_by of a session that ended by itself: no action for the days of login_policy
_ACTED = "CASE WHEN acted = '' THEN seen ELSE acted END"        # a session of before 2026-12-26: its last request


def session_row(conn, sid: str) -> Optional[dict]:
    """{ended, ended_by, acted} of a session, None when there is no such row."""
    row = conn.execute("SELECT ended, ended_by, %s FROM panel_session WHERE sid = ?" % _ACTED, (sid,)).fetchone() if sid else None
    return {"ended": bool(row[0]), "ended_by": row[1], "acted": row[2]} if row else None


def touch(conn, sid: str, now: str, acted: bool = True) -> None:
    """«Последний раз в панели» of the session; `acted`: by an action of the person, not by a poll of an open tab. Commits."""
    if sid:
        conn.execute("UPDATE panel_session SET seen = ?, acted = %s WHERE sid = ? AND ended = ''" % ("?" if acted else _ACTED),
                     (now, now, sid) if acted else (now, sid))
        conn.commit()


def end_idle(conn, sid: str, now: str) -> None:
    """The session is over by itself. Commits."""
    conn.execute("UPDATE panel_session SET ended = ?, ended_by = ? WHERE sid = ? AND ended = ''", (now, IDLE, sid))
    conn.commit()


def end_session(conn, sid: str, now: str, author: str, audit: bool = True) -> str:
    """«Завершить» one session; returns its login. Commits."""
    row = conn.execute("SELECT login, ended FROM panel_session WHERE sid = ?", (sid,)).fetchone()
    if row is None:
        raise AdminError("Такой сессии нет.")
    if not row[1]:
        conn.execute("UPDATE panel_session SET ended = ?, ended_by = ? WHERE sid = ?", (now, author, sid))
        if audit:                                         # one's own «Выйти» is not an action of the journal
            store.write_audit(conn, now, author, "session_ended", {"login": row[0]})
    conn.commit()
    return row[0]


def end_all(conn, login: str, now: str, author: str, main_login: str) -> None:
    """«Завершить все сессии» of a person: the counter of the person (every session made before the marks too). Commits."""
    login = users.normalize(login)
    conn.execute("UPDATE panel_session SET ended = ?, ended_by = ? WHERE login = ? AND ended = ''", (now, author, login))
    store.bump_session_epoch(conn, None if login == main_login else login)
    store.write_audit(conn, now, author, "sessions_ended", {"login": login})


def _since(now: str, **delta) -> str:
    return (datetime.fromisoformat(now[:19]) - timedelta(**delta)).isoformat(timespec="seconds")


def sessions(conn, login: str, now: str, limit: int = 20) -> List[dict]:
    """The person's open sessions, newest first: {sid, started, seen, device, ip, online}; one idle for too long is over already."""
    online = _since(now, minutes=ONLINE_MINUTES)
    alive = _since(now, days=login_policy.get(conn)["days"])
    rows = conn.execute("SELECT sid, started, seen, ip, agent FROM panel_session WHERE login = ? AND ended = '' AND %s >= ? "
                        "ORDER BY seen DESC LIMIT ?" % _ACTED, (users.normalize(login), alive, limit)).fetchall()
    return [{"sid": r[0], "started": r[1], "seen": r[2], "ip": mask_ip(r[3]), "device": device(r[4]), "online": r[2] >= online} for r in rows]


def logins(conn, login: Optional[str] = None, limit: int = 50, only_failed: bool = False) -> List[dict]:
    """The sign-ins, newest first (of one login, or of all): {at, login, ok, ip, device}."""
    where, args = [], []
    if login is not None:
        where.append("login = ?")
        args.append(users.normalize(login))
    if only_failed:
        where.append("ok = 0")
    rows = conn.execute("SELECT at, login, ok, ip, agent FROM panel_login_log %s ORDER BY id DESC LIMIT ?" % ("WHERE " + " AND ".join(where) if where else ""),
                        args + [limit]).fetchall()
    return [{"at": r[0], "login": r[1], "ok": bool(r[2]), "ip": mask_ip(r[3]), "device": device(r[4])} for r in rows]


def last_seen(conn, now: str) -> Dict[str, dict]:
    """{login: {at (the last good sign-in or the last page of a session, the later), device, ip, online}}."""
    out: Dict[str, dict] = {}
    for login, at, ip, agent in conn.execute("SELECT l.login, l.at, l.ip, l.agent FROM panel_login_log l JOIN (SELECT login, MAX(id) AS id "
                                             "FROM panel_login_log WHERE ok = 1 GROUP BY login) m ON m.id = l.id"):
        out[login] = {"at": at, "ip": mask_ip(ip), "device": device(agent), "online": False}
    online = _since(now, minutes=ONLINE_MINUTES)
    for login, seen, ip, agent in conn.execute("SELECT s.login, s.seen, s.ip, s.agent FROM panel_session s JOIN (SELECT login, MAX(seen) AS seen "
                                               "FROM panel_session WHERE ended = '' GROUP BY login) m ON m.login = s.login AND m.seen = s.seen "
                                               "WHERE s.ended = ''"):
        row = out.setdefault(login, {"at": seen, "ip": mask_ip(ip), "device": device(agent), "online": False})
        if seen > row["at"]:
            row.update(at=seen, ip=mask_ip(ip), device=device(agent))
        row["online"] = row["online"] or seen >= online
    return out


def tell_failed(conn, login: str, count: int, now: str, main_login: str = "") -> None:
    """3 wrong passwords of one login (the owner 2026-12-17): a row of the administrators' bell, once per login and window."""
    if count < FAILED_ALERT:
        return
    from . import critical, order_notify
    people = set(order_notify.owner_logins(conn)) | {order_notify.get_owner_login(conn)}
    window = now[:13]                                     # once an hour per login at most
    if login == users.normalize(main_login):              # no card and no «Сбросить вход»: its password is in panel.env
        text = ("Неверный пароль %d раза подряд для основного входа «%s». Если это не вы — посмотрите «Настройки → Пользователи → "
                "Безопасность и входы»; пароль основного входа меняется на сервере." % (count, login))
    else:
        text = ("Неверный пароль %d раза подряд для входа «%s». Если это не он — «Настройки → Пользователи → %s → Входы»: завершите "
                "сессии и сбросьте вход." % (count, login, login))
    critical.note_once(conn, "login_failed_alert:" + login, window, people, text, now)


# ---- the list ---------------------------------------------------------------------------------------------------------------------

def deleted_at(conn, login: str) -> str:
    row = conn.execute("SELECT deleted_at FROM panel_user_role WHERE login = ?", (users.normalize(login),)).fetchone()
    return row[0] if row and row[0] else ""


def deleted_logins(conn) -> frozenset:
    """The logins deleted from the list («Удалить»; «Восстановить» 30 days): not shown in the lists of now (B2B clients, «Программы», KPI);
    their money of the past stays in the reports of the past (the owner 2026-12-25)."""
    return frozenset(r[0] for r in conn.execute("SELECT login FROM panel_user_role WHERE deleted_at != ''"))


def people(conn, now: str) -> List[dict]:
    """Every user with what the list shows: users.list_users + deleted_at, deleted_by, last (last_seen), kind (staff / point / client / driver),
    idle (never signed in or the last time IDLE_DAYS ago)."""
    seen = last_seen(conn, now)
    gone = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT login, deleted_at, deleted_by FROM panel_user_role WHERE deleted_at != ''")}
    idle_since = _since(now, days=IDLE_DAYS)
    out = []
    company_people = frozenset(r[0] for r in conn.execute("SELECT login FROM b2b_member"))    # kept in «B2B → Компании» (b2b_groups)
    for row in users.list_users(conn):
        if row["login"] in company_people:
            continue
        last = seen.get(row["login"])
        row = dict(row, deleted_at=gone.get(row["login"], ("", ""))[0], deleted_by=gone.get(row["login"], ("", ""))[1], last=last,
                   kind=row["role"] if row["role"] in ("point", "client", "driver") else "staff",
                   idle=last is None or last["at"] < idle_since)
        out.append(row)
    return out


def restore_until(deleted: str) -> str:
    return (datetime.fromisoformat(deleted[:19]) + timedelta(days=RESTORE_DAYS)).isoformat(timespec="seconds") if deleted else ""


# ---- the open work and «Удалить» ------------------------------------------------------------------------------------------------

def open_work(conn, login: str) -> dict:
    """What the person answers for now: {orders: [ids] (open stages), tasks: [ids] (not done, not cancelled), chats: [ids] (open)}."""
    login = users.normalize(login)
    orders_ = [r[0] for r in conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.responsible = ? "
                                          "AND s.kind = 'open' ORDER BY c.id", (login,))]
    tasks = [r[0] for r in conn.execute("SELECT id FROM callback_task WHERE assignee = ? AND done_at IS NULL AND cancelled_at IS NULL ORDER BY id",
                                        (login,))]
    chats = [r[0] for r in conn.execute("SELECT id FROM avito_chat WHERE responsible = ? AND status = 'open' ORDER BY id", (login,))]
    return {"orders": orders_, "tasks": tasks, "chats": chats}


def heirs(conn, login: str) -> List[dict]:
    """Who may take the open work: the working office people (not a point, not a client, not deleted), the person aside."""
    return [u for u in people(conn, "9999-12-31T00:00:00") if u["active"] and not u["deleted_at"] and u["kind"] == "staff"
            and u["login"] != users.normalize(login)]


# The places where a person is «ответственный по умолчанию» (the owner 2026-12-22): a deletion hands each to the person chosen (by default
# the owner), never leaves it on the deleted login. The rows already written (orders, chats, the journal) are not touched here.
DEFAULT_STATE = (("orders_default_responsible", "Ответственный по умолчанию за новые заказы", False),     # orders.DEFAULT_RESPONSIBLE_KEY
                 ("shop_orders_responsible", "Ответственный за заказы клиентов B2B", False),         # shop_cart.RESPONSIBLE_KEY
                 ("shop_orders_responsible_backup", "Запасной ответственный за заказы клиентов", False),   # shop_cart.BACKUP_KEY
                 ("bot_to", "Кому идут заявки бота", True),                                          # bot.TO_KEY
                 ("site_callback_to", "Кому идут заявки с сайта", True))                             # site_api.MANAGER_KEY
OFFICE_ONLY = "может вести только администратор, партнёр или оператор"


def default_roles(conn, login: str) -> List[dict]:
    """Where `login` is the responsible by default: [{kind ("state" / "avito" / "client"), ref, field, what, office}] — the settings above,
    «Ответственный» and «Кому сообщать о проблемах» of an Avito account, the manager of a B2B client. A point has no such field (its
    manager is its own user)."""
    from . import connections
    login = users.normalize(login)
    if not login:
        return []
    out = []
    for key, what, office in DEFAULT_STATE:
        if (store.get_state(conn, key) or "") == login:
            out.append({"kind": "state", "ref": key, "field": "", "what": what, "office": office})
    from . import order_manager
    week = _json_state(conn, order_manager.DUTY_KEY)
    for day in sorted(k for k, v in week.items() if v == login):
        name = WEEKDAYS[int(day)] if str(day).isdigit() and int(day) < 7 else str(day)
        out.append({"kind": "duty", "ref": order_manager.DUTY_KEY, "field": day, "what": "Дежурный (клиенты от точек): %s" % name, "office": True})
    today = _json_state(conn, order_manager.DUTY_TODAY_KEY)
    if today.get("login") == login:
        out.append({"kind": "duty", "ref": order_manager.DUTY_TODAY_KEY, "field": "login", "office": True,
                    "what": "Дежурный по замене на %s" % today.get("date", "")})
    for a in connections.list_accounts(conn):
        config = connections.get_config(conn, "avito", a["id"])
        for field, what in (("responsible", "Ответственный аккаунта Авито «%s»"), ("problems_to", "Кому сообщать о проблемах аккаунта «%s»")):
            if str(config.get(field) or "") == login:
                out.append({"kind": "avito", "ref": a["id"], "field": field, "what": what % a["name"], "office": False})
    for (client,) in conn.execute("SELECT login FROM b2b_client WHERE manager = ? ORDER BY login", (login,)):
        out.append({"kind": "client", "ref": client, "field": "manager", "office": False,
                    "what": "Ответственный клиента «%s»" % users.person_name(conn, client)})
    return out


WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def _json_state(conn, key: str) -> dict:
    import json
    try:
        value = json.loads(store.get_state(conn, key) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def default_heir(conn, login: str) -> str:
    """The one offered first to take the defaults: the owner's login, while a working person of the office other than `login`."""
    from . import order_notify
    owner = users.normalize(order_notify.get_owner_login(conn) or "")
    return owner if owner in {u["login"] for u in heirs(conn, login)} else ""


def _hand_defaults(conn, login: str, found: List[dict], heir: str, now: str, author: str) -> None:
    from . import connections
    for d in found:
        if d["kind"] == "state":
            conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (d["ref"], heir))      # committed with the deletion
        elif d["kind"] == "duty":
            import json
            value = _json_state(conn, d["ref"])
            value[d["field"]] = heir
            conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (d["ref"], json.dumps(value, ensure_ascii=False)))
        elif d["kind"] == "avito":
            config = connections.get_config(conn, "avito", d["ref"])
            config[d["field"]] = heir
            if d["field"] == "responsible":
                config.pop("responsible_shared", None)              # the heir is a user of the panel (heirs): no shared owner
            connections.set_config(conn, "avito", d["ref"], config, now, author)
        else:
            conn.execute("UPDATE b2b_client SET manager = ? WHERE login = ?", (heir, d["ref"]))
    store.write_audit(conn, now, author, "defaults_handed", {"from": login, "to": heir, "places": [d["what"] for d in found]})


def _active_owners(conn) -> List[str]:
    return [u["login"] for u in users.list_users(conn) if u["role"] == "owner" and u["active"] and not deleted_at(conn, u["login"])]


def delete(conn, login: str, heir: str, now: str, author: str, order_now: Optional[str] = None, defaults_heir: str = "") -> dict:
    """«Удалить»: the open work goes to `heir` (required when there is any), the places where the person is the responsible by default
    (default_roles) to `defaults_heir` (required when there are any), then the person is out of the list and signed out. Returns
    {orders, tasks, chats, defaults} handed over (counts). Nothing is erased."""
    from . import chats as chats_mod, orders as orders_mod
    login = users.normalize(login)
    if not users.exists(conn, login):
        raise AdminError("Пользователя «%s» нет." % login)
    if deleted_at(conn, login):
        raise AdminError("Пользователь «%s» уже удалён." % login)
    if login == users.normalize(author):
        raise AdminError("Себя удалить нельзя.")
    role = users.get_role(conn, login)
    if role["role"] == "owner" and _active_owners(conn) == [login]:
        raise AdminError("Это последний администратор: сначала назначьте другого администратора.")
    work = open_work(conn, login)
    heir = users.normalize(heir) if heir else ""
    if any(work.values()):
        if not heir:
            raise AdminError("Выберите, кому передать открытые заказы, задачи и чаты.")
        if heir not in {u["login"] for u in heirs(conn, login)}:
            raise AdminError("Передать можно только работающему сотруднику офиса.")
    found = default_roles(conn, login)
    defaults_heir = users.normalize(defaults_heir) if defaults_heir else ""
    if found:
        if not defaults_heir:
            raise AdminError("Выберите, кто станет ответственным по умолчанию вместо удаляемого: %s." % "; ".join(d["what"] for d in found))
        if defaults_heir not in {u["login"] for u in heirs(conn, login)}:
            raise AdminError("Ответственным по умолчанию можно сделать только работающего сотрудника офиса.")
        from . import chat_handover
        if any(d["office"] for d in found) and users.get_role(conn, defaults_heir)["role"] not in chat_handover.OFFICE:
            raise AdminError("«%s» %s: выберите другого." % (next(d["what"] for d in found if d["office"]), OFFICE_ONLY))
    for card_id in work["orders"]:
        orders_mod.update_card(conn, card_id, {"responsible": heir}, order_now or now, author)
    if work["tasks"]:
        conn.execute("UPDATE callback_task SET assignee = ? WHERE id IN (%s)" % ",".join("?" * len(work["tasks"])), [heir] + work["tasks"])
        store.write_audit(conn, now, author, "tasks_handed", {"from": login, "to": heir, "tasks": work["tasks"]})
    for chat_row in work["chats"]:
        try:
            chats_mod.set_responsible(conn, chat_row, heir, now, author)
        except ValueError as err:                       # what is handed stays handed (to the heir); the person is not deleted
            raise AdminError("Чат не передан: %s. Удаление остановлено, повторите." % err)
    if found:
        _hand_defaults(conn, login, found, defaults_heir, now, author)
    conn.execute("INSERT INTO panel_user_role (login, role, active, point_id, display_name, updated, updated_by, deleted_at, deleted_by) "
                 "VALUES (?,?,0,?,?,?,?,?,?) ON CONFLICT(login) DO UPDATE SET active = 0, updated = excluded.updated, "
                 "updated_by = excluded.updated_by, deleted_at = excluded.deleted_at, deleted_by = excluded.deleted_by",
                 (login, role["role"], role["point_id"], role["display_name"], now, author, now, author))
    conn.execute("UPDATE panel_login_reset SET revoked_at = ? WHERE login = ? AND used_at IS NULL AND revoked_at IS NULL", (now, login))
    conn.execute("UPDATE panel_session SET ended = ?, ended_by = ? WHERE login = ? AND ended = ''", (now, author, login))
    users.revoke_issued(conn, login, now, author)
    handed = {"orders": len(work["orders"]), "tasks": len(work["tasks"]), "chats": len(work["chats"]), "defaults": len(found)}
    store.write_audit(conn, now, author, "user_deleted", dict({"login": login, "to": heir}, **handed))
    store.bump_session_epoch(conn, login)
    return handed


def restore(conn, login: str, now: str, author: str) -> None:
    """«Восстановить» within RESTORE_DAYS: back to the list switched off (the administrator switches the person on). Commits."""
    login = users.normalize(login)
    gone = deleted_at(conn, login)
    if not gone:
        raise AdminError("Пользователь «%s» не удалён." % login)
    if restore_until(gone) < now[:19]:
        raise AdminError("Прошло больше %d дней: восстановить нельзя." % RESTORE_DAYS)
    conn.execute("UPDATE panel_user_role SET deleted_at = '', deleted_by = '', updated = ?, updated_by = ? WHERE login = ?", (now, author, login))
    store.write_audit(conn, now, author, "user_restored", {"login": login})


def actions(conn, login: str, limit: int = 30) -> List[dict]:
    """The person's last actions of the journal (audit by its author), newest first."""
    import json

    def _detail(text):
        try:
            value = json.loads(text or "{}")
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}
    return [{"at": r[0], "action": r[1], "detail": _detail(r[2])} for r in
            conn.execute("SELECT at, action, detail FROM audit WHERE author = ? ORDER BY id DESC LIMIT ?", (users.normalize(login), limit))]
