"""The section «B2B» (the owner 2026-12-07): the menu item with «Клиенты» (search, filters, levels), «Заявки», «Условия», «Программы (KPI)»
(a stub); a new client (a typed or a made password); the card «Основное / Адреса / Условия / Заказы / Журнал» (kind, legal data, contacts
with roles, manager, status, level, source, tags, notes, start); the status (paused: no order; off: no sign-in, no order; the data stays);
the client's request for an address (accepted → offered at the checkout, rejected → the reason in «Профиль»); the checkout offers only the
approved addresses (both views); the conditions moved with the same prices, the old addresses redirect; the rights (the owner changes,
the partner looks)."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, post
from test_shop import make_shop, page, prices
from test_shop_cart import add, checkout, keys, shop
from test_shop_new_view import DELIVERY, new_view, order_id
from tires_sync import b2b_clients as b2b, orders, shop_cart, store, users

NOW = "2026-12-07T12:00:00"
PASSWORD = "длинный-пароль-1"
ADDR1 = dict(label="Склад", city="Тест", street="ул. Вторая", house="5", recipient="", recipient_phone="", driver_note="")
ADDR2 = dict(label="", city="Тест", street="пр. Третий", house="7", recipient="Кладовщик", recipient_phone="+7 900 333-44-55", driver_note="ворота 2")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def owner_of(app):
    owner = app.test_client()
    return owner, login(owner)


def as_user(app, conn, login_):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = login_
        session["epoch"] = store.get_session_epoch(conn, login_)
        session["csrf"] = "tok"
    return client


def actions(conn):
    return [r[0] for r in conn.execute("SELECT action FROM audit WHERE action LIKE 'b2b_%' ORDER BY id")]


def oid(r):
    return int(re.search(r"/shop/orders/(\d+)", r.headers["Location"]).group(1))


# ---- the section ---------------------------------------------------------------------------------------------------------------------

def test_the_section_has_its_menu_item_tabs_and_links_and_settings_lost_the_tab(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner, tok = owner_of(app)
    html = page(owner, "/b2b")
    assert 'href="/b2b" data-b2b-link' in html
    for href, label in (("/b2b", "Клиенты"), ("/b2b/requests", "Заявки")):
        assert '<a href="%s"' % href in html and label in html
    assert 'href="/b2b/terms">Общие правила B2B' in html                  # «Условия», «Программы»: «Настройки → B2B-клиенты» (2026-12-17)
    assert 'class="i on" href="/b2b/programs"' in page(owner, "/b2b/programs")
    assert 'href="/orders?tab=b2b"' in html and 'href="/shares"' in html
    assert "Программы включены" in page(owner, "/b2b/programs")              # the stub is gone: «Продаёт» (b2b_program, test_b2b_program)
    assert "/client-terms" not in page(owner, "/settings") and "Панель клиента" not in page(owner, "/settings")


def test_the_list_searches_and_filters(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner, tok = owner_of(app)
    lid = b2b.add_level(conn, "Партнёр", NOW, "owner")
    post(owner, "/b2b/c/buyer", tok, name="Шиномонтаж Альфа", kind="tire_service", inn="7700000000", level_id=str(lid), tags="опт, север")
    b2b.save_contact(conn, "buyer", "", {"name": "Пётр", "role": "Закупки", "phone": "+7 900 555-66-77"}, NOW, "owner")
    post(owner, "/b2b/new", tok, name="Мастер Бета", login="beta", password="другой-пароль-2", kind="master")
    b2b.set_status(conn, "beta", "paused", NOW, "owner")

    def shown(url):
        return re.findall(r'data-client="([^"]+)"', page(owner, url))
    assert shown("/b2b") == ["buyer", "beta"]
    assert shown("/b2b?q=альфа") == ["buyer"] and shown("/b2b?q=7700000000") == ["buyer"] and shown("/b2b?q=5556677") == ["buyer"]
    assert shown("/b2b?q=петр") == [] and shown("/b2b?q=пётр") == ["buyer"] and shown("/b2b?q=север") == ["buyer"]
    assert shown("/b2b?kind=master") == ["beta"] and shown("/b2b?status=paused") == ["beta"] and shown("/b2b?level=%d" % lid) == ["buyer"]
    b2b.remove_level(conn, lid, NOW, "owner")
    assert b2b.info(conn, "buyer")["level"] == "Партнёр"                                   # a removed level stays where it is


# ---- a new client --------------------------------------------------------------------------------------------------------------------

def test_a_new_client_with_a_made_password_shown_once_and_with_a_typed_one(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner, tok = owner_of(app)
    r = post(owner, "/b2b/new", tok, name="ООО Пример", kind="workshop", phone="+7 900 000-11-22", login="Shina-Test", password="",
             inn="770000000000", legal_name="ООО «Пример»", source="Авито", started_on="2026-12-01")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Пароль показан один раз" in html and r.headers["Cache-Control"] == "no-store"
    made = re.search(r"<code data-password>([^<]+)</code>", html).group(1)
    assert len(made) == 12 and users.verify(conn, "shina-test", made) == "shina-test"
    card = b2b.info(conn, "shina-test")
    assert (card["name"], card["kind"], card["phone"], card["inn"], card["source"], card["started_on"], card["status"]) == \
        ("ООО Пример", "workshop", "+79000001122", "770000000000", "Авито", "2026-12-01", "active")
    assert users.get_role(conn, "shina-test")["role"] == "client" and "b2b_client_created" in actions(conn)
    assert made not in page(owner, "/b2b/c/shina-test") and made not in page(owner, "/b2b/c/shina-test/journal")
    assert not conn.execute("SELECT COUNT(*) FROM audit WHERE detail LIKE ?", ("%" + made + "%",)).fetchone()[0]
    r = post(owner, "/b2b/new", tok, name="Второй", login="second", password="другой-пароль-2")
    assert r.status_code == 302 and r.headers["Location"].endswith("/b2b/c/second")


@pytest.mark.parametrize("form, field", [
    (dict(name="", login="x1"), "name"), (dict(name="А", login="Плохой логин"), "login"), (dict(name="А", login="buyer"), "login"),
    (dict(name="А", login="newone", password="short"), "password"), (dict(name="А", login="newone", phone="12"), "phone"),
    (dict(name="А", login="newone", manager="buyer"), "manager"), (dict(name="А", login="newone", inn="123"), "inn"),
    (dict(name="А", login="newone", kind="shop"), "kind"), (dict(name="А", login="newone", level_id="99"), "level_id")])
def test_a_refused_new_client_leaves_nothing(tmp_path, form, field):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner, tok = owner_of(app)
    count = conn.execute("SELECT COUNT(*) FROM panel_user").fetchone()[0]
    r = post(owner, "/b2b/new", tok, **form)
    assert r.status_code == 400 and 'data-field-error="%s"' % field in r.get_data(as_text=True)
    assert conn.execute("SELECT COUNT(*) FROM panel_user").fetchone()[0] == count and not conn.execute("SELECT 1 FROM b2b_client").fetchone()


# ---- the card ------------------------------------------------------------------------------------------------------------------------

def test_the_card_saves_its_fields_and_contacts_with_the_journal(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    users.add_user(conn, "mgr1", PASSWORD, NOW, role="chats", display_name="Менеджер Один")
    owner, tok = owner_of(app)
    html = page(owner, "/b2b/c/buyer")
    for label, url in (("Основное", ""), ("Адреса", "/addresses"), ("Условия", "/terms"), ("Заказы", "/orders"), ("Журнал", "/journal")):
        assert '<a href="/b2b/c/buyer%s"' % url in html and label in html
    r = post(owner, "/b2b/c/buyer", tok, name="ИП Тестовый", kind="master", phone="8 900 123-45-67", manager="mgr1", notes="звонить после 10")
    assert r.status_code == 302
    card = b2b.info(conn, "buyer")
    assert card["manager"] == "mgr1" and card["notes"] == "звонить после 10" and users.get_role(conn, "buyer")["display_name"] == "ИП Тестовый"
    assert shop_cart.profile(conn, "buyer")["phone"] == "+79001234567"                   # the same phone the client sees in «Профиль»
    post(owner, "/b2b/c/buyer", tok, name="ИП Тестовый", kind="master", phone="8 900 123-45-67", manager="mgr1", notes="звонить после 10")
    assert actions(conn).count("b2b_client_saved") == 1                                  # nothing changed: no line
    assert post(owner, "/b2b/c/buyer/contacts", tok, name="Анна", role="Бухгалтерия", phone="+7 900 765-43-21",
                email="anna@example.com").status_code == 302
    assert post(owner, "/b2b/c/buyer/contacts", tok, name="Олег", email="плохо").status_code == 400
    (c,) = b2b.contacts(conn, "buyer")
    post(owner, "/b2b/c/buyer/contacts", tok, id=str(c["id"]), name="Анна", role="Директор")
    assert b2b.contacts(conn, "buyer")[0]["role"] == "Директор"
    post(owner, "/b2b/c/buyer/contacts/%d/remove" % c["id"], tok)
    assert b2b.contacts(conn, "buyer") == []
    journal = page(owner, "/b2b/c/buyer/journal")
    for text in ("название — → ИП Тестовый", "тип — → Мастер", "ответственный — → mgr1", "добавлен контакт Анна (Бухгалтерия)",
                 "контакт Анна (Бухгалтерия) → Анна (Директор)", "удалён контакт Анна (Директор)"):
        assert text in journal, text


def test_paused_never_orders_off_never_signs_in_and_the_data_stays(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    add(client, keys(page(client))[0])
    assert checkout(client).status_code == 302
    owner, tok = owner_of(app)
    post(owner, "/b2b/c/buyer/status", tok, status="paused")
    assert b2b.status_of(conn, "buyer") == "paused" and users.is_active(conn, "buyer")
    add(client, keys(page(client))[0])
    r = checkout(client)
    assert r.status_code == 400 and "Заказы приостановлены" in r.get_data(as_text=True)
    post(owner, "/b2b/c/buyer/status", tok, status="off")
    assert not users.is_active(conn, "buyer") and users.verify(conn, "buyer", "длинный-пароль-1") is None
    assert checkout(client).status_code == 302 and client.get("/shop").status_code == 302      # the session ended: to /login
    view = [shop_cart.Line(g, q, object()) for g, q in shop_cart.cart(conn, "buyer").items()]
    with pytest.raises(shop_cart.CartError, match="выключен"):
        shop_cart.place(conn, "buyer", "x", view, {"phone": "+79000000000", "address": "адрес 12345"}, None, "", NOW)
    assert conn.execute("SELECT COUNT(*) FROM shop_order").fetchone()[0] == 1 and shop_cart.cart(conn, "buyer")
    assert "№%d" % conn.execute("SELECT order_id FROM shop_order").fetchone()[0] in page(owner, "/b2b/c/buyer/orders")
    post(owner, "/b2b/c/buyer/status", tok, status="active")
    assert users.verify(conn, "buyer", "длинный-пароль-1") == "buyer" and b2b.may_order(conn, "buyer") is None
    assert "статус Активен → Приостановлен" in page(owner, "/b2b/c/buyer/journal")


def test_the_clients_manager_gets_its_new_orders(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    users.add_user(conn, "mgr1", PASSWORD, NOW, role="chats")
    owner, tok = owner_of(app)
    post(owner, "/b2b/c/buyer", tok, name="buyer", manager="mgr1")
    add(client, keys(page(client))[0])
    assert orders.get_card(conn, oid(checkout(client)))["responsible"] == "mgr1"
    users.set_active(conn, "mgr1", False, NOW, "owner")                                    # off: the general one again
    add(client, keys(page(client))[0])
    assert orders.get_card(conn, oid(checkout(client)))["responsible"] == "zaman1"


def test_the_orders_tab_reads_the_sum_the_average_and_the_last(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    ks = keys(page(client))
    add(client, ks[0], qty="2")
    first = oid(checkout(client))
    add(client, ks[0], qty="4")
    second = oid(checkout(client))
    rows = b2b.orders_of(conn, "buyer")
    s = b2b.orders_summary(rows)
    total = sum(i["qty"] * i["sale_unit"] for o in (first, second) for i in orders.get_card(conn, o)["items"])
    assert (s["count"], s["sum"], s["avg"], s["last"]["id"]) == (2, total, round(total / 2), second)
    owner, tok = owner_of(app)
    html = page(owner, "/b2b/c/buyer/orders")
    assert 'href="/orders/%d"' % first in html and "Средний чек" in html
    assert b2b.orders_summary(b2b.orders_of(conn, "buyer", "2000-01-01", "2000-01-02"))["count"] == 0


# ---- the addresses and the requests -------------------------------------------------------------------------------------------------

def test_the_addresses_add_change_default_and_remove_with_the_history(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner, tok = owner_of(app)
    assert post(owner, "/b2b/c/buyer/addresses", tok, **ADDR1).status_code == 302
    assert post(owner, "/b2b/c/buyer/addresses", tok, **ADDR2).status_code == 302
    a1, a2 = b2b.addresses(conn, "buyer")
    assert a1["is_default"] and not a2["is_default"]
    post(owner, "/b2b/c/buyer/addresses/%d/default" % a2["id"], tok)
    assert [a["id"] for a in b2b.addresses(conn, "buyer")] == [a2["id"], a1["id"]]
    assert post(owner, "/b2b/c/buyer/addresses", tok, id=str(a1["id"]), **dict(ADDR1, house="")).status_code == 400
    assert post(owner, "/b2b/c/buyer/addresses", tok, id=str(a1["id"]), **dict(ADDR1, house="6")).status_code == 302
    post(owner, "/b2b/c/buyer/addresses/%d/remove" % a2["id"], tok)
    left = b2b.addresses(conn, "buyer")
    assert [a["id"] for a in left] == [a1["id"]] and left[0]["is_default"]
    html = page(owner, "/b2b/c/buyer/addresses")
    assert "ул. Вторая, д. 6" in html and "История адресов" in html and "Удалённые:" in html and "удалён адрес «Тест, пр. Третий, д. 7»" in html
    users.add_user(conn, "buyer2", PASSWORD, NOW, role="client")
    assert b2b.address(conn, "buyer2", a1["id"]) is None
    with pytest.raises(b2b.ClientError):
        b2b.remove_address(conn, "buyer2", a1["id"], NOW, "owner")


def test_the_client_asks_for_an_address_the_office_accepts_or_rejects(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    for view in (False, True):                                                            # both views of «Профиль» draw the form
        new_view(conn, "all" if view else "off")
        assert 'action="/shop/address-request"' in page(client, "/shop/profile")
    r = post(client, "/shop/address-request", "tok", **dict(ADDR2, house=""))
    assert r.status_code == 400 and "Дом: впишите" in r.get_data(as_text=True)
    assert post(client, "/shop/address-request", "tok", **ADDR2).status_code == 302
    assert post(client, "/shop/address-request", "tok", **ADDR1).status_code == 302
    r1, r2 = sorted(b2b.requests(conn, "new"), key=lambda r: r["id"])
    owner, tok = owner_of(app)
    assert '<span class="sb-count sb-count--red" title="Заявки клиентов ждут ответа">2</span>' in page(owner, "/b2b")
    assert 'data-request="%d"' % r1["id"] in page(owner, "/b2b/requests")
    assert "Заявки клиента на адрес" in page(owner, "/b2b/c/buyer/addresses")
    assert post(owner, "/b2b/requests/%d/reject" % r2["id"], tok, reason="").status_code == 302 and b2b.pending_count(conn) == 2
    post(owner, "/b2b/requests/%d/reject" % r2["id"], tok, reason="Адрес вне зоны доставки")
    post(owner, "/b2b/requests/%d/accept" % r1["id"], tok, next="/b2b/c/buyer/addresses")
    assert b2b.pending_count(conn) == 0 and [a["street"] for a in b2b.addresses(conn, "buyer")] == ["пр. Третий"]
    post(owner, "/b2b/requests/%d/accept" % r2["id"], tok)                                  # decided: nothing more happens
    assert len(b2b.addresses(conn, "buyer")) == 1
    profile = page(client, "/shop/profile")
    assert "принята" in profile and "отклонена" in profile and "Причина: Адрес вне зоны доставки" in profile
    other = as_user(app, conn, "buyer")                                                    # never another's request decided by a client
    assert other.post("/b2b/requests/%d/accept" % r1["id"], data={"csrf": "tok"}).status_code == 403


def test_the_new_checkout_offers_only_the_approved_addresses(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    new_view(conn)
    b2b.save_contact(conn, "buyer", "", {"name": "Пётр"}, NOW, "owner")
    a1 = b2b.save_address(conn, "buyer", "", ADDR1, NOW, "owner")
    a2 = b2b.save_address(conn, "buyer", "", ADDR2, NOW, "owner")
    add(client, keys(page(client))[0])
    cart = page(client, "/shop/cart")
    assert 'name="address_id" value="%d" checked' % a1 in cart and "пр. Третий, д. 7" in cart and 'name="city"' not in cart
    r = post(client, "/shop/checkout", "tok", way="delivery", phone="+7 900 111-22-33", address_id=str(a2))
    card = orders.get_card(conn, order_id(r))
    assert card["comment"] == "Доставка: Тест, пр. Третий, д. 7. Получатель: Кладовщик, +79003334455. Водителю: ворота 2"
    assert not shop_cart.delivery(conn, "buyer")["saved"]
    add(client, keys(page(client))[0])
    r = post(client, "/shop/checkout", "tok", way="delivery", phone="+7 900 111-22-33", address_id=str(a1))
    assert orders.get_card(conn, order_id(r))["comment"] == "Доставка: Тест, ул. Вторая, д. 5. Получатель: Пётр, +79001112233"
    add(client, keys(page(client))[0])                                                     # typed by hand: refused while there is a list
    r = post(client, "/shop/checkout", "tok", way="delivery", phone="+7 900 111-22-33", **DELIVERY)
    assert r.status_code == 400 and "Выберите адрес доставки из списка" in r.get_data(as_text=True)
    users.add_user(conn, "buyer2", PASSWORD, NOW, role="client")
    other_id = b2b.save_address(conn, "buyer2", "", ADDR1, NOW, "owner")
    r = post(client, "/shop/checkout", "tok", way="delivery", phone="+7 900 111-22-33", address_id=str(other_id))
    assert r.status_code == 400 and "Этого адреса больше нет" in r.get_data(as_text=True)
    assert post(client, "/shop/checkout", "tok", way="point", point_id=str(pid), phone="+7 900 111-22-33").status_code == 302


def test_the_old_checkout_offers_the_approved_addresses_too(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    aid = b2b.save_address(conn, "buyer", "", ADDR2, NOW, "owner")
    add(client, keys(page(client))[0])
    cart = page(client, "/shop/cart")
    assert 'name="address_id"' in cart and 'name="address"' not in cart
    r = checkout(client, way="delivery", address="", address_id=str(aid))
    assert r.status_code == 302
    assert orders.get_card(conn, oid(r))["comment"].startswith("Доставка: Тест, пр. Третий, д. 7. Получатель: Кладовщик")
    assert conn.execute("SELECT place FROM shop_order WHERE order_id = ?", (oid(r),)).fetchone()[0] == "Тест, пр. Третий, д. 7"
    add(client, keys(page(client))[0])
    assert checkout(client, way="point", point_id=str(pid), address="", address_id=str(aid)).status_code == 302


# ---- the conditions moved, the old addresses, the rights ----------------------------------------------------------------------------

def test_the_conditions_are_in_b2b_with_the_same_prices_and_the_old_addresses_lead_there(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(10, 20))
    owner, tok = owner_of(app)
    before = sorted(prices(page(buyer)))
    assert sorted(prices(page(owner, "/b2b/c/buyer/preview"))) == before
    html = page(owner, "/b2b/c/buyer/terms")
    assert 'action="/b2b/c/buyer/terms"' in html and "client-brands" in html
    assert 'href="/b2b/c/buyer/terms"' in page(owner, "/b2b/terms")
    assert sorted(prices(page(buyer))) == before
    for old, new in (("/client-terms", "/b2b/terms"), ("/client-terms/c/buyer", "/b2b/c/buyer/terms"),
                     ("/client-terms/c/buyer/preview?size=245/45R18", "/b2b/c/buyer/preview?size=245/45R18")):
        r = owner.get(old)
        assert r.status_code == 301 and r.headers["Location"].endswith(new), old
    r = owner.post("/client-terms/c/buyer", data={"csrf": tok, "bk": "laufenn"})
    assert r.status_code == 307 and r.headers["Location"].endswith("/b2b/c/buyer/terms")


@pytest.mark.parametrize("role", ["partner", "chats", "viewer", "client"])
def test_the_owner_changes_the_partner_looks_nobody_else(tmp_path, role):
    app, buyer, conn, _ = make_shop(tmp_path)
    aid = b2b.save_address(conn, "buyer", "", ADDR1, NOW, "owner")
    rid = b2b.request_address(conn, "buyer", ADDR2, NOW)
    lid = b2b.add_level(conn, "Партнёр", NOW, "owner")
    cid = b2b.save_contact(conn, "buyer", "", {"name": "Анна"}, NOW, "owner")
    if role != "client":
        users.add_user(conn, "who", PASSWORD, NOW, role=role)
    other = as_user(app, conn, "buyer" if role == "client" else "who")
    pages = ("/b2b", "/b2b/requests", "/b2b/terms", "/b2b/programs", "/b2b/new", "/b2b/c/buyer", "/b2b/c/buyer/addresses",
             "/b2b/c/buyer/orders", "/b2b/c/buyer/journal", "/b2b/c/buyer/terms")
    assert [other.get(u).status_code for u in pages] == ([200] * len(pages) if role == "partner" else [403] * len(pages))
    for url, data in (("/b2b/new", dict(name="Х", login="hacker", password="длинный-пароль-9")), ("/b2b/c/buyer", dict(name="Х")),
                      ("/b2b/c/buyer/status", dict(status="off")), ("/b2b/c/buyer/addresses", ADDR2),
                      ("/b2b/c/buyer/addresses/%d/remove" % aid, {}), ("/b2b/c/buyer/addresses/%d/default" % aid, {}),
                      ("/b2b/c/buyer/contacts", dict(name="Х")), ("/b2b/c/buyer/contacts/%d/remove" % cid, {}),
                      ("/b2b/requests/%d/accept" % rid, {}), ("/b2b/requests/%d/reject" % rid, dict(reason="нет")),
                      ("/b2b/levels", dict(name="Х")), ("/b2b/levels/%d/remove" % lid, {})):
        assert other.post(url, data=dict(data, csrf="tok")).status_code == 403, url
    assert not users.exists(conn, "hacker") and users.is_active(conn, "buyer") and len(b2b.addresses(conn, "buyer")) == 1
    assert b2b.pending_count(conn) == 1 and len(b2b.contacts(conn, "buyer")) == 1 and len(b2b.levels(conn)) == 1
    if role == "partner":
        html = page(other, "/b2b/c/buyer")
        assert "ro-form" in html and 'action="/b2b/c/buyer/status"' not in html and 'action="/b2b/c/buyer/contacts"' not in html
        assert "+ Новый клиент" not in page(other, "/b2b") and "Принять" not in page(other, "/b2b/requests")


def test_a_login_that_is_not_a_client_has_no_card(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    users.add_user(conn, "olya", PASSWORD, NOW, role="chats")
    owner, tok = owner_of(app)
    for url in ("/b2b/c/olya", "/b2b/c/olya/addresses", "/b2b/c/olya/orders", "/b2b/c/olya/journal", "/b2b/c/nobody"):
        assert owner.get(url).status_code == 404, url
    assert owner.post("/b2b/c/olya/status", data={"csrf": tok, "status": "off"}).status_code == 404
    assert users.is_active(conn, "olya")


def test_the_b2b_tables_come_again_on_an_old_base_without_harm(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    b2b.add_level(conn, "Партнёр", NOW, "owner")
    conn.close()
    conn = store.connect(tmp_path / "t.db")                          # the schema runs again: nothing lost, nothing doubled
    assert [l["name"] for l in b2b.levels(conn)] == ["Партнёр"]
