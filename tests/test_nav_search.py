"""«Найти» (Ctrl+K) — the navigation, step 2 (the owner 2026-12-23): one description of the panel's places (nav_catalog) and one field in
the top bar that finds the actions, the pages, the settings and the data (/search). The main things: every address of the description
and of the menu still opens; a person never finds a place they may not open (shown → opens; 403 → not shown); the menu is not touched."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from test_roles import person
from tires_sync import order_points as points, users
from tires_sync.panel import nav_catalog

ROLES = ("partner", "chats", "viewer")

# the addresses of the menu of base.html before this change (all of them must open for the owner as before)
MENU = ("/", "/orders", "/deliveries", "/supplier-mail", "/chats", "/calls", "/handovers", "/clients", "/b2b", "/shares", "/tasks",
        "/calendar", "/team", "/alerts", "/orders/km", "/reviews", "/catalog", "/new", "/mappings", "/photos/review", "/feeds", "/oth",
        "/stock", "/catalog/own-below", "/prices/changes", "/analytics", "/dashboard", "/economics", "/economics/ads", "/orders/report",
        "/points/payouts", "/finance", "/connections", "/settings", "/ui-new", "/whats-new", "/work-as", "/search", "/settings/search")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def owner(app):
    client = app.test_client()
    login(client)
    return client


def found(client, q):
    response = client.get("/search.json", query_string={"q": q})
    assert response.status_code == 200
    return {g["key"]: g for g in response.get_json()["groups"]}


def urls(groups, *keys):
    return {i["url"] for k in keys for i in groups.get(k, {"items": []})["items"]}


def test_every_place_and_every_menu_address_opens_for_the_owner(app):
    client = owner(app)
    for href in sorted({p.href.split("#")[0] for p in nav_catalog.PLACES} | set(MENU)):
        status = client.get(href).status_code
        assert status in (200, 301, 302), (href, status)
    assert len({p.key for p in nav_catalog.PLACES}) == len(nav_catalog.PLACES)
    assert {p.kind for p in nav_catalog.PLACES} <= {"action", "page"} and {p.menu for p in nav_catalog.PLACES} <= set(nav_catalog.MENU)


def test_the_owner_finds_every_place_by_its_title(app):
    client = owner(app)
    for place in nav_catalog.PLACES:
        assert place.href in urls(found(client, place.title), "actions", "pages"), place.title


def test_prepay_leads_to_the_money_of_the_order_card_and_to_the_recipients(app):
    groups = found(owner(app), "предоплата")
    action = [i for i in groups["actions"]["items"] if i["title"] == "Предоплата"]
    assert action and action[0]["subtitle"].startswith("Карточка заказа → Деньги")
    assert [i for i in groups["pages"]["items"] if i["title"] == "Получатели денег"]
    assert "Оплатили" not in str(groups)                                 # no such button: paid by itself when the point hands over (the owner 2026-12-23)
    refund = [i for i in found(owner(app), "вернуть деньги")["actions"]["items"] if i["title"] == "Вернуть деньги клиенту"]
    assert refund and refund[0]["url"] == "/finance/money/refund"
    for word in ("аванс", "оплата", "предоплату"):                       # the other words and the forms of a word
        assert "Предоплата" in [i["title"] for i in found(owner(app), word).get("actions", {"items": []})["items"]], word


def test_a_former_name_is_found_and_said(app):
    item = [i for i in found(owner(app), "генерация")["pages"]["items"] if i["title"] == "Фото шин"][0]
    assert item["url"] == "/photos/review" and "Генерация" in item["subtitle"]


def test_settings_are_found_in_the_same_answer(app):
    groups = found(owner(app), "получатели")
    assert "settings" in groups or "pages" in groups
    assert "/settings/roles" in urls(found(owner(app), "роли и права"), "settings")


def test_a_number_or_a_phone_finds_no_place(app):
    for q in ("123", "№123", "+7 900 000-00-11", "Ч-12"):
        assert not {"actions", "pages", "settings"} & set(found(owner(app), q)), q


@pytest.mark.parametrize("role", ROLES)
def test_no_role_finds_a_place_it_may_not_open_and_finds_what_it_may(app, role):
    client, _ = person(app, role)
    shown_any = False
    for place in nav_catalog.PLACES:
        shown = place.href in urls(found(client, place.title), "actions", "pages")
        status = client.get(place.href.split("#")[0]).status_code
        if shown:
            shown_any = True
            assert status in (200, 301, 302), (role, place.title, status)
        if status in (403, 404):
            assert not shown, (role, place.title)
    assert shown_any
    for q in ("настройки", "права", "деньги", "расчёты", "письма"):        # the settings too: each one shown opens
        for url in urls(found(client, q), "settings", "pages", "actions"):
            assert client.get(url.split("#")[0]).status_code in (200, 301, 302), (role, q, url)


def test_without_money_no_money_place_and_the_viewer_no_prepay(app):
    viewer, _ = person(app, "viewer")
    chats, _ = person(app, "chats")
    for client in (viewer, chats):
        assert not [u for u in urls(found(client, "касса долги ддс расходы"), "pages") if u.startswith("/finance")]
        assert not urls(found(client, "получатели денег"), "pages")
    assert "Предоплата" not in str(found(viewer, "предоплата").get("actions"))


def test_the_point_finds_no_place_and_has_no_field(app, tmp_path):
    from test_roles import conn_of
    point = points.save_point(conn_of(app), {"name": "Тестовая", "manager_name": "А", "channel": "vk"})
    client, _ = person(app, "point", point)
    assert not {"actions", "pages", "settings"} & set(found(client, "заказы"))
    assert not {"actions", "pages", "settings"} & set(found(client, "предоплата"))
    page = client.get("/my-point").get_data(as_text=True)
    assert "data-navq" not in page and "nav_search.js" not in page


@pytest.mark.parametrize("role", ("owner",) + ROLES)
def test_the_field_is_on_top_of_every_office_page_without_an_inline_script(app, role):
    client = owner(app) if role == "owner" else person(app, role)[0]
    for path in ("/orders", "/chats", "/settings/search"):
        response = client.get(path)
        if response.status_code != 200:
            continue
        page = response.get_data(as_text=True)
        assert 'action="/search"' in page and "data-navq-in" in page and "nav_search.js" in page, (role, path)
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", page), (role, path)       # CSP «script-src 'self'»: no inline script
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]


def test_the_search_page_shows_the_places_first(app):
    page = owner(app).get("/search?q=предоплата").get_data(as_text=True)
    assert page.index("Действия") < page.index("Страницы") and "Карточка заказа → Деньги" in page
