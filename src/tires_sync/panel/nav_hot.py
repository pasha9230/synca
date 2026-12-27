"""The «hot» counters of the office's menu (the owner 2026-12-24: «переданные клиенты перестали светиться на уровне раздела»): the new things
someone must take — the clients handed by the points and the B2B clients, the questions of the points, the new B2B orders and requests, the
unread messages. Since the menu of seven sections (#349) an item can stand in a folded section: its section's title shows the sum too.
One source for the menu (base.html), its section titles and the live refresh of notify.js (/tasks/feed): the numbers once per request."""
from __future__ import annotations

import logging
from typing import Callable, Dict

from flask import current_app, session

from . import nav_catalog
from .common import current_user, get_conn, once, own_point

log = logging.getLogger(__name__)

# the key of an item of nav_catalog.SECTIONS -> what it counts; only the red «new» counters (not «ждут ответа», not the draft)
HOT_KEYS = ("handovers", "b2b_referrals", "orders", "b2b", "chats", "team")    # no «Вопросы точек» (removed 2026-12-25)
LIVE_HOT = ("handovers", "b2b_referrals")                     # their marks of the menu are drawn here and kept fresh by notify.js; the others
                                                              # keep their own marks (base.html nav_count) and count in their section's sum


def _counter(key: str) -> Callable[[], int]:
    conn = get_conn()
    if key == "handovers":
        from . import _handovers_new
        return lambda: _handovers_new(conn)
    if key == "b2b_referrals":
        from .. import b2b_referral
        return lambda: once("b2b_referrals_new", lambda: b2b_referral.new_count(conn))
    if key == "orders":
        from . import b2b_new
        return lambda: b2b_new(conn)
    if key == "b2b":
        from . import b2b_requests
        return lambda: b2b_requests(conn)
    if key == "chats":
        from .routes_messenger import office_counts
        return lambda: office_counts().get("all", 0)
    from .routes_team import unread_total
    return unread_total


def _count() -> Dict[str, int]:
    if own_point() is not None or current_user()["role"] in ("point", "client", "driver"):
        return {}
    out = {}
    for key in HOT_KEYS:
        try:
            if not nav_catalog.visible(nav_catalog.BY_KEY[key]):
                continue
            out[key] = int(_counter(key)() or 0)
        except Exception:                                        # noqa: BLE001 - a counter is never worth the page
            log.exception("a hot counter of the menu failed: %s", key)
    return out


def counts() -> Dict[str, int]:
    """{key of an item: N} of the items this person sees (zero ones included, so a script can light them), the office only."""
    return once("nav_hot", _count)


def sections() -> Dict[str, int]:
    """{key of a section: the sum of its items' red counters}: the hot ones and the person's late tasks — the section is folded by default
    (2026-12-27), so what is red inside must be seen on its title. Not in counts(): «(N)» of the tab is only the new."""
    out: Dict[str, int] = {}
    for key, n in counts().items():
        section = nav_catalog.IN_MENU.get(key)
        if section:
            out[section] = out.get(section, 0) + n
    due = live().get("tasks")
    if due and due["red"]:                                       # the item is red only then (base.html nav_count)
        out["team"] = out.get("team", 0) + due["n"]
    return out


def _live() -> Dict[str, dict]:
    if own_point() is not None or current_user()["role"] in ("point", "client", "driver"):
        return {}
    from . import _chat_wait, tasks_counter

    def due() -> dict:
        got = tasks_counter(get_conn(), session["user"], current_app.config["AUTHOR"], False, current_user()["as_point"])
        return {"n": int(got["count"] or 0), "red": bool(got["late"])}
    out = {}
    for key, count in (("chats", lambda: {"n": int(_chat_wait(get_conn()) or 0), "red": False}), ("tasks", due)):
        try:
            if nav_catalog.visible(nav_catalog.BY_KEY[key]):
                out[key] = count()
        except Exception:                                        # noqa: BLE001 - a counter is never worth the page
            log.exception("a counter of the menu failed: %s", key)
    return out


def live() -> Dict[str, dict]:
    """{key of an item: {n, red}} of the numbers that are not «new» but are kept fresh too (2026-12-27): the Avito chats without an answer
    (grey) and the person's tasks late or due today (red when some are late) — the item and its section's title show the same."""
    return once("nav_live", _live)


def register(app) -> None:
    app.jinja_env.globals.update(nav_hot=counts, nav_hot_sec=sections, LIVE_HOT=LIVE_HOT, nav_live=live)


def _short(text, size: int = 100) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[:size - 1] + "…"


def feed_items(conn, login: str) -> list:
    """The items notify.js rings for (/tasks/feed, the owner 2026-12-24): every client handed over and not taken yet — by a point
    (chat_handover) to who works «Переданные точками», by a B2B client (b2b_referral) to who sees «Передачи клиентов B2B». One key per
    handover: it rings once, in one tab. The person's «Переданные клиенты: звук» off — the items are quiet (no sound, no notification)."""
    from .. import office_notify
    hot = counts()
    quiet = not office_notify.hot_sound(conn, login)
    items = []
    if "handovers" in hot:
        for r in conn.execute("SELECT id, point_name, need FROM chat_handover WHERE outcome = '' AND taken_at IS NULL ORDER BY id DESC LIMIT 50"):
            items.append({"key": "handover-%d" % r[0], "title": "Точка передала клиента" + (": " + _short(r[1], 40) if r[1] else ""),
                          "text": _short(r[2]) or "Откройте «Переданные точками» и возьмите клиента", "href": "/handovers"})
    if "b2b_referrals" in hot:
        for r in conn.execute("SELECT id, name, need FROM b2b_referral WHERE status = 'new' ORDER BY id DESC LIMIT 50"):
            items.append({"key": "referral-%d" % r[0], "title": "B2B-клиент передал клиента" + (": " + _short(r[1], 40) if r[1] else ""),
                          "text": _short(r[2]) or "Откройте «Передачи клиентов B2B»", "href": "/b2b/referrals"})
    if quiet:
        for item in items:
            item["quiet"] = True
    return items
