"""The menu on the left of a computer (the owner 2026-12-26, the mockup 2, screen 3): only the section of the open page is open, the others are
folded by the server and open by a press (navfold.js remembers it on the device); a folded section shows the red number of what is inside;
every role has the links it had; the renamed items are found by their former names."""
from __future__ import annotations

import re

import pytest

from panel_helpers import make_app
from test_menu_fold import NAVFOLD, SECTIONS
from test_nav_menu import as_role, owner, sidebar
from tires_sync import store, users

# the links of the menu of each role on master before this change (2026-12-27), the ⚙ of the sections included
OFFICE = ("/ /analytics /calendar /calls /catalog /chats /clients /deleted /deliveries /feeds /mappings /new /orders /orders/webmim /oth "
          "/photos/review /settings/section/stock /settings/section/team /shares /stock /tasks /team /whats-new").split()
PARTNER = OFFICE + ("/b2b /b2b/analytics /b2b/referrals /b2b/requests /catalog/own-below /dashboard /economics /economics/ads /finance /finance/close "
                    "/finance/money /finance/money/card /finance/money/dds /finance/report /finance/split /handovers /history /orders/bulk "
                    "/orders/report /points/payouts /points/payouts/analytics /prices/avito /reviews /settings/section/goods "
                    "/settings/section/money /settings/section/orders /settings/section/sales /supplier").split()
LINKS = {"owner": PARTNER + ["/connections/points", "/prices/bulk", "/prices/changes", "/prices/sale"], "partner": PARTNER,
         "chats": OFFICE + ["/handovers", "/history/ads", "/settings/section/orders", "/supplier"], "viewer": OFFICE + ["/history/ads"]}


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def state(html):
    """{section: open} as the server draws it. aria-expanded is «true» everywhere: without the script all is seen, navfold.js sets it."""
    out = {}
    for m in re.finditer(r'<nav class="sb-group( is-closed)?" data-sec="(\w+)"[^>]*>.*?aria-expanded="(\w+)"', sidebar(html), re.S):
        assert m.group(3) == "true", m.group(2)
        out[m.group(2)] = m.group(1) is None
    return out


@pytest.mark.parametrize("url, here", [("/orders", "orders"), ("/chats", "sales"), ("/stock", "stock"), ("/tasks", "team"), ("/", None),
                                       ("/history", None), ("/orders/settings", "orders"), ("/settings/section/money", "money")])
def test_only_the_section_of_the_page_is_open(app, url, here):
    html = owner(app).get(url).get_data(as_text=True)
    assert state(html) == {key: key == here for key in SECTIONS}


@pytest.mark.parametrize("role", sorted(LINKS))
def test_every_role_has_the_links_it_had(app, role):
    client = owner(app) if role == "owner" else as_role(app, "u" + role, role)
    side = sidebar(client.get("/").get_data(as_text=True))
    assert sorted(re.findall(r'<a class="sb-link[^"]*" href="([^"]+)"', side)) == sorted(LINKS[role])


def test_a_folded_section_shows_its_number_on_its_row(app, monkeypatch):
    from tires_sync.panel import nav_hot
    monkeypatch.setattr(nav_hot, "_counter", lambda key: lambda: 3 if key == "handovers" else 0)
    html = owner(app).get("/orders").get_data(as_text=True)
    assert state(html)["sales"] is False
    head = re.search(r'data-sec="sales".*?<button[^>]*>(.*?)</button>', sidebar(html), re.S).group(1)
    assert re.search(r'<span data-hot="sec-sales" class="sb-count sb-count--red sb-sec-count"[^>]*>3</span>', head)


def test_late_tasks_are_seen_on_the_folded_section_and_not_in_the_new_of_the_tab(app, monkeypatch):
    from tires_sync import tasks
    client = owner(app)
    monkeypatch.setattr(tasks, "counter", lambda *a, **k: {"count": 8, "late": 2})
    assert re.search(r'<span data-hot="sec-team"[^>]*>8</span>', sidebar(client.get("/orders").get_data(as_text=True)))
    feed = client.get("/tasks/feed").get_json()
    assert feed["hot_sec"]["team"] == 8 and "tasks" not in feed["hot"]          # the refresh of notify.js keeps the same number
    assert feed["live"]["tasks"] == {"n": 8, "red": True}                      # … and gives it to the item too
    monkeypatch.setattr(tasks, "counter", lambda *a, **k: {"count": 5, "late": 0})
    assert 'data-hot="sec-team"' not in sidebar(client.get("/orders").get_data(as_text=True))      # due today only: not red, as its item


def test_a_point_a_driver_and_a_client_have_the_links_they_had(app):
    from tires_sync import order_points as points
    conn = store.connect(app.config["DB_PATH"])
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    conn.close()
    side = {"point": "/alerts /calendar /calls /chats /my-point /my-point/handed /my-point/notices /tasks /whats-new".split(),
            "driver": ["/driver", "/whats-new"]}
    for role, links in side.items():
        html = as_role(app, "u" + role, role, point_id=pid if role == "point" else None).get("/account/password").get_data(as_text=True)
        assert sorted(re.findall(r'<a class="sb-link[^"]*" href="([^"]+)"', sidebar(html))) == links, role
    html = as_role(app, "uclient", "client").get("/shop").get_data(as_text=True)
    assert '<aside class="sidebar"' not in html
    nav = re.search(r'<nav class="shop-nav".*?</nav>', html, re.S).group(0)
    assert sorted(set(re.findall(r'href="([^"]+)"', nav))) == ["/shop", "/shop/calc", "/shop/cart", "/shop/orders", "/shop/profile", "/shop/requests",
                                                              "/shop/shares", "/whats-new"]


def test_the_chats_without_an_answer_are_seen_on_the_folded_section_and_in_the_feed(app, monkeypatch):
    from tires_sync import panel
    client = owner(app)
    monkeypatch.setattr(panel, "_chat_wait_count", lambda conn: 4)
    side = sidebar(client.get("/orders").get_data(as_text=True))
    head = re.search(r'data-sec="sales".*?<button[^>]*>(.*?)</button>', side, re.S).group(1)
    assert re.search(r'<span data-hot="wait-sales" class="sb-count sb-sec-count sb-sec-wait" title="Чаты без ответа: 4">4</span>', head)
    assert re.search(r'data-live-link="chats">.*?<span data-hot="live-chats" class="sb-count">4</span>', side, re.S)
    feed = client.get("/tasks/feed").get_json()
    assert feed["live"]["chats"] == {"n": 4, "red": False} and feed["hot_sec"].get("sales", 0) == 0       # grey: not in the red sum
    monkeypatch.setattr(panel, "_chat_wait_count", lambda conn: 0)
    assert "wait-sales" not in sidebar(client.get("/orders").get_data(as_text=True))


def test_a_point_keeps_its_section_open(app):
    from tires_sync import order_points as points
    conn = store.connect(app.config["DB_PATH"])
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    conn.close()
    side = sidebar(as_role(app, "alfa", "point", point_id=pid).get("/my-point").get_data(as_text=True))
    assert '<nav class="sb-group" data-sec="sales" data-open>' in side and "data-sb-all" not in side


@pytest.mark.parametrize("old, href", [("На ОТХ", "/oth"), ("Закрыть разом", "/orders/bulk"), ("Удалённые", "/deleted")])
def test_a_renamed_item_is_found_by_its_former_name(app, old, href):
    client = owner(app)
    hits = [i["url"] for g in client.get("/search.json", query_string={"q": old}).get_json()["groups"] for i in g["items"]]
    assert href in hits


def test_the_title_of_a_renamed_page_is_its_name_in_the_menu(app):
    client = owner(app)
    client.get("/orders")                                                 # the stages of the funnel are made on the first page of the orders
    for href, name in (("/oth", "Заказы на ОТХ"), ("/orders/bulk", "Закрыть заказы разом"), ("/deleted", "Удалённые заказы")):
        html = client.get(href).get_data(as_text=True)
        assert re.search(r'class="sb-link is-active" href="%s">.*?</svg>%s' % (href, name), sidebar(html), re.S), href
        assert "<title>%s ·" % name in html and "<h1>%s<" % name in html, href


def test_without_the_script_nothing_is_hidden():
    css = NAVFOLD.with_name("panel.css").read_text(encoding="utf-8")
    assert ".nav-js .sb-group.is-closed .sb-items{display:none}" in css
    assert not re.search(r"(?m)^\.sb-group\.is-closed", css)
    assert 'classList.add("nav-js")' in NAVFOLD.read_text(encoding="utf-8")
    assert all('.navo-%s .sb-group[data-sec="%s"] .sb-items' % (key, key) in css for key in SECTIONS)
    assert '.navc-sales .sb-group[data-open]:not([data-current]) .sb-items{display:none}' in css     # a point's own, folded before paint
