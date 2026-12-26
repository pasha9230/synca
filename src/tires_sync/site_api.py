"""The site of the shop (API v1, stage 1, the owner 2026-12-07): the site writes to the panel by its own bearer key (only its sha256 is kept,
a new key revokes the old one, none issued — always refused). Here: the key and the settings of «Подключения → Сайт», the replies kept by
`Idempotency-Key`, the requests «Перезвоните мне» (a task «Перезвонить» to the manager of the site, a row of the bell) and the journal of
the notices to the buyer of an order («Уведомления клиенту»: the site's SMS/Telegram/Max and the manager's «Позвонили клиенту»).

Nothing goes to the client, to Avito nor to WebMIM from here. The catalog, the orders of the site and the webhooks are stage 2
(site_catalog, site_orders, site_hooks)."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import clients, store, tasks, users

TOKEN_KEY = "site_api_token"            # app_state: sha256 of the key of the site
MIN_STOCK_KEY = "site_min_stock"        # «Минимальный остаток для показа на сайте» (the catalog of stage 2 reads it)
CALLBACKS_KEY = "site_callbacks_on"     # «Приём заявок с сайта»: "0" off, anything else on
MANAGER_KEY = "site_callback_to"        # the login the requests go to; '' — the people of «Передать клиента» (chat_handover.recipients)
LIMIT_HOUR_KEY = "site_limit_hour"      # «Не больше заявок с сайта за час / за сутки»: new requests and orders of the key together
LIMIT_DAY_KEY = "site_limit_day"
LIMIT_HOUR_DEFAULT, LIMIT_DAY_DEFAULT = 60, 300
LIMIT_MAX = 100000
LIMIT_TOLD_KEY = "site_limit_told"      # the hour the office was told that the limit is reached
MIN_STOCK_DEFAULT = 2
MIN_STOCK_MAX = 1000
IDEM_DAYS = 7                           # a reply kept by its Idempotency-Key this long (the site repeats for a day at most)

WHEN = {"asap": "как можно скорее", "morning": "утром (9–12)", "day": "днём (12–17)", "evening": "вечером (17–20)"}
WINDOW = {"asap": (9, 20), "morning": (9, 12), "day": (12, 17), "evening": (17, 20)}     # Moscow hours; the points work 9:00–20:00
NIGHT = "оставлена ночью — звонить утром после 9:00"
STATUSES = {"new": "новая", "called": "перезвонили", "no_answer": "не дозвонились", "closed": "закрыта"}
CHANNELS = {"sms": "SMS", "tg": "Telegram", "max": "Макс", "call": "Звонок менеджера"}
BUYER_STATUS = {"accepted": "Принят", "processing": "Заказ обрабатывается", "ready": "Готов к выдаче", "shipped": "Отправлен",
                "done": "Выполнен", "cancelled": "Отменён"}
# the stage of the order → the status the buyer sees (the owner 2026-12-05: «В пути» is never shown); an own stage: «Принят»
STAGE_STATUS = {"new": "accepted", "talk": "accepted", "wait": "accepted", "placed": "processing", "moving": "processing",
                "at_point": "ready", "shipped": "shipped", "done": "done", "cancel": "cancelled", "oth": "cancelled",
                "return_agree": "cancelled", "return_given": "cancelled", "return": "cancelled"}
NOTICES_MAX = 500
TEXT_MAX = {"name": 120, "comment": 1000, "page": 300, "siteId": 80}
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})$")
_MOSCOW = timezone(timedelta(hours=3))


class ApiError(Exception):
    """A refused request: the HTTP status, the code of the contract and a text for the people of the site."""

    def __init__(self, status: int, code: str, message: str, extra: Optional[dict] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


# ---- the key and the settings ------------------------------------------------------------------------------------------------------

def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_key(conn) -> str:
    """A new key (shown once by the caller); the old one stops working at once."""
    token = secrets.token_urlsafe(32)
    store.set_state(conn, TOKEN_KEY, _digest(token))
    return token


def revoke_key(conn) -> None:
    store.set_state(conn, TOKEN_KEY, "")


def has_key(conn) -> bool:
    return bool(store.get_state(conn, TOKEN_KEY))


def authorized(conn, header: str) -> bool:
    sent = header[len("Bearer "):].strip() if header.startswith("Bearer ") else ""
    stored = store.get_state(conn, TOKEN_KEY) or ""
    return bool(sent and stored) and hmac.compare_digest(_digest(sent), stored)


def min_stock(conn) -> int:
    raw = store.get_state(conn, MIN_STOCK_KEY)
    return int(raw) if raw and raw.isdigit() else MIN_STOCK_DEFAULT


def limits(conn) -> tuple:
    """(new requests an hour, a day) taken from the site."""
    def number(key, default):
        raw = store.get_state(conn, key)
        return int(raw) if raw and raw.isdigit() and int(raw) else default
    return number(LIMIT_HOUR_KEY, LIMIT_HOUR_DEFAULT), number(LIMIT_DAY_KEY, LIMIT_DAY_DEFAULT)


def _taken(conn, since: str, test: bool) -> int:
    if test:
        return conn.execute("SELECT COUNT(*) FROM site_test_order WHERE created_at > ?", (since,)).fetchone()[0]
    return conn.execute("SELECT (SELECT COUNT(*) FROM site_order WHERE linked_at > ?) + (SELECT COUNT(*) FROM site_callback WHERE received_at > ?) "
                        "+ (SELECT COUNT(*) FROM site_lead WHERE received_at > ?)", (since, since, since)).fetchone()[0]


def check_limit(conn, now: str, test: bool = False) -> None:
    """Before a NEW request of the site (an order, «Перезвоните мне», «Стать партнёром»; a repeat of a known siteId never comes here):
    ApiError 429 rate_limited over the limits of «Подключения → Сайт», the office told once an hour. The site keeps a 429 in its queue and
    sends it again, so nothing is lost. Test orders have a count of their own: they never take the place of a buyer."""
    per_hour, per_day = limits(conn)
    moment = datetime.fromisoformat(now[:19])
    for hours, limit, words in ((1, per_hour, "за час"), (24, per_day, "за сутки")):
        if _taken(conn, (moment - timedelta(hours=hours)).isoformat(timespec="seconds"), test) < limit:
            continue
        if not test:
            from . import critical
            critical.note_once(conn, LIMIT_TOLD_KEY, now[:13], recipients(conn),
                               "С сайта пришло слишком много заявок: предел %d %s. Новые заявки и заказы ждут на стороне сайта. Если это не "
                               "накрутка — увеличьте предел в «Подключения → Сайт»." % (limit, words), now)
        raise ApiError(429, "rate_limited", "слишком много заявок: не больше %d %s, повторите позже" % (limit, words))


def callbacks_on(conn) -> bool:
    return store.get_state(conn, CALLBACKS_KEY) != "0"


def manager(conn) -> str:
    return store.get_state(conn, MANAGER_KEY) or ""


def managers(conn) -> List[dict]:
    """Whom «Ответственный за заявки» may name: the active people of the office (the owner, the partner, the chats' manager)."""
    from . import chat_handover
    return [{"login": u["login"], "name": users.person_name(conn, u["login"])} for u in users.list_users(conn)
            if u["active"] and u["role"] in chat_handover.OFFICE]


def _limit_number(raw, name: str) -> int:
    text = str(raw or "").strip()
    if not (text.isascii() and text.isdigit()) or not 1 <= int(text) <= LIMIT_MAX:
        raise ValueError("%s: целое число от 1 до %d." % (name, LIMIT_MAX))
    return int(text)


def save_settings(conn, *, min_stock_text: str, on: bool, to: str, now: str, author: str, hook_url=None, limit_hour=None, limit_day=None) -> None:
    """`hook_url` None: «Адрес вебхука сайта» is not touched (site_hooks.clean_url: https only, empty — no webhooks); the limits as well."""
    from . import site_hooks
    text = str(min_stock_text or "").strip()
    hook = site_hooks.clean_url(hook_url) if hook_url is not None else None
    if not text.isdigit() or int(text) > MIN_STOCK_MAX:
        raise ValueError("Минимальный остаток: целое число от 0 до %d." % MIN_STOCK_MAX)
    if to and to not in {m["login"] for m in managers(conn)}:
        raise ValueError("Такого сотрудника офиса нет.")
    new_limits = None
    if limit_hour is not None or limit_day is not None:
        new_limits = _limit_number(limit_hour, "Заявок за час"), _limit_number(limit_day, "Заявок за сутки")
        if new_limits[1] < new_limits[0]:
            raise ValueError("Заявок за сутки не может быть меньше, чем за час.")
    store.set_state(conn, MIN_STOCK_KEY, str(int(text)))
    store.set_state(conn, CALLBACKS_KEY, "1" if on else "0")
    store.set_state(conn, MANAGER_KEY, to)
    detail = {"min_stock": int(text), "callbacks": on, "to": to}
    if new_limits is not None:
        store.set_state(conn, LIMIT_HOUR_KEY, str(new_limits[0]))
        store.set_state(conn, LIMIT_DAY_KEY, str(new_limits[1]))
        detail["limit_hour"], detail["limit_day"] = new_limits
    if hook is not None:
        store.set_state(conn, site_hooks.URL_KEY, hook)
        detail["hook"] = bool(hook)
    store.write_audit(conn, now, author, "site_settings", detail)


def recipients(conn) -> List[str]:
    """Whom a request goes to: the chosen manager if still an active one of the office, else the people of «Передать клиента»."""
    from . import chat_handover
    chosen = manager(conn)
    if chosen and chosen in {m["login"] for m in managers(conn)}:
        return [chosen]
    return chat_handover.recipients(conn)


# ---- Idempotency-Key ----------------------------------------------------------------------------------------------------------------

def body_hash(method: str, path: str, raw: bytes) -> str:
    return hashlib.sha256(b"%s %s " % (method.encode(), path.encode()) + raw).hexdigest()


def replay(conn, key: str, digest: str) -> Optional[tuple]:
    """(status, body) kept for this key and the same request; ApiError 422 for the same key with another body; None when new."""
    row = conn.execute("SELECT hash, status, body FROM site_api_idem WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    if row[0] != digest:
        raise ApiError(422, "idempotency_mismatch", "тот же Idempotency-Key, другое тело")
    return int(row[1]), json.loads(row[2])


def remember(conn, key: str, digest: str, status: int, body: dict, now: str) -> None:
    border = (datetime.fromisoformat(now[:19]) - timedelta(days=IDEM_DAYS)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM site_api_idem WHERE at < ?", (border,))
    conn.execute("INSERT OR IGNORE INTO site_api_idem (key, hash, status, body, at) VALUES (?,?,?,?,?)",
                 (key, digest, status, json.dumps(body, ensure_ascii=False), now))
    conn.commit()


# ---- «Перезвоните мне» -----------------------------------------------------------------------------------------------------------

def _text(data: dict, name: str) -> str:
    value = data.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, "invalid", "%s: строка" % name)
    return " ".join(value.split())[:TEXT_MAX.get(name, 200)]


def _iso(value, name: str) -> str:
    if not isinstance(value, str) or not ISO.match(value):
        raise ApiError(400, "invalid", "%s: дата и время ISO 8601 со смещением" % name)
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(400, "invalid", "%s: дата и время ISO 8601 со смещением" % name) from None
    return value


def due_of(when: str, now: str) -> str:
    """The time to call (Moscow, «ГГГГ-ММ-ДДTЧЧ:ММ»): now inside the window the client chose, else its start today or the next day.
    A request of the night (asap after 20:00 or before 9:00) is due at 9:00."""
    moment = datetime.fromisoformat(now[:16])
    start, end = WINDOW[when]
    if moment.hour < start:
        due = moment.replace(hour=start, minute=0)
    elif moment.hour < end:
        due = moment
    else:
        due = (moment + timedelta(days=1)).replace(hour=start, minute=0)
    return due.strftime("%Y-%m-%dT%H:%M")


def parse_callback(data) -> dict:
    if not isinstance(data, dict):
        raise ApiError(400, "invalid", "нужен JSON-объект")
    site_id = _text(data, "siteId")
    if not site_id:
        raise ApiError(400, "invalid", "нужны siteId и phone")
    raw_phone = data.get("phone")
    phone = clients.normalize(raw_phone) if isinstance(raw_phone, str) else ""
    if not phone:
        raise ApiError(400, "invalid", "phone: номер телефона")
    when = data.get("when", "asap")
    if when not in WHEN:
        raise ApiError(400, "invalid", "when: asap, morning, day или evening")
    night = data.get("night", False)
    if not isinstance(night, bool):
        raise ApiError(400, "invalid", "night: true или false")
    return {"site_id": site_id, "phone": phone, "name": _text(data, "name"), "comment": _text(data, "comment"), "when": when,
            "night": night, "page": _text(data, "page"), "created_at": _iso(data.get("createdAt"), "createdAt")}


def _client(conn, phone: str, name: str, now: str) -> int:
    """The client of the phone (CRM), a new one when the phone is not known yet."""
    found = clients._by_phone(conn, phone)
    if found:
        return found
    client_id = clients._new_client(conn, name, now, "site")
    clients._add_phone(conn, client_id, phone)
    return client_id


def callback_id(conn, site_id: str) -> Optional[int]:
    row = conn.execute("SELECT id FROM site_callback WHERE site_id = ?", (site_id,)).fetchone()
    return row[0] if row else None


def add_callback(conn, data: dict, now: str) -> int:
    """The request of the site: one row per siteId (a repeat returns the same), a task «Перезвонить» to each recipient and a row of their
    bell. Returns the id of the request."""
    found = callback_id(conn, data["site_id"])
    if found:
        return found
    to = recipients(conn)
    client_id = _client(conn, data["phone"], data["name"], now)
    cur = conn.execute("INSERT OR IGNORE INTO site_callback (site_id, phone, name, comment, when_code, night, page, created_at, received_at, "
                       "client_id, status) VALUES (?,?,?,?,?,?,?,?,?,?, 'new')",
                       (data["site_id"], data["phone"], data["name"], data["comment"], data["when"], int(data["night"]), data["page"],
                        data["created_at"], now, client_id))
    if cur.rowcount != 1:                                                  # another process was first
        conn.rollback()
        return callback_id(conn, data["site_id"])
    row_id = cur.lastrowid
    conn.commit()
    due = due_of(data["when"], now)
    title = "Заявка с сайта: %s" % ", ".join(p for p in (data["name"], clients.display(data["phone"])) if p)
    note = " · ".join(p for p in ("Сайт", "когда удобно: " + WHEN[data["when"]], NIGHT if data["night"] else "",
                                  ("вопрос: " + data["comment"]) if data["comment"] else "") if p)
    made = []
    try:
        for login in to:
            made.append(tasks.add(conn, kind="callback", title=title, due_at=due, note=note, now=now, author="site", assignee=login,
                                  owner_login=to[0], client_id=client_id))
            conn.execute("UPDATE site_callback SET tasks = ? WHERE id = ?", (json.dumps(made), row_id))
            conn.commit()
    except BaseException:
        conn.rollback()
        conn.execute("DELETE FROM site_callback WHERE id = ?", (row_id,))
        if made:
            conn.execute("DELETE FROM callback_task WHERE id IN (%s)" % ",".join("?" * len(made)), made)
        conn.commit()
        raise
    from . import critical
    critical.note(conn, to, "Заявка с сайта «Перезвоните мне»: %s — %s%s. Задача «Перезвонить» в «Задачах»." % (
        ", ".join(p for p in (data["name"], clients.display(data["phone"])) if p), WHEN[data["when"]], ", " + NIGHT if data["night"] else ""), now)
    store.write_audit(conn, now, "site", "site_callback", {"callback": row_id, "site_id": data["site_id"], "to": to, "tasks": made})
    return row_id


def _task_ids(raw) -> List[int]:
    try:
        return [int(t) for t in json.loads(raw or "[]")]
    except (TypeError, ValueError):
        return []


def callbacks_of_tasks(conn, task_ids) -> Dict[int, dict]:
    """{task id: the request of the site} for the rows of «Задачи» (the card of the task: the phone, the question, when, the night)."""
    wanted = {int(t) for t in task_ids}
    if not wanted:
        return {}
    found = {}
    for row in conn.execute("SELECT id, phone, name, comment, when_code, night, page, received_at, status, status_at, status_by, tasks "
                            "FROM site_callback WHERE tasks != '[]' ORDER BY id DESC LIMIT 2000"):
        ids = set(_task_ids(row[11])) & wanted
        if not ids:
            continue
        view = {"id": row[0], "phone": row[1], "name": row[2], "comment": row[3], "when": WHEN.get(row[4], row[4]), "night": bool(row[5]),
                "page": row[6], "received_at": row[7], "status": row[8], "status_label": STATUSES.get(row[8], row[8]),
                "status_at": row[9], "status_by": row[10], "open": row[8] in ("new", "no_answer")}
        for t in ids:
            found[t] = view
    return found


def set_status(conn, callback: int, status: str, who: str, now: str) -> None:
    """«Перезвонили» (the open tasks are done), «Не дозвонились» (the tasks stay: call again), «Закрыть» (the open tasks are cancelled)."""
    if status not in ("called", "no_answer", "closed"):
        raise ValueError("Неизвестный статус.")
    row = conn.execute("SELECT status, tasks FROM site_callback WHERE id = ?", (callback,)).fetchone()
    if row is None:
        raise ValueError("Такой заявки нет.")
    allowed = {"called": ("new", "no_answer"), "no_answer": ("new", "no_answer"), "closed": ("new", "no_answer", "called")}[status]
    if row[0] not in allowed:
        raise ValueError("Заявка уже %s." % STATUSES.get(row[0], row[0]))
    if conn.execute("UPDATE site_callback SET status = ?, status_at = ?, status_by = ? WHERE id = ? AND status = ?",
                    (status, now, who, callback, row[0])).rowcount != 1:
        conn.rollback()
        raise ValueError("Заявку уже изменили: обновите страницу.")
    conn.commit()
    if status != "no_answer":
        how = "done" if status == "called" else "cancel"
        for task_id in _task_ids(row[1]):
            try:
                tasks.close(conn, task_id, how, now, who, "перезвонили" if how == "done" else "")
            except tasks.TaskError:                                        # closed already
                pass
    store.write_audit(conn, now, who, "site_callback_status", {"callback": callback, "status": status})


def task_closed(conn, task: dict, how: str, who: str, now: str) -> None:
    """A task of a request closed in «Задачи» (tasks.close): «Выполнено» — the request is «перезвонили», the other tasks are done;
    «Отменить» of the last open task — the request is «закрыта»."""
    task_id = int(task["id"])
    for row_id, status, raw in conn.execute("SELECT id, status, tasks FROM site_callback WHERE status IN ('new', 'no_answer') "
                                            "AND tasks LIKE ?", ("%" + str(task_id) + "%",)).fetchall():
        ids = _task_ids(raw)
        if task_id not in ids:
            continue
        others = [t for t in ids if t != task_id]
        still = [t for t in others if conn.execute("SELECT 1 FROM callback_task WHERE id = ? AND done_at IS NULL AND cancelled_at IS NULL",
                                                    (t,)).fetchone()]
        if how == "done":
            new = "called"
        elif not still:
            new = "closed"
        else:
            continue
        if conn.execute("UPDATE site_callback SET status = ?, status_at = ?, status_by = ? WHERE id = ? AND status = ?",
                        (new, now, who, row_id, status)).rowcount == 1:
            conn.commit()
            if new == "called":
                for t in still:
                    try:
                        tasks.close(conn, t, "done", now, who, "перезвонили")
                    except tasks.TaskError:
                        pass
            store.write_audit(conn, now, who, "site_callback_status", {"callback": row_id, "status": new, "task": task_id})


# ---- «Стать партнёром» (a lead of B2B) ---------------------------------------------------------------------------------------------

def parse_lead(data) -> dict:
    """The form «Стать партнёром» of the site: siteId, phone, formats (sell / pickup / refer, at least one) — as the mock; name, address,
    comment are texts; createdAt as /callbacks."""
    from .b2b_clients import LEAD_FORMATS, LEAD_TEXT_MAX
    if not isinstance(data, dict):
        raise ApiError(400, "invalid", "нужен JSON-объект")
    site_id = _text(data, "siteId")
    formats = data.get("formats")
    if not site_id or not isinstance(data.get("phone"), str) or not data.get("phone") or not isinstance(formats, list):
        raise ApiError(400, "invalid", "нужны siteId, phone, formats")
    phone = clients.normalize(data["phone"])
    if not phone:
        raise ApiError(400, "invalid", "phone: номер телефона")
    if not formats or any(not isinstance(f, str) or f not in LEAD_FORMATS for f in formats):
        raise ApiError(400, "invalid", "formats: sell, pickup или refer, хотя бы один")
    out = {"site_id": site_id, "phone": phone, "formats": list(dict.fromkeys(formats)), "created_at": _iso(data.get("createdAt"), "createdAt")}
    for name, limit in LEAD_TEXT_MAX.items():
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            raise ApiError(400, "invalid", "%s: строка" % name)
        out[name] = (value or "").strip().replace("\r\n", "\n")[:limit] if name == "comment" else " ".join((value or "").split())[:limit]
    return out


def add_lead(conn, data: dict, now: str) -> int:
    """The lead → a request «Стать партнёром» of «B2B → Заявки» (one per siteId) and a row of the bell of the people of the requests
    (recipients: «Ответственный за заявки» of «Подключения → Сайт», else the office). Returns its id."""
    from . import b2b_clients, critical
    rid, made = b2b_clients.add_lead(conn, data, now)
    if made:
        to = recipients(conn)
        who = ", ".join(p for p in (data["name"], clients.display(data["phone"])) if p)
        critical.note(conn, to, "Заявка с сайта «Стать партнёром»: %s — %s. Открыть: B2B → Заявки." % (
            who, ", ".join(b2b_clients.LEAD_FORMATS[f] for f in data["formats"])), now)
        store.write_audit(conn, now, "site", "site_lead", {"lead": rid, "site_id": data["site_id"], "to": to})
    return rid


# ---- «Уведомления клиенту» -----------------------------------------------------------------------------------------------------------

def find_order(conn, order_id: int, site_order_id: str) -> int:
    """The order of the panel the site means: by its id; a link of the site (site_order, stage 2) must agree; an unknown id is looked up
    by the link. ApiError 404 when there is none.
    Only an order of the site (the owner 2026-12-24 «сайт к сайту»): made by the site (site_order) or «Откуда» «Сайт» (the channel «Сайт»,
    #339). Any other order of the panel is as one that is not there — the same 404, so the key never tells which numbers exist."""
    linked = conn.execute("SELECT site_order_id FROM site_order WHERE order_id = ?", (order_id,)).fetchone()
    exists = conn.execute("SELECT 1 FROM order_card WHERE id = ? AND (source = 'site' OR ?)", (order_id, int(linked is not None))).fetchone() is not None
    # a siteOrderId linked to another order never lands on this one (an unlinked order would get a notice of another order)
    elsewhere = site_order_id and linked is None and conn.execute(
        "SELECT 1 FROM site_order WHERE site_order_id = ? AND order_id != ?", (site_order_id, order_id)).fetchone() is not None
    if exists and not elsewhere and (linked is None or not site_order_id or linked[0] == site_order_id):
        return order_id
    if site_order_id:
        row = conn.execute("SELECT s.order_id FROM site_order s JOIN order_card c ON c.id = s.order_id WHERE s.site_order_id = ?",
                           (site_order_id,)).fetchone()
        if row and not exists:
            return row[0]
    raise ApiError(404, "not_found", "нет заказа")


def parse_notices(data) -> tuple:
    if not isinstance(data, dict):
        raise ApiError(400, "invalid", "нужен JSON-объект")
    site_order_id = data.get("siteOrderId", "")
    if not isinstance(site_order_id, str) or len(site_order_id) > 80:
        raise ApiError(400, "invalid", "siteOrderId: строка")
    notices = data.get("notices")
    if not isinstance(notices, list):
        raise ApiError(400, "invalid", "notices — массив")
    if len(notices) > NOTICES_MAX:
        raise ApiError(400, "invalid", "notices: не больше %d" % NOTICES_MAX)
    clean = []
    for n in notices:
        if not isinstance(n, dict) or n.get("channel") not in CHANNELS:
            raise ApiError(400, "invalid", "channel: sms, tg, max или call")
        status = n.get("status")
        if not isinstance(status, str) or not status or len(status) > 40:
            raise ApiError(400, "invalid", "status: строка до 40 знаков")
        if not isinstance(n.get("delivered"), bool):
            raise ApiError(400, "invalid", "delivered: true или false")
        clean.append({"channel": n["channel"], "status": status, "delivered": n["delivered"], "at": _iso(n.get("at"), "at")})
    return site_order_id.strip(), clean


def add_notices(conn, order_id: int, notices: List[dict], now: str, source: str = "site", author: str = "site", site_order_id: str = "") -> int:
    """Kept once per channel + at; returns how many the order has after."""
    for n in notices:
        conn.execute("INSERT OR IGNORE INTO order_notice (order_id, channel, status, delivered, at, source, author, received_at, site_order_id) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (order_id, n["channel"], n["status"], int(n["delivered"]), n["at"], source, author, now,
                                                    site_order_id))
    conn.commit()
    return conn.execute("SELECT COUNT(*) FROM order_notice WHERE order_id = ?", (order_id,)).fetchone()[0]


def buyer_status(conn, order_id: int) -> str:
    row = conn.execute("SELECT s.code FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (order_id,)).fetchone()
    from . import order_arrive
    code = order_arrive.shown_stage(conn, order_id, row[0])[0] if row else ""     # «Получил частично»: ready when the rest comes
    return STAGE_STATUS.get(code, "accepted")


def mark_call(conn, order_id: int, who: str, now_moscow: str) -> None:
    """«Позвонили клиенту»: the manager's call, a notice «call» with the buyer's status of the order now and a line of the journal."""
    if conn.execute("SELECT 1 FROM order_card WHERE id = ?", (order_id,)).fetchone() is None:
        raise ValueError("Такого заказа нет.")
    at = now_moscow[:19] + "+03:00"
    status = buyer_status(conn, order_id)
    add_notices(conn, order_id, [{"channel": "call", "status": status, "delivered": True, "at": at}], now_moscow, source="panel", author=who)
    from . import orders
    orders.add_event(conn, order_id, now_moscow, who, "note", "Позвонили клиенту (статус для покупателя: %s)." % BUYER_STATUS[status],
                     level="grey")
    conn.commit()


def notices_of(conn, order_id: int) -> List[dict]:
    """The notices of the order in the format of the contract (TsOrder.notices; GET /orders/{id} and order.updated of stage 2): the site's
    and the managers' marks of the panel, oldest first."""
    rows = [{"channel": r[0], "status": r[1], "delivered": bool(r[2]), "at": r[3]}
            for r in conn.execute("SELECT channel, status, delivered, at FROM order_notice WHERE order_id = ? ORDER BY id", (order_id,))]
    return sorted(rows, key=lambda n: _moment(n["at"]))         # by the real moment: the offsets of the site and of the panel may differ


def _moment(at: str) -> datetime:
    try:
        moment = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=_MOSCOW)
    return moment if moment.tzinfo else moment.replace(tzinfo=_MOSCOW)


def notices_view(conn, order_id: int) -> List[dict]:
    """The block «Уведомления клиенту» of the card: newest first, in Russian."""
    rows = []
    found = conn.execute("SELECT channel, status, delivered, at, source, author FROM order_notice WHERE order_id = ? ORDER BY id DESC",
                         (order_id,)).fetchall()
    for channel, status, delivered, at, source, author in sorted(found, key=lambda r: _moment(r[3]), reverse=True):
        shown = _moment(at).astimezone(_MOSCOW).strftime("%d.%m.%Y %H:%M")
        rows.append({"channel": CHANNELS.get(channel, channel), "status": BUYER_STATUS.get(status, status), "delivered": bool(delivered),
                     "at": shown, "who": users.person_name(conn, author) if source == "panel" else ("бот" if source == "bot" else "сайт")})
    return rows

