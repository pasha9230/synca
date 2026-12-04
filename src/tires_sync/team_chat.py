"""«Организация → Сообщения» (ТЗ №82, the owner 2026-12-04): the inner chats of the team — never the chats of Avito (chats.py), nothing
goes outside the panel (no VK, no Telegram).

Kinds of a chat (team_chat.kind):
- «direct»: one person with another, any role but a client (a buyer is not of the team); made by either of them, found again, never twice;
- «group»: made by an administrator of the chats (the right «team» of users.RIGHTS: the built-in owner and partner, an own role ticked so);
  its administrators add and remove the members, mute a member (reads, never writes) for a while or for good, and may make it a channel
  («только администраторы пишут»: the news — only the members who hold the right «team» write there);
- «point»: «Администраторы ↔ точка N», one for every point, made by itself, never deleted; its members are counted, not kept: every person
  with the right «team» and every active manager of that point. A mute of a person there is a row of team_member (only the mute).

Who sees a chat is who is its member (member()); a point never sees another point's chat nor the personal chats of others, an administrator
never the personal chats of others either. Every change of the members, a mute, a rename is in team_log (the journal of the chat).
A message: a text up to TEXT_MAX, «№ 123» becomes a link to the order (WebMIM's number first, then the panel's), a file (a picture or a
PDF up to 5 MB, the check of the receipts: finance_ledger._mime). Read marks: team_read (the last message one has seen)."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from markupsafe import Markup, escape

from . import roles, users

ADMIN_RIGHT = "team"
KINDS = {"direct": "Личный", "group": "Группа", "point": "Точка"}
TEXT_MAX = 4000
TITLE_MAX = 60
FILE_MAX = 5 * 1024 * 1024
FOREVER = "forever"
PAGE = 100                                   # messages shown at once (older: «Показать раньше»)
FEED_HOURS = 24                              # the notifications of the panel: unread messages not older than this
MUTE_HOURS = {"1": 1, "3": 3, "24": 24, "168": 168}
ORDER_REF = re.compile(r"№\s?(\d{1,12})")
ACTIONS = {"created": "создал(а) чат", "added": "добавил(а)", "removed": "удалил(а) из чата", "muted": "запретил(а) писать",
           "unmuted": "снял(а) запрет писать", "renamed": "переименовал(а) чат", "channel_on": "включил(а) «Только администраторы пишут»",
           "channel_off": "выключил(а) «Только администраторы пишут»", "left": "вышел(вышла) из чата"}


class TeamError(ValueError):
    pass


# ---- people ------------------------------------------------------------------------------------------------------------------------------

def people(conn, main_login: str) -> List[dict]:
    """The active people of the panel who may be in a chat (every role but a client), the main login of the owner first."""
    out = []
    if main_login and not users.exists(conn, main_login):
        out.append({"login": main_login, "name": users.person_name(conn, main_login, main_login), "role": "owner", "point_id": None})
    for u in users.list_users(conn):
        if u["active"] and u["role"] != "client":
            out.append({"login": u["login"], "name": users.person_name(conn, u["login"], main_login), "role": u["role"],
                        "point_id": u["point_id"]})
    return out


def is_person(conn, login: str, main_login: str) -> bool:
    login = str(login or "")
    if not login:
        return False
    if login == main_login:
        return True
    if not users.exists(conn, login):
        return False
    info = users.get_role(conn, login)
    return info["active"] and info["role"] != "client"


def _acting_point(login: str):
    """«Работать как точка» (panel/common.current_user puts it in flask.g): the person is that point's manager here, never an
    administrator of the chats (roles.as_point: never more than the point). None out of the mode or out of a request."""
    try:
        from flask import g, has_app_context
        return (g.get("team_as_point") or {}).get(login) if has_app_context() else None
    except Exception:
        return None


def is_admin(conn, login: str, main_login: str) -> bool:
    """An administrator of the chats: the right «team» and «Сообщения → менять»."""
    if not is_person(conn, login, main_login) or _acting_point(login) is not None:
        return False
    perms = roles.perms_of(conn, login, main_login)
    return ADMIN_RIGHT in perms["rights"] and perms["sections"].get("team", 0) >= users.EDIT


def _point_of(conn, login: str) -> Optional[int]:
    acting = _acting_point(login)
    if acting is not None:
        return acting
    if not users.exists(conn, login):
        return None
    info = users.get_role(conn, login)
    return info["point_id"] if info["active"] and info["role"] == "point" else None


def _admins(conn, main_login: str) -> List[str]:
    return [p["login"] for p in people(conn, main_login) if is_admin(conn, p["login"], main_login)]


def _point_people(conn, point_id) -> List[str]:
    return [r[0] for r in conn.execute("SELECT r.login FROM panel_user_role r JOIN panel_user u ON u.login = r.login "
                                       "WHERE r.role = 'point' AND r.active = 1 AND r.point_id = ? ORDER BY r.login", (point_id,))]


# ---- chats -------------------------------------------------------------------------------------------------------------------------------

CHAT_COLS = ("id", "kind", "title", "point_id", "admins_only", "created_at", "created_by", "last_at")


def chat(conn, chat_id) -> Optional[dict]:
    try:
        chat_id = int(chat_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT %s FROM team_chat WHERE id = ?" % ", ".join(CHAT_COLS), (chat_id,)).fetchone()
    return dict(zip(CHAT_COLS, row)) if row else None


def _log(conn, chat_id, now: str, author: str, action: str, target: str = "", detail: str = "") -> None:
    conn.execute("INSERT INTO team_log (chat_id, at, author, action, target, detail) VALUES (?,?,?,?,?,?)",
                 (chat_id, now, author, action, target, detail))


def ensure_point_chats(conn, now: str) -> None:
    """«Администраторы ↔ точка N» for every point that has none yet (made by itself; a deleted point keeps its chat, unseen)."""
    missing = [r[0] for r in conn.execute("SELECT p.id FROM point p WHERE NOT EXISTS "
                                          "(SELECT 1 FROM team_chat c WHERE c.kind = 'point' AND c.point_id = p.id)")]
    for point_id in missing:
        cur = conn.execute("INSERT INTO team_chat (kind, title, point_id, created_at, created_by, last_at) VALUES ('point', '', ?, ?, 'server', ?)",
                           (point_id, now, now))
        _log(conn, cur.lastrowid, now, "server", "created")
    if missing:
        conn.commit()


def _listed(conn, chat_row: dict) -> List[str]:
    return [r[0] for r in conn.execute("SELECT login FROM team_member WHERE chat_id = ? AND removed_at = '' AND listed = 1 ORDER BY added_at, login",
                                       (chat_row["id"],))]


def members(conn, chat_row: dict, main_login: str) -> List[str]:
    """The logins of the members now (the active people only): a point's chat counts them, the others keep them."""
    if chat_row["kind"] == "point":
        if not conn.execute("SELECT 1 FROM point WHERE id = ?", (chat_row["point_id"],)).fetchone():
            return []
        found = _admins(conn, main_login) + _point_people(conn, chat_row["point_id"])
        return list(dict.fromkeys(found))
    return [login for login in _listed(conn, chat_row) if is_person(conn, login, main_login)]


def is_member(conn, chat_row: Optional[dict], login: str, main_login: str) -> bool:
    if chat_row is None or not is_person(conn, login, main_login):
        return False
    if chat_row["kind"] == "point":
        if not conn.execute("SELECT 1 FROM point WHERE id = ?", (chat_row["point_id"],)).fetchone():
            return False
        return _point_of(conn, login) == chat_row["point_id"] or is_admin(conn, login, main_login)
    return conn.execute("SELECT 1 FROM team_member WHERE chat_id = ? AND login = ? AND removed_at = '' AND listed = 1",
                        (chat_row["id"], login)).fetchone() is not None


def muted_until(conn, chat_id, login: str, now: str) -> str:
    """'' — may write; FOREVER or the moment («YYYY-MM-DDTHH:MM:SS», Moscow) the mute ends."""
    row = conn.execute("SELECT muted_until FROM team_member WHERE chat_id = ? AND login = ?", (chat_id, login)).fetchone()
    until = row[0] if row else ""
    if not until or (until != FOREVER and until <= now):
        return ""
    return until


def can_write(conn, chat_row: Optional[dict], login: str, main_login: str, now: str) -> bool:
    if not is_member(conn, chat_row, login, main_login):
        return False
    if chat_row["admins_only"] and not is_admin(conn, login, main_login):
        return False
    return not muted_until(conn, chat_row["id"], login, now)


def may_manage(conn, chat_row: Optional[dict], login: str, main_login: str) -> bool:
    """Members, mutes, the name, the channel: an administrator who is a member of the group or of the point's chat; never a personal chat."""
    return chat_row is not None and chat_row["kind"] in ("group", "point") and is_admin(conn, login, main_login) \
        and is_member(conn, chat_row, login, main_login)


def title_of(conn, chat_row: dict, login: str, main_login: str) -> str:
    if chat_row["kind"] == "point":
        row = conn.execute("SELECT name FROM point WHERE id = ?", (chat_row["point_id"],)).fetchone()
        name = row[0] if row else "удалена"
        return "Офис — точка «%s»" % name if _point_of(conn, login) == chat_row["point_id"] else "Администраторы ↔ точка «%s»" % name
    if chat_row["kind"] == "direct":
        others = [m for m in _listed(conn, chat_row) if m != login]
        return users.person_name(conn, others[0], main_login) if others else "Личный чат"
    return chat_row["title"] or "Группа"


def _add_member(conn, chat_id, login: str, now: str, author: str) -> bool:
    row = conn.execute("SELECT removed_at, listed FROM team_member WHERE chat_id = ? AND login = ?", (chat_id, login)).fetchone()
    if row is not None and row[0] == "" and row[1]:
        return False
    if row is None:
        conn.execute("INSERT INTO team_member (chat_id, login, listed, added_at, added_by) VALUES (?,?,1,?,?)", (chat_id, login, now, author))
    else:                                                   # added again: an old mute does not come back with the person
        conn.execute("UPDATE team_member SET listed = 1, removed_at = '', removed_by = '', added_at = ?, added_by = ?, muted_until = '', "
                     "muted_by = '' WHERE chat_id = ? AND login = ?", (now, author, chat_id, login))
    last = conn.execute("SELECT MAX(id) FROM team_message WHERE chat_id = ?", (chat_id,)).fetchone()[0]
    if last:                                                # the history is there to read, not a pile of «unread»
        _set_read(conn, chat_id, login, last)
    return True


def open_direct(conn, me: str, other: str, main_login: str, now: str) -> int:
    """The personal chat of two people: found, else made."""
    if other == me:
        raise TeamError("Выберите другого человека.")
    if not is_person(conn, other, main_login) or not is_person(conn, me, main_login):
        raise TeamError("Нет такого пользователя.")
    row = conn.execute("SELECT c.id FROM team_chat c JOIN team_member a ON a.chat_id = c.id AND a.login = ? AND a.removed_at = '' "
                       "JOIN team_member b ON b.chat_id = c.id AND b.login = ? AND b.removed_at = '' WHERE c.kind = 'direct' ORDER BY c.id LIMIT 1", (me, other)).fetchone()
    if row:
        return row[0]
    cur = conn.execute("INSERT INTO team_chat (kind, title, created_at, created_by, last_at) VALUES ('direct', '', ?, ?, ?)", (now, me, now))
    chat_id = cur.lastrowid
    for login in (me, other):
        _add_member(conn, chat_id, login, now, me)
    _log(conn, chat_id, now, me, "created")
    conn.commit()
    return chat_id


def _title(text) -> str:
    title = re.sub(r"\s+", " ", str(text or "")).strip()[:TITLE_MAX]
    if not title:
        raise TeamError("Назовите группу.")
    return title


def create_group(conn, title, logins, admins_only: bool, author: str, main_login: str, now: str) -> int:
    """A group made by an administrator of the chats (the route checks the right): the author is in it."""
    if not is_admin(conn, author, main_login):
        raise TeamError("Группы создают администраторы.")
    title = _title(title)
    wanted = [author] + [l for l in dict.fromkeys(str(x) for x in (logins or [])) if l != author]
    for login in wanted:
        if not is_person(conn, login, main_login):
            raise TeamError("Нет такого пользователя: %s." % login)
    cur = conn.execute("INSERT INTO team_chat (kind, title, admins_only, created_at, created_by, last_at) VALUES ('group', ?, ?, ?, ?, ?)",
                       (title, 1 if admins_only else 0, now, author, now))
    chat_id = cur.lastrowid
    _log(conn, chat_id, now, author, "created", detail=title)
    for login in wanted:
        _add_member(conn, chat_id, login, now, author)
        if login != author:
            _log(conn, chat_id, now, author, "added", login)
    if admins_only:
        _log(conn, chat_id, now, author, "channel_on")
    conn.commit()
    return chat_id


def _managed(conn, chat_id, author: str, main_login: str, kinds=("group", "point")) -> dict:
    row = chat(conn, chat_id)
    if row is None or row["kind"] not in kinds or not may_manage(conn, row, author, main_login):
        raise TeamError("Это могут только администраторы чата.")
    return row


def add_members(conn, chat_id, logins, author: str, main_login: str, now: str) -> int:
    row = _managed(conn, chat_id, author, main_login, ("group",))
    added = 0
    for login in dict.fromkeys(str(x) for x in (logins or [])):
        if not is_person(conn, login, main_login):
            raise TeamError("Нет такого пользователя: %s." % login)
        if _add_member(conn, row["id"], login, now, author):
            _log(conn, row["id"], now, author, "added", login)
            added += 1
    conn.commit()
    return added


def remove_member(conn, chat_id, login: str, author: str, main_login: str, now: str) -> None:
    """Out of a group (its messages stay; added again, the person sees them all). Leaving oneself: any member of a group."""
    row = chat(conn, chat_id)
    leaving = login == author and row is not None and row["kind"] == "group" and is_member(conn, row, author, main_login)
    if not leaving:
        row = _managed(conn, chat_id, author, main_login, ("group",))
        if is_admin(conn, login, main_login):
            raise TeamError("Администратора чатов из группы не удаляют: он может выйти сам.")
    done = conn.execute("UPDATE team_member SET removed_at = ?, removed_by = ? WHERE chat_id = ? AND login = ? AND removed_at = '' AND listed = 1",
                        (now, author, row["id"], login)).rowcount
    if not done:
        raise TeamError("Этого человека нет в чате.")
    _log(conn, row["id"], now, author, "left" if leaving else "removed", "" if leaving else login)
    conn.commit()


def mute(conn, chat_id, login: str, hours, author: str, main_login: str, now: str) -> str:
    """A member may not write: for `hours` (MUTE_HOURS) or for good (FOREVER); '' takes the mute off. Never oneself."""
    row = _managed(conn, chat_id, author, main_login)
    if login == author:
        raise TeamError("Себе запрет не ставится.")
    if is_admin(conn, login, main_login):
        raise TeamError("Администратору чатов запрет не ставится.")
    if not is_member(conn, row, login, main_login):
        raise TeamError("Этого человека нет в чате.")
    if hours in ("", None, "0"):
        until = ""
    elif hours == FOREVER:
        until = FOREVER
    elif str(hours) in MUTE_HOURS:
        from datetime import datetime, timedelta
        until = (datetime.fromisoformat(now[:19]) + timedelta(hours=MUTE_HOURS[str(hours)])).isoformat(timespec="seconds")
    else:
        raise TeamError("Срок запрета не понятен.")
    exists = conn.execute("SELECT 1 FROM team_member WHERE chat_id = ? AND login = ?", (row["id"], login)).fetchone()
    if exists:
        conn.execute("UPDATE team_member SET muted_until = ?, muted_by = ? WHERE chat_id = ? AND login = ?", (until, author, row["id"], login))
    else:                                                   # a point's chat: a row of the mute only (listed = 0: the members are counted)
        conn.execute("INSERT INTO team_member (chat_id, login, listed, added_at, added_by, muted_until, muted_by) VALUES (?,?,0,?,?,?,?)",
                     (row["id"], login, now, author, until, author))
    _log(conn, row["id"], now, author, "muted" if until else "unmuted", login, until)
    conn.commit()
    return until


def save_settings(conn, chat_id, title, admins_only: bool, author: str, main_login: str, now: str) -> None:
    row = _managed(conn, chat_id, author, main_login, ("group",))
    title = _title(title)
    if title != row["title"]:
        conn.execute("UPDATE team_chat SET title = ? WHERE id = ?", (title, row["id"]))
        _log(conn, row["id"], now, author, "renamed", detail=title)
    if bool(admins_only) != bool(row["admins_only"]):
        conn.execute("UPDATE team_chat SET admins_only = ? WHERE id = ?", (1 if admins_only else 0, row["id"]))
        _log(conn, row["id"], now, author, "channel_on" if admins_only else "channel_off")
    conn.commit()


# ---- messages ----------------------------------------------------------------------------------------------------------------------------

def _mime(data: bytes) -> Optional[str]:
    from .finance_ledger import _mime as ledger_mime        # the same check as the receipts of the operations
    return ledger_mime(data)


def send(conn, chat_id, author: str, body, main_login: str, now: str, filename: str = "", data: bytes = b"") -> int:
    row = chat(conn, chat_id)
    if not can_write(conn, row, author, main_login, now):
        if is_member(conn, row, author, main_login):
            raise TeamError("Вам сейчас нельзя писать в этот чат.")
        raise TeamError("Нет такого чата.")
    text = str(body or "").replace("\r\n", "\n").strip()
    if len(text) > TEXT_MAX:
        raise TeamError("Сообщение длиннее %d знаков." % TEXT_MAX)
    file_id = None
    if data:
        if len(data) > FILE_MAX:
            raise TeamError("Файл больше 5 МБ.")
        mime = _mime(data)
        if mime is None:
            raise TeamError("Файл: только картинка (JPEG, PNG, WEBP) или PDF.")
        import os
        name = os.path.basename(str(filename or "").replace("\\", "/")).strip()[:120] or "файл"
        file_id = conn.execute("INSERT INTO team_file (name, mime, size, data, uploaded_at, uploaded_by) VALUES (?,?,?,?,?,?)",
                               (name, mime, len(data), bytes(data), now, author)).lastrowid
    if not text and file_id is None:
        raise TeamError("Пустое сообщение.")
    msg_id = conn.execute("INSERT INTO team_message (chat_id, author, body, file_id, at) VALUES (?,?,?,?,?)",
                          (row["id"], author, text, file_id, now)).lastrowid
    conn.execute("UPDATE team_chat SET last_at = ? WHERE id = ?", (now, row["id"]))
    _set_read(conn, row["id"], author, msg_id)
    conn.commit()
    return msg_id


MSG_COLS = ("id", "chat_id", "author", "body", "file_id", "at")


def messages(conn, chat_id, after: int = 0, before: int = 0, limit: int = PAGE) -> List[dict]:
    """The messages of a chat in time order: newer than `after`, or the last `limit` (older than `before`)."""
    cols = ", ".join("m." + c for c in MSG_COLS)
    if after:
        rows = conn.execute("SELECT %s, f.name, f.mime FROM team_message m LEFT JOIN team_file f ON f.id = m.file_id WHERE m.chat_id = ? "
                            "AND m.id > ? ORDER BY m.id LIMIT ?" % cols, (chat_id, after, limit)).fetchall()
    else:
        rows = conn.execute("SELECT %s, f.name, f.mime FROM team_message m LEFT JOIN team_file f ON f.id = m.file_id WHERE m.chat_id = ? "
                            "AND (? = 0 OR m.id < ?) ORDER BY m.id DESC LIMIT ?" % cols, (chat_id, before, before, limit)).fetchall()[::-1]
    return [dict(zip(MSG_COLS + ("file_name", "file_mime"), r)) for r in rows]


def file_of(conn, file_id) -> Optional[dict]:
    """The file and the chat of its message (the route checks the person is a member of that chat)."""
    row = conn.execute("SELECT f.id, f.name, f.mime, f.data, m.chat_id FROM team_file f JOIN team_message m ON m.file_id = f.id WHERE f.id = ?",
                       (file_id,)).fetchone()
    return {"id": row[0], "name": row[1], "mime": row[2], "data": bytes(row[3]), "chat_id": row[4]} if row else None


def _order_id(conn, number: str) -> Optional[int]:
    row = conn.execute("SELECT id FROM order_card WHERE webmim_number = ? ORDER BY id DESC LIMIT 1", (number,)).fetchone()
    if row is None and len(number) <= 9:
        row = conn.execute("SELECT id FROM order_card WHERE id = ?", (int(number),)).fetchone()
    return row[0] if row else None


def render(conn, text: str) -> Markup:
    """The text of a message as HTML: escaped, «№ 123» a link to the order (when there is such an order), the lines kept."""
    out, last = [], 0
    text = str(text or "")
    for m in ORDER_REF.finditer(text):
        found = _order_id(conn, m.group(1))
        if found is None:
            continue
        out.append(escape(text[last:m.start()]))
        out.append(Markup('<a href="/orders/%d" class="tm-order">%s</a>') % (found, m.group(0)))
        last = m.end()
    out.append(escape(text[last:]))
    return Markup("").join(out)


# ---- read marks, counters, notifications -------------------------------------------------------------------------------------------------

def _set_read(conn, chat_id, login: str, msg_id: int) -> None:
    conn.execute("INSERT INTO team_read (chat_id, login, last_id) VALUES (?,?,?) ON CONFLICT(chat_id, login) DO UPDATE SET "
                 "last_id = MAX(last_id, excluded.last_id)", (chat_id, login, msg_id))


def mark_read(conn, chat_id, login: str) -> None:
    row = conn.execute("SELECT MAX(id) FROM team_message WHERE chat_id = ?", (chat_id,)).fetchone()
    if row and row[0]:
        _set_read(conn, chat_id, login, row[0])
        conn.commit()


def visible(conn, login: str, main_login: str) -> List[dict]:
    """The chats of a person: their personal chats and groups, the chats of the points they are a member of; the latest first."""
    if not is_person(conn, login, main_login):
        return []
    ids = [r[0] for r in conn.execute("SELECT chat_id FROM team_member WHERE login = ? AND removed_at = '' AND listed = 1", (login,))]
    if is_admin(conn, login, main_login):
        ids += [r[0] for r in conn.execute("SELECT c.id FROM team_chat c JOIN point p ON p.id = c.point_id WHERE c.kind = 'point'")]
    else:
        point = _point_of(conn, login)
        if point is not None:
            ids += [r[0] for r in conn.execute("SELECT id FROM team_chat WHERE kind = 'point' AND point_id = ?", (point,))]
    found = [chat(conn, i) for i in dict.fromkeys(ids)]
    found = [c for c in found if c is not None]
    found.sort(key=lambda c: (c["last_at"] or "", c["id"]), reverse=True)
    return found


def unread(conn, login: str, main_login: str, chats: Optional[List[dict]] = None) -> Dict[int, int]:
    """{chat_id: the messages of the others after one's read mark} of the person's chats."""
    chats = visible(conn, login, main_login) if chats is None else chats
    out = {}
    for c in chats:
        n = conn.execute("SELECT COUNT(*) FROM team_message m WHERE m.chat_id = ? AND m.author != ? AND m.id > "
                         "COALESCE((SELECT last_id FROM team_read WHERE chat_id = ? AND login = ?), 0)", (c["id"], login, c["id"], login)).fetchone()[0]
        if n:
            out[c["id"]] = n
    return out


def unread_total(conn, login: str, main_login: str) -> int:
    return sum(unread(conn, login, main_login).values())


def feed_items(conn, login: str, main_login: str, now: str, limit: int = 5) -> List[dict]:
    """For notify.js (the sound and the notification of the browser): the newest unread messages of the others, a day old at most."""
    from datetime import datetime, timedelta
    since = (datetime.fromisoformat(now[:19]) - timedelta(hours=FEED_HOURS)).isoformat(timespec="seconds")
    items = []
    for c in visible(conn, login, main_login):
        rows = conn.execute("SELECT id, author, body, file_id FROM team_message m WHERE chat_id = ? AND author != ? AND at >= ? AND id > "
                            "COALESCE((SELECT last_id FROM team_read WHERE chat_id = ? AND login = ?), 0) ORDER BY id DESC LIMIT ?",
                            (c["id"], login, since, c["id"], login, limit)).fetchall()
        title = title_of(conn, c, login, main_login)
        for r in rows:
            text = (r[2] or ("[файл]" if r[3] else "")).replace("\n", " ")
            items.append({"key": "team-%d" % r[0], "title": "Сообщение: %s" % title,
                          "text": "%s: %s" % (users.person_name(conn, r[1], main_login), text[:120]), "href": "/team/%d" % c["id"], "id": r[0]})
    items.sort(key=lambda i: i["id"], reverse=True)
    return [{k: v for k, v in i.items() if k != "id"} for i in items[:limit]]


def journal(conn, chat_id, main_login: str, limit: int = 50) -> List[dict]:
    rows = conn.execute("SELECT at, author, action, target, detail FROM team_log WHERE chat_id = ? ORDER BY id DESC LIMIT ?", (chat_id, limit))
    out = []
    for at, author, action, target, detail in rows:
        what = ACTIONS.get(action, action)
        if target:
            what += " " + users.person_name(conn, target, main_login)
        if action == "muted":
            what += " — навсегда" if detail == FOREVER else " — до %s" % detail[:16].replace("T", " ")
        elif detail and action in ("renamed", "created"):
            what += " «%s»" % detail
        out.append({"at": at, "who": "Система" if author == "server" else users.person_name(conn, author, main_login), "what": what})
    return out
