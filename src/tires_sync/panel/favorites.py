"""«Избранное» (the owner 2026-12-23, the navigation, step 7): the places of the panel a person pins for himself — a star in the top bar
of a page, or «Добавить» on «Главной». Kept in the person's own settings (user_prefs, the key KEY: the keys of nav_catalog.PLACES in
their order), no table of its own. At most MAX. A place shows only while the person may open it (nav_catalog.visible): a right taken
away hides it, nothing is deleted. The office only: a point, a driver and a client have their own panels.

`items()` is the one list for the pages: «Главная» now, the bottom bar of a phone later (step 8)."""
from __future__ import annotations

from typing import List, Optional

from flask import request

from .. import user_prefs
from . import nav_catalog
from .common import current_user, get_conn, now_iso

KEY = "nav.fav"
MAX = 8
SECTION_ICON = {"home": "home", "sales": "chat", "orders": "clipboard", "goods": "tire", "stock": "layers", "money": "report",
                "team": "check", "general": "sliders"}


class FavoriteError(ValueError):
    """The place cannot be pinned (unknown, not the person's, already there, the list is full)."""


def _office() -> bool:
    return current_user()["role"] not in ("point", "client", "driver") and not current_user().get("acting")


def _icons() -> dict:
    return {key: icon for _, rows in nav_catalog.SECTIONS for key, _, icon, _ in rows}


def _short() -> dict:
    return {key: short for _, rows in nav_catalog.SECTIONS for key, short, _, _ in rows if short}


def pinnable() -> List[nav_catalog.Place]:
    """The places that may be pinned, in the order of the description: the pages and the actions with an address of their own (not
    «Предоплата», which is a button of an order's card and opens «Заказы»), the person may open."""
    pages = {p.href for p in nav_catalog.PLACES if p.kind == "page"}
    return [p for p in nav_catalog.PLACES if p.key != "home" and (p.kind == "page" or p.href not in pages) and nav_catalog.visible(p)]


def keys(conn, login: str) -> List[str]:
    """The keys saved, as saved (the ones no longer known dropped)."""
    saved = user_prefs.get(conn, login, KEY, [])
    if not isinstance(saved, list):
        return []
    out = []
    for key in saved:
        if isinstance(key, str) and key in nav_catalog.BY_KEY and key not in out:
            out.append(key)
    return out[:MAX]


def items(conn=None, login: Optional[str] = None) -> List[dict]:
    """The person's «Избранное» in its order: [{key, title, href, icon}] — only the places he may open now. Empty for a point, a
    driver, a client and the office working as one of them."""
    if not _office():
        return []
    conn = conn or get_conn()
    login = login or current_user()["login"]
    icons, short = _icons(), _short()
    out = []
    for key in keys(conn, login):
        place = nav_catalog.BY_KEY[key]
        if not nav_catalog.visible(place):
            continue
        out.append({"key": key, "title": short.get(key) or place.title, "href": place.href,
                    "icon": icons.get(key) or SECTION_ICON.get(place.menu, "sparkle")})
    return out


def _save(conn, login: str, saved: List[str]) -> None:
    user_prefs.put(conn, login, KEY, saved[:MAX], now_iso())


def add(conn, login: str, key: str) -> None:
    place = nav_catalog.BY_KEY.get(str(key or ""))
    if place is None or place not in pinnable():
        raise FavoriteError("Этот пункт нельзя добавить в избранное.")
    saved = keys(conn, login)
    if key in saved:
        raise FavoriteError("«%s» уже в избранном." % place.title)
    shown = {row["key"] for row in items(conn, login)}
    visible_saved = [k for k in saved if k in shown]
    if len(visible_saved) >= MAX:
        raise FavoriteError("В избранном уже %d пунктов — уберите один, чтобы добавить новый." % MAX)
    # the hidden ones (a right taken away) are kept; only when no room is left for the new one they make it
    _save(conn, login, (saved if len(saved) < MAX else visible_saved) + [key])


def remove(conn, login: str, key: str) -> None:
    _save(conn, login, [k for k in keys(conn, login) if k != key])


def up(conn, login: str, key: str) -> None:
    """One place up (the first ones go to the bottom bar of a phone, step 8)."""
    saved = keys(conn, login)
    shown = [row["key"] for row in items(conn, login)]
    if key in shown and shown.index(key) > 0:                     # above the visible neighbour, never a hidden one
        i, j = saved.index(key), saved.index(shown[shown.index(key) - 1])
        saved[i], saved[j] = saved[j], saved[i]
        _save(conn, login, saved)


def here() -> Optional[dict]:
    """The star of the top bar: the place this page is ({key, title, on, full}), or None (not a place, not the office)."""
    if not _office() or request.method != "GET":
        return None
    path = request.path.rstrip("/") or "/"
    near = [p for p in nav_catalog.PLACES if (p.href.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/") == path]
    if not near:                                                  # most pages: no place, no check of the rights at all
        return None
    allowed = {p.key for p in pinnable()}
    found = [p for p in near if p.key in allowed]
    if not found:
        return None
    found.sort(key=lambda p: (p.key not in nav_catalog.IN_MENU, p.kind != "page"))     # «/b2b»: «Клиенты B2B», not its tab
    place = found[0]
    conn, login = get_conn(), current_user()["login"]
    shown = [row["key"] for row in items(conn, login)]
    return {"key": place.key, "title": place.title, "on": place.key in shown, "full": len(shown) >= MAX}


BAR = 3                                                           # the bottom bar of a phone: «Главная», three, «Ещё»
BAR_DEFAULT = ("orders", "chats", "catalog", "calls")             # «Избранное» empty: these, the ones the person may open


def bar() -> List[dict]:
    """The bottom bar of a phone (the owner 2026-12-23, the navigation step 8): «Главная», the first BAR of «Избранного» (empty — of
    BAR_DEFAULT the ones the person may open), each {key, title, href, icon, on}; the one of this page lit (the longest address it falls
    under, as the menu). Empty for a point, a driver, a client and the office working as one of them: their bars are their own."""
    if not _office():
        return []
    picked = items()[:BAR]
    if not picked:
        icons = _icons()
        for key in BAR_DEFAULT:
            place = nav_catalog.BY_KEY[key]
            if len(picked) < BAR and nav_catalog.visible(place):
                picked.append({"key": key, "title": place.title, "href": place.href, "icon": icons.get(key, "sparkle")})
    out = [{"key": "home", "title": "Главная", "href": "/", "icon": "home"}] + [dict(row) for row in picked]
    path = request.path
    best, lit = 0, None
    for row in out:
        row["on"] = False
        score = nav_catalog._lit(path, row["href"])
        if score > best:
            best, lit = score, row
    if lit:
        lit["on"] = True
    return out
