"""«Роли и права» and «Пользователи» fit the window (the coordinator 2026-12-27: at 1210 px, beside the two menus, the links of a person ran out
of the card «Люди»): nothing runs out of its card and the page never scrolls sideways; a wide table scrolls in its own box only. A browser
test: skipped where Playwright or a Chromium is not installed."""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime

import pytest

from panel_helpers import make_app
from test_custom_roles import NOW, PASSWORD, _owner_client, conn_of
from tires_sync import order_points as points, roles, users

sync_api = pytest.importorskip("playwright.sync_api")

CHROMIUM = "/opt/pw-browsers/chromium"                   # as in test_point_card_width.py
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
WIDTHS = (375, 768, 1024, 1210, 1280, 1440)
PAGES = ("/settings/roles", "/settings/roles?role=chats", "/settings/roles?tab=compare", "/settings/roles?tab=journal", "/users", "/users?tab=points", "/users?tab=invites")
LISTS = ("/users", "/users?tab=points")
# what sticks out of its card, except inside a box that scrolls by itself
OUT = """() => [...document.querySelectorAll('.page .card')].flatMap(card => { const edge = card.getBoundingClientRect().right;
  return [...card.querySelectorAll('*')].filter(e => { if (!e.offsetParent) return false;
    for (let p = e.parentElement; p && p !== card; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowX)) return false;
    const b = e.getBoundingClientRect(); return b.width && b.right > edge + 1; }).map(e => e.className + ': ' + e.textContent.trim().slice(0, 30)); })"""
WIDE = """() => Math.max(...[...document.querySelectorAll('.uh-list .table-x')].map(e => e.scrollWidth - e.clientWidth), 0)"""


@pytest.fixture
def served(tmp_path, monkeypatch):
    from werkzeug.serving import make_server
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    app = make_app(tmp_path, NOW=lambda: datetime.fromisoformat(NOW))
    conn = conn_of(app)
    pid = points.save_point(conn, {"name": "Точка на Примерной улице", "manager_name": "А", "channel": "panel"})
    senior = roles.create(conn, "Старший менеджер по чатам и заказам", "chats", NOW, "owner")
    users.add_user(conn, "konstantin.example", PASSWORD, NOW, role="chats", role_id=senior, display_name="Константин Длиннофамильный")
    users.add_user(conn, "viewer1", PASSWORD, NOW, role="viewer", display_name="Анна")
    users.add_user(conn, "point.manager", PASSWORD, NOW, role="point", point_id=pid, display_name="Менеджер Примерный")
    for login in ("konstantin.example", "point.manager"):
        conn.execute("INSERT INTO panel_login_log (at, login, ok, ip, agent) VALUES (?,?,1,'192.0.2.111',?)", (NOW, login, AGENT))
    conn.commit()
    client = _owner_client(app)
    client.get("/")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_port, client.get_cookie("session").value
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = None
        for options in ({"executable_path": CHROMIUM} if os.path.exists(CHROMIUM) else {}, {"channel": "chrome"}):
            try:
                b = p.chromium.launch(**options)
                break
            except Exception as err:                                        # noqa: BLE001 - no browser on this machine
                why = err
        if b is None:
            pytest.skip("no Chromium: %s" % why)
        yield b
        b.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_the_people_and_the_roles_fit_the_window(served, browser, width):
    base, cookie = served
    ctx = browser.new_context(viewport={"width": width, "height": 860})
    ctx.add_cookies([{"name": "session", "value": cookie, "domain": "127.0.0.1", "path": "/"}])
    page = ctx.new_page()
    try:
        for url in PAGES:
            assert page.goto(base + url).status == 200
            assert page.evaluate("Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)") <= width, (width, url)
            assert page.locator(".page .card").count() and page.evaluate(OUT) == [], (width, url)
            if url in LISTS and width >= 1210:
                assert page.evaluate(WIDE) <= 1, (width, url)                 # the list of the people needs no scrolling beside the menus
        page.goto(base + "/settings/roles")
        row = page.locator("[data-person='konstantin.example']")
        assert row.locator("select[name=role]").is_visible() and row.locator(".rl-links a").count() == 2
    finally:
        ctx.close()
