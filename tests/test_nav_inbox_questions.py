"""«Вопросы точек и бота» (the owner 2026-12-24, the structure step 1; plans/2026-12-24-structure-audit.md, finding 3): /orders/inbox is
not «Входящие заказы» — it holds the questions of the points' managers to the VK bot, their disputed commands and the messages to clients
that did not go. Named by what it is, it stands in «Продажи и клиенты» next to the chats; «Автоответы бота» moved to ⚙ «Продажи и клиенты»
(/orders/inbox/answers). The addresses, the forms and the rights are as before; the search finds it by the old names."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import order_manager, store, users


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


def as_role(app, login_name, role):
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, login_name, "длинный-пароль-1", "2026-10-01T10:00:00", role=role)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = login_name, store.get_session_epoch(conn, login_name), "tok"
    conn.close()
    return c


def menu_of(html, sec):
    side = html[html.index('<aside class="sidebar"'):html.index("</aside>")]
    m = re.search(r'<nav class="sb-group" data-sec="%s".*?</nav>' % sec, side, re.S)
    return m.group(0) if m else ""


def test_it_is_named_by_what_it_is_and_stands_in_sales_next_to_the_chats(app):
    c = owner(app)
    html = c.get("/orders/inbox").get_data(as_text=True)
    assert "<h1>Вопросы точек и бота</h1>" in html and "<title>Вопросы точек и бота" in html
    sales, orders = menu_of(html, "sales"), menu_of(html, "orders")
    assert 'href="/orders/inbox"' in sales and "Вопросы точек" in sales and 'href="/orders/inbox"' not in orders
    assert sales.index('href="/chats"') < sales.index('href="/orders/inbox"') < sales.index('href="/clients"')
    assert re.search(r'class="sb-link[^"]*is-active[^"]*" href="/orders/inbox"', sales)          # its item lit
    assert "Входящие" not in sales + orders


def test_the_auto_answers_live_in_the_gear_of_sales_and_work_as_before(app):
    c = owner(app)
    page = c.get("/orders/inbox").get_data(as_text=True)
    assert 'action="/orders/inbox/answers/add"' not in page and 'href="/orders/inbox/answers"' in page     # only the way there
    gear = c.get("/settings/section/sales").get_data(as_text=True)
    assert 'href="/orders/inbox/answers"' in gear and "Автоответы бота точкам" in gear
    resp = c.post("/orders/inbox/answers/add", data={"csrf": "tok", "keywords": "график", "answer": "С 9 до 21"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/orders/inbox/answers")
    html = c.get("/orders/inbox/answers").get_data(as_text=True)
    assert "<b>график</b> → С 9 до 21" in html and 'action="/orders/inbox/answers/add"' in html
    assert "Автоответы бота точкам" in html and "Продажи и клиенты ⚙" in html                    # a page of ⚙ «Продажи»
    conn = store.connect(app.config["DB_PATH"])
    answer = order_manager.list_bot_answers(conn)[0]
    assert not answer["enabled"]                                                                 # a new one is off, as before
    c.post("/orders/inbox/answers/%d/toggle" % answer["id"], data={"csrf": "tok"})
    assert order_manager.list_bot_answers(conn)[0]["enabled"]
    assert "включено 1 из 1" in c.get("/orders/inbox").get_data(as_text=True)
    conn.close()


def test_the_rights_are_as_before(app):
    conn = store.connect(app.config["DB_PATH"])
    order_manager.add_bot_answer(conn, "график", "С 9 до 21")
    conn.commit()
    conn.close()
    c = as_role(app, "manager1", "chats")
    page = c.get("/orders/inbox").get_data(as_text=True)
    assert owner(app).get("/orders/inbox").status_code == 200
    assert "data-bot-answers-ro" in page and "<b>график</b> → С 9 до 21" in page               # still seen, read-only, as before
    assert 'href="/orders/inbox/answers"' not in page and 'action="/orders/inbox/answers' not in page
    assert c.get("/orders/inbox/answers").status_code == 403
    viewer = as_role(app, "viewer1", "viewer")
    assert viewer.post("/orders/inbox/answers/add", data={"csrf": "tok", "keywords": "a", "answer": "b"}).status_code == 403


@pytest.mark.parametrize("query", ["входящие", "входящие заказы", "вопросы точек", "автоответы"])
def test_the_search_finds_it_by_the_new_and_the_old_names(app, query):
    c = owner(app)
    hits = [i for g in c.get("/search.json", query_string={"q": query}).get_json()["groups"] for i in g["items"]]
    urls = [i["url"] for i in hits]
    assert "/orders/inbox" in urls or "/orders/inbox/answers" in urls, (query, urls)
    if query == "входящие заказы":
        assert any(i["url"] == "/orders/inbox" and "было:" in i["subtitle"] for i in hits)


def test_the_old_addresses_open(app):
    c = owner(app)
    for href in ("/orders/inbox", "/orders/inbox/answers", "/orders", "/settings/section/sales"):
        assert c.get(href).status_code == 200, href
