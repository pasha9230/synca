"""«Товар и цены → Цены и наценки Авито» (the owner 2026-12-23, the navigation step 6; plans/2026-12-23-nav-inventory.md §4.6): only the
way in moves — the list of the Avito accounts with links to where their prices live; the pages, their forms and their rights are as before.
«Подключения → аккаунт» says on its tabs «Цены и наценки», «Бренды» that they moved; the search finds the place by its new and old name."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import connections, store, users


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def app(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    if not connections.list_accounts(conn):
        connections.create_account(conn, "Второй", "2026-10-07T10:00:00", "owner")
        conn.commit()
    app.config["ACC"] = connections.list_accounts(conn)[0]["id"]
    conn.close()
    return app


def owner(app):
    c = app.test_client()
    login(c)
    return c


def as_role(app, login_name, role):
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, login_name, "длинный-пароль-1", "2026-10-01T10:00:00", role=role)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = login_name, store.get_session_epoch(conn, login_name), "tok"
    conn.close()
    return c


def goods_menu(html):
    side = html[html.index('<aside class="sidebar"'):html.index("</aside>")]
    m = re.search(r'<nav class="sb-group(?: is-closed)?" data-sec="goods".*?</nav>', side, re.S)
    return m.group(0) if m else ""


def test_the_administrator_opens_the_prices_of_every_account_from_goods(app):
    acc = app.config["ACC"]
    resp = owner(app).get("/prices/avito")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert 'href="/prices/avito"' in goods_menu(html) and "Цены и наценки Авито" in goods_menu(html)
    assert re.search(r'class="sb-link[^"]*is-active[^"]*" href="/prices/avito"', goods_menu(html))   # its item lit
    for href in ("/settings/channels/avito-%d?tab=terms" % acc, "/settings/channels/avito-%d?tab=export" % acc,
                 "/connections/avito/%d#tab-price" % acc, "/connections/avito/%d#tab-addr" % acc, "/connections/avito/%d#tab-stock" % acc):
        assert 'href="%s"' % href in html, href
    assert "<form" not in html[html.index("<h1>Цены и наценки Авито"):]          # only the way in: nothing is saved here


def test_the_pages_it_leads_to_are_as_before_and_say_where_they_moved(app):
    acc = app.config["ACC"]
    c = owner(app)
    page = c.get("/connections/avito/%d" % acc).get_data(as_text=True)
    assert 'action="/connections/accounts/%d/pricing"' % acc in page             # the forms stay on the account's page
    assert 'action="/connections/accounts/%d/price-push"' % acc in page
    for pane in ("brands", "price"):
        part = page[page.index('id="pane-%s"' % pane):]
        part = part[:part.index('class="acc-pane"', 10)]
        assert "Перенесено в «Товар и цены»" in part and 'href="/prices/avito"' in part, pane
    for pane in ("main", "conn"):                                                 # the keys and the phone stay without the note
        part = page[page.index('id="pane-%s"' % pane):]
        nxt = part.find('class="acc-pane"', 10)
        assert "Перенесено в «Товар и цены»" not in (part[:nxt] if nxt > 0 else part), pane
    assert c.get("/settings/channels/avito-%d?tab=terms" % acc).status_code == 200
    assert c.get("/connections/avito").status_code == 302                         # the old addresses still open


def test_the_partner_sees_it_as_before_without_the_forms_of_connections(app):
    acc = app.config["ACC"]
    c = as_role(app, "petya", "partner")
    html = c.get("/prices/avito").get_data(as_text=True)
    assert "Цены и наценки Авито" in goods_menu(html)
    assert "?tab=terms" in html and "/connections/avito/%d#tab-price" % acc in html
    page = c.get("/connections/avito/%d" % acc).get_data(as_text=True)              # opens by GET as before
    assert 'action="/connections/accounts/%d/pricing"' % acc not in page          # its forms: «менять подключения» only, as before


@pytest.mark.parametrize("role", ["chats", "viewer"])
def test_a_manager_and_a_viewer_neither_see_nor_open_it(app, role):
    c = as_role(app, "x" + role, role)
    html = c.get("/catalog").get_data(as_text=True)
    assert "/prices/avito" not in html
    assert c.get("/prices/avito").status_code == 403


def test_the_search_finds_it_by_the_new_and_the_old_name(app):
    c = owner(app)
    for query in ("цены и наценки авито", "наценки авито", "подключения цены и наценки"):
        hits = [i for g in c.get("/search.json", query_string={"q": query}).get_json()["groups"] for i in g["items"]]
        urls = [i["url"] for i in hits]
        assert "/prices/avito" in urls and urls.count("/prices/avito") == 1, query
    hits = [i for g in c.get("/search.json", query_string={"q": "подключения цены и наценки"}).get_json()["groups"] for i in g["items"]]
    assert any(i["url"] == "/prices/avito" and "было:" in i["subtitle"] for i in hits)
    hits = [i for g in as_role(app, "vv", "viewer").get("/search.json", query_string={"q": "наценки авито"}).get_json()["groups"]
            for i in g["items"]]
    assert "/prices/avito" not in [i["url"] for i in hits]


def test_the_gear_of_goods_leads_there(app):
    html = owner(app).get("/settings/section/goods").get_data(as_text=True)
    assert 'href="/prices/avito"' in html and "Цены и наценки Авито" in html
    assert html.index("Цены и наценки Авито") < html.index("Общие бренды и наценки")
