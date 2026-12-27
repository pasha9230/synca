"""«Деньги и отчёты» in two groups (the owner 2026-12-24, the structure step 5; plans/2026-12-24-structure-audit.md, finding 5 and table В):
«Деньги» and «Отчёты» headings inside the section, «Аналитика точек» and «Аналитика B2B» in «Отчёты», the renames of the menu (one «воронка»
only, «Фиды», «Внешний вид»). Only the menu and the names: the addresses, the rights and the money pages are as before."""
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


def money(html):
    side = html[html.index('<aside class="sidebar"'):html.index("</aside>")]
    return re.search(r'<nav class="sb-group(?: is-closed)?" data-sec="money".*?</nav>', side, re.S).group(0)


def test_two_groups_money_then_reports(app):
    sec = money(owner(app).get("/orders").get_data(as_text=True))
    heads = re.findall(r'<div class="sb-sub"[^>]*>([^<]+)</div>', sec)
    assert heads == ["Деньги", "Отчёты"]
    m, r = sec.index(">Деньги</div>"), sec.index(">Отчёты</div>")
    for href in ("/finance/money", "/finance/money/dds", "/points/payouts", "/finance/split", "/finance/report"):
        assert m < sec.index('href="%s"' % href) < r, href
    for href in ("/dashboard", "/analytics", "/economics", "/economics/ads", "/orders/report", "/points/payouts/analytics", "/b2b/analytics"):
        assert sec.index('href="%s"' % href) > r, href
    assert "Продажи и этапы" in sec and "Продажи и воронка" not in sec


def test_a_chat_manager_sees_only_the_reports_heading(app):
    sec = money(as_role(app, "masha", "chats").get("/orders").get_data(as_text=True))
    assert re.findall(r'<div class="sb-sub"[^>]*>([^<]+)</div>', sec) == ["Отчёты"]


def test_the_reports_light_their_own_item(app):
    c = owner(app)
    for url in ("/points/payouts/analytics", "/b2b/analytics"):
        sec = money(c.get(url).get_data(as_text=True))
        assert re.search(r'class="sb-link[^"]*is-active[^"]*" href="%s"' % re.escape(url), sec), url


def test_the_renames(app):
    c = owner(app)
    assert "<h1>Продажи и этапы" in c.get("/analytics").get_data(as_text=True)
    assert "<h1>Внешний вид</h1>" in c.get("/ui-new").get_data(as_text=True)
    goods = c.get("/feeds").get_data(as_text=True)
    assert re.search(r'href="/feeds"[^>]*>.*?Фиды</a>', goods, re.S) and "Фиды Авито" not in goods[goods.index('<aside'):goods.index('</aside>')]
    assert ">Воронка объявлений Авито</a>" in c.get("/economics").get_data(as_text=True)


@pytest.mark.parametrize("query, href", [("продажи и воронка", "/analytics"), ("фиды авито", "/feeds"), ("аналитика точек", "/points/payouts/analytics")])
def test_the_search_finds_them_by_the_old_names(app, query, href):
    hits = [i for g in owner(app).get("/search.json", query_string={"q": query}).get_json()["groups"] for i in g["items"]]
    assert href in [i["url"] for i in hits], (query, hits)


def test_the_old_addresses_open(app):
    c = owner(app)
    for url in ("/finance/money", "/finance/money/card", "/finance/money/dds", "/finance/ledger", "/finance", "/points/payouts", "/finance/split",
                "/finance/report", "/dashboard", "/analytics", "/economics", "/economics/funnel", "/economics/ads", "/orders/report",
                "/points/payouts/analytics", "/b2b/analytics", "/feeds", "/ui-new"):
        assert c.get(url, follow_redirects=True).status_code == 200, url
