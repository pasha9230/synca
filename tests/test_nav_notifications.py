"""«Настройки (общие) → Уведомления» (the owner 2026-12-24, the structure step 3; plans/2026-12-24-structure-audit.md, finding 2): who
gets what — the critical news first — on one page instead of five places. Only shown: every block leads to the page where the value lives;
the addresses, the forms, the rights and the sending are as before."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import connections, critical, store, users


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


def block(html, key):
    part = html[html.index('data-notif="%s"' % key):]
    return part[:part.index("</section>")]


def test_an_empty_panel_says_the_critical_news_reach_no_telegram(app):
    html = owner(app).get("/settings/notifications").get_data(as_text=True)
    crit = block(html, "critical")
    assert "чат не указан" in crit and "в главный чат критичное не приходит" in crit and 'href="/connections/telegram"' in crit
    assert "Сбои по заказу" in crit and "ответственного за заказ" in crit                         # forward_red: the person's own chat
    assert html.index('data-notif="critical"') < html.index('data-notif="orders"')                  # the critical news first
    for href in ("/settings/notify/channels", "/settings/notify#mine-notify", "/settings/notify#points-notify", "/connections/bots",
                 "/connections/vk"):
        assert 'href="%s"' % href in html, href
    assert "<form" not in html[html.index("<h1>"):]                                                # nothing is saved here


def test_it_shows_who_gets_the_critical_news(app):
    conn = store.connect(app.config["DB_PATH"])
    connections.set_config(conn, "telegram", 0, {"chat_id": "100200300"}, "2026-12-24T10:00:00", "owner")
    critical.set_user_vk(conn, "owner", "555666", "2026-12-24T10:00:00", "owner")
    conn.commit()
    conn.close()
    crit = block(owner(app).get("/settings/notifications").get_data(as_text=True), "critical")
    assert "чат …0300" in crit and "100200300" not in crit                                          # only the last digits
    assert "в главный чат критичное не приходит" in crit                                         # a chat without a readable bot: nothing goes
    assert re.search(r"<li>owner — Telegram: .*?ВК <span class=\"badge badge--ok\">указан</span>", crit)
    assert "555666" not in crit


def test_it_is_in_the_general_settings_and_the_notify_pages_lead_there(app):
    c = owner(app)
    html = c.get("/settings/notifications").get_data(as_text=True)
    menu = html[html.index('<nav class="snav"'):].split("</nav>")[0]
    assert '<a class="i on" href="/settings/notifications" aria-current="page">Уведомления</a>' in menu
    for url in ("/settings/notify", "/settings/notify/channels"):
        page = c.get(url).get_data(as_text=True)
        assert 'href="/settings/notifications"' in page and "Кто что получает" in page, url
    assert 'href="/settings/notifications"' in c.get("/connections/telegram").get_data(as_text=True)


@pytest.mark.parametrize("role", ["chats", "viewer"])
def test_the_rights_are_as_the_notify_pages(app, role):
    c = as_role(app, "x" + role, role)
    assert c.get("/settings/notifications").status_code == c.get("/settings/notify/channels").status_code


@pytest.mark.parametrize("query", ["уведомления о сбоях", "кто что получает", "уведомления сбои", "критичное"])
def test_the_search_finds_it(app, query):
    hits = [i for g in owner(app).get("/search.json", query_string={"q": query}).get_json()["groups"] for i in g["items"]]
    assert "/settings/notifications" in [i["url"] for i in hits], (query, hits)


def test_the_old_addresses_open(app):
    c = owner(app)
    for url in ("/settings/notify", "/settings/notify/channels", "/connections/telegram", "/connections/bots", "/connections/vk",
                "/settings/notifications"):
        assert c.get(url).status_code == 200, url


def test_a_chat_and_a_readable_bot_reach_the_main_chat(app, monkeypatch):
    conn = store.connect(app.config["DB_PATH"])
    connections.set_config(conn, "telegram", 0, {"chat_id": "100200300"}, "2026-12-24T10:00:00", "owner")
    conn.commit()
    conn.close()
    monkeypatch.setattr(connections, "secret_status", lambda *a, **k: {"bot_token": {"readable": True, "mask": "", "updated": ""}})
    app.config["SECRET_BOX"] = object()
    crit = block(owner(app).get("/settings/notifications").get_data(as_text=True), "critical")
    assert "чат …0300" in crit and "не приходит" not in crit and "задан</span>" in crit


def test_the_morning_summary_is_said_to_go_to_the_bell(app):
    mine = block(owner(app).get("/settings/notifications").get_data(as_text=True), "mine")
    assert "в колокольчик администраторов" in mine and "Telegram" not in mine
