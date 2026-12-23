"""«Главная» = «Что сделать» + «Избранное» (the owner 2026-12-23, the navigation step 7; plans/2026-12-23-nav-inventory.md §2.4): the cards
of what waits for an action come from the counters the panel has already, each role sees only what it may open, no sums without «деньги»;
the full «Дашборд» stays in «Деньги и отчёты» (its address opens), «Главная» links to it for who may open it. «Избранное» is the person's
own setting (user_pref), at most 8, the office only."""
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


def todo(html):
    """{key: number} of the cards of «Что сделать»."""
    return {m.group(1): m.group(2) for m in re.finditer(r'data-todo="(\w+)"><span class="todo-n">(\d+)</span>', html)}


def favs(html):
    block = html[html.index("data-home-favs"):html.index("home-fav-edit")]
    return re.findall(r'<a class="fav-chip" href="([^"]+)"', block)


def test_home_is_what_to_do_with_the_figures_and_a_link_to_the_full_dashboard(app):
    c = owner(app)
    html = c.get("/").get_data(as_text=True)
    assert "<h1>Что сделать</h1>" in html and "Коротко" in html and "Избранное" in html and "Мои дела на сегодня" in html
    assert 'href="/dashboard">Полный дашборд' in html and "Выручка" in html
    assert c.get("/dashboard").status_code == 200                          # the full dashboard: its address, in «Деньги и отчёты»


def test_the_cards_come_from_the_existing_counters_and_only_above_zero(app, monkeypatch):
    from tires_sync import b2b_clients, tasks
    from tires_sync import panel
    monkeypatch.setattr(panel, "_chat_wait", lambda conn: 3)
    monkeypatch.setattr(b2b_clients, "pending_count", lambda conn, login="": 2)
    monkeypatch.setattr(tasks, "counter", lambda *a, **k: {"count": 4, "late": 1})
    html = owner(app).get("/").get_data(as_text=True)
    cards = todo(html)
    assert cards["chats"] == "3" and cards["b2b_requests"] == "2" and cards["tasks"] == "4"
    assert "из них просрочено: 1" in html
    assert "inbox" not in cards and "km" not in cards and "delivery" not in cards      # 0: no card
    keys = list(cards)
    assert keys.index("chats") < keys.index("b2b_requests")                         # the red ones first


def test_a_broken_counter_never_breaks_the_page(app, monkeypatch):
    from tires_sync import b2b_clients

    def boom(*a, **k):
        raise RuntimeError("broken")
    monkeypatch.setattr(b2b_clients, "pending_count", boom)
    r = owner(app).get("/")
    assert r.status_code == 200 and "b2b_requests" not in todo(r.get_data(as_text=True))


def test_each_role_sees_its_own_and_no_sums_without_money(app, monkeypatch):
    from tires_sync import b2b_clients
    from tires_sync import panel
    monkeypatch.setattr(panel, "_chat_wait", lambda conn: 3)
    monkeypatch.setattr(b2b_clients, "pending_count", lambda conn, login="": 2)
    html = as_role(app, "olya", "chats").get("/").get_data(as_text=True)
    cards = todo(html)
    assert cards.get("chats") == "3" and "b2b_requests" not in cards                   # «Клиенты B2B» is not hers
    assert "Выручка" not in html and "Прибыль" not in html and "/dashboard" not in html.split("<main", 1)[1].split("data-home-favs")[0]
    assert " мин" not in html                                                        # no waiting time (the audit 08.11, п. 8)


def test_nothing_waits_says_all_is_fine(app, monkeypatch):
    from tires_sync.panel import home_todo, service
    real = service.dashboard_data
    monkeypatch.setattr(service, "dashboard_data", lambda *a, **k: dict(real(*a, **k), attention=[]))
    monkeypatch.setattr(home_todo, "cards", lambda *a, **k: [])
    html = owner(app).get("/").get_data(as_text=True)
    assert "Всё в порядке" in html and "можно не заходить" in html


def test_pin_a_page_by_its_star_then_unpin_it(app):
    c = owner(app)
    page = c.get("/chats").get_data(as_text=True)
    assert "data-fav-star>☆<" in page and 'name="key" value="chats"' in page
    r = c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "chats", "next": "/chats"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/chats")
    assert "data-fav-star>★<" in c.get("/chats").get_data(as_text=True)
    assert favs(c.get("/").get_data(as_text=True)) == ["/chats"]
    c.post("/favorites", data={"csrf": "tok", "do": "remove", "key": "chats"})
    assert favs(c.get("/").get_data(as_text=True)) == []


def test_order_up_and_at_most_eight(app):
    c = owner(app)
    keys = ["orders", "chats", "catalog", "calls", "clients", "tasks", "stock", "money_card"]
    for key in keys:
        c.post("/favorites", data={"csrf": "tok", "do": "add", "key": key})
    c.post("/favorites", data={"csrf": "tok", "do": "up", "key": "chats"})
    html = c.get("/").get_data(as_text=True)
    assert favs(html)[:2] == ["/chats", "/orders"] and len(favs(html)) == 8
    r = c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "new"}, follow_redirects=True)
    assert "уже 8 пунктов" in r.get_data(as_text=True) and len(favs(c.get("/").get_data(as_text=True))) == 8
    assert "data-fav-star" not in c.get("/new").get_data(as_text=True)              # full: no star to pin one more
    conn = store.connect(app.config["DB_PATH"])
    assert user_prefs.get(conn, "owner", favorites.KEY)[:2] == ["chats", "orders"]


def test_an_unknown_or_foreign_place_is_refused_and_a_lost_right_hides_it(app):
    c = as_role(app, "olya", "chats")
    r = c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "money_cash"}, follow_redirects=True)
    assert "нельзя добавить" in r.get_data(as_text=True)
    r = c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "nope"}, follow_redirects=True)
    assert "нельзя добавить" in r.get_data(as_text=True)
    conn = store.connect(app.config["DB_PATH"])
    user_prefs.put(conn, "olya", favorites.KEY, ["money_cash", "chats"], "2026-12-23T10:00:00")     # pinned when she could open it
    assert favs(c.get("/").get_data(as_text=True)) == ["/chats"]
    assert user_prefs.get(conn, "olya", favorites.KEY) == ["money_cash", "chats"]                   # hidden, never deleted


def test_a_point_has_no_favorites(app):
    from tires_sync import order_points
    conn = store.connect(app.config["DB_PATH"])
    pid = order_points.save_point(conn, {"name": "Точка-1", "manager_name": "А", "channel": "panel"})
    conn.close()
    c = as_role(app, "pt1", "point", point_id=pid)
    assert c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "chats"}).status_code == 403


def test_adding_keeps_the_hidden_ones_and_home_is_not_pinned(app):
    conn = store.connect(app.config["DB_PATH"])
    user_prefs.put(conn, "olya", favorites.KEY, ["money_cash", "chats"], "2026-12-23T10:00:00")
    c = as_role(app, "olya", "chats")
    c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "calls"})
    assert user_prefs.get(conn, "olya", favorites.KEY) == ["money_cash", "chats", "calls"]
    c.post("/favorites", data={"csrf": "tok", "do": "up", "key": "chats"})              # the hidden one above: nothing to swap with
    assert user_prefs.get(conn, "olya", favorites.KEY) == ["money_cash", "chats", "calls"]
    c.post("/favorites", data={"csrf": "tok", "do": "up", "key": "calls"})
    assert favs(c.get("/").get_data(as_text=True)) == ["/calls", "/chats"]
    assert "data-fav-star" not in c.get("/").get_data(as_text=True)                     # «Главная» itself is not pinned
    r = c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "home"}, follow_redirects=True)
    assert "нельзя добавить" in r.get_data(as_text=True)


def test_next_never_leads_off_the_panel(app):
    c = owner(app)
    for bad in ("//evil.example.com/x", "https://evil.example.com/", "/\\evil.example.com"):
        r = c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "chats", "next": bad})
        assert r.status_code == 302 and r.headers["Location"] in ("/", "http://localhost/"), bad
        c.post("/favorites", data={"csrf": "tok", "do": "remove", "key": "chats"})


def test_no_csrf_no_change(app):
    c = owner(app)
    assert c.post("/favorites", data={"do": "add", "key": "chats"}).status_code in (400, 403)
    assert favs(c.get("/").get_data(as_text=True)) == []


@pytest.mark.parametrize("role", ["client", "driver"])
def test_a_client_or_a_driver_has_no_favorites(app, role):
    c = as_role(app, "someone", role)
    assert c.post("/favorites", data={"csrf": "tok", "do": "add", "key": "chats"}).status_code == 403
