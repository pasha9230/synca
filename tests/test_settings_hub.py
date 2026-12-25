"""«Настройки» (the owner 2026-12-17, the mockup 1; the navigation step 5, 2026-12-23): «Настройки (общие)» and the ⚙ of every section, the menu
inside, the search over all the settings. Only the place in the menu changes: every former page opens with the same roles as before
(the matrix below was taken on master before the change), the left menu shows exactly the pages a person may open."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import order_points as points, store, users


NOW = "2026-10-07T12:00:00"
PASSWORD = "длинный-пароль-1"
ROLES = ("owner", "partner", "chats", "viewer", "point", "client")

# every former address of «Настройки», «Настройки заказов», «Пользователи» and the general rules of «B2B»
URLS = ("/settings", "/settings/channels", "/settings/channels/general", "/settings/brands", "/settings/exclusions", "/settings/notify",
        "/settings/notify/channels", "/settings/calc-terms", "/settings/modules", "/settings/roles", "/history", "/history/ads",
        "/history/catalog", "/history/points", "/points/notify", "/points/history", "/orders/settings", "/orders/settings/fields",
        "/orders/settings/tiktak", "/orders/settings/money", "/orders/settings/receipt", "/orders/templates", "/supplier/templates",
        "/users", "/b2b/terms", "/b2b/programs", "/b2b/settings", "/connections", "/ui-new")

# GET status by role, taken on master before the change («до»): the change must keep it («после»)
MATRIX = {
    'owner': {'/settings': 200,
 '/settings/channels': 200,
 '/settings/channels/general': 200,
 '/settings/brands': 302,
 '/settings/exclusions': 200,
 '/settings/notify': 200,
 '/settings/notify/channels': 200,
 '/settings/calc-terms': 200,
 '/settings/modules': 200,
 '/settings/roles': 200,
 '/history': 200,
 '/history/ads': 200,
 '/history/catalog': 200,
 '/history/points': 200,
 '/points/notify': 302,
 '/points/history': 301,
 '/orders/settings': 200,
 '/orders/settings/fields': 200,
 '/orders/settings/tiktak': 200,
 '/orders/settings/money': 200,
 '/orders/settings/receipt': 200,
 '/orders/templates': 200,
 '/supplier/templates': 200,
 '/users': 200,
 '/b2b/terms': 200,
 '/b2b/programs': 200,
 '/b2b/settings': 200,
 '/connections': 302,
 '/ui-new': 200},
    'partner': {'/settings': 200,
 '/settings/channels': 200,
 '/settings/channels/general': 200,
 '/settings/brands': 302,
 '/settings/exclusions': 200,
 '/settings/notify': 200,
 '/settings/notify/channels': 200,
 '/settings/calc-terms': 200,
 '/settings/modules': 200,
 '/settings/roles': 403,
 '/history': 200,
 '/history/ads': 200,
 '/history/catalog': 200,
 '/history/points': 200,
 '/points/notify': 302,
 '/points/history': 301,
 '/orders/settings': 200,
 '/orders/settings/fields': 200,
 '/orders/settings/tiktak': 200,
 '/orders/settings/money': 200,
 '/orders/settings/receipt': 200,
 '/orders/templates': 200,
 '/supplier/templates': 200,
 '/users': 200,
 '/b2b/terms': 200,
 '/b2b/programs': 200,
 '/b2b/settings': 200,
 '/connections': 302,
 '/ui-new': 200},
    'chats': {'/settings': 403,
 '/settings/channels': 403,
 '/settings/channels/general': 403,
 '/settings/brands': 403,
 '/settings/exclusions': 403,
 '/settings/notify': 200,
 '/settings/notify/channels': 403,
 '/settings/calc-terms': 403,
 '/settings/modules': 403,
 '/settings/roles': 403,
 '/history': 403,
 '/history/ads': 200,
 '/history/catalog': 200,
 '/history/points': 403,
 '/points/notify': 302,
 '/points/history': 403,
 '/orders/settings': 403,
 '/orders/settings/fields': 403,
 '/orders/settings/tiktak': 403,
 '/orders/settings/money': 403,
 '/orders/settings/receipt': 403,
 '/orders/templates': 403,
 '/supplier/templates': 403,
 '/users': 403,
 '/b2b/terms': 403,
 '/b2b/programs': 403,
 '/b2b/settings': 403,
 '/connections': 403,
 '/ui-new': 403},
    'viewer': {'/settings': 403,
 '/settings/channels': 403,
 '/settings/channels/general': 403,
 '/settings/brands': 403,
 '/settings/exclusions': 403,
 '/settings/notify': 200,
 '/settings/notify/channels': 403,
 '/settings/calc-terms': 403,
 '/settings/modules': 403,
 '/settings/roles': 403,
 '/history': 403,
 '/history/ads': 200,
 '/history/catalog': 200,
 '/history/points': 403,
 '/points/notify': 302,
 '/points/history': 403,
 '/orders/settings': 403,
 '/orders/settings/fields': 403,
 '/orders/settings/tiktak': 403,
 '/orders/settings/money': 403,
 '/orders/settings/receipt': 403,
 '/orders/templates': 403,
 '/supplier/templates': 403,
 '/users': 403,
 '/b2b/terms': 403,
 '/b2b/programs': 403,
 '/b2b/settings': 403,
 '/connections': 403,
 '/ui-new': 403},
    'point': {'/settings': 403,
 '/settings/channels': 403,
 '/settings/channels/general': 403,
 '/settings/brands': 403,
 '/settings/exclusions': 403,
 '/settings/notify': 403,
 '/settings/notify/channels': 403,
 '/settings/calc-terms': 403,
 '/settings/modules': 403,
 '/settings/roles': 403,
 '/history': 403,
 '/history/ads': 403,
 '/history/catalog': 403,
 '/history/points': 403,
 '/points/notify': 403,
 '/points/history': 403,
 '/orders/settings': 403,
 '/orders/settings/fields': 403,
 '/orders/settings/tiktak': 403,
 '/orders/settings/money': 403,
 '/orders/settings/receipt': 403,
 '/orders/templates': 403,
 '/supplier/templates': 403,
 '/users': 403,
 '/b2b/terms': 403,
 '/b2b/programs': 403,
 '/b2b/settings': 403,
 '/connections': 403,
 '/ui-new': 403},
    'client': {'/settings': 403,
 '/settings/channels': 403,
 '/settings/channels/general': 403,
 '/settings/brands': 403,
 '/settings/exclusions': 403,
 '/settings/notify': 403,
 '/settings/notify/channels': 403,
 '/settings/calc-terms': 403,
 '/settings/modules': 403,
 '/settings/roles': 403,
 '/history': 403,
 '/history/ads': 403,
 '/history/catalog': 403,
 '/history/points': 403,
 '/points/notify': 403,
 '/points/history': 403,
 '/orders/settings': 403,
 '/orders/settings/fields': 403,
 '/orders/settings/tiktak': 403,
 '/orders/settings/money': 403,
 '/orders/settings/receipt': 403,
 '/orders/templates': 403,
 '/supplier/templates': 403,
 '/users': 403,
 '/b2b/terms': 403,
 '/b2b/programs': 403,
 '/b2b/settings': 403,
 '/connections': 403,
 '/ui-new': 403},
}


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def client_of(app, role):
    client = app.test_client()
    if role == "owner":
        login(client)
        return client
    conn = store.connect(app.config["DB_PATH"])
    pid = points.save_point(conn, {"name": "Гамма", "manager_name": "А", "channel": "vk"}) if role == "point" else None
    users.add_user(conn, role + "1", PASSWORD, NOW, role=role, point_id=pid)
    with client.session_transaction() as session:
        session["user"] = role + "1"
        session["epoch"] = store.get_session_epoch(conn, role + "1")
        session["csrf"] = "tok"
    return client


def statuses(app, role):
    client = client_of(app, role)
    return {url: client.get(url).status_code for url in URLS}


@pytest.mark.parametrize("role", ROLES)
def test_every_former_page_opens_with_the_same_roles_as_before(tmp_path, role):
    app = make_app(tmp_path)
    assert statuses(app, role) == MATRIX[role]


def _hub_links(html):
    nav = re.search(r'<nav class="snav"[^>]*>(.*?)</nav>', html, re.S)
    return re.findall(r'href="([^"]+)"', nav.group(1)) if nav else []


@pytest.mark.parametrize("role", ("owner", "partner", "chats", "viewer"))
def test_the_menu_inside_shows_exactly_the_pages_the_person_opens(tmp_path, role):
    app = make_app(tmp_path)
    client = client_of(app, role)
    seen = set()
    for url in URLS:
        page = client.get(url)
        if page.status_code != 200:
            continue
        for href in _hub_links(page.get_data(as_text=True)):
            seen.add(href)
    for href in seen:
        assert client.get(href).status_code in (200, 301, 302), (role, href)


def test_the_point_and_the_client_never_get_the_settings(tmp_path):
    app = make_app(tmp_path)
    for role in ("point", "client"):
        client = client_of(app, role)
        assert client.get("/settings/search?q=бренд").status_code == 403


def _menu(html):
    side = re.search(r'<aside class="sidebar".*?</aside>', html, re.S).group(0)
    return side


def test_one_item_in_the_menu_and_the_settings_of_the_section_inside(tmp_path):
    app = make_app(tmp_path)
    client = client_of(app, "owner")
    html = client.get("/orders/settings").get_data(as_text=True)
    side = _menu(html)
    assert side.count(">Настройки (общие)</a>") == 1 and "Настройки заказов" not in side and ">Пользователи</a>" not in side
    assert 'href="/connections"' not in side                               # «Подключения»: inside «Настройки (общие)» since 2026-12-23 (below)
    links = _hub_links(html)
    assert "/history" in links and "/settings/roles" not in links          # «Заказы и доставка» ⚙ is open (step 4: «Общие» open «Журнал»): its settings, «Общие» / «Разделы»
    assert {"/orders/settings", "/orders/settings/fields", "/orders/settings/tiktak", "/orders/settings/receipt", "/supplier/templates",
            "/supplier/returns#schedule", "/orders/km?tab=schedule", "/settings/section/orders", "/settings/sections"} == set(links) - {"/history"}
    assert 'class="i on" href="/orders/settings"' in html and "<h1>Воронки и этапы" in html
    assert 'href="/settings/section/orders">Заказы и доставка ⚙</a>' in html          # the crumbs lead to the ⚙ of the section
    system = _hub_links(client.get("/history").get_data(as_text=True))
    assert {"/users", "/settings/roles", "/settings/modules", "/settings/sections", "/history", "/connections", "/ui-new",
            "/users/security"} <= set(system)
    assert not {"/settings/notify", "/orders/settings", "/settings/channels", "/b2b/terms"} & set(system)   # only the general ones


# the settings of every section (the owner 2026-12-23, plans/2026-12-23-nav-inventory.md §2.1); the prices of Avito — step 6
GEARS = {
    "sales": {"/orders/templates", "/orders/inbox/answers", "/connections/vk#copy", "/settings/notify/channels", "/b2b/terms", "/b2b/programs",
              "/b2b/kpi", "/b2b/settings", "/reviews?tab=settings"},     # «Программы-награды (KPI)» (b2b_kpi, 2026-12-25)
    "orders": {"/orders/settings", "/orders/settings/fields", "/orders/settings/tiktak", "/orders/settings/receipt", "/supplier/templates",
               "/supplier/returns#schedule", "/orders/km?tab=schedule"},
    "goods": {"/prices/avito", "/settings/channels/general", "/settings/calc-terms", "/settings/channels", "/settings/categories", "/settings/exclusions",
              "/settings", "/settings#distribution"},                   # step 4: the former «Компания»
    "stock": {"/connections/points", "/settings/notify#points-notify"},
    "money": {"/economics/avito-costs", "/finance/money/dds?v=opens#recipients", "/orders/settings/money", "/finance/split/settings", "/dashboard/plan"},
    "team": {"/settings/notify"},
}


def _gear_links(html):
    return set(re.findall(r'<a class="gear-row" href="([^"]+)"', html))


def test_the_gear_of_every_section_lists_its_settings_and_they_open(tmp_path):
    app = make_app(tmp_path)
    client = client_of(app, "owner")
    for section, hrefs in GEARS.items():
        page = client.get("/settings/section/" + section)
        assert page.status_code == 200, section
        html = page.get_data(as_text=True)
        assert _gear_links(html) == hrefs, section
        assert 'class="i on" href="/settings/section/%s" aria-current="page"' % section in html
        for href in hrefs:
            assert client.get(href.split("#")[0]).status_code in (200, 301, 302), href
    every = client.get("/settings/sections").get_data(as_text=True)
    assert _gear_links(every) == set().union(*GEARS.values())
    assert all('href="/settings/section/%s"' % s in every for s in GEARS)
    assert client.get("/settings/section/nothing").status_code == 404


@pytest.mark.parametrize("role", ("partner", "chats", "viewer"))
def test_the_gear_shows_a_role_only_what_it_opens(tmp_path, role):
    app = make_app(tmp_path)
    client = client_of(app, role)
    every = client.get("/settings/sections")
    links = _gear_links(every.get_data(as_text=True)) if every.status_code == 200 else set()
    for href in links:
        assert client.get(href.split("#")[0]).status_code in (200, 301, 302), (role, href)
    for section in GEARS:
        page = client.get("/settings/section/" + section)
        own = _gear_links(page.get_data(as_text=True)) if page.status_code == 200 else set()
        assert page.status_code in (200, 404) and own <= links, (role, section)
    if role != "partner":                                                  # nothing of money without «деньги»
        assert client.get("/settings/section/money").status_code == 404
        assert not [h for h in links if h.startswith(("/finance", "/dashboard", "/orders/settings/money"))]


def test_the_point_and_the_client_get_no_gear(tmp_path):
    app = make_app(tmp_path)
    for role in ("point", "client"):
        client = client_of(app, role)
        assert client.get("/settings/section/orders").status_code == 403
        assert client.get("/settings/sections").status_code == 403


def test_the_search_of_the_top_bar_finds_the_gear_and_the_former_names(tmp_path):
    app = make_app(tmp_path)
    client = client_of(app, "owner")

    def hits(q):
        return [i for g in client.get("/search.json", query_string={"q": q}).get_json()["groups"] for i in g["items"]]
    assert any(i["url"] == "/settings/section/orders" for i in hits("настройки раздела заказы"))
    assert any(i["url"] == "/settings/sections" for i in hits("все настройки разделов"))
    assert any(i["url"] == "/ui-new" and "было: Новый вид" in i["subtitle"] for i in hits("новый вид"))
    assert any(i["url"] == "/finance/money/dds?v=opens#recipients" for i in hits("получатели денег"))
    assert any(i["url"] == "/supplier/templates" and i["subtitle"].startswith("Заказы и доставка ⚙") for i in hits("шаблоны писем"))
    chats = client_of(app, "chats")
    assert not [i for g in chats.get("/search.json", query_string={"q": "настройки раздела деньги"}).get_json()["groups"]
                for i in g["items"] if i["url"] == "/settings/section/money"]


def test_the_general_rules_of_b2b_are_inside_the_settings_and_the_b2b_keeps_its_work(tmp_path):
    app = make_app(tmp_path)
    client = client_of(app, "owner")
    html = client.get("/b2b/programs").get_data(as_text=True)
    assert 'class="i on" href="/b2b/programs"' in html and "data-b2b-tabs" not in html
    b2b = client.get("/b2b").get_data(as_text=True)
    tabs = re.search(r"<nav class=\"tabs\" data-b2b-tabs>(.*?)</nav>", b2b, re.S).group(1)
    assert 'href="/b2b/requests"' in tabs and 'href="/b2b/programs"' not in tabs and 'href="/b2b/settings"' not in tabs
    assert '<nav class="snav"' not in b2b and 'href="/b2b/terms"' in b2b             # the link «Общие правила B2B»


def test_the_operator_sees_only_what_it_opens(tmp_path):
    app = make_app(tmp_path)
    client = client_of(app, "chats")
    html = client.get("/settings/notify").get_data(as_text=True)
    assert 'href="/history/ads">' in _menu(html)                          # «Настройки (общие)»: the first general one the operator opens
    assert set(_hub_links(html)) == {"/settings/notify", "/history/ads", "/settings/sections", "/settings/section/team"}


def test_the_search_finds_inside_the_pages_and_only_what_the_person_opens(tmp_path):
    app = make_app(tmp_path)
    owner = client_of(app, "owner")
    page = owner.get("/settings/search?q=ответственный клиентов").get_data(as_text=True)
    assert "Ответственный за заказы клиентов" in page and 'href="/users"' in page
    rows = owner.get("/settings/search.json").get_json()
    assert any(r["href"] == "/b2b/settings#credit" for r in rows) and any("Модули" in r["where"] for r in rows)
    chats = client_of(app, "chats")
    assert "Ответственный за заказы клиентов" not in chats.get("/settings/search?q=ответственный").get_data(as_text=True)
    assert all(not r["href"].startswith(("/users", "/settings/roles", "/connections")) for r in chats.get("/settings/search.json").get_json())
    assert "ничего не нашлось" in owner.get("/settings/search?q=zzzz").get_data(as_text=True)


def test_the_search_never_leads_to_a_page_the_person_cannot_open_with_own_ticks(tmp_path):
    from tires_sync import roles
    app = make_app(tmp_path)
    client = client_of(app, "partner")
    conn = store.connect(app.config["DB_PATH"])
    roles.set_user_perms(conn, "partner1", {"users": 0}, {"money": False, "supplier": False}, NOW, "owner")
    rows = client.get("/settings/search.json").get_json()
    assert rows
    for row in rows:
        assert client.get(row["href"].split("#")[0]).status_code in (200, 301, 302), row
    assert not any(r["href"].startswith("/b2b/") for r in rows)
    assert "Ответственный за заказы клиентов" not in client.get("/settings/search?q=ответственный").get_data(as_text=True)
