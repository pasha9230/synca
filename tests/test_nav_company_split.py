"""«Компания» разнесена (the owner 2026-12-24, the structure step 4; plans/2026-12-24-structure-audit.md, finding 4 and 6): /settings held
the feed's settings — it is «Товар и цены ⚙ → Каналы и выгрузка → Остатки и публикация фида» (the same page and form); the distribution is
over Avito's addresses, not our points; «Расходы Авито» left the stub tab «Условия поставщика» for ⚙ «Деньги и отчёты» (/economics/terms
leads there). «Настройки (общие)» start with «Журнал»; «Компания: реквизиты» leads to the seller's details. Rights and values as before."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import store, users
from tires_sync import terms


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


def gear_links(html):
    return set(re.findall(r'<a class="gear-row" href="([^"]+)"', html))


def test_the_feed_settings_are_in_the_gear_of_goods(app):
    c = owner(app)
    html = c.get("/settings").get_data(as_text=True)
    assert "<title>Остатки и публикация фида" in html and 'action="/settings/draft"' in html          # the same form
    assert "Распределение по адресам Авито" in html and "Распределение по точкам" not in html
    assert "Товар и цены ⚙" in html                                                               # a page of ⚙ «Товар и цены»
    goods = gear_links(c.get("/settings/section/goods").get_data(as_text=True))
    assert {"/settings", "/settings#distribution"} <= goods
    assert "/settings#distribution" not in gear_links(c.get("/settings/section/stock").get_data(as_text=True))


def test_the_general_settings_start_with_the_journal_and_have_no_company(app):
    c = owner(app)
    html = c.get("/history").get_data(as_text=True)
    side = html[html.index('<aside class="sidebar"'):html.index("</aside>")]
    assert re.search(r'<nav class="sb-group sb-under"><a class="sb-link[^"]*" href="/history">', side)
    menu = html[html.index('<nav class="snav"'):].split("</nav>")[0]
    assert ">Компания</a>" not in menu and 'href="/settings"' not in menu


def test_the_costs_of_avito_are_in_the_gear_of_money_and_the_stub_tab_is_gone(app):
    c = owner(app)
    got = c.get("/economics/terms")
    assert got.status_code == 302 and got.headers["Location"].endswith("/economics/avito-costs")
    html = c.get("/economics/avito-costs").get_data(as_text=True)
    assert 'action="/economics/params"' in html and "Деньги и отчёты ⚙" in html and 'href="/settings/calc-terms"' in html
    assert 'href="/economics/terms"' not in c.get("/economics").get_data(as_text=True)              # no stub tab
    assert "/economics/avito-costs" in gear_links(c.get("/settings/section/money").get_data(as_text=True))
    c.post("/economics/params", data={"csrf": "tok", "fee_pct": "4", "promo_pct": "1"})
    conn = store.connect(app.config["DB_PATH"])
    assert terms.get_params(conn) == {"fee_pct": 4.0, "promo_pct": 1.0}
    conn.close()


@pytest.mark.parametrize("role", ["chats", "viewer"])
def test_the_rights_are_as_before(app, role):
    c = as_role(app, "x" + role, role)
    assert c.get("/economics/avito-costs").status_code == c.get("/economics").status_code


@pytest.mark.parametrize("query, href", [("компания", "/settings"), ("порог остатка", "/settings"), ("распределение по точкам", "/settings#distribution"),
                                         ("расходы авито", "/economics/avito-costs"), ("реквизиты компании", "/orders/settings/receipt"), ("условия поставщика", "/economics/avito-costs")])
def test_the_search_finds_them_by_the_old_names(app, query, href):
    hits = [i for g in owner(app).get("/search.json", query_string={"q": query}).get_json()["groups"] for i in g["items"]]
    assert href in [i["url"] for i in hits], (query, hits)


def test_the_old_addresses_open(app):
    c = owner(app)
    for url in ("/settings", "/economics/terms", "/economics/avito-costs", "/orders/settings/receipt", "/economics"):
        assert c.get(url, follow_redirects=True).status_code == 200, url
