"""One press of a button of money — one record (the audit before the launch 2026-12-26). A form that writes money carries a random key made
when the form is drawn (panel/common.once_field); the key is marked as taken (form_press) in the same transaction as the money: a double
press or a form sent again finds it taken (Repeated) and writes nothing, and a refused form gives the key back with the rollback, so it can
be corrected and sent. A form without a key (a tab opened before, another caller) is taken as before. The press of a driver has its own
(delivery.claim): there a form without a key is refused."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta

FIELD = "once_key"
KEEP_DAYS = 7                      # a page kept open longer than that is not a double press any more
SAID = "Уже записано: повторное нажатие не учтено. Если это новая операция, внесите её ещё раз на этой странице."
CHANGED = ("Первая отправка этой формы уже записана — с прежними данными. Новые данные НЕ записаны. Посмотрите записи на этой странице: "
           "если нужна ещё одна операция или исправление — внесите заново.")
_KEY = re.compile(r"^[0-9a-f]{32}(-\d{1,12})?\Z")


class Repeated(Exception):
    """The form with this key is written already, nothing is written now. The same data — a double press, not an error for the person;
    other data (`changed`: «Назад», another sum) — a new operation that must not be lost quietly: an error."""
    def __init__(self, changed: bool = False):
        super().__init__(CHANGED if changed else SAID)
        self.changed = changed


def new_key() -> str:
    return secrets.token_hex(16)


def part(key, number: int) -> str:
    """The key of one record of a form that writes several, each in its own transaction (b2b_money.mark_paid: an order)."""
    return "%s-%d" % (key, number) if key else ""


def of(form, files=()) -> str:
    """The key of the sent form with the mark of what was sent («key:hash» of every field but the key and csrf, and of the files), for take()."""
    key = str(form.get(FIELD) or "").strip()
    if not _KEY.match(key):
        return ""
    fields = form.items(multi=True) if hasattr(form, "getlist") else form.items()
    sent = sorted((str(k), "" if v is None else str(v)) for k, v in fields if k not in (FIELD, "csrf"))
    for f in files:
        if f and f.filename:
            sent.append((str(f.filename), hashlib.sha256(f.read()).hexdigest()))
            f.seek(0)
    return "%s:%s" % (key, hashlib.sha256(json.dumps(sent, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()[:32])


def _taken(conn, key: str, mark: str) -> None:
    row = conn.execute("SELECT mark FROM form_press WHERE token = ?", (key,)).fetchone()
    if row is not None:
        raise Repeated(changed=row[0] != mark)


def check(conn, once) -> None:
    """Repeated when the form is written already; marks nothing. For a check made before the write that a repeat would fail first."""
    key, _, mark = str(once or "").partition(":")
    if _KEY.match(key):
        _taken(conn, key, mark)


def take(conn, once, now: str) -> None:
    """Marks the key of `once` (of()) as taken, or raises Repeated. Call it first inside the transaction that writes the money (outside one it
    opens it: of two presses at the same moment the second waits here for the first); the caller commits or rolls back. The keys of long ago
    go at the same time."""
    key, _, mark = str(once or "").partition(":")
    if not _KEY.match(key):
        return
    if conn.execute("INSERT OR IGNORE INTO form_press (token, mark, at) VALUES (?, ?, ?)", (key, mark, now)).rowcount != 1:
        _taken(conn, key, mark)
    conn.execute("DELETE FROM form_press WHERE at < ?", ((datetime.fromisoformat(now) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds"),))
