"""«Поделиться» of a B2B client (the owner 2026-12-08): a named set of tyres with the client's final prices behind a link for its buyer —
3 days, never extended; the buyer's page shows our logo, the client's name (and phone when the client allows it), the photo, the size,
the country and the price (when the set shows it), «остаток мало» below 12; never our prices, the client's purchase or the stock of
our points. «Хочу эти шины» makes a request only the client sees (its bell, «Заявки покупателей»); nothing comes to us.

The token: an HMAC of a random salt with the panel's secret — the client can copy its link again from «Мои подборки», the base keeps the
salt and the hash of the token only (a stolen base alone opens nothing)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta
from typing import List, Optional

from . import connections

TTL_DAYS = 3
MAX_ITEMS = 30
MAX_ACTIVE = 50
MAX_TITLE = 80
MAX_REQUESTS = 100            # of one link: a flood stops there
MAX_NAME, MAX_COMMENT = 60, 500
STATUSES = {"new": "Новая", "work": "В работе", "sold": "Продано", "refused": "Отказ"}
DATA_FIELDS = ("brand", "model", "name", "size", "season", "studs", "runflat", "load", "speed", "origin", "year")


class ShareError(ValueError):
    def __init__(self, message: str, field: str = ""):
        super().__init__(message)
        self.field = field


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def token_of(secret, salt: str) -> str:
    key = secret.encode() if isinstance(secret, str) else bytes(secret)
    digest = hmac.new(key, b"client-share:" + salt.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:32]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean_title(text) -> str:
    title = " ".join(str(text or "").split())[:MAX_TITLE]
    if not title:
        raise ShareError("Название подборки: например «Для Юры».", "title")
    return title


def create(conn, secret, login: str, title, show_price: bool, lines: List[dict], now: datetime) -> int:
    """`lines`: {goods_id, qty, price, data} of positions the client may see (the panel checked them); returns the link's id. Commits."""
    title = clean_title(title)
    if not lines:
        raise ShareError("Отметьте шины для подборки.")
    if len(lines) > MAX_ITEMS:
        raise ShareError("В подборке не больше %d шин: отмечено %d." % (MAX_ITEMS, len(lines)))
    live = conn.execute("SELECT COUNT(*) FROM client_share WHERE login = ? AND revoked_at = '' AND expires_at > ?", (login, _iso(now))).fetchone()[0]
    if live >= MAX_ACTIVE:
        raise ShareError("Действует уже %d подборок: отключите ненужные в «Мои подборки»." % MAX_ACTIVE)
    salt = secrets.token_urlsafe(16)
    try:
        sid = conn.execute("INSERT INTO client_share (login, salt, token_hash, title, show_price, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (login, salt, _hash(token_of(secret, salt)), title, 1 if show_price else 0, _iso(now),
                            _iso(now + timedelta(days=TTL_DAYS)))).lastrowid
        for pos, line in enumerate(lines):
            data = {k: line["data"].get(k) for k in DATA_FIELDS}
            conn.execute("INSERT INTO client_share_item (share_id, pos, goods_id, qty, price, data) VALUES (?, ?, ?, ?, ?, ?)",
                         (sid, pos, line["goods_id"], int(line["qty"]), int(line["price"]), json.dumps(data, ensure_ascii=False)))
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return sid


def find(conn, token: str, now: datetime) -> Optional[dict]:
    """The link of a token: {"id", "login", "title", "show_price", "live", …}; None for no such token. An expired or switched off link
    is found with live False (its page says so); so is every link of a client switched off («B2B → Выключен»): its buyers never see
    its prices nor its phone, and send it no requests (2026-12-15)."""
    if not token or len(token) > 64:
        return None
    row = conn.execute("SELECT id, login, title, show_price, created_at, expires_at, revoked_at FROM client_share WHERE token_hash = ?",
                       (_hash(token),)).fetchone()
    if row is None:
        return None
    from . import users
    who = conn.execute("SELECT role, active FROM panel_user_role WHERE login = ?", (users.normalize(row[1]),)).fetchone()
    client_on = who is not None and who[0] == "client" and bool(who[1])          # switched off or removed: its links are gone
    return {"id": row[0], "login": row[1], "title": row[2], "show_price": bool(row[3]), "created_at": row[4], "expires_at": row[5],
            "live": not row[6] and row[5] > _iso(now) and client_on}


def items(conn, share_id: int) -> List[dict]:
    out = []
    for pos, gid, qty, price, data in conn.execute("SELECT pos, goods_id, qty, price, data FROM client_share_item WHERE share_id = ? ORDER BY pos",
                                                   (share_id,)):
        row = json.loads(data or "{}")
        row.update(pos=pos, goods_id=gid, qty=qty, price=price)
        out.append(row)
    return out


def seen(conn, share_id: int) -> None:
    conn.execute("UPDATE client_share SET views = views + 1 WHERE id = ?", (share_id,))
    conn.commit()


def mine(conn, secret, login: str, now: datetime) -> List[dict]:
    """«Мои подборки»: the newest first, with the link (made anew from the salt), the state, the tyres and the buyers' requests."""
    rows = conn.execute("SELECT s.id, s.salt, s.title, s.show_price, s.created_at, s.expires_at, s.revoked_at, s.views, "
                        "(SELECT COUNT(*) FROM client_share_item i WHERE i.share_id = s.id), "
                        "(SELECT COUNT(*) FROM client_share_request r WHERE r.share_id = s.id) "
                        "FROM client_share s WHERE s.login = ? ORDER BY s.id DESC LIMIT 200", (login,)).fetchall()
    out = []
    for r in rows:
        live = not r[6] and r[5] > _iso(now)
        out.append({"id": r[0], "token": token_of(secret, r[1]) if live else "", "title": r[2], "show_price": bool(r[3]), "created_at": r[4],
                    "expires_at": r[5], "live": live, "state": "действует" if live else ("отключена" if r[6] else "истекла"),
                    "views": r[7], "count": r[8], "requests": r[9]})
    return out


def one(conn, login: str, share_id) -> Optional[dict]:
    try:
        sid = int(share_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT id, salt, title, show_price, created_at, expires_at, revoked_at FROM client_share WHERE id = ? AND login = ?",
                       (sid, login)).fetchone()
    if row is None:
        return None
    return {"id": row[0], "salt": row[1], "title": row[2], "show_price": bool(row[3]), "created_at": row[4], "expires_at": row[5],
            "revoked": bool(row[6])}


def revoke(conn, login: str, share_id, now: datetime) -> bool:
    link = one(conn, login, share_id)
    if link is None or link["revoked"]:
        return False
    conn.execute("UPDATE client_share SET revoked_at = ? WHERE id = ?", (_iso(now), link["id"]))
    conn.commit()
    return True


# ---- the client's phone on the buyer's page -------------------------------------------------------------------------------------

def phone_shown(conn, login: str) -> bool:
    row = conn.execute("SELECT share_phone FROM client_profile WHERE login = ?", (login,)).fetchone()
    return bool(row and row[0])


def set_phone_shown(conn, login: str, show: bool, now: str) -> None:
    conn.execute("INSERT INTO client_profile (login, phone, address, updated_at, share_phone) VALUES (?, '', '', ?, ?) ON CONFLICT (login) DO UPDATE "
                 "SET share_phone = excluded.share_phone, updated_at = excluded.updated_at", (login, now, 1 if show else 0))
    conn.commit()


# ---- «Хочу эти шины»: the buyer's request to the client ------------------------------------------------------------------------------

def want(conn, link: dict, form, now: datetime, allowed=None) -> int:
    """A request of the buyer of a live link: the name, the phone (Russian), a comment. ShareError with the field otherwise."""
    if not link.get("live"):
        raise ShareError("Срок ссылки истёк.")
    name = " ".join(str(form.get("name", "") or "").split())[:MAX_NAME]
    if len(name) < 2:
        raise ShareError("Имя: как к вам обращаться.", "name")
    phone = connections.normalize_phone(form.get("phone", ""))
    if not phone:
        raise ShareError("Телефон: российский номер, например +7 900 000-00-00.", "phone")
    comment = " ".join(str(form.get("comment", "") or "").split())[:MAX_COMMENT]
    chosen = picked(conn, link["id"], form, allowed)
    if conn.execute("SELECT COUNT(*) FROM client_share_request WHERE share_id = ?", (link["id"],)).fetchone()[0] >= MAX_REQUESTS:
        raise ShareError("По этой ссылке уже много заявок: позвоните продавцу.")
    rid = conn.execute("INSERT INTO client_share_request (share_id, login, name, phone, comment, created_at, updated_at, items) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (link["id"], link["login"], name, phone, comment, _iso(now), _iso(now),
                                                          json.dumps(chosen))).lastrowid
    conn.commit()
    return rid


def picked(conn, share_id: int, form, allowed=None) -> List[list]:
    """The tyres «Хочу эту» of the buyer and their quantities: [[pos, qty], …] of this link only; one tyre in the set — it by itself.
    ShareError when none is ticked among several or a quantity is wrong."""
    lines = {l["pos"]: l for l in items(conn, share_id) if allowed is None or l["pos"] in allowed}   # in stock now only
    wanted = [str(p) for p in (form.getlist("want") if hasattr(form, "getlist") else form.get("want", []))]
    if not wanted and len(lines) == 1:
        wanted = [str(next(iter(lines)))]
    out = []
    for text in dict.fromkeys(wanted):
        if not text.isdigit() or int(text) not in lines:
            continue
        pos = int(text)
        qty_text = str(form.get("qty_%d" % pos, "") or lines[pos]["qty"]).strip()
        if not qty_text.isdigit() or not 1 <= int(qty_text) <= 100:
            raise ShareError("Количество: от 1 до 100 шт.", "qty_%d" % pos)
        out.append([pos, int(qty_text)])
    if not out:
        raise ShareError("Отметьте «Хочу эту» у нужных шин.", "want")
    return out


def chosen_lines(conn, share_id: int, items_json: str) -> List[dict]:
    """The lines of the set the buyer chose, with the quantities asked (an old request without a choice: the whole set)."""
    lines = {l["pos"]: l for l in items(conn, share_id)}
    try:
        chosen = json.loads(items_json or "[]")
    except ValueError:
        chosen = []
    if not chosen:
        return list(lines.values())
    return [dict(lines[p], qty=q) for p, q in chosen if p in lines]


def requests(conn, login: str) -> List[dict]:
    rows = conn.execute("SELECT r.id, r.share_id, r.name, r.phone, r.comment, r.status, r.created_at, s.title, r.items FROM client_share_request r "
                        "JOIN client_share s ON s.id = r.share_id WHERE r.login = ? ORDER BY r.status != 'new', r.id DESC LIMIT 300",
                        (login,)).fetchall()
    return [{"id": r[0], "share_id": r[1], "name": r[2], "phone": r[3], "comment": r[4], "status": r[5], "status_label": STATUSES.get(r[5], r[5]),
             "created_at": r[6], "title": r[7], "lines": chosen_lines(conn, r[1], r[8])} for r in rows]


def new_count(conn, login: str) -> int:
    try:
        return conn.execute("SELECT COUNT(*) FROM client_share_request WHERE login = ? AND status = 'new'", (login,)).fetchone()[0]
    except Exception:                                   # the bell never breaks a page
        return 0


def request_of(conn, login: str, request_id) -> Optional[dict]:
    try:
        rid = int(request_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT id, share_id, status, items FROM client_share_request WHERE id = ? AND login = ?", (rid, login)).fetchone()
    return {"id": row[0], "share_id": row[1], "status": row[2], "items": row[3]} if row else None


def set_status(conn, login: str, request_id, status: str, now: datetime) -> bool:
    if status not in STATUSES:
        raise ShareError("Статус: из списка.")
    req = request_of(conn, login, request_id)                # never another client's request
    if req is None or req["status"] == status:
        return False
    conn.execute("UPDATE client_share_request SET status = ?, updated_at = ? WHERE id = ?", (status, _iso(now), req["id"]))
    conn.commit()
    return True
