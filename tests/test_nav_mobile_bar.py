"""The bottom bar of a phone (the owner 2026-12-23, the navigation step 8; plans/2026-12-23-nav-inventory.md): the office sees «Главная»,
the first three of its «Избранное» (empty — «Заказы», «Чаты», «Каталог» of what the role may open) and «Ещё», which opens the same menu
(data-mnav, app.js). The counters are the menu's own. A point, a driver and a client keep their own bars as they were."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import store, user_prefs, users
from tires_sync.panel import favorites


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def owner(app):
    c = app.test_client()
    login(c)
    return c


def as_role(app, name, role, point_id=None):
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, name, "длинный-пароль-1", "2026-10-01T10:00:00", role=role, point_id=point_id)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = name, store.get_session_epoch(conn, name), "tok"
    conn.close()
    return c


def bar(html):
    """The office's bar: [(href, name, lit)] and whether «Ещё» is there; None — no office's bar."""
    if "mbn-office" not in html:
        return None
    block = html[html.index('class="mobile-bottom-nav mbn-office"'):]
    block = block[:block.index("</nav>")]
    links = [(m.group(1), m.group(3), bool(m.group(2)))
             for m in re.finditer(r'<a href="([^"]+)"( aria-current="page")?>.*?<span class="mbn-t">([^<]+)</span></a>', block, re.S)]
    return links, 'data-mnav aria-label="Ещё' in block


def test_empty_favorites_give_the_defaults_and_home_and_more(app):
    links, more = bar(owner(app).get("/").get_data(as_text=True))
    assert [(h, t) for h, t, _ in links] == [("/", "Главная"), ("/orders", "Заказы"), ("/chats", "Чаты"), ("/catalog", "Каталог")]
    assert [on for _, _, on in links] == [True, False, False, False]
    assert more


def test_the_first_three_of_favorites_in_their_order_and_the_page_lit(app):
    c = owner(app)
    conn = store.connect(app.config["DB_PATH"])
    user_prefs.put(conn, "owner", favorites.KEY, ["calls", "clients", "orders", "chats"], "2026-12-23T10:00:00")
    conn.close()
    links, _ = bar(c.get("/orders").get_data(as_text=True))
    assert [h for h, _, _ in links] == ["/", "/calls", "/clients", "/orders"]
    assert [h for h, _, on in links if on] == ["/orders"]


def test_a_role_without_the_rights_gets_only_what_it_may_open(app):
    c = as_role(app, "olya", "chats")
    html = c.get("/").get_data(as_text=True)
    links, more = bar(html)
    for href, _, _ in links[1:]:
        assert c.get(href).status_code == 200, href
    assert more


def test_the_counter_is_the_menus_own(app, monkeypatch):
    from tires_sync import b2b_orders
    monkeypatch.setattr(b2b_orders, "fresh", lambda conn: [1, 2, 3])
    html = owner(app).get("/").get_data(as_text=True)
    block = html[html.index("mbn-office"):]
    block = block[:block.index("</nav>")]
    assert re.search(r'href="/orders".*?<span class="sb-count sb-count--red" data-nav-b2b[^>]*>3</span>', block, re.S)
    assert 'id="navpend"' not in block and html.count('id="navpend"') == 1          # one id: the menu keeps it


def test_a_point_keeps_its_page_without_any_bar(app):
    from tires_sync import order_points
    conn = store.connect(app.config["DB_PATH"])
    pid = order_points.save_point(conn, {"name": "Точка-1", "manager_name": "А", "channel": "panel"})
    conn.close()
    html = as_role(app, "pt1", "point", point_id=pid).get("/", follow_redirects=True).get_data(as_text=True)
    assert "mobile-bottom-nav" not in html


@pytest.mark.parametrize("role", ["client", "driver"])
def test_a_client_or_a_driver_keeps_the_old_bar(app, role):
    html = as_role(app, "someone", role).get("/", follow_redirects=True).get_data(as_text=True)
    assert bar(html) is None


def test_the_css_hides_it_on_a_computer_and_gives_the_more_button_44px():
    from pathlib import Path
    css = (Path(__file__).resolve().parents[1] / "src/tires_sync/panel/static/office-mobile.css").read_text(encoding="utf-8")
    phone = css[css.index("@media (max-width:760px)"):]
    assert ".mbn-office button{" in phone and "min-height:56px" in phone[phone.index(".mbn-office button{"):][:300]
    assert ".mbn-office" not in css[:css.index("@media")]
