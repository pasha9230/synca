"""«Работать как …» (the owner 2026-12-20): the owner and the partner work as a point (test_as_point.py), as a B2B client or as a driver —
that person's panel with no more rights than one's own, the bar with «Сменить» and «Выйти», every author «<name> за клиента «X»» / «за
водителя «X»». Looking writes nothing of the client's: nothing read in the chat, no cart, no settings. Everything here is made up."""
from __future__ import annotations

import json
import re

import pytest

import test_delivery as td
from panel_helpers import login, post
from test_roles import sign_in
from test_shop import page
from test_shop_cart import add, checkout, keys, second_client, shop
from tires_sync import delivery, messenger as ms, orders, roles, shop_cart, store, user_prefs, users, users_admin

NOW = "2026-10-07T12:00:00"
PASSWORD = "длинный-пароль-1"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def tok_of(client):
    """The mode takes a new CSRF token (a page left open in another tab never acts as the next one)."""
    with client.session_transaction() as session:
        session["csrf"] = "tok"


def start(client, what, who):
    tok_of(client)
    r = post(client, "/as-" + what, "tok", **{"login" if what != "point" else "point_id": str(who)})
    tok_of(client)
    return r


def mode(client):
    with client.session_transaction() as session:
        return {k: session[k] for k in ("as_point", "as_client", "as_driver") if k in session}


def audits(conn, *actions):
    return [(r[0], r[1], json.loads(r[2])) for r in conn.execute(
        "SELECT action, author, detail FROM audit WHERE action IN (%s) ORDER BY id" % ",".join("?" * len(actions)), actions)]


@pytest.fixture
def b(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    users.set_main_name(conn, "Иван", NOW, "owner")
    conn.execute("UPDATE panel_user_role SET display_name = 'Шиномонтаж «Круг»' WHERE login = 'buyer'")
    conn.commit()
    boss = app.test_client()
    login(boss)
    return {"app": app, "conn": conn, "buyer": buyer, "boss": boss, "pid": pid, "tg": tg}


@pytest.fixture
def d(tmp_path):
    app, boss, tok, conn, point = td.setup(tmp_path)
    users.set_main_name(conn, "Иван", NOW, "owner")
    users.set_active(conn, "drv2", False, NOW, "owner")
    conn.commit()
    return {"app": app, "conn": conn, "boss": boss, "point": point, "tok": tok}


WHO = "Иван за клиента «Шиномонтаж «Круг»»"


# ---- who may, the forged and the switched off ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("role", ["chats", "viewer", "point", "client", "driver"])
def test_nobody_else_can_start_it(b, role):
    conn = b["conn"]
    users.add_user(conn, "some1", PASSWORD, NOW, role=role, point_id=b["pid"] if role == "point" else None)
    users.add_user(conn, "drv1", PASSWORD, NOW, role="driver")
    client = b["app"].test_client()
    sign_in(client, conn, "some1")
    assert start(client, "client", "buyer").status_code == 403 and start(client, "driver", "drv1").status_code == 403
    assert client.get("/work-as").status_code == 403 and mode(client) == {}
    with client.session_transaction() as session:                      # planted in the session all the same: the mode ends, nothing opens
        session["as_client"] = "buyer"
    r = client.get("/shop/cart")
    assert r.status_code == 302 and r.headers["Location"] == "/" and mode(client) == {}
    assert audits(conn, "as_client_start", "as_driver_start") == []


def test_only_an_active_client_and_never_another_role(b):
    conn, boss = b["conn"], b["boss"]
    users.add_user(conn, "off1", PASSWORD, NOW, role="client")
    users.set_active(conn, "off1", False, NOW, "owner")
    users.add_user(conn, "gone1", PASSWORD, NOW, role="client")
    conn.execute("UPDATE panel_user_role SET deleted_at = ? WHERE login = 'gone1'", (NOW,))
    users.add_user(conn, "drv1", PASSWORD, NOW, role="driver")
    conn.commit()
    for forged in ("off1", "gone1", "zaman1", "owner", "drv1", "nobody", "", "buyer' OR '1'='1"):
        assert start(boss, "client", forged).status_code == 400, forged
    for forged in ("buyer", "zaman1", "owner", ""):
        assert start(boss, "driver", forged).status_code == 400, forged
    assert mode(boss) == {} and boss.get("/as-client").status_code == 405
    assert boss.post("/as-client", data={"login": "buyer"}).status_code == 400                              # the CSRF token
    listed = boss.get("/work-as").get_data(as_text=True)
    assert 'value="buyer"' in listed and "off1" not in listed and "gone1" not in listed


@pytest.mark.parametrize("how", ["off", "deleted", "role", "removed"])
def test_a_client_switched_off_ends_the_mode_at_once(b, how):
    conn, boss = b["conn"], b["boss"]
    key = keys(page(b["buyer"]))[0]
    start(boss, "client", "buyer")
    if how == "off":
        users.set_active(conn, "buyer", False, NOW, "owner")
    elif how == "deleted":
        conn.execute("UPDATE panel_user_role SET deleted_at = ? WHERE login = 'buyer'", (NOW,))
    elif how == "role":
        users.set_role(conn, "buyer", "viewer", None, "Кто-то", NOW, "owner")
    else:
        users.remove_user(conn, "buyer", NOW)
    conn.commit()
    r = add(boss, key)
    assert r.status_code == 302 and r.headers["Location"] == "/" and mode(boss) == {}
    assert shop_cart.cart(conn, "buyer") == {}
    assert "больше не действует" in boss.get("/", follow_redirects=True).get_data(as_text=True)
    assert [x[2]["why"] for x in audits(conn, "as_client_stop")] == ["invalid"]


def test_a_partner_made_an_operator_loses_the_mode(b):
    conn = b["conn"]
    partner = b["app"].test_client()
    sign_in(partner, conn, "zaman1")
    assert start(partner, "client", "buyer").status_code == 302 and partner.get("/shop").status_code == 200
    conn.execute("UPDATE panel_user_role SET role = 'chats' WHERE login = 'zaman1'")
    conn.commit()
    assert partner.get("/shop").status_code == 302 and mode(partner) == {}


def test_the_partner_works_as_the_client_and_never_more_than_own(b):
    """The rights are capped by «B2B» (the owner 2026-12-22), never by «Заказы»: the partner (B2B «смотреть») only looks — every press of
    a change is turned back by the server with a word, the forms say «Только просмотр» in place; «менять» in B2B (the owner: the next
    test) — the buttons work; no B2B — no mode and no «Как B2B…» in the menu."""
    conn = b["conn"]
    partner = b["app"].test_client()
    sign_in(partner, conn, "zaman1")
    key = keys(page(b["buyer"]))[0]
    assert "Как B2B…" in partner.get("/orders").get_data(as_text=True)
    assert start(partner, "client", "buyer").status_code == 302
    for url in ("/shop", "/shop/cart", "/shop/orders", "/shop/profile", "/shop/shares", "/shop/requests", "/shop/prices", "/shop/calc",
                "/shop/messenger", "/whats-new"):
        got = partner.get(url)
        assert got.status_code == 200 and "Только просмотр" in got.get_data(as_text=True), url
    html = page(partner)
    assert 'class="shop shop-ro' in html or ' shop-ro"' in html
    assert ' shop-ro' not in page(b["buyer"]) and "Только просмотр" not in page(b["buyer"])
    before = dump(conn)
    presses = [("/shop/cart/add", dict(key=key, qty="2", next="/shop")), ("/shop/cart/set", dict(code="77001", qty="1")),
               ("/shop/checkout", dict(phone="+7 900 111-22-33", way="point", point_id=str(b["pid"]))), ("/shop/orders/1/cancel", dict(confirm="1")),
               ("/shop/profile", dict(phone="+7 900 000-00-00")), ("/shop/address-request", dict(address="Невский, 1")),
               ("/shop/share/new", dict(k=key)), ("/shop/share", dict(k=key, title="x")), ("/shop/shares/1/off", {}),
               ("/shop/shares/phone", dict(phone="+7 900 000-00-00")), ("/shop/prices", dict(markup="10")), ("/shop/requests/1", dict(status="done")),
               ("/shop/requests/1/order", {}), ("/shop/issue/1/issue", {}), ("/shop/income/cash", dict(amount="100")),
               ("/shop/wheels/cart/add", dict(key=key, qty="1"))]
    for url, form in presses:
        r = partner.post(url, data=dict(form, csrf="tok"), headers={"Referer": "http://localhost/shop/cart"})
        assert r.status_code == 302 and r.headers["Location"].endswith("/shop/cart"), url
        assert "Только просмотр: в разделе «B2B»" in page(partner, "/shop/cart"), url
    r = partner.post("/shop/cart/add", data=dict(key=key, csrf="tok"), headers={"Referer": "https://evil.example/x"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/shop")                  # never back to another site
    assert post(partner, "/shop/columns", "tok", show="year").status_code == 302                 # the look: as before, nothing written
    assert post(partner, "/shop/filters-view", "tok", fv="2").status_code == 302
    assert post(partner, "/shop/messenger/send", "tok", body="привет").status_code == 403
    after = dump(conn)
    assert {t for t in before if before[t] != after[t]} == set() and shop_cart.cart(conn, "buyer") == {}
    # «менять» in «B2B» is the built-in owner's only (roles.cap): ticks never give it, «Заказы» never widen the client's panel
    for perms, opens, edits in (({"sections": {"users": 2, "orders": 2}}, True, False), ({"sections": {"users": 1, "orders": 0}}, True, False),
                                ({"sections": {"users": 0}}, False, False)):
        conn.execute("UPDATE panel_user_role SET perms = ? WHERE login = 'zaman1'", (json.dumps(perms),))
        conn.commit()
        tok_of(partner)
        got = partner.get("/shop")
        assert (got.status_code == 200) is opens, perms
        if opens:
            assert (" shop-ro" in got.get_data(as_text=True)) is not edits, perms
            assert add(partner, key).status_code == 302 and (shop_cart.cart(conn, "buyer") == {"77001": 2}) is edits, perms
            conn.execute("DELETE FROM shop_cart")
            conn.commit()
        else:
            assert got.headers["Location"] == "/" and mode(partner) == {} and start(partner, "client", "buyer").status_code == 400
            assert "Как B2B…" not in partner.get("/orders").get_data(as_text=True)
            conn.execute("UPDATE panel_user_role SET perms = '' WHERE login = 'zaman1'")
            conn.commit()
            start(partner, "client", "buyer")
    info = users.get_role(conn, "buyer")
    got = roles.as_other(roles.perms_of(conn, "owner", "owner"), conn, info, "shop", "users")
    assert got["sections"] == roles.effective(conn, info)["sections"] and got["rights"] <= roles.effective(conn, info)["rights"]


def test_view_only_says_it_once_and_greys_the_buttons(b):
    """375 px (2026-12-23): «Только просмотр» is one bar at the top, never a word in place of every button; the buttons of a change stay,
    greyed and not pressed; the server still turns a press back (the test above)."""
    partner = b["app"].test_client()
    sign_in(partner, b["conn"], "zaman1")
    start(partner, "client", "buyer")
    for url in ("/shop", "/shop/cart", "/shop/profile"):
        html = page(partner, url)
        assert html.count("Только просмотр") == 1 and 'class="as-ro-note"' in html, url
    css = (store_root() / "src/tires_sync/panel/static/work-as.css").read_text(encoding="utf-8")
    ro = css[css.index(".shop-ro"):]
    assert "content:" not in ro and "display:none" not in ro
    assert "pointer-events:none" in ro and "opacity:" in ro


def store_root():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent


def test_the_owner_still_does_everything_as_the_client(b):
    conn, boss = b["conn"], b["boss"]
    start(boss, "client", "buyer")
    html = page(boss)
    assert "Только просмотр" not in html and " shop-ro" not in html
    assert add(boss, keys(html)[0]).status_code == 302 and shop_cart.cart(conn, "buyer") == {"77001": 2}
    assert "/shop/orders/" in checkout(boss).headers["Location"]


# ---- the client's panel --------------------------------------------------------------------------------------------------------------

def test_the_owner_sees_exactly_the_clients_panel(b):
    conn, boss, buyer = b["conn"], b["boss"], b["buyer"]
    r = start(boss, "client", "buyer")
    assert r.status_code == 302 and r.headers["Location"] == "/shop" and mode(boss) == {"as_client": "buyer"}
    assert boss.get("/").headers["Location"].endswith("/shop")
    mine, theirs = page(boss), page(buyer)
    prices = lambda html: re.findall(r"\d[\d\u00a0\u202f ]*₽", html)                                     # noqa: E731
    assert prices(mine) == prices(theirs) and keys(mine) == keys(theirs) != []
    assert "Вы работаете как клиент «Шиномонтаж «Круг»»" in mine and 'href="/work-as"' in mine and 'action="/as-point/stop"' in mine
    assert "Вы работаете как" not in theirs and "work-as" not in theirs                                    # the client's own page as before
    for url in ("/shop", "/shop/cart", "/shop/orders", "/shop/profile", "/shop/shares", "/shop/requests", "/shop/prices", "/shop/calc",
                "/shop/messenger", "/whats-new"):
        r = boss.get(url)
        text = r.get_data(as_text=True)
        assert r.status_code == 200 and "Вы работаете как клиент" in text, url
        for inner in ("12345", "SECRETCODE", "77001", "Закупк", "закупк"):                              # nothing of the purchase nor of the inside
            assert inner not in text, (url, inner)
        csp = r.headers["Content-Security-Policy"]
        assert csp == re.sub(r"'nonce-[^']+'", re.search(r"'nonce-[^']+'", csp).group(0) if "nonce" in csp else "",
                             buyer.get(url).headers["Content-Security-Policy"]), url                        # the CSP is not weakened
        for script in re.findall(r"<script[^>]*>", text):
            assert "src=" in script
    for closed in ("/orders", "/connections", "/users", "/finance", "/b2b", "/driver", "/my-point", "/alerts/feed", "/search?q=1", "/deliveries"):
        assert boss.get(closed).status_code in (403, 404), closed
    strict = boss.get("/work-as")
    assert strict.status_code == 200 and "script-src" not in strict.headers["Content-Security-Policy"] and "<script" not in strict.get_data(as_text=True)


def dump(conn, but=("audit", "sqlite_sequence", "panel_session", "app_state")):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if r[0] not in but]
    return {t: conn.execute("SELECT * FROM %s" % t).fetchall() for t in tables}


def test_looking_changes_nothing_of_the_clients(b):
    conn, boss, buyer = b["conn"], b["boss"], b["buyer"]
    page(buyer)
    row = ms.client_chat(conn, "buyer", NOW)
    from tires_sync.panel.routes_orders import local_iso
    with b["app"].test_request_context("/"):
        at = local_iso()
    ms.send(conn, row, "zaman1", "office", "Шины приехали", at)
    before = dump(conn)
    start(boss, "client", "buyer")
    for url in ("/shop?w=205&h=55&d=16", "/shop?chat=1", "/shop/cart", "/shop/orders", "/shop/profile", "/shop/shares", "/shop/requests", "/shop/prices",
                "/shop/messenger", "/shop/messenger/messages?after=0&seen=1", "/whats-new", "/whats-new?tab=tour", "/shop/export?fmt=csv"):
        assert boss.get(url).status_code == 200, url
    assert "Шины приехали" in page(boss, "/shop/messenger")
    post(boss, "/shop/columns", "tok", show="year")
    assert "личная настройка клиента" in page(boss)
    post(boss, "/shop/filters-view", "tok", fv="2")
    post(boss, "/tour/done", "tok")
    post(boss, "/tour/again", "tok")
    page(boss)
    after = dump(conn)
    assert {t for t in before if before[t] != after[t]} == set()
    assert ms.their_seen(conn, row) < ms.messages(conn, row["id"])[-1]["id"]                              # the office: not read by the client
    assert user_prefs.get(conn, "buyer", "shop.fview2") == 1                                              # as the client had it
    assert ms.unread_for(conn, row, "buyer", "office", at) == 1
    page(buyer, "/shop/messenger")                                                                         # the client's own look reads it
    assert ms.unread_for(conn, row, "buyer", "office", at) == 0


def test_no_words_in_the_clients_name_and_no_password(b):
    conn, boss = b["conn"], b["boss"]
    start(boss, "client", "buyer")
    chat = page(boss, "/shop/messenger")
    assert "писать за него нельзя" in chat and "data-msgr-send" not in chat
    assert "data-msgr-send" in page(b["buyer"], "/shop/messenger")
    assert post(boss, "/shop/messenger/send", "tok", body="привет").status_code == 403
    assert conn.execute("SELECT COUNT(*) FROM team_message").fetchone()[0] == 0
    assert 'action="/account/password"' not in page(boss, "/shop/profile")
    assert boss.get("/account/password").status_code == 403
    assert post(boss, "/account/password", "tok", old=PASSWORD, new="другой-пароль-22", new2="другой-пароль-22").status_code == 403
    assert users.verify(conn, "buyer", "другой-пароль-22") is None


def test_an_order_and_its_cancel_name_the_person_of_the_office(b):
    conn, boss = b["conn"], b["boss"]
    start(boss, "client", "buyer")
    add(boss, keys(page(boss))[0], qty="2")
    assert shop_cart.cart(conn, "buyer") == {"77001": 2}                     # an action pressed: in the client's cart
    r = checkout(boss)
    card_id = int(re.search(r"/shop/orders/(\d+)", r.headers["Location"]).group(1))
    card = orders.get_card(conn, card_id)
    assert card["created_by"] == WHO and card["responsible"] == "zaman1" and card["source"] == "shop"
    assert conn.execute("SELECT login FROM shop_order WHERE order_id = ?", (card_id,)).fetchone()[0] == "buyer"
    assert page(b["buyer"], "/shop/orders/%d" % card_id) and WHO not in page(b["buyer"], "/shop/orders/%d" % card_id)
    sent = json.dumps([json.loads(c[3]) for c in b["tg"].calls], ensure_ascii=False)
    assert "Оформил сотрудник: %s" % WHO in sent
    assert post(boss, "/shop/orders/%d/cancel" % card_id, "tok", confirm="1").status_code == 302
    card = orders.get_card(conn, card_id)
    assert card["stage"]["code"] == "cancel" and WHO in card["cancel_reason"] and "сам, в каталоге" not in card["cancel_reason"]
    authors = {r[0] for r in conn.execute("SELECT author FROM order_event WHERE order_id = ?", (card_id,))}
    assert WHO in authors and "buyer" not in authors
    assert [x[1] for x in audits(conn, "shop_order_cancel")] == [WHO]
    told = shop_cart.cancel_message(card, "Шиномонтаж «Круг»", "", by=WHO)
    assert told.startswith(WHO + " отменил заказ №%d" % card_id) and shop_cart.cancel_message(card, "Круг", "").startswith("Клиент отменил заказ")


def test_every_record_of_the_mode_has_the_real_author(b):
    """Whatever a client may press: not one record of the journals by the client's login."""
    conn, boss = b["conn"], b["boss"]
    start(boss, "client", "buyer")
    last = conn.execute("SELECT MAX(id) FROM audit").fetchone()[0]
    key = keys(page(boss))[0]
    post(boss, "/shop/profile", "tok", name="Круг", phone="+7 900 111-22-33", address="г. Город, ул. Шинная, 5", part="contacts")
    post(boss, "/shop/profile", "tok", part="pickup", pickup="point:%d" % b["pid"])
    post(boss, "/shop/address-request", "tok", city="Город", street="Шинная", house="5", recipient="Пётр", phone="+7 900 111-22-33",
         recipient_phone="+7 900 111-22-33")
    post(boss, "/shop/share", "tok", **{"k": key, "qty_" + key: "4", "title": "Подборка", "show_price": "1"})
    rows = conn.execute("SELECT action, author, detail FROM audit WHERE id > ?", (last,)).fetchall()
    assert {"client_pickup", "client_share_created"} <= {r[0] for r in rows}
    assert all(r[1].startswith("Иван за клиента «") for r in rows if r[1] != "system"), rows
    assert conn.execute("SELECT updated_by FROM panel_user_role WHERE login = 'buyer'").fetchone()[0] != "buyer"
    from tires_sync.panel import texts
    told = [texts.audit_text({"action": a, "author": who, "detail": json.loads(x)}) for a, who, x in rows if a in texts.CLIENT_DID]
    assert told and all("сделал сотрудник: Иван за клиента «" in t for t in told)
    assert "сотрудник" not in texts.audit_text({"action": "client_pickup", "author": "buyer", "detail": {"login": "buyer", "name": "Бета"}})


def test_one_client_never_through_another(b):
    conn, boss, app = b["conn"], b["boss"], b["app"]
    other = second_client(app, conn)
    add(other, keys(page(other))[0])
    card_id = int(re.search(r"/shop/orders/(\d+)", checkout(other).headers["Location"]).group(1))
    start(boss, "client", "buyer")
    assert boss.get("/shop/orders/%d" % card_id).status_code == 404
    assert post(boss, "/shop/orders/%d/cancel" % card_id, "tok", confirm="1").status_code == 404
    assert boss.get("/shop/orders?login=buyer2").status_code == 200 and "№%d" % card_id not in page(boss, "/shop/orders?login=buyer2")


# ---- the way back, another choice, the end of the session ----------------------------------------------------------------------------

def test_switching_at_once_and_the_way_back(b):
    conn, boss = b["conn"], b["boss"]
    second_client(b["app"], conn)
    users.add_user(conn, "drv1", PASSWORD, NOW, role="driver", display_name="Пётр")
    start(boss, "client", "buyer")
    with boss.session_transaction() as session:
        session["csrf"] = "old-tab"
    assert post(boss, "/as-client", "old-tab", login="buyer2").status_code == 302 and mode(boss) == {"as_client": "buyer2"}
    assert post(boss, "/shop/profile", "old-tab", name="Не тот").status_code == 400                       # the tab of the former client
    assert start(boss, "driver", "drv1").headers["Location"] == "/driver" and mode(boss) == {"as_driver": "drv1"}
    assert start(boss, "point", b["pid"]).headers["Location"] == "/my-point" and mode(boss) == {"as_point": b["pid"]}
    assert 'href="/work-as"' in boss.get("/my-point").get_data(as_text=True)
    assert start(boss, "client", "buyer").status_code == 302
    r = post(boss, "/as-point/stop", "tok")
    assert r.headers["Location"] == "/" and mode(boss) == {}
    assert boss.get("/orders").status_code == 200 and boss.get("/shop/cart").status_code == 403
    told = audits(conn, "as_client_start", "as_client_stop", "as_driver_start", "as_driver_stop", "as_point_start", "as_point_stop")
    assert {x[1] for x in told} == {"owner"}
    assert [(x[0], x[2].get("why")) for x in told] == [
        ("as_client_start", None), ("as_client_stop", "switch"), ("as_client_start", None), ("as_client_stop", "switch"), ("as_driver_start", None),
        ("as_driver_stop", "switch"), ("as_point_start", None), ("as_point_stop", "switch"), ("as_client_start", None), ("as_client_stop", "exit")]
    from tires_sync.panel import texts
    assert all("«" in texts.audit_text({"action": a, "author": w, "detail": x}) for a, w, x in told)


def test_a_sign_out_ends_it_and_leaves_the_client_signed_in(b):
    conn = b["conn"]
    partner = b["app"].test_client()
    sign_in(partner, conn, "zaman1")
    start(partner, "client", "buyer")
    post(partner, "/logout", "tok")
    assert mode(partner) == {} and partner.get("/shop").headers["Location"].endswith("/login")
    assert page(b["buyer"])                                                                                 # the client's own session is not touched
    assert [(x[1], x[2]["why"]) for x in audits(conn, "as_client_stop")] == [("zaman1", "logout")]


def test_outside_the_mode_the_client_is_its_own_author(b):
    conn, buyer = b["conn"], b["buyer"]
    add(buyer, keys(page(buyer))[0])
    card_id = int(re.search(r"/shop/orders/(\d+)", checkout(buyer).headers["Location"]).group(1))
    assert orders.get_card(conn, card_id)["created_by"] == "buyer"
    assert "Оформил сотрудник" not in json.dumps([json.loads(c[3]) for c in b["tg"].calls], ensure_ascii=False)
    post(buyer, "/shop/orders/%d/cancel" % card_id, "tok", confirm="1")
    assert orders.get_card(conn, card_id)["cancel_reason"] == "отменил клиент: сам, в каталоге клиента"
    assert store.actor("buyer") == "buyer" and not orders.acting("buyer") and orders.acting("Иван за точку «Бета»") and orders.acting(WHO)


# ---- the list ------------------------------------------------------------------------------------------------------------------------

def test_the_list_of_the_menu_and_the_search_of_many(b):
    conn, boss = b["conn"], b["boss"]
    menu = boss.get("/orders").get_data(as_text=True)
    box = menu[menu.index('<details class="as-point">'):]
    box = box[:box.index('<div class="bell"')]                                    # in the top bar, left of the bell (2026-12-23)
    assert "Работать как … ▾" in box and box.index("Наши точки") < box.index("Как B2B…") < box.index("Как водитель")
    assert "open" not in re.findall(r"<details[^>]*>", box)[1] and "Бета" in box and "Шиномонтаж «Круг»" in box
    assert "водитель ещё не добавлен" in box and 'href="/users"' in box and "disabled" in box and 'action="/as-driver"' not in box
    assert "data-wa-search" not in box                                              # few clients: no search
    for n in range(210):
        conn.execute("INSERT INTO panel_user (login, password_hash, created) VALUES (?, 'x', ?)", ("c%03d" % n, NOW))
        conn.execute("INSERT INTO panel_user_role (login, role, active, display_name, updated, updated_by) VALUES (?, 'client', 1, ?, ?, 'owner')",
                     ("c%03d" % n, "Мастерская %03d" % n, NOW))
    conn.commit()
    menu = boss.get("/orders").get_data(as_text=True)
    assert "data-wa-search" in menu and "и ещё 11" in menu
    found = boss.get("/work-as?q=мастерская 20").get_data(as_text=True)
    assert found.count('name="login"') == 10 and "Мастерская 205" in found and "Круг" not in found
    none = boss.get("/work-as?q=<script>").get_data(as_text=True)
    assert "никого не нашли" in none and "<script>" not in none
    viewer = b["app"].test_client()
    users.add_user(conn, "look1", PASSWORD, NOW, role="viewer")
    sign_in(viewer, conn, "look1")
    assert "Работать как" not in viewer.get("/orders").get_data(as_text=True) and "work-as" not in page(b["buyer"])


# ---- the driver ----------------------------------------------------------------------------------------------------------------------

def test_as_the_driver_his_runs_and_his_debt_with_the_real_author(d):
    conn, boss, app = d["conn"], d["boss"], d["app"]
    cid = td.card(conn, role="moving", b2b=True, point=d["point"])
    assert td.assign(boss, d["tok"], [cid]).status_code == 302
    menu = boss.get("/deliveries").get_data(as_text=True)
    assert 'action="/as-driver"' in menu and 'value="drv1"' in menu and "drv2" not in menu[menu.index('action="/as-driver"'):][:400]
    assert start(boss, "driver", "drv2").status_code == 400                                                # switched off
    r = start(boss, "driver", "drv1")
    assert r.status_code == 302 and r.headers["Location"] == "/driver" and boss.get("/").headers["Location"].endswith("/driver")
    text = boss.get("/driver").get_data(as_text=True)
    assert "Вы работаете как водитель «Водитель Один»" in text and 'href="/account/password"' not in text and "4321" not in text
    for closed in ("/deliveries", "/orders", "/shop", "/finance", "/account/password", "/my-point"):
        assert boss.get(closed).status_code == 403, closed
    row = td.first_row(conn, cid)
    stop = "/driver/stop/%d" % row
    who = "Иван за водителя «Водитель Один»"
    assert post(boss, "/driver/picked", "tok", token=td.token(boss, "/driver"), row=str(row)).status_code == 302
    before = delivery.hands(conn, "drv1", "owner")
    post(boss, stop + "/money", "tok", token=td.token(boss, stop), way="cash", amount="3000")
    after = delivery.hands(conn, "drv1", "owner")
    assert before != after
    authors = {r[0] for r in conn.execute("SELECT author FROM order_event WHERE order_id = ? AND text LIKE 'Доставка: водитель%'", (cid,))}
    assert authors == {who}
    assert [x[1] for x in audits(conn, "delivery_money")] == [who] and audits(conn, "delivery_money")[0][2]["driver"] == "drv1"
    assert conn.execute("SELECT COUNT(*) FROM order_event WHERE author = 'drv1'").fetchone()[0] == 0
    users.set_active(conn, "drv1", False, NOW, "owner")
    tok_of(boss)
    r = post(boss, stop + "/money", "tok", token="0" * 24, way="cash", amount="1000")
    assert r.headers["Location"] == "/" and mode(boss) == {} and delivery.hands(conn, "drv1", "owner") == after
    assert "водитель ещё не добавлен" in boss.get("/deliveries").get_data(as_text=True)


def test_several_drivers_are_a_choice_of_names(d):
    conn, boss = d["conn"], d["boss"]
    users.set_active(conn, "drv2", True, NOW, "owner")
    conn.commit()
    menu = boss.get("/deliveries").get_data(as_text=True)
    box = menu[menu.index('action="/as-driver"'):]
    assert "Водитель Два" in box[:600] and "Водитель Один" in box[:600]
    assert start(boss, "driver", "drv2").status_code == 302 and mode(boss) == {"as_driver": "drv2"}


def test_the_issue_and_the_fee_kept_name_the_person(tmp_path, monkeypatch):
    """«Выдача» of a B2B partner: the order moves and the partner owes as by its own press; the journal has the person of the office."""
    import test_b2b_income as inc
    from test_b2b_money import make
    from test_vk_commands import _card
    from tires_sync import b2b_cash, point_payouts
    inc._today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = inc.pickup(conn)
    users.set_main_name(conn, "Иван", inc.NOW, "owner")
    conn.commit()
    boss = app.test_client()
    login(boss)
    start(boss, "client", "buyer")
    card = _card(conn, pid, code="at_point")
    tok = inc.token(page(boss, "/shop/issue?tab=here"), card, "issued")
    post(boss, "/shop/issue/%d/issued" % card, "tok", token=tok, tab="here", confirm="yes")
    assert orders.get_card(conn, card)["stage"]["code"] == "done"
    assert point_payouts.balance(conn, pid, "2026-12-10")["issue"] == 400 and b2b_cash.owed_of(conn, "buyer")["due"] == 20000   # the same rules
    post(boss, "/shop/income/cash", "tok", amount="400", day="2026-12-10", comment="")
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 19600
    who = "Иван за клиента «buyer»"
    assert {x[1] for x in audits(conn, "point_cash")} == {who}
    assert conn.execute("SELECT sender FROM order_command_log ORDER BY at DESC LIMIT 1").fetchone()[0] == "панель клиента: " + who
    authors = {r[0] for r in conn.execute("SELECT author FROM order_event WHERE order_id = ?", (card,))}
    assert who in authors and "buyer" not in authors


def test_without_the_right_money_no_drivers_panel(d):
    """The driver's panel shows the money of the runs: the right «деньги» of the office's «Доставки» (review 2026-12-20)."""
    conn, app = d["conn"], d["app"]
    users.add_user(conn, "zaman1", PASSWORD, NOW, role="partner")
    conn.execute("UPDATE panel_user_role SET perms = ? WHERE login = 'zaman1'", (json.dumps({"rights": {"money": 0}}),))
    conn.commit()
    partner = app.test_client()
    sign_in(partner, conn, "zaman1")
    assert start(partner, "driver", "drv1").status_code == 400 and mode(partner) == {}
    assert 'action="/as-driver"' not in partner.get("/orders").get_data(as_text=True)
    conn.execute("UPDATE panel_user_role SET perms = '' WHERE login = 'zaman1'")
    conn.commit()
    assert start(partner, "driver", "drv1").status_code == 302 and partner.get("/driver").status_code == 200


def test_a_point_deleted_meanwhile_does_not_take_the_press(b):
    conn, boss = b["conn"], b["boss"]
    other = conn.execute("INSERT INTO point (name) VALUES ('Гамма')").lastrowid
    conn.commit()
    start(boss, "point", other)
    conn.execute("DELETE FROM point WHERE id = ?", (other,))
    conn.commit()
    r = post(boss, "/shop/cart/add", "tok", key="x")
    assert r.status_code == 302 and r.headers["Location"] == "/" and mode(boss) == {}
