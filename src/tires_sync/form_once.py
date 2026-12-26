"""One press of a button of money — one record (the audit before the launch 2026-12-26). A form that writes money carries a random key made
when the form is drawn (panel/common.once_field); the key is marked as taken (form_press) in the same transaction as the money: a double
press or a form sent again finds it taken (Repeated) and writes nothing, and a refused form gives the key back with the rollback, so it can
be corrected and sent. A form without a key (a tab opened before, another caller) is taken as before. The press of a driver has its own
(delivery.claim): there a form without a key is refused."""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta

FIELD = "once_key"
KEEP_DAYS = 7                      # a page kept open longer than that is not a double press any more
SAID = "Уже записано: повторное нажатие не учтено. Если это новая операция, внесите её ещё раз на этой странице."
_KEY = re.compile(r"^[0-9a-f]{32}(-\d{1,12})?\Z")


class Repeated(Exception):
    """The form with this key is written already: nothing to write, not an error for the person."""
    def __init__(self):
        super().__init__(SAID)


def new_key() -> str:
    return secrets.token_hex(16)


def part(key, number: int) -> str:
    """The key of one record of a form that writes several, each in its own transaction (b2b_money.mark_paid: an order)."""
    return "%s-%d" % (key, number) if key else ""


def take(conn, key, now: str) -> None:
    """Marks the key as taken, or raises Repeated. Call it first inside the transaction that writes the money (outside one it opens it: of two
    presses at the same moment the second waits here for the first); the caller commits or rolls back. The keys of long ago go at the same time."""
    key = str(key or "").strip()
    if not _KEY.match(key):
        return
    if conn.execute("INSERT OR IGNORE INTO form_press (token, at) VALUES (?, ?)", (key, now)).rowcount != 1:
        raise Repeated()
    conn.execute("DELETE FROM form_press WHERE at < ?", ((datetime.fromisoformat(now) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds"),))
