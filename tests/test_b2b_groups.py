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


# ---- the invitation of a client, «Удалить» everywhere (the owner 2026-12-26) -----------------------------------------------------

def test_an_invitation_sets_the_company_the_point_and_the_ways_of_work_before_the_sign_up(tmp_path):
    from test_client_terms import accept, invite
    from tires_sync import b2b_methods
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    # a new point of a new company, with two ways of work
    path = invite(app, owner, tok, display_name="Сеть Новая", inv_methods=["sells", "hands"], inv_company="new", inv_company_name="Сеть Новая")
    new_id = next(c["id"] for c in groups.companies(conn) if c["name"] == "Сеть Новая")         # made with the link: seen at once
    assert "Компания «Сеть Новая»: новая точка" in page(owner, "/users?tab=invites")
    assert accept(app, path, "np-1").status_code == 302
    assert groups.company_of(conn, "np-1") == new_id
    ways = b2b_methods.state(conn, "np-1", NOW[:10])
    assert ways["sells"] and ways["hands"] and not ways["issues"]
    # a person of a point of an existing company: a login bound to that point, no client of its own
    path = invite(app, owner, tok, display_name="Мастер 2", inv_company=str(cid), inv_as="m:beta")
    assert accept(app, path, "m-beta2").status_code == 302
    assert groups.member(conn, "m-beta2")["point"] == "beta" and not b2b.is_client(conn, "m-beta2")
    # the owner of the client
    path = invite(app, owner, tok, display_name="Совладелец", inv_company=str(cid), inv_as="owner")
    assert accept(app, path, "boss2").status_code == 302 and groups.member(conn, "boss2")["kind"] == "owner"
    # refused with the message: ways of work for a person, a person without a company, a point of another company
    for bad in ({"inv_company": str(cid), "inv_as": "owner", "inv_methods": ["sells"]}, {"inv_as": "owner"},
                {"inv_company": str(new_id), "inv_as": "m:beta"}):
        r = owner.post("/users/invite", data=dict({"csrf": tok, "role": "client", "display_name": "X"}, **bad))
        assert r.status_code == 400, bad
    # nothing set: the invitation works as before (one client on its own)
    path = invite(app, owner, tok, display_name="Сам по себе")
    assert accept(app, path, "solo").status_code == 302 and groups.company_of(conn, "solo") is None and b2b.is_client(conn, "solo")
    actions = [j["action"] for j in groups.journal(conn, new_id)]
    assert "b2b_invite_applied" in actions and "b2b_point_joined" in actions


def test_an_invitation_whose_company_was_removed_still_makes_the_login(tmp_path):
    from test_client_terms import accept, invite
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    path = invite(app, owner, tok, display_name="Опоздал", inv_company="new", inv_company_name="Пустая сеть")
    gone = next(c["id"] for c in groups.companies(conn) if c["name"] == "Пустая сеть")
    groups.remove_company(conn, gone, NOW, "owner")
    assert accept(app, path, "late-1").status_code == 302
    assert users.exists(conn, "late-1") and groups.company_of(conn, "late-1") is None
    assert conn.execute("SELECT 1 FROM audit WHERE action = 'b2b_invite_unfinished'").fetchone()


def test_a_person_of_a_company_is_deleted_and_a_removed_company_comes_back(tmp_path):
    from tires_sync import users_admin
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    assert 'members/m-beta/remove' in page(owner, "/b2b/company/%d" % cid)
    assert post(owner, "/b2b/company/%d/members/m-beta/remove" % cid, tok).status_code == 302
    assert "m-beta" not in [m["login"] for m in groups.members(conn, cid)] and users_admin.deleted_at(conn, "m-beta")
    assert users.verify(conn, "m-beta", PASSWORD) is None
    empty = groups.create_company(conn, {"name": "Пустая"}, NOW, "owner")
    assert post(owner, "/b2b/company/%d/remove" % empty, tok).status_code == 302
    html = page(owner, "/b2b/companies")
    assert "data-removed-company=\"%d\"" % empty in html
    assert post(owner, "/b2b/company/%d/restore" % empty, tok).status_code == 302
    assert not groups.company(conn, empty)["removed_at"]
    assert "b2b_company_restored" in [j["action"] for j in groups.journal(conn, empty)]
    assert "b2b_member_removed" in [j["action"] for j in groups.journal(conn, cid)]


def test_the_card_of_a_b2b_client_has_delete_at_the_bottom(tmp_path):
    from tires_sync import users_admin
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    b2b.create(conn, {"login": "solo2", "password": "другой-пароль-5", "name": "Одиночка"}, NOW, "owner")
    html = page(owner, "/b2b/c/solo2")
    assert "data-client-delete" in html and 'action="/users/solo2/delete"' in html and "data-confirm" in html
    r = post(owner, "/users/solo2/delete", tok, next="/b2b")
    assert r.status_code == 302 and r.headers["Location"].endswith("/b2b") and users_admin.deleted_at(conn, "solo2")
    assert post(owner, "/users/beta/delete", tok, next="https://example.com/").headers["Location"].endswith("/users")
    assert "Метка для фильтра" in page(owner, "/b2b/c/buyer")


def test_a_refused_invitation_sent_again_makes_no_second_company_and_a_deleted_person_frees_the_point(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    bad = {"csrf": tok, "role": "client", "display_name": "X", "inv_company": "new", "inv_company_name": "Сеть Повтор", "inv_as": "owner"}
    assert owner.post("/users/invite", data=bad).status_code == 400
    ok = dict(bad, inv_as="point")
    assert owner.post("/users/invite", data=ok).status_code == 302 and owner.post("/users/invite", data=ok).status_code == 302
    assert [c["name"] for c in groups.companies(conn)].count("Сеть Повтор") == 1
    clash = dict(ok, inv_company_name="сеть тест")                                                # another firm of that name (any case)
    assert owner.post("/users/invite", data=clash).status_code == 400 and groups.point_logins(conn, cid) == ["buyer", "beta"]
    # beta's person deleted: the point may leave the company (the deleted one is not counted)
    groups.remove_member(conn, cid, "m-beta", NOW, "owner")
    assert groups.leave(conn, "beta", NOW, "owner") and groups.company_of(conn, "beta") is None
    # the partner and the client never delete nor bring back
    users.add_user(conn, "zaman3", PASSWORD, NOW, role="partner")
    partner = as_user(app, conn, "zaman3")
    assert post(partner, "/b2b/company/%d/members/m-alfa/remove" % cid, "tok").status_code == 403
    assert post(partner, "/b2b/company/%d/restore" % cid, "tok").status_code == 403
    assert post(as_user(app, conn, "boss"), "/b2b/company/%d/members/m-alfa/remove" % cid, "tok").status_code in (302, 403)
    assert groups.member(conn, "m-alfa") and not __import__("tires_sync.users_admin", fromlist=["x"]).deleted_at(conn, "m-alfa")


# ---- the client's panel: each way of work gives its section, «Работать как» (the owner 2026-12-26) ------------------------------

def test_hands_on_gives_the_section_right_after_the_catalog_and_the_button_under_the_header(tmp_path):
    from tires_sync import b2b_methods
    app, buyer, conn, cid = company(tmp_path)
    b2b.create(conn, {"login": "ref1", "password": "другой-пароль-6", "name": "Передающий"}, NOW, "owner")
    client = as_user(app, conn, "ref1")
    html = page(client, "/shop")
    assert "/shop/refer" not in html and client.get("/shop/refer").status_code == 404
    b2b_methods.save(conn, "ref1", {"hands": "1", "issues": "1"}, NOW[:10], NOW, "owner")       # «B2B → Программы» stay off
    html = page(client, "/shop")
    nav = html[html.index('class="shop-nav"'):]
    pos = [nav.index('href="%s"' % h) for h in ("/shop", "/shop/issue", "/shop/refer", "/shop/cart")]
    assert pos == sorted(pos)                                                                     # Каталог, Выдача, Передать, Корзина
    assert "data-refer-bar" in html and "data-refer-bar" not in page(client, "/shop/refer")
    r = client.post("/shop/profile", data={"csrf": "tok", "part": "referral", "back": "/shop/refer", "name": "Пётр", "phone": "+79001112244",
                                           "need": "зима R16"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/shop/refer")
    assert "Пётр" in page(client, "/shop/refer")


def test_work_as_shows_our_points_only_and_the_b2b_clients_by_company(tmp_path):
    from tires_sync import b2b_methods, order_points
    app, buyer, conn, cid = company(tmp_path)
    b2b_methods.save(conn, "beta", {"issues": "1"}, NOW[:10], NOW, "owner")                      # its point «B2B: Точка Бета»
    partner_point = b2b_methods.point_of(conn, "beta")
    owner = app.test_client()
    login(owner)
    html = page(owner, "/work-as")
    points_part = html[html.index("Наши точки"):html.index("Как B2B")]
    assert "B2B:" not in points_part and 'value="%d"' % partner_point not in points_part
    assert "Сеть Тест › Точка Альфа" in html and "Сеть Тест › Точка Бета" in html
    assert order_points.get_point(conn, partner_point)                                             # the point itself stays: only the list


def test_the_manager_and_his_phone_are_set_in_the_card(tmp_path):
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    users.add_user(conn, "manager2", PASSWORD, NOW, role="partner", display_name="Ирина")
    html = page(owner, "/b2b/c/beta")
    assert 'name="manager_phone"' in html and 'value="manager2"' in html                          # any active person of the office
    r = post(owner, "/b2b/c/beta", tok, name="Точка Бета", manager="manager2", manager_phone="+7 900 111-22-33")
    assert r.status_code == 302, re.findall(r'flash-text">([^<]+)', r.get_data(as_text=True))
    contact = b2b.manager_contact(conn, "beta")
    assert contact["phone"].endswith("9001112233") and contact["href"] and contact["name"] == "Ирина"
    assert post(owner, "/b2b/c/beta", tok, name="Точка Бета", manager_phone="12").status_code == 400


def test_orders_off_turns_the_cart_into_call_your_manager_and_prices_stay(tmp_path):
    from tires_sync import b2b_methods
    app, buyer, conn, cid = company(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    assert b2b_methods.may_order(conn, "buyer")                                                  # on for everyone by default
    before = page(buyer, "/shop")
    assert 'name="orders" value="1" checked' in page(owner, "/b2b/c/buyer")
    assert post(owner, "/b2b/c/buyer/methods", tok, orders_shown="1").status_code == 302
    assert not b2b_methods.may_order(conn, "buyer")
    groups_sum = conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    html = page(buyer, "/shop/cart")
    assert "data-contact-manager" in html and "Свяжитесь с менеджером" in html
    assert buyer.post("/shop/checkout", data={"csrf": "tok", "way": "delivery"}).headers["Location"].endswith("/shop/cart")
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == groups_sum
    m_alfa = as_user(app, conn, "m-alfa")                                                         # its point's switch
    assert "data-contact-manager" in page(m_alfa, "/shop/cart")
    assert re.findall(r"\d[\d\s]*₽", page(buyer, "/shop")) == re.findall(r"\d[\d\s]*₽", before)  # the prices did not move
    assert post(owner, "/b2b/c/buyer/methods", tok, orders_shown="1", orders="1").status_code == 302 and b2b_methods.may_order(conn, "buyer")
    assert "«Заказывает у нас» выключено" in page(owner, "/b2b/c/buyer/journal")
