"""The office's menu of seven sections (the owner 2026-12-23, the navigation step 4; plans/2026-12-23-nav-inventory.md §2.1–3): built from
nav_catalog (SECTIONS → menu()), each role sees only what it may open, an empty section is not drawn; nothing is lost — every address of
the former menu stands in the new one or in nav_catalog (the search) and opens. A point, a driver keep their own menus."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from tires_sync import store, users
from tires_sync.panel import nav_catalog

# the former menu of the administrator, top to bottom (base.html before step 4)
OLD_MENU = ("/", "/orders", "/deliveries", "/supplier-mail", "/chats", "/calls", "/handovers", "/clients", "/b2b", "/shares", "/tasks",
            "/calendar", "/team", "/alerts", "/orders/km", "/reviews", "/catalog", "/new", "/mappings", "/photos/review", "/feeds", "/oth",
            "/stock", "/catalog/own-below", "/prices/changes", "/analytics", "/dashboard", "/economics", "/economics/ads", "/orders/report",
            "/points/payouts", "/finance", "/connections", "/settings", "/ui-new", "/whats-new", "/work-as")
TITLES = ["Продажи и клиенты", "Заказы и доставка", "Товар и цены", "Склад и точки", "Деньги и отчёты", "Задачи и команда"]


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


def as_role(app, login_name, role, point_id=None):
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, login_name, "длинный-пароль-1", "2026-10-01T10:00:00", role=role, point_id=point_id)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = login_name, store.get_session_epoch(conn, login_name), "tok"
    conn.close()
    return c


def sidebar(html):
    return html[html.index('<aside class="sidebar"'):html.index("</aside>")]


def sections(html):
    """[(key, title, [(href, text, lit)])] of the sidebar's folding sections."""
    out = []
    for m in re.finditer(r'<nav class="sb-group(?: is-closed)?" data-sec="(\w+)"[^>]*>.*?<span class="sb-label">([^<]+)</span>.*?</nav>', sidebar(html), re.S):
        links = [(a.group(2), re.sub(r"<[^>]+>", "", re.sub(r"<span class=\"sb-count.*?</span>", "", a.group(3))).strip(), "is-active" in a.group(1))
                 for a in re.finditer(r'<a class="(sb-link[^"]*)" href="([^"]+)"[^>]*>(.*?)</a>', m.group(0), re.S) if "sb-gear" not in a.group(1)]
        out.append((m.group(1), m.group(2), links))
    return out


def test_the_administrator_sees_seven_sections_in_order(app):
    html = owner(app).get("/orders").get_data(as_text=True)
    side = sidebar(html)
    assert [t for _, t, _ in sections(html)] == TITLES
    assert side.index(">Главная</a>") < side.index("Продажи и клиенты")
    assert side.index("Задачи и команда") < side.index("Настройки (общие)") < side.index("Что нового")
    for gone in ("Организация", "Товар и фид", ">Аналитика<", ">Настройка<", ">Подключения<", ">Новый вид<", ">Уведомления<"):
        assert gone not in side, gone                     # «Уведомления» — the bell; «Подключения», «Новый вид» — in «Настройки (общие)»
    names = {key: [text for _, text, _ in links] for key, _, links in sections(html)}
    assert names["orders"][:2] == ["Заказы", "Доставки"] and "Вопросы точек" not in names["orders"] and "Работа с поставщиком" in names["orders"]
    assert names["goods"][:3] == ["Каталог", "Новые позиции", "Сопоставления"] and "Распродажи" in names["goods"]
    assert names["stock"] == ["Остатки по местам", "Заказы на ОТХ", "Наши точки"]
    assert names["money"][0] == "Касса и долги" and "Реклама" in names["money"] and "Выплаты точкам" in names["money"]
    assert names["team"] == ["Задачи", "Календарь", "Команда"]


def test_every_address_of_the_former_menu_is_kept_and_opens(app):
    c = owner(app)
    with c:
        html = c.get("/").get_data(as_text=True)
        known = {e["href"].split("#", 1)[0] for e in nav_catalog.entries()}
    side = sidebar(html) + html[html.index('<div class="topbar">'):]
    moved = {"/supplier-mail": "/supplier/mail"}           # «Работа с поставщиком» (2026-12-24): the former address leads to the new one
    for href in OLD_MENU:
        assert 'href="%s"' % href in side or href in known or moved.get(href) in known, href
        assert c.get(href).status_code in (200, 302), href
    for _, _, links in sections(html):                     # and every item of the new menu opens
        for href, text, _ in links:
            assert c.get(href).status_code in (200, 302), (href, text)


def test_the_item_of_the_page_is_lit_and_only_it(app):
    c = owner(app)
    for url, lit in (("/orders", "/orders"), ("/orders/km-mark", "/supplier"), ("/orders/km", "/supplier"), ("/supplier/returns", "/supplier"),
                     ("/finance/ledger", "/finance/money/dds"), ("/finance/money/card", "/finance/money/card"),
                     ("/economics/ads", "/economics/ads"), ("/prices/sale", "/prices/sale"), ("/connections/points", "/connections/points"),
                     ("/catalog/own-below", "/catalog/own-below")):
        html = c.get(url).get_data(as_text=True)
        on = [href for _, _, links in sections(html) for href, _, is_on in links if is_on]
        assert on == [lit], (url, on)
        current = re.findall(r'<nav class="sb-group(?: is-closed)?" data-sec="(\w+)" data-current>', html)
        assert len(current) == 1, url


def gears(html):
    """{section: (href, lit)} of the ⚙ «Настройки раздела» of the sidebar (step 5)."""
    return {m.group(1): (m.group(3), "is-active" in m.group(2)) for m in re.finditer(
        r'<nav class="sb-group(?: is-closed)?" data-sec="(\w+)".*?<a class="(sb-link sb-gear[^"]*)" href="([^"]+)" data-sb-gear>.*?</nav>', sidebar(html), re.S)}


def test_a_page_of_the_settings_lights_the_settings_not_a_section(app):
    html = owner(app).get("/history").get_data(as_text=True)          # step 4: /settings is «Товар и цены ⚙», «Журнал» is first
    assert not [href for _, _, links in sections(html) for href, _, on in links if on]
    assert re.search(r'<a class="sb-link is-active" href="/history">[^<]*<svg[^>]*>.*?</svg>Настройки \(общие\)</a>', sidebar(html), re.S)
    assert not [k for k, (_, lit) in gears(html).items() if lit]
    hub = owner(app).get("/history").get_data(as_text=True)   # step 4: «Настройки (общие)» open «Журнал»
    assert 'href="/connections"' in hub and 'href="/ui-new"' in hub  # reached from «Настройки (общие)» (↗)


def test_a_setting_of_a_section_lights_its_gear_not_the_general_settings(app):
    c = owner(app)
    for url, section in (("/orders/settings", "orders"), ("/orders/settings/money", "money"), ("/settings/channels", "goods"),
                         ("/b2b/terms", "sales"), ("/settings/notify", "team"), ("/settings/section/stock", "stock")):
        html = c.get(url).get_data(as_text=True)
        assert [k for k, (_, lit) in gears(html).items() if lit] == [section], url
        assert not [href for _, _, links in sections(html) for href, _, on in links if on], url
        assert not re.search(r'<a class="sb-link is-active" href="[^"]+">[^<]*<svg[^>]*>.*?</svg>Настройки \(общие\)', sidebar(html), re.S), url
        assert len(re.findall(r'<nav class="sb-group(?: is-closed)?" data-sec="(\w+)" data-current>', html)) == 1, url


def test_every_section_with_settings_has_its_gear_in_the_row_of_its_title(app):
    html = owner(app).get("/orders").get_data(as_text=True)
    found = gears(html)
    assert set(found) == {"sales", "orders", "goods", "stock", "money", "team"}
    for key, (href, _) in found.items():
        assert href == "/settings/section/" + key
        sec = re.search(r'<nav class="sb-group(?: is-closed)?" data-sec="%s".*?</nav>' % key, sidebar(html), re.S).group(0)
        head = sec[sec.index('<div class="sb-head">'):sec.index('<div class="sb-items"')]
        assert head.count("data-sb-gear") == sec.count("data-sb-gear") == 1, key     # not an item of the list (the mockup 2026-12-26)
        assert head.index("</button>") < head.index("data-sb-gear"), key             # a link beside the button, not inside it
        assert ">Настройки раздела</span>" in head, key                              # its name for a reader and the tip


def test_a_chat_manager_sees_only_his_and_no_empty_section(app):
    html = as_role(app, "masha", "chats").get("/orders").get_data(as_text=True)
    found = {key: [href for href, _, _ in links] for key, _, links in sections(html)}
    assert set(found) == {"sales", "orders", "goods", "stock", "money", "team"}
    assert found["money"] == ["/analytics"]                # «Продажи и воронка» as before; nothing of «деньги»
    assert "/b2b" not in found["sales"] and "/reviews" not in found["sales"]
    assert "/supplier-mail" not in found["orders"] and "/prices/changes" not in found["goods"]
    assert all(links for links in found.values())
    assert "Настройки (общие)" in sidebar(html)


def test_a_viewer_without_money_sees_no_money_items(app):
    html = as_role(app, "vera", "viewer").get("/").get_data(as_text=True)
    hrefs = [href for _, _, links in sections(html) for href, _, _ in links]
    assert not [h for h in hrefs if h.startswith(("/finance", "/points/payouts", "/economics", "/dashboard"))]


def test_a_point_keeps_its_own_menu(app):
    from tires_sync import order_points as points
    conn = store.connect(app.config["DB_PATH"])
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    conn.close()
    html = as_role(app, "alfa", "point", point_id=pid).get("/my-point").get_data(as_text=True)
    side = sidebar(html)
    assert "Рабочее место" in side and ">Чаты" in side and ">Звонки" in side
    assert [(k, t) for k, t, _ in sections(html)] == [("sales", "Продажи")]
    for office in TITLES:
        assert office not in side


def test_work_as_stands_in_the_top_bar_and_no_inline_script(app):
    html = owner(app).get("/").get_data(as_text=True)
    assert '<details class="as-point">' not in sidebar(html)
    top = html[html.index('<div class="topbar">'):]
    assert top.index('<details class="as-point">') < top.index('<div class="bell"')
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)


def test_the_search_says_where_a_place_stands_now_and_finds_it_by_the_former_section(app):
    c = owner(app)
    hits = [i for g in c.get("/search.json", query_string={"q": "Сверка с WebMIM"}).get_json()["groups"] for i in g["items"]]
    assert any(i["url"] == "/orders/webmim" and i["subtitle"].startswith("Заказы и доставка") for i in hits)
    hits = [i for g in c.get("/search.json", query_string={"q": "товар и фид остатки"}).get_json()["groups"] for i in g["items"]]
    assert any(i["url"] == "/stock" for i in hits)
    hits = [i for g in c.get("/search.json", query_string={"q": "наши точки"}).get_json()["groups"] for i in g["items"]]
    assert [i["url"] for i in hits].count("/connections/points") == 1   # one line: the page of the menu, not the setting again
