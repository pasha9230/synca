"""«Чаты → Точки / Клиенты B2B» (макет 4, the owner 2026-12-17 «Да, строй»): one dialog of the office with every point and with every B2B
client (any of its methods: buys, a pickup point, hands over clients). The point and the client write from the icon at the bottom left of
their panel; the office answers from «Чаты». Nothing goes outside the panel.

The dialogs are rows of the tables of «Команда» (team_chat.py): team_chat kind «point» (the old «Администраторы ↔ точка», its history kept)
and kind «client» (client_login), team_message (side: «office» — written by the office, «them» — by the point or the client), team_file,
team_read (the read marks of each person). A point of a B2B client («Пункт B2B-партнёра», b2b_methods) has no dialog of its own: the client's
dialog is the one.

Who sees what (the routes check it too): the office — every dialog (the section «Чаты»); a point — the dialog of its own point only; a client
— its own only. The order in a message («№ …» as a card) must be an order of that point / that client: never another's, never a price.
Kept: the text 90 days (a message with an order lives while the order does), a file 14 days (then «файл удалён по сроку»).
No answer of the office for 15 minutes of the hours of the answers (settings: 10:00–18:00 Moscow by default, the owner 2026-12-17) — a task
«Ответить» to the dialog's responsible. The window of the point and the client says the hours and the phone for the urgent (settings)."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from markupsafe import Markup, escape

from . import users

KINDS = {"point": "Точка", "client": "Клиент B2B"}
TEXT_MAX = 4000
FILE_MAX = 5 * 1024 * 1024
TEXT_DAYS = 90
FILE_DAYS = 14
UNREAD_DAYS = 14                     # a new office person: only the messages of the last two weeks are «unread»
WAIT_MINUTES = 15
WORK_FROM, WORK_TO = 10, 18          # the hours of the answers by default (Moscow; the owner 2026-12-17), «Чаты → Настройки чата» change them
SETTINGS = "messenger"               # connection setting: {"from": hour, "to": hour, "phone": the phone for the urgent, "tg": answers in Telegram}
PAGE = 100
FEED_HOURS = 24
ORDER_REF = re.compile(r"№\s?([A-Za-zА-Яа-я]?-?\d{1,12})")
QUICK = {
    "office": ("Принято, проверяем.", "Шины приедут завтра до 14:00.", "Перезвоним в течение 10 минут.", "Спасибо, всё верно."),
    "point": ("Клиент не пришёл, что делаем?", "Шины приехали.", "Нужна помощь по заказу.", "Клиент просит перезвонить."),
    "client": ("Где мой заказ?", "Вопрос по оплате", "Нужен подбор", "Нужна доставка"),
}


class MessengerError(ValueError):
    pass


# ---- the settings (the owner 2026-12-17): the hours of the answers, the phone for the urgent, Telegram ---------------------------------

def settings(conn) -> dict:
    """{"from", "to": the hours of the answers (Moscow), "phone": the phone of the urgent as typed ('' — the phone of «B2B → Настройки»
    for questions, if any), "tg": the news of a new message in Telegram with an answer from there (on by default)}."""
    from . import connections
    raw = connections.get_config(conn, SETTINGS, 0)
    try:
        start, end = int(raw.get("from", WORK_FROM)), int(raw.get("to", WORK_TO))
    except (TypeError, ValueError):
        start, end = WORK_FROM, WORK_TO
    if not 0 <= start < end <= 24:
        start, end = WORK_FROM, WORK_TO
    return {"from": start, "to": end, "phone": str(raw.get("phone") or ""), "tg": raw.get("tg", True) is not False}


def save_settings(conn, start, end, phone, tg: bool, now: str, author: str) -> dict:
    from . import b2b_clients, connections
    try:
        start, end = int(start), int(end)
    except (TypeError, ValueError):
        raise MessengerError("Часы ответа: числа от 0 до 24.")
    if not 0 <= start < end <= 24:
        raise MessengerError("Часы ответа: «с» меньше «до», от 0 до 24.")
    phone = " ".join(str(phone or "").split())[:40]
    if phone and not b2b_clients.phone_href(phone):
        raise MessengerError("Телефон: впишите номер, например +7 900 000-00-00.")
    connections.set_config(conn, SETTINGS, 0, {"from": start, "to": end, "phone": phone, "tg": bool(tg)}, now, author)
    conn.commit()
    return settings(conn)


def urgent(conn) -> dict:
    """The line of the window: {"from", "to", "phone", "href"} — the phone of the settings, else the phone for questions of «B2B → Настройки»."""
    from . import b2b_clients
    found = settings(conn)
    phone = found["phone"] or b2b_clients.support_phone(conn)["phone"]
    return {"from": found["from"], "to": found["to"], "phone": phone, "href": b2b_clients.phone_href(phone)}


def in_hours(conn, now: str) -> bool:
    found = settings(conn)
    return found["from"] <= datetime.fromisoformat(now[:19]).hour < found["to"]


# ---- the dialogs -------------------------------------------------------------------------------------------------------------------------

COLS = ("id", "kind", "point_id", "client_login", "responsible", "wait_since", "wait_task", "last_at")


def _row(r) -> Optional[dict]:
    return dict(zip(COLS, r)) if r else None


def chat(conn, chat_id) -> Optional[dict]:
    try:
        chat_id = int(chat_id)
    except (TypeError, ValueError):
        return None
    return _row(conn.execute("SELECT %s FROM team_chat WHERE id = ? AND kind IN ('point', 'client')" % ", ".join(COLS), (chat_id,)).fetchone())


def _b2b_points(conn) -> frozenset:
    return frozenset(r[0] for r in conn.execute("SELECT point_id FROM b2b_point"))


def _clients(conn) -> List[str]:
    return [r[0] for r in conn.execute("SELECT u.login FROM panel_user u JOIN panel_user_role r ON r.login = u.login WHERE r.role = 'client' "
                                       "AND u.login NOT IN (SELECT login FROM b2b_member) ORDER BY u.login")]


def ensure(conn, now: str) -> None:
    """A dialog for every point (team_chat.ensure_point_chats) and every B2B client that has none yet (the side of the old messages of the
    points' chats: store.migrate, once)."""
    from . import team_chat
    team_chat.ensure_point_chats(conn, now)
    have = {r[0] for r in conn.execute("SELECT client_login FROM team_chat WHERE kind = 'client'")}
    made = False
    for login in _clients(conn):
        if login not in have:
            made = conn.execute("INSERT OR IGNORE INTO team_chat (kind, title, client_login, created_at, created_by, last_at) "
                                "VALUES ('client', '', ?, ?, 'server', '')", (login, now)).rowcount > 0 or made
    if made:
        conn.commit()


def point_chat(conn, point_id, now: str) -> Optional[dict]:
    """The dialog of a point (never of a B2B client's point: its client's dialog is the one)."""
    if point_id is None or point_id in _b2b_points(conn):
        return None
    ensure(conn, now)
    return _row(conn.execute("SELECT %s FROM team_chat WHERE kind = 'point' AND point_id = ? ORDER BY id LIMIT 1" % ", ".join(COLS),
                             (point_id,)).fetchone())


def client_chat(conn, login: str, now: str) -> Optional[dict]:
    login = users.normalize(login)
    if not users.exists(conn, login) or users.get_role(conn, login)["role"] != "client":
        return None
    ensure(conn, now)
    return _row(conn.execute("SELECT %s FROM team_chat WHERE kind = 'client' AND client_login = ? ORDER BY id LIMIT 1" % ", ".join(COLS),
                             (login,)).fetchone())


def alive(conn, row: Optional[dict]) -> bool:
    """The dialog's point is there (and is not a B2B client's), its client is a client."""
    if row is None:
        return False
    if row["kind"] == "point":
        return row["point_id"] not in _b2b_points(conn) and conn.execute("SELECT 1 FROM point WHERE id = ?", (row["point_id"],)).fetchone() is not None
    return users.exists(conn, row["client_login"]) and users.get_role(conn, row["client_login"])["role"] == "client"


def name_of(conn, row: dict) -> str:
    if row["kind"] == "point":
        found = conn.execute("SELECT name FROM point WHERE id = ?", (row["point_id"],)).fetchone()
        return "Точка «%s»" % (found[0] if found else "удалена")
    return users.person_name(conn, row["client_login"], "") or row["client_login"]


def methods_of(conn, login: str) -> List[str]:
    """The methods of a B2B client as the marks of the list («Покупает», «Пункт B2B-партнёра», «Передаёт»)."""
    try:
        from . import b2b_program
        models = b2b_program.models(conn, login)
    except Exception:                                       # the marks never break the list
        return []
    names = {"sells": "Покупает", "issues": "Пункт B2B-партнёра", "hands": "Передаёт"}
    return [names[k] for k in ("sells", "issues", "hands") if models.get(k)]


def their_logins(conn, row: dict) -> List[str]:
    """The people of the other side: the active managers of the point, or the client."""
    if row["kind"] == "point":
        return [r[0] for r in conn.execute("SELECT r.login FROM panel_user_role r JOIN panel_user u ON u.login = r.login WHERE r.role = 'point' "
                                           "AND r.active = 1 AND r.point_id = ?", (row["point_id"],))]
    return [row["client_login"]]


def default_responsible(conn, row: dict) -> str:
    """Who answers a dialog no one took: a client's own manager, else «Ответственный за заказы клиентов»; a point — the default
    responsible of the orders, else the owner."""
    from . import order_notify, orders
    if row["kind"] == "client":
        from . import b2b_clients, shop_cart
        return b2b_clients.manager_of(conn, row["client_login"]) or shop_cart.responsible(conn)
    return orders.default_responsible(conn) or order_notify.get_owner_login(conn)


def _staff(conn, login: str) -> bool:
    return bool(login) and users.exists(conn, login) and users.is_active(conn, login) and users.get_role(conn, login)["role"] not in ("point", "client", "viewer")


def responsible_of(conn, row: dict) -> str:
    return row["responsible"] if _staff(conn, row["responsible"]) else default_responsible(conn, row)


def set_responsible(conn, row: dict, login: str, author: str, now: str) -> None:
    login = str(login or "").strip()
    if login and not _staff(conn, login):
        raise MessengerError("Ответственный: выберите сотрудника офиса.")
    to = login or default_responsible(conn, row)
    conn.execute("UPDATE team_chat SET responsible = ? WHERE id = ?", (login, row["id"]))
    conn.execute("INSERT INTO team_log (chat_id, at, author, action, target, detail) VALUES (?,?,?,?,?,?)",
                 (row["id"], now, author, "responsible", login, ""))
    if row["wait_task"] and to:                             # the open task «Ответить» goes to the new responsible (or the default one)
        conn.execute("UPDATE callback_task SET assignee = ? WHERE id = ? AND done_at IS NULL AND cancelled_at IS NULL", (to, row["wait_task"]))
    conn.commit()


# ---- orders of the other side ------------------------------------------------------------------------------------------------------------

def _orders_by_number(conn, number: str) -> List[int]:
    """The orders a typed number may name: WebMIM's number (a chain or a record of ОТХ share it: every one, the newest first), then the
    panel's own number."""
    number = str(number or "").strip().lstrip("№").strip()
    if not number:
        return []
    found = [r[0] for r in conn.execute("SELECT id FROM order_card WHERE webmim_number = ? ORDER BY id DESC", (number,))]
    if number.isdigit() and len(number) <= 9:
        found += [r[0] for r in conn.execute("SELECT id FROM order_card WHERE id = ?", (int(number),))]
    return found


def own_order(conn, row: dict, order_id) -> bool:
    """The order is the other side's: of that point, or the client's own order of the catalog / an order at the client's pickup point."""
    try:
        order_id = int(order_id)
    except (TypeError, ValueError):
        return False
    card = conn.execute("SELECT point_id FROM order_card WHERE id = ?", (order_id,)).fetchone()
    if card is None:
        return False
    if row["kind"] == "point":
        return card[0] is not None and card[0] == row["point_id"]
    if conn.execute("SELECT 1 FROM shop_order WHERE order_id = ? AND login = ?", (order_id, row["client_login"])).fetchone():
        return True
    from . import b2b_methods
    mine = b2b_methods.point_of(conn, row["client_login"])
    return mine is not None and card[0] == mine


def find_order(conn, row: dict, number: str) -> Optional[int]:
    """«№ заказа» typed in the composer: the order, only if it is the other side's (else an error)."""
    if not str(number or "").strip():
        return None
    found = next((i for i in _orders_by_number(conn, number) if own_order(conn, row, i)), None)
    if found is None:
        raise MessengerError("Заказ %s не найден среди заказов %s." % (str(number).strip()[:20], "этой точки" if row["kind"] == "point" else "этого клиента"))
    return found


def order_view(conn, order_id, viewer: str, client_login: str = "") -> Optional[dict]:
    """The card of an order in a message: the number, the stage as the viewer knows it, the tyres (name × qty) — never a price.
    viewer: «office», «point», «client»."""
    card = conn.execute("SELECT c.id, c.webmim_number, COALESCE(s.name, ''), COALESCE(s.code, ''), c.point_id FROM order_card c "
                        "LEFT JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (order_id,)).fetchone()
    if card is None:
        return None
    items = conn.execute("SELECT name, qty FROM order_item WHERE order_id = ? ORDER BY id LIMIT 3", (order_id,)).fetchall()
    stage = card[2]
    href = "/orders/%d" % card[0]
    if viewer == "client":
        from . import shop_cart
        stage = shop_cart.STATUS.get(card[3], shop_cart.STATUS_OTHER)
        href = "/shop/orders/%d" % card[0] if conn.execute("SELECT 1 FROM shop_order WHERE order_id = ? AND login = ?",
                                                           (card[0], client_login)).fetchone() else ""
    return {"id": card[0], "label": str(card[1] or card[0]), "stage": stage, "href": href,
            "tyres": ", ".join("%s ×%d" % (n, q) for n, q in items)}


# ---- messages ----------------------------------------------------------------------------------------------------------------------------

def _mime(data: bytes) -> Optional[str]:
    from .finance_ledger import _mime as ledger_mime        # the same check as the receipts and «Команда»
    return ledger_mime(data)


def send(conn, row: dict, author: str, side: str, body, now: str, filename: str = "", data: bytes = b"", order: str = "") -> int:
    """A message of the office (side «office») or of the point / the client (side «them»). The office's message ends the wait (and closes
    the task «Ответить»); the other side's first unanswered message starts it."""
    if side not in ("office", "them") or not alive(conn, row):
        raise MessengerError("Нет такого диалога.")
    text = str(body or "").replace("\r\n", "\n").strip()
    if len(text) > TEXT_MAX:
        raise MessengerError("Сообщение длиннее %d знаков." % TEXT_MAX)
    order_id = find_order(conn, row, order)
    file_id = None
    if data:
        if len(data) > FILE_MAX:
            raise MessengerError("Файл больше 5 МБ.")
        mime = _mime(data)
        if mime is None:
            raise MessengerError("Файл: только фото (JPEG, PNG, WEBP) или PDF.")
        name = os.path.basename(str(filename or "").replace("\\", "/")).strip()[:120] or "файл"
        file_id = conn.execute("INSERT INTO team_file (name, mime, size, data, uploaded_at, uploaded_by) VALUES (?,?,?,?,?,?)",
                               (name, mime, len(data), bytes(data), now, author)).lastrowid
    if not text and file_id is None and order_id is None:
        raise MessengerError("Пустое сообщение.")
    msg_id = conn.execute("INSERT INTO team_message (chat_id, author, body, file_id, at, side, order_id) VALUES (?,?,?,?,?,?,?)",
                          (row["id"], author, text, file_id, now, side, order_id)).lastrowid
    conn.execute("UPDATE team_chat SET last_at = ? WHERE id = ?", (now, row["id"]))
    if side == "office":
        if not row["responsible"]:                          # the first who answers takes the dialog
            conn.execute("UPDATE team_chat SET responsible = ? WHERE id = ?", (author, row["id"]))
        _end_wait(conn, row, now, author)
    elif not row["wait_since"]:
        conn.execute("UPDATE team_chat SET wait_since = ? WHERE id = ?", (now, row["id"]))
    conn.execute("INSERT INTO team_read (chat_id, login, last_id) VALUES (?,?,?) ON CONFLICT(chat_id, login) DO UPDATE SET "
                 "last_id = MAX(last_id, excluded.last_id)", (row["id"], author, msg_id))
    conn.commit()
    return msg_id


def _end_wait(conn, row: dict, now: str, author: str) -> None:
    conn.execute("UPDATE team_chat SET wait_since = '', wait_task = NULL WHERE id = ?", (row["id"],))
    if row["wait_task"]:
        from . import tasks
        try:
            task = tasks.get(conn, row["wait_task"])
            if not task.get("done_at") and not task.get("cancelled_at"):
                tasks.close(conn, row["wait_task"], "done", now, author, result="Ответили в чате")
        except Exception:                                   # a task removed or closed already: the answer stands
            pass


MSG_COLS = ("id", "author", "body", "file_id", "at", "side", "order_id")


def messages(conn, chat_id, after: int = 0, before: int = 0, limit: int = PAGE) -> List[dict]:
    cols = ", ".join("m." + c for c in MSG_COLS)
    tail = "f.name, f.mime, COALESCE(f.expired_at, '')"
    if after:
        rows = conn.execute("SELECT %s, %s FROM team_message m LEFT JOIN team_file f ON f.id = m.file_id WHERE m.chat_id = ? AND m.id > ? "
                            "ORDER BY m.id LIMIT ?" % (cols, tail), (chat_id, after, limit)).fetchall()
    else:
        rows = conn.execute("SELECT %s, %s FROM team_message m LEFT JOIN team_file f ON f.id = m.file_id WHERE m.chat_id = ? "
                            "AND (? = 0 OR m.id < ?) ORDER BY m.id DESC LIMIT ?" % (cols, tail), (chat_id, before, before, limit)).fetchall()[::-1]
    return [dict(zip(MSG_COLS + ("file_name", "file_mime", "file_gone"), r)) for r in rows]


def render(conn, text: str, office: bool) -> Markup:
    """The text as HTML: escaped, the lines kept; for the office «№ 123» links the order (the team's way)."""
    if office:
        from . import team_chat
        return team_chat.render(conn, text)
    return escape(str(text or ""))


def view_rows(conn, row: dict, msgs: List[dict], viewer: str, me: str) -> List[dict]:
    """The messages as a viewer sees them: «office» (names of everybody), «point» / «client» (the office is «Офис» + the first name)."""
    office = viewer == "office"
    seen = their_seen(conn, row) if office else 0
    out = []
    for m in msgs:
        who = users.person_name(conn, m["author"], "") or m["author"]
        if not office and m["side"] == "office":
            who = "Офис · %s" % who.split()[0] if who else "Офис"
        mine = m["author"] == me if m["side"] == ("office" if office else "them") else False
        out.append(dict(m, who=who, mine=m["side"] == ("office" if office else "them"), own=mine, html=render(conn, m["body"], office),
                        order=order_view(conn, m["order_id"], viewer, row["client_login"]) if m["order_id"] else None,
                        read=office and m["side"] == "office" and seen >= m["id"]))
    return out


def file_of(conn, file_id) -> Optional[dict]:
    row = conn.execute("SELECT f.id, f.name, f.mime, f.data, m.chat_id, COALESCE(f.expired_at, '') FROM team_file f "
                       "JOIN team_message m ON m.file_id = f.id JOIN team_chat c ON c.id = m.chat_id "
                       "WHERE f.id = ? AND c.kind IN ('point', 'client')", (file_id,)).fetchone()
    if row is None or row[5]:
        return None
    return {"id": row[0], "name": row[1], "mime": row[2], "data": bytes(row[3]), "chat_id": row[4]}


# ---- read marks, counters ----------------------------------------------------------------------------------------------------------------

def mark_read(conn, row: dict, login: str) -> None:
    last = conn.execute("SELECT MAX(id) FROM team_message WHERE chat_id = ?", (row["id"],)).fetchone()[0]
    if last:
        conn.execute("INSERT INTO team_read (chat_id, login, last_id) VALUES (?,?,?) ON CONFLICT(chat_id, login) DO UPDATE SET "
                     "last_id = MAX(last_id, excluded.last_id)", (row["id"], login, last))
        conn.commit()


def their_seen(conn, row: dict) -> int:
    """The last message the other side has seen (any of its people): «✓✓ прочитано» of the office's messages."""
    logins = their_logins(conn, row)
    if not logins:
        return 0
    return conn.execute("SELECT COALESCE(MAX(last_id), 0) FROM team_read WHERE chat_id = ? AND login IN (%s)" % ",".join("?" * len(logins)),
                        [row["id"]] + logins).fetchone()[0]


def _since(now: str, days: int) -> str:
    return (datetime.fromisoformat(now[:19]) - timedelta(days=days)).isoformat(timespec="seconds")


def unread_for(conn, row: dict, login: str, side_of_others: str, now: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM team_message WHERE chat_id = ? AND side = ? AND at >= ? AND id > "
                        "COALESCE((SELECT last_id FROM team_read WHERE chat_id = ? AND login = ?), 0)",
                        (row["id"], side_of_others, _since(now, UNREAD_DAYS), row["id"], login)).fetchone()[0]


def office_unread(conn, login: str, now: str) -> Dict[int, int]:
    """{chat_id: unread} of the office person: the messages of the points and the clients after their read mark (two weeks at most)."""
    rows = conn.execute("SELECT m.chat_id, COUNT(*) FROM team_message m JOIN team_chat c ON c.id = m.chat_id LEFT JOIN team_read r "
                        "ON r.chat_id = m.chat_id AND r.login = ? WHERE c.kind IN ('point', 'client') AND m.side = 'them' AND m.at >= ? "
                        "AND m.id > COALESCE(r.last_id, 0) GROUP BY m.chat_id", (login, _since(now, UNREAD_DAYS))).fetchall()
    out = {}
    for chat_id, n in rows:
        if alive(conn, chat(conn, chat_id)):
            out[chat_id] = n
    return out


def office_counts(conn, login: str, now: str) -> Dict[str, int]:
    """The digits of the tabs: unread of the points, of the clients, all."""
    unread = office_unread(conn, login, now)
    out = {"point": 0, "client": 0}
    for chat_id, n in unread.items():
        out[chat(conn, chat_id)["kind"]] += n
    out["all"] = out["point"] + out["client"]
    return out


def _last(conn, chat_id) -> Optional[dict]:
    r = conn.execute("SELECT body, file_id, order_id, side, at FROM team_message WHERE chat_id = ? ORDER BY id DESC LIMIT 1", (chat_id,)).fetchone()
    if r is None:
        return None
    text = (r[0] or ("📎 файл" if r[1] else "📦 заказ" if r[2] else "")).replace("\n", " ")
    return {"text": ("Вы: " if r[3] == "office" else "") + text[:90], "at": r[4]}


def office_list(conn, login: str, now: str, tab: str = "all", show: str = "", q: str = "") -> List[dict]:
    """The dialogs of «Чаты» for the office: tab «point» / «client» / «all»; show «unread» / «wait» / '' (all); q — a part of the name.
    The newest first; the dialogs never written are below (every client is listed, to write first)."""
    ensure(conn, now)
    unread = office_unread(conn, login, now)
    kinds = ("point", "client") if tab not in KINDS else (tab,)
    rows = [_row(r) for r in conn.execute("SELECT %s FROM team_chat WHERE kind IN (%s)" % (", ".join(COLS), ",".join("?" * len(kinds))), kinds)]
    needle = str(q or "").strip().casefold()
    out = []
    for row in rows:
        if not alive(conn, row):
            continue
        name = name_of(conn, row)
        if needle and needle not in (name + " " + (row["client_login"] or "")).casefold():
            continue
        n = unread.get(row["id"], 0)
        if show == "unread" and not n or show == "wait" and not row["wait_since"]:
            continue
        resp = responsible_of(conn, row)
        out.append(dict(row, name=name, unread=n, last=_last(conn, row["id"]), methods=methods_of(conn, row["client_login"]) if row["kind"] == "client" else [],
                        responsible_name=users.person_name(conn, resp, "") if resp else ""))
    out.sort(key=lambda r: r["name"].casefold())
    out.sort(key=lambda r: r["last"]["at"] if r["last"] else "", reverse=True)
    return out


def feed_office(conn, login: str, now: str, limit: int = 5) -> List[dict]:
    """For notify.js and the bell: the newest unread messages of the points and the clients, a day old at most."""
    since = (datetime.fromisoformat(now[:19]) - timedelta(hours=FEED_HOURS)).isoformat(timespec="seconds")
    out = []
    for chat_id in office_unread(conn, login, now):
        row = chat(conn, chat_id)
        r = conn.execute("SELECT id, body, file_id, at FROM team_message WHERE chat_id = ? AND side = 'them' AND at >= ? ORDER BY id DESC LIMIT 1",
                         (chat_id, since)).fetchone()
        if r:
            out.append({"key": "msgr-%d" % r[0], "title": "%s пишет" % name_of(conn, row), "text": (r[1] or "[файл]").replace("\n", " ")[:120],
                        "href": "/chats/m/%d" % chat_id, "at": r[3], "id": r[0]})
    out.sort(key=lambda i: i["id"], reverse=True)
    return out[:limit]


def feed_them(conn, row: Optional[dict], login: str, now: str, href: str) -> List[dict]:
    """For the point (notify.js, the bell): the office's unread message of the point's dialog."""
    if row is None:
        return []
    since = (datetime.fromisoformat(now[:19]) - timedelta(hours=FEED_HOURS)).isoformat(timespec="seconds")
    r = conn.execute("SELECT id, body, file_id, at FROM team_message WHERE chat_id = ? AND side = 'office' AND at >= ? AND id > "
                     "COALESCE((SELECT last_id FROM team_read WHERE chat_id = ? AND login = ?), 0) ORDER BY id DESC LIMIT 1",
                     (row["id"], since, row["id"], login)).fetchone()
    if r is None:
        return []
    return [{"key": "msgr-%d" % r[0], "title": "Сообщение от офиса", "text": (r[1] or "[файл]").replace("\n", " ")[:120], "href": href, "at": r[3]}]


# ---- the wait of an answer, the clean-up (the ticks) -------------------------------------------------------------------------------------

def answer_due(since: str, start: int = WORK_FROM, end: int = WORK_TO) -> datetime:
    """The moment the office should have answered: 15 minutes of the hours of the answers (start–end) after `since`."""
    at = datetime.fromisoformat(since[:19])
    if at.hour < start:
        at = at.replace(hour=start, minute=0, second=0)
    elif at.hour >= end:
        at = (at + timedelta(days=1)).replace(hour=start, minute=0, second=0)
    due = at + timedelta(minutes=WAIT_MINUTES)
    finish = at.replace(hour=0, minute=0, second=0) + timedelta(hours=end)
    if due > finish:                                        # the rest of the 15 minutes the next morning
        due = (at + timedelta(days=1)).replace(hour=start, minute=0, second=0) + (due - finish)
    return due


def wait_tick(conn, now: str) -> int:
    """Every minute (chats-sync): a dialog the office has not answered for 15 minutes of the hours of the answers gets a task «Ответить»
    to its responsible (one per wait; the office's answer closes it)."""
    from . import order_notify, tasks
    made = 0
    hours = settings(conn)
    rows = [_row(r) for r in conn.execute("SELECT %s FROM team_chat WHERE kind IN ('point', 'client') AND wait_since != '' AND wait_task IS NULL"
                                          % ", ".join(COLS))]
    for row in rows:
        if not alive(conn, row) or datetime.fromisoformat(now[:19]) < answer_due(row["wait_since"], hours["from"], hours["to"]):
            continue
        last = conn.execute("SELECT body FROM team_message WHERE chat_id = ? AND side = 'them' ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
        if conn.execute("UPDATE team_chat SET wait_task = -1 WHERE id = ? AND wait_task IS NULL", (row["id"],)).rowcount != 1:
            conn.commit()                                   # another run has taken this wait
            continue
        who = responsible_of(conn, row) or order_notify.get_owner_login(conn)
        title = ("Ответить в чате: %s" if row["kind"] == "point" else "Ответить в чате клиенту «%s»") % name_of(conn, row)
        try:
            task_id = tasks.add(conn, kind="other", title=title, due_at=now[:16], note=((last[0] if last else "") or "[файл]").replace("\n", " ")[:200],
                                now=now, author="server", assignee=who, owner_login=order_notify.get_owner_login(conn), commit=False)
        except Exception:
            conn.rollback()                                 # the claim goes back: the next run tries again
            raise
        conn.execute("UPDATE team_chat SET wait_task = ? WHERE id = ?", (task_id, row["id"]))
        conn.commit()
        made += 1
    return made


def clean(conn, now: str) -> Dict[str, int]:
    """The keeping (the hourly orders-tick): the files of the dialogs older than 14 days are emptied («файл удалён по сроку»), the messages
    older than 90 days removed — but a message with an order lives while the order does."""
    file_cut, text_cut = _since(now, FILE_DAYS), _since(now, TEXT_DAYS)
    files = conn.execute("UPDATE team_file SET data = X'', expired_at = ? WHERE expired_at = '' AND uploaded_at < ? AND id IN "
                         "(SELECT m.file_id FROM team_message m JOIN team_chat c ON c.id = m.chat_id WHERE c.kind IN ('point', 'client') "
                         "AND m.file_id IS NOT NULL)", (now, file_cut)).rowcount
    old = "SELECT m.id FROM team_message m JOIN team_chat c ON c.id = m.chat_id WHERE c.kind IN ('point', 'client') AND m.at < ? " \
          "AND (m.order_id IS NULL OR NOT EXISTS (SELECT 1 FROM order_card o WHERE o.id = m.order_id))"
    conn.execute("DELETE FROM team_file WHERE id IN (SELECT file_id FROM team_message WHERE id IN (%s) AND file_id IS NOT NULL)" % old, (text_cut,))
    texts = conn.execute("DELETE FROM team_message WHERE id IN (%s)" % old, (text_cut,)).rowcount
    conn.commit()
    return {"files": files, "messages": texts}
