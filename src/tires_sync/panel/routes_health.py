"""/health for the outside watchdog (.github/workflows/watch.yml): open without a login, so it tells anybody only `ok` or `fail`
(аудит 23.12 п.9: never which part is broken). The short codes of what is wrong (`fail cycle chats`), never a time, a number or a name,
only to who sends the header X-Health-Key equal to PANEL_HEALTH_KEY of panel.env (the watchdog's secret of the same name); no key set on
the panel: nobody gets them. Not by the address: behind nginx without PANEL_TRUST_PROXY every request comes from 127.0.0.1.
Checked: the panel answers and reads the base, the last cycle is at most 2 hours old, each live feed was published within 3 hours, and
chats were read within 15 minutes."""
from __future__ import annotations

import hmac
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

from flask import Response, current_app, request

from .. import connections
from .common import get_conn, now

CYCLE_MAX = timedelta(hours=2)                  # the cycle runs every hour at :40
CHATS_MAX = timedelta(minutes=15)               # the chats are read every minute
FEED_MAX = timedelta(hours=3)                    # two missed hourly publications
MOSCOW = timedelta(hours=3)                     # run.started is UTC, avito_chat.synced_at is Moscow time


def _stamp(value) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value or "")[:19])
    except ValueError:
        return None


def _stale(last: Optional[datetime], current: datetime, limit: timedelta) -> bool:
    return last is None or current - last > limit


def problems(conn, utc_now: datetime) -> List[str]:
    found = []
    if _stale(_stamp(conn.execute("SELECT MAX(started) FROM run").fetchone()[0]), utc_now, CYCLE_MAX):
        found.append("cycle")
    feed_root = current_app.config.get("FEED_ROOT")
    if feed_root:
        for account in connections.list_feed_accounts(conn):
            if not account["live"]:
                continue
            path = Path(feed_root) / account["feed_token"] / "avito_feed.xml"
            try:
                published = datetime.utcfromtimestamp(path.stat().st_mtime)
            except OSError:
                published = None
            if _stale(published, utc_now, FEED_MAX):
                found.append("feed")
                break
    accounts = [a["id"] for a in connections.list_chat_accounts(conn)]
    if accounts:
        last = conn.execute("SELECT MAX(synced_at) FROM avito_chat WHERE synced_at != '' AND account_id IN (%s)"
                            % ",".join("?" for _ in accounts), accounts).fetchone()[0]
        if _stale(_stamp(last), utc_now + MOSCOW, CHATS_MAX):
            found.append("chats")
    return found


def register(app) -> None:
    @app.route("/health")
    def health():
        try:
            found = problems(get_conn(), now())
        except sqlite3.Error:                                            # a busy or broken base: the watchdog only needs to know
            found = ["db"]
        text = "ok\n"
        if found:
            text = "fail %s\n" % " ".join(found) if _keyed() else "fail\n"
        return Response(text, status=503 if found else 200, mimetype="text/plain", headers={"Cache-Control": "no-store"})


def _keyed() -> bool:
    """The request carries the panel's own health key (compared in constant time); no key on the panel: never."""
    key = str(current_app.config.get("HEALTH_KEY") or "").strip()
    given = request.headers.get("X-Health-Key", "").strip()
    return bool(key) and hmac.compare_digest(given.encode("utf-8"), key.encode("utf-8"))
