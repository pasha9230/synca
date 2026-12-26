"""«B2B → Компании» (b2b_groups, the owner 2026-12-25): a company of two and more points, each with its own address and money; the people
of a company with their own logins — a person of a point sees and orders for its point only (in every address of the client's panel), the
owner of the client sees every point and chooses whose point he works as; only the office adds and changes points and people; the money
stays each point's own; the list groups the points under their company; the journal «кто и когда»; the search and «Выгрузить»."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, post
from test_shop import page
from test_shop_cart import add, checkout, keys, shop
from tires_sync import b2b_clients as b2b, b2b_groups as groups, store, users
from tires_sync.panel.common import acting_people

NOW = "2026-12-25T12:00:00"
PASSWORD = "длинный-пароль-1"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def as_user(app, conn, login_):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = login_
        session["epoch"] = store.get_session_epoch(conn, login_)
        session["csrf"] = "tok"
    return client


def oid(r):
    return int(re.search(r"/shop/orders/(\d+)", r.headers["Location"]).group(1))


def order(client):
    add(client, keys(page(client))[0], qty="1")
    r = checkout(client)
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    return oid(r)


def company(tmp_path):
    """«buyer» and «beta» — two points of the company «Сеть Тест»; «m-alfa» a master of buyer, «m-beta» a manager of beta, «boss» the owner."""
    app, buyer, conn, tg, pid = shop(tmp_path)
    b2b.create(conn, {"login": "beta", "password": "другой-пароль-2", "name": "Точка Бета"}, NOW, "owner")
    users.set_own_name(conn, "buyer", "Точка Альфа", NOW)
    from tires_sync import client_terms
    client_terms.set_warehouses(conn, "beta", (1,), NOW, "o")
    cid = groups.create_company(conn, {"name": "Сеть Тест", "inn": "7700000001"}, NOW, "owner")
    for p in ("buyer", "beta"):
        groups.join(conn, p, cid, NOW, "owner")
    groups.add_member(conn, cid, {"login": "m-alfa", "password": PASSWORD, "name": "Мастер Альфы", "kind": "point", "point": "buyer", "job": "Мастер"}, NOW, "owner")
    groups.add_member(conn, cid, {"login": "m-beta", "password": PASSWORD, "name": "Менеджер Беты", "kind": "point", "point": "beta"}, NOW, "owner")
    groups.add_member(conn, cid, {"login": "boss", "password": PASSWORD, "name": "Хозяин", "kind": "owner"}, NOW, "owner")
    return app, buyer, conn, cid


# ---- the person of a point -------------------------------------------------------------------------------------------------------

def test_a_person_of_a_point_works_as_its_point_and_is_named_in_the_journal(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    alfa = as_user(app, conn, "m-alfa")
    before = conn.execute("SELECT MAX(id) FROM audit").fetchone()[0]
    html = page(alfa)
    assert "data-b2b-bar" in html and "Точка Альфа" in html and "Точка Бета" not in html
    no = order(alfa)
    assert conn.execute("SELECT login FROM shop_order WHERE order_id = ?", (no,)).fetchone()[0] == "buyer"      # the point's order and money
    authors = {r[0] for r in conn.execute("SELECT author FROM audit WHERE id > ?", (before,))}
    assert "m-alfa" in authors and "buyer" not in authors                                                    # the journals name the person, never the point


def test_a_person_of_a_point_never_sees_another_point_in_any_address(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    beta_no = order(as_user(app, conn, "m-beta"))
    alfa = as_user(app, conn, "m-alfa")
    alfa_no = order(alfa)
    assert conn.execute("SELECT login FROM shop_order WHERE order_id = ?", (beta_no,)).fetchone()[0] == "beta"
    assert alfa.get("/shop/orders/%d" % beta_no).status_code in (403, 404)
    assert post(alfa, "/shop/orders/%d/cancel" % beta_no, "tok").status_code in (302, 403, 404)
    assert conn.execute("SELECT s.kind FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (beta_no,)).fetchone()[0] == "open"
    for url in ("/shop", "/shop/cart", "/shop/orders", "/shop/profile", "/shop/requests", "/shop/shares", "/shop/prices", "/shop/calc", "/whats-new"):
        r = alfa.get(url)
        assert r.status_code == 200, url
        body = r.get_data(as_text=True)
        assert "Точка Бета" not in body and "/shop/orders/%d" % beta_no not in body, url
    assert "/shop/orders/%d" % alfa_no in page(alfa, "/shop/orders")
    exported = alfa.get("/shop/orders/export?xf=csv").get_data().decode("utf-8-sig")
    numbers = [line.split(";")[0] for line in exported.splitlines()[1:]]
    assert numbers == [str(alfa_no)]
    assert alfa.get("/shop/company").status_code == 403                             # «Мои точки» is the owner's
    assert post(alfa, "/shop/point", "tok", point="beta").status_code == 403         # no switch to another point
    assert "Точка Бета" not in page(alfa)
    assert alfa.get("/b2b").status_code in (302, 403) and alfa.get("/b2b/companies").status_code in (302, 403)


def test_the_owner_sees_every_point_and_works_as_the_one_he_chose(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    beta_no = order(as_user(app, conn, "m-beta"))
    boss = as_user(app, conn, "boss")
    html = page(boss)
    assert 'action="/shop/point"' in html and "Точка Альфа" in html and "Точка Бета" in html and 'href="/shop/company"' in html
    mine = page(boss, "/shop/company")
    assert re.findall(r'data-point="([^"]+)"', mine) == ["buyer", "beta"] and "data-total" in mine
    assert "/shop/orders/%d" % beta_no not in page(boss, "/shop/orders")              # the first point: buyer
    r = post(boss, "/shop/point", "tok", point="beta", back="/shop/orders")
    assert r.status_code == 302 and r.headers["Location"].endswith("/shop/orders")
    assert "/shop/orders/%d" % beta_no in page(boss, "/shop/orders")
    no = order(boss)
    assert conn.execute("SELECT login FROM shop_order WHERE order_id = ?", (no,)).fetchone()[0] == "beta"
    assert post(boss, "/shop/point", "tok", point="stranger").status_code == 403


def test_a_switched_off_point_or_person_cannot_sign_in_and_the_point_keeps_its_people(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    alfa = as_user(app, conn, "m-alfa")
    b2b.set_status(conn, "buyer", "off", NOW, "owner")
    r = alfa.get("/shop")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert users.verify(conn, "m-alfa", PASSWORD) is None                            # its sign-in is refused at once
    boss = as_user(app, conn, "boss")
    assert "Точка Альфа" not in page(boss) and "Точка Бета" in page(boss)              # the owner: the points switched on only
    b2b.set_status(conn, "buyer", "active", NOW, "owner")
    groups.set_member_active(conn, cid, "m-alfa", False, NOW, "owner")
    assert users.verify(conn, "m-alfa", PASSWORD) is None
    with pytest.raises(groups.GroupError):
        groups.leave(conn, "buyer", NOW, "owner")                                   # its person first
    with pytest.raises(groups.GroupError):
        groups.remove_company(conn, cid, NOW, "owner")


def test_a_person_changes_its_own_password_never_the_points_and_cannot_rename_the_point(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    alfa = as_user(app, conn, "m-alfa")
    r = post(alfa, "/account/password", "tok", old=PASSWORD, new="новый-пароль-333", new2="новый-пароль-333")
    assert r.status_code == 302
    assert users.verify(conn, "m-alfa", "новый-пароль-333") == "m-alfa"
    assert users.verify(conn, "buyer", PASSWORD) == "buyer"
    with pytest.raises(users.UserError):
        users.set_own_name(conn, "buyer", "Другое имя", NOW)
    assert users.get_role(conn, "buyer")["display_name"] == "Точка Альфа"


def test_the_people_are_no_clients_of_their_own(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    assert [c["login"] for c in b2b.list_clients(conn)] == ["buyer", "beta"] or {c["login"] for c in b2b.list_clients(conn)} == {"buyer", "beta"}
    with app.test_request_context():
        assert {p["login"] for p in acting_people(conn, "client")} == {"buyer", "beta"}
    from tires_sync import b2b_kpi, users_admin
    assert {c["login"] for c in b2b_kpi.clients(conn)} == {"buyer", "beta"}
    assert not {"m-alfa", "m-beta", "boss"} & {u["login"] for u in users_admin.people(conn, NOW)}
    assert not b2b.is_client(conn, "m-alfa")
    owner = app.test_client()
    login(owner)
    assert owner.get("/b2b/c/m-alfa").status_code == 404                              # no card, no money on a person's login


# ---- the office ----------------------------------------------------------------------------------------------------------------

def test_the_list_groups_the_points_under_the_company_and_searches_it(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    b2b.create(conn, {"login": "solo", "password": "другой-пароль-3", "name": "Одиночка"}, NOW, "owner")
    owner = app.test_client()
    login(owner)
    html = page(owner, "/b2b")
    assert 'data-company="%d"' % cid in html and "Компания: Сеть Тест" in html
    assert re.findall(r'data-client="([^"]+)" data-in-company', html) == ["buyer", "beta"]
    assert 'data-client="solo">' in html and "m-alfa" not in html
    assert re.findall(r'data-client="([^"]+)"', page(owner, "/b2b?q=Сеть")) == ["buyer", "beta"]
    assert re.findall(r'data-client="([^"]+)"', page(owner, "/b2b?q=Хозяин")) == ["buyer", "beta"]
    companies = page(owner, "/b2b/companies")
    assert 'data-company="%d"' % cid in companies and 'data-point="buyer"' in companies
    assert 'data-company="%d"' % cid not in page(owner, "/b2b/companies?q=нетакой")
    assert 'data-company="%d"' % cid in page(owner, "/b2b/companies?q=Менеджер Беты")
    csv = owner.get("/b2b/companies/export?xf=csv").get_data().decode("utf-8-sig")
    assert "Сеть Тест" in csv and "Точка Альфа" in csv and "Итого: точек 2" in csv
    assert "Компания" in page(owner, "/b2b/c/buyer") and 'data-company-link' in page(owner, "/b2b/c/buyer")


def test_the_card_of_the_company_sums_the_money_of_its_points(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    order(as_user(app, conn, "m-alfa"))
    order(as_user(app, conn, "m-beta"))
    owner = app.test_client()
    login(owner)
    html = page(owner, "/b2b/company/%d" % cid)
    assert re.findall(r'<tr data-point="([^"]+)"', html) == ["buyer", "beta"]
    assert re.findall(r'data-member="([^"]+)"', html) == ["boss", "m-alfa", "m-beta"]
    month = conn.execute("SELECT substr(MAX(created_at), 1, 7) FROM shop_order").fetchone()[0]       # the app's clock
    m = groups.money(conn, ["buyer", "beta"], month)
    assert m["total"]["orders"] == m["rows"]["buyer"]["orders"] + m["rows"]["beta"]["orders"] == 2
    assert m["total"]["limit"] == round(m["rows"]["buyer"]["limit"] + m["rows"]["beta"]["limit"], 2)
    assert "data-total" in html and "Итого по компании" in html


def test_the_office_adds_moves_switches_and_the_journal_says_who_and_when(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    r = post(owner, "/b2b/companies/new", tok, name="Вторая сеть")
    assert r.status_code == 302
    cid2 = int(r.headers["Location"].rsplit("/", 1)[1])
    assert post(owner, "/b2b/company/%d/join" % cid2, tok, point="beta").status_code == 302
    assert groups.company_of(conn, "beta") == cid                                      # its person m-beta: refused
    assert post(owner, "/b2b/company/%d/members/m-beta" % cid, tok, name="Менеджер Беты", kind="point", point="buyer").status_code == 302
    assert groups.member(conn, "m-beta")["point"] == "buyer"
    assert post(owner, "/b2b/company/%d/join" % cid2, tok, point="beta").status_code == 302
    assert groups.company_of(conn, "beta") == cid2
    # a new point of the company from «+ Новая точка»
    assert 'name="company" value="%d"' % cid in page(owner, "/b2b/new?company=%d" % cid)
    post(owner, "/b2b/new", tok, name="Точка Гамма", login="gamma", password="другой-пароль-4", company=str(cid))
    assert groups.company_of(conn, "gamma") == cid
    # a person: made with a password shown once, switched off and back, a new password
    r = post(owner, "/b2b/company/%d/members" % cid, tok, name="Новый мастер", kind="point", point="gamma", login="m-gamma")
    assert r.status_code == 200 and "data-made-member" in r.get_data(as_text=True) and r.headers["Cache-Control"] == "no-store"
    assert post(owner, "/b2b/company/%d/members/m-gamma/active" % cid, tok, on="").status_code == 302
    assert not groups.member(conn, "m-gamma")["active"]
    assert post(owner, "/b2b/company/%d/members/m-gamma/active" % cid, tok, on="1").status_code == 302
    assert post(owner, "/b2b/company/%d/members/m-gamma/password" % cid, tok).status_code == 200
    assert post(owner, "/b2b/company/%d/members" % cid, tok, name="Чужая", kind="point", point="beta", login="m-x").status_code == 400
    assert post(owner, "/b2b/company/%d/leave" % cid2, tok, point="beta").status_code == 302 and groups.company_of(conn, "beta") is None
    actions = [j["action"] for j in groups.journal(conn, cid)]
    for a in ("b2b_company_created", "b2b_point_joined", "b2b_point_left", "b2b_member_added", "b2b_member_saved", "b2b_member_off",
              "b2b_member_on", "b2b_member_password"):
        assert a in actions, a
    html = page(owner, "/b2b/company/%d" % cid)
    assert "Менеджер Беты" in html and "Точка: Точка Бета → Точка Альфа" in html
    assert "стал точкой компании" in page(owner, "/b2b/c/gamma/journal")


def test_the_partner_looks_and_never_changes(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    users.add_user(conn, "zaman2", PASSWORD, NOW, role="partner")
    partner = as_user(app, conn, "zaman2")
    assert partner.get("/b2b/company/%d" % cid).status_code == 200
    assert post(partner, "/b2b/company/%d" % cid, "tok", name="Иначе").status_code == 403
    assert post(partner, "/b2b/company/%d/members" % cid, "tok", name="X", kind="owner", login="m-z").status_code == 403
    assert post(partner, "/b2b/companies/new", "tok", name="Z").status_code == 403


def test_a_client_without_a_company_works_as_before(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    assert "data-b2b-bar" not in page(buyer)
    no = order(buyer)
    assert conn.execute("SELECT login FROM shop_order WHERE order_id = ?", (no,)).fetchone()[0] == "buyer"
    assert buyer.get("/shop/company").status_code == 403
    users.set_own_name(conn, "buyer", "Своё имя", NOW)                                   # renames itself as before
