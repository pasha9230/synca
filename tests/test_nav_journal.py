"""«Журнал» (the owner 2026-12-24, the structure step 2; plans/2026-12-24-structure-audit.md, finding 1): the former «История» —
who did what, the versions and the rollback, the state of the system — stands right under «Компания» in «Настройки
(общие)» and «Главная» has «Что произошло» and «Состояние системы». The pages, their addresses and their rights are as before;
the search finds it by the old name."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import store, users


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


def inner_menu(html):
    return html[html.index('<nav class="snav"'):].split("</nav>")[0]


def test_the_journal_stands_high_in_the_general_settings(app):
    c = owner(app)
    html = c.get("/history").get_data(as_text=True)
    links = re.findall(r'<a class="i[^"]*" href="([^"]+)"[^>]*>([^<]+)</a>', inner_menu(html))
    assert links[0] == ("/history", "Журнал"), links[:3]                  # step 4: the first (no «Компания»: the feed's page went to «Товар и цены ⚙»)
    assert "История" not in [t for _, t in links]
    page = c.get("/history").get_data(as_text=True)
    assert "<title>Журнал · Tires Sync" in page and '<a class="i on" href="/history" aria-current="page">Журнал</a>' in page


def test_the_home_page_leads_to_what_happened(app):
    html = owner(app).get("/").get_data(as_text=True)
    head = html[html.index('<header class="page-head">'):html.index("</header>")]
    assert re.search(r'href="/history" data-home-journal>.*?Что произошло</a>', head)
    assert re.search(r'href="/history/system" data-home-journal>.*?Состояние системы</a>', head)


@pytest.mark.parametrize("role", ["chats", "viewer"])
def test_the_rights_are_as_before(app, role):
    c = as_role(app, "x" + role, role)
    assert c.get("/history").status_code == 403 and c.get("/history/system").status_code == 403
    html = c.get("/").get_data(as_text=True)
    head = html[html.index('<header class="page-head">'):html.index("</header>")]
    assert 'href="/history"' not in head and "/history/system" not in head
    assert 'href="/history/ads" data-home-journal' in head                                         # what they open: «События позиций»
    page = c.get("/history/ads").get_data(as_text=True)
    assert '<a class="i on" href="/history/ads" aria-current="page">Журнал</a>' in page


@pytest.mark.parametrize("query", ["журнал", "история", "что произошло"])
def test_the_search_finds_it_by_the_new_and_the_old_name(app, query):
    hits = [i for g in owner(app).get("/search.json", query_string={"q": query}).get_json()["groups"] for i in g["items"]]
    assert "/history" in [i["url"] for i in hits], (query, hits)


def test_the_old_addresses_open(app):
    c = owner(app)
    for url in ("/history", "/history/ads", "/history/catalog", "/history/points", "/points/history", "/history/system", "/settings"):
        assert c.get(url, follow_redirects=True).status_code == 200, url
