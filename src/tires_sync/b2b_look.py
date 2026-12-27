"""The look of a B2B client's cabinet (the owner 2026-12-26): the style and the order of the menu, chosen by the client (⚙ next to «Пройти
обзор заново», /shop/look) or by the office working as the client. Kept on the server in the client's card (b2b_client.look, .nav_order:
the login the cabinet runs as — a person of a company point shares its point's look) until somebody changes it. Only the look changes:
every section, button and right stays as it is. A style is a set of CSS variables over the same pages (shop-looks.css), never a copy of
a template."""
from __future__ import annotations

import json
from typing import Dict, List

from . import users

DEFAULT = "classic"
# key, the name the client sees, one line of what it is like. The names are our own: no logo, name or font of another company.
LOOKS = (
    ("classic", "Классик", "Как сейчас: спокойный, привычный"),
    ("air", "Эйр", "Много воздуха: серый фон, лёгкие карточки, крупные заголовки"),
    ("neo", "Нео", "Цветные плашки, крупные фильтры, залитый текущий раздел"),
    ("market", "Маркет", "Витрина: плитка с крупным фото и ценой, яркая кнопка"),
    ("graphite", "Графит", "Тёмная тема: светлый текст на тёмном фоне"),
)
NAMES = {key: name for key, name, _hint in LOOKS}
ORDER_MAX = 40                                     # hrefs kept in the order (the menu has ~15)


def _row(conn, login: str):
    return conn.execute("SELECT look, nav_order FROM b2b_client WHERE login = ?", (users.normalize(login),)).fetchone()


def look(conn, login: str) -> str:
    """The style of the cabinet of `login`: one of LOOKS, the default when nothing (or no longer a known style) is kept."""
    row = _row(conn, login) if login else None
    value = row[0] if row else ""
    return value if value in NAMES else DEFAULT


def order(conn, login: str) -> List[str]:
    """The menu's hrefs in the order the client put them; [] — the default order."""
    row = _row(conn, login) if login else None
    try:
        value = json.loads(row[1]) if row and row[1] else []
    except ValueError:
        return []
    return [str(h) for h in value if isinstance(h, str)][:ORDER_MAX] if isinstance(value, list) else []


def arrange(items: list, kept: List[str]) -> list:
    """The menu `items` (dicts with "href") in the client's order. The places of the sections the client ordered are filled by them in
    that order; a section not in it (a new one, or one switched on later) keeps the place the default order gives it."""
    if not kept:
        return list(items)
    rank = {h: i for i, h in enumerate(kept)}
    known = sorted((it for it in items if it.get("href") in rank), key=lambda it: rank[it["href"]])
    out, take = [], iter(known)
    for it in items:
        out.append(next(take) if it.get("href") in rank else it)
    return out


def _write(conn, login: str, field: str, value: str, now: str, author: str) -> None:
    # the look is no change of the card: «изменено» of the card (updated_at/by) stays the office's last edit; the journal has the look
    conn.execute("INSERT INTO b2b_client (login, %s, updated_at, updated_by) VALUES (?, ?, ?, ?) ON CONFLICT (login) DO UPDATE SET "
                 "%s = excluded.%s" % (field, field, field), (users.normalize(login), value, now, author))


def set_look(conn, login: str, key: str, now: str, author: str) -> bool:
    """Keep the style `key` for `login`; journal «b2b_look_changed» (было → стало). False — not a style, or already so."""
    from . import b2b_clients
    if key not in NAMES:
        return False
    was = look(conn, login)
    if was == key:
        return False
    _write(conn, login, "look", key, now, author)
    b2b_clients._audit(conn, now, author, "b2b_look_changed", {"login": users.normalize(login), "was": NAMES[was], "now": NAMES[key]})
    conn.commit()
    return True


def move(conn, login: str, shown: List[str], href: str, step: int, now: str, author: str, label: str = "") -> bool:
    """Move the section `href` of the menu the client sees (`shown`, in its order now) one place up (step −1) or down (+1); journal
    «b2b_nav_moved». False — not in the menu or already at the edge."""
    from . import b2b_clients
    if href not in shown or step not in (-1, 1):
        return False
    at = shown.index(href)
    to = at + step
    if not 0 <= to < len(shown):
        return False
    new = list(shown)
    new[at], new[to] = new[to], new[at]
    rest = [h for h in order(conn, login) if h not in new]           # a section hidden now keeps its kept place at the end
    _write(conn, login, "nav_order", json.dumps((new + rest)[:ORDER_MAX], ensure_ascii=False), now, author)
    b2b_clients._audit(conn, now, author, "b2b_nav_moved", {"login": users.normalize(login), "href": href, "label": label, "up": step < 0})
    conn.commit()
    return True


def reset(conn, login: str, now: str, author: str) -> bool:
    """Back to the default style and order; journal «b2b_look_reset». False — nothing was changed."""
    from . import b2b_clients
    if look(conn, login) == DEFAULT and not order(conn, login):
        return False
    conn.execute("UPDATE b2b_client SET look = '', nav_order = '' WHERE login = ?", (users.normalize(login),))
    b2b_clients._audit(conn, now, author, "b2b_look_reset", {"login": users.normalize(login)})
    conn.commit()
    return True


def choices(conn, login: str) -> List[Dict[str, object]]:
    """The styles for the page: key, name, hint, chosen."""
    now = look(conn, login)
    return [{"key": k, "name": n, "hint": h, "on": k == now} for k, n, h in LOOKS]
