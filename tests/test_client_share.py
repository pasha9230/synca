"""«Управление ценами», «Поделиться», the buyer's page and «Заявки покупателей» of a B2B client (the owner 2026-12-08; client_prices.py,
client_share.py, routes_client_share.py): the recommended price = the client's price + 10 % (a setting with a journal), «Ваша цена» by
the client's own rules, a link of 3 days with the client's final prices that never shows our prices, the buyer's request only the client
sees; our prices to the client never change."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, post
from test_shop import page, prices
from test_shop_cart import keys, shop
from test_shop_new_view import new_view
from tires_sync import client_prices, client_share, shop_cart, store, users
from tires_sync.panel import routes_client_share
from helpers import no_catalog_script, no_chat_csp, no_chat_script, own_script_csp

NOW = "2026-10-07T12:00:00"
PASSWORD = "длинный-пароль-1"


@pytest.fixture(autouse=True)
def _fresh_limits():
    routes_client_share._hits.clear()
    yield
    routes_client_share._hits.clear()


def _share(client, ks, **form):
    data = {"title": "Для Юры", "show_price": "1", "k": ks}
    data.update(form)
    r = client.post("/shop/share", data=dict(data, csrf="tok"))
    assert r.status_code == 302, r.get_data(as_text=True)[:3000]
    return r


def _token(client) -> str:
    html = page(client, "/shop/shares")
    return re.search(r"/p/([A-Za-z0-9_-]{32})\"", html).group(1)


# ---- the prices ---------------------------------------------------------------------------------------------------------------------

def test_the_recommended_and_your_price(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    before = sorted(prices(page(client)))
    html = page(client)
    assert "Рекомендованная цена <b>14 940" in html.replace("\xa0", " ") and "Ваша цена" not in html    # 13 580 × 1.10
    client_prices.save_rule(conn, "buyer", {"pct": "20"}, NOW)                          # on all: 13 580 × 1.20 = 16 296 → 16 300
    client_prices.save_rule(conn, "buyer", {"pct": "5", "radius": "R18"}, NOW)          # R18: more exact
    html = page(client).replace("\xa0", " ")
    assert "Рекомендованная цена <b>16 300" in html and "Рекомендованная цена <b>68 450" in html                    # 65 190 × 1.05 = 68 449.5
    assert sorted(prices(page(client))) == before                                       # our prices to the client: as they were


def test_the_most_exact_rule_wins_and_a_hand_price_wins_over_all():
    class O:
        goods_id, diameter = "1", 17

        class season:
            value = "winter"

    class I:
        offer, price, brand, rec = O, 10000, "ikon", None
    p = client_prices.Pricer.__new__(client_prices.Pricer)
    p.pct, p.hand = 10.0, {}
    p.rules = [{"brand": "", "season": "", "radius": 0, "pct": 1.0}, {"brand": "ikon", "season": "", "radius": 0, "pct": 2.0},
               {"brand": "ikon", "season": "winter", "radius": 0, "pct": 3.0}, {"brand": "", "season": "winter", "radius": 17, "pct": 4.0},
               {"brand": "other", "season": "winter", "radius": 17, "pct": 9.0}]
    assert p.retail(I) == 11000 and p.mine(I) == 10300                                 # brand + season (6) over season + radius (3)
    p.hand = {"1": {"price": 12345, "label": ""}}
    assert p.mine(I) == 12345


def test_the_owner_sets_the_recommended_pct_with_a_journal(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    before = sorted(prices(page(client)))
    owner = app.test_client()
    login(owner)
    assert "Рекомендованная цена клиенту" in page(owner, "/b2b/settings")
    assert post(owner, "/b2b/settings/rec", "tok", rec_pct="15").status_code == 302
    assert client_prices.rec_pct(conn) == 15.0 and "Рекомендованная цена <b>15 620" in page(client).replace("\xa0", " ")   # 13 580 × 1.15
    post(owner, "/b2b/settings/rec", "tok", rec_pct="много")
    assert client_prices.rec_pct(conn) == 15.0
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_rec_pct'").fetchone()[0] == 1
    assert client.post("/b2b/settings/rec", data={"csrf": "tok", "rec_pct": "1"}).status_code in (302, 403)
    assert client_prices.rec_pct(conn) == 15.0 and sorted(prices(page(client))) == before


def test_the_client_keeps_its_rules_and_hand_prices(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    assert post(client, "/shop/prices", "tok", what="rule", pct="12", brand="", season="winter", radius="").status_code == 302
    assert post(client, "/shop/prices", "tok", what="rule", pct="x").status_code == 400
    assert [r["label"] for r in client_prices.rules(conn, "buyer")] == ["Зима"]
    k = keys(page(client))[0]
    post(client, "/shop/prices", "tok", what="hand", key=k, price="15 000")
    assert list(client_prices.hand_prices(conn, "buyer").values())[0]["price"] == 15000
    html = page(client, "/shop/prices")
    assert "77001" not in html and k in html                                           # the opaque key, never the goods id
    post(client, "/shop/prices", "tok", what="hand", key=k, price="")
    assert client_prices.hand_prices(conn, "buyer") == {}
    rid = client_prices.rules(conn, "buyer")[0]["id"]
    users.add_user(conn, "buyer2", PASSWORD, NOW, role="client")
    client_prices.save_rule(conn, "buyer2", {"pct": "3"}, NOW)
    other = client_prices.rules(conn, "buyer2")[0]["id"]
    post(client, "/shop/prices", "tok", what="drop", id=str(other))                    # another client's rule: never
    assert len(client_prices.rules(conn, "buyer2")) == 1
    post(client, "/shop/prices", "tok", what="drop", id=str(rid))
    assert client_prices.rules(conn, "buyer") == []


# ---- «Поделиться» and the buyer's page ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("view", ["off", "all"])
def test_the_catalog_has_the_ticks_and_the_bar(tmp_path, view):
    app, client, conn, tg, pid = shop(tmp_path)
    new_view(conn, view)
    html = page(client)
    assert 'form="shop-share"' in html and 'id="shop-share"' in html and "Поделиться" in html
    assert "<script" not in no_catalog_script(no_chat_script(html)) and own_script_csp(client.get("/shop").headers["Content-Security-Policy"])   # the count: CSS only
    form = client.post("/shop/share/new", data={"csrf": "tok", "k": keys(html)[:1]})
    assert "shop-share.js" in form.get_data(as_text=True) and "<script>" not in form.get_data(as_text=True)
    assert "script-src 'self'" in form.headers["Content-Security-Policy"]                     # our own file only


def test_a_set_is_made_and_the_buyer_sees_only_what_is_his(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    shop_cart.save_profile(conn, "buyer", "+7 900 111-22-33", "г. Тест, ул. Первая, 1", NOW)
    ks = keys(page(client))
    form = client.post("/shop/share/new", data={"csrf": "tok", "k": ks[:2]}).get_data(as_text=True).replace("\xa0", " ")
    assert "Название подборки" in form and "Покупка 13 580" in form and "разница за 1 шт.: <b data-diff>1 360" in form   # 14 940 − 13 580
    assert "сумма за 4 шт.: <b data-sum>59 760" in form
    _share(client, ks[:2], **{"price_" + ks[0]: "15000", "qty_" + ks[0]: "2"})
    sid = conn.execute("SELECT id FROM client_share").fetchone()[0]
    assert [(i["qty"], i["price"]) for i in client_share.items(conn, sid)][0] == (2, 15000)
    token = _token(client)
    shares = page(client, "/shop/shares")
    assert "https://wa.me/?text=" in shares and "https://t.me/share/url?url=" in shares
    buyer = app.test_client()                                                          # no session at all
    r = buyer.get("/p/" + token)
    html = r.get_data(as_text=True).replace("\xa0", " ")
    assert r.status_code == 200 and "Для Юры" in html and "15 000" in html and "30 000" in html and "Шинтека" in html
    for secret in ("13 580", "13580", "12345", "77001", "SECRETCODE", "Бета", "ул. Шинная", "zaman1", "111-22-33", "9001112233", "<script"):
        assert secret not in html, secret
    assert "Set-Cookie" not in r.headers and "noindex" in r.headers["X-Robots-Tag"] and r.headers["Referrer-Policy"] == "no-referrer"
    assert "script-src" not in r.headers["Content-Security-Policy"] and "form-action 'self'" in r.headers["Content-Security-Policy"]
    assert 'name="robots" content="noindex' in html
    assert "остаток мало" not in html                                                  # 12 and 41 in stock: not few (below 12)
    store.set_state(conn, "shop.stock_rules", '{"min_show": 1, "bounds": [8, 12, 24, 48, 62], "share_few": 13}')
    assert "остаток мало" in buyer.get("/p/" + token).get_data(as_text=True)


def test_without_the_price_and_with_the_phone(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    shop_cart.save_profile(conn, "buyer", "+7 900 111-22-33", "г. Тест, ул. Первая, 1", NOW)
    _share(client, keys(page(client))[:1], show_price="0")
    token = _token(client)
    html = app.test_client().get("/p/" + token).get_data(as_text=True).replace("\xa0", " ")
    assert "14 940" not in html and "за шт." not in html and "111-22-33" not in html
    post(client, "/shop/shares/phone", "tok", show="1")
    assert "111-22-33" in app.test_client().get("/p/" + token).get_data(as_text=True)


def test_an_expired_or_switched_off_or_guessed_link_says_so(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:1])
    token = _token(client)
    buyer = app.test_client()
    assert buyer.get("/p/" + token).status_code == 200
    for bad in ("x" * 32, token[:-1] + ("A" if token[-1] != "A" else "B"), "short"):
        r = buyer.get("/p/" + bad)
        assert r.status_code == 404 and "Срок ссылки истёк" in r.get_data(as_text=True)
    conn.execute("UPDATE client_share SET expires_at = '2000-01-01T00:00:00'")
    conn.commit()
    r = buyer.get("/p/" + token)
    assert r.status_code == 404 and "Срок ссылки истёк" in r.get_data(as_text=True)
    assert "/p/" not in page(client, "/shop/shares") and "истекла" in page(client, "/shop/shares")
    assert buyer.post("/p/%s/want" % token, data={"name": "Юра", "phone": "+7 900 555-66-77"}).status_code == 404


def test_the_buyer_wants_the_tyres_and_only_the_client_sees_it(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    ks = keys(page(client))
    _share(client, ks[:2])
    token = _token(client)
    buyer = app.test_client()
    r = buyer.post("/p/%s/want" % token, data={"name": "Ю", "phone": "12"})
    assert r.status_code == 400 and "Имя" in r.get_data(as_text=True)
    r = buyer.post("/p/%s/want" % token, data={"name": "Юра", "phone": "+7 900 555-66-77", "comment": "к субботе", "want": ["0", "1"]})
    assert r.status_code == 302 and r.headers["Location"].endswith("?sent=1") and "Set-Cookie" not in r.headers
    assert "Заявка отправлена" in buyer.get(r.headers["Location"]).get_data(as_text=True)
    buyer.post("/p/%s/want" % token, data={"name": "Робот", "phone": "+7 900 555-66-78", "website": "spam"})   # the trap: nothing kept
    assert [x["name"] for x in client_share.requests(conn, "buyer")] == ["Юра"]
    assert client_share.new_count(conn, "buyer") == 1
    html = page(client)
    assert re.search(r'href="/shop/requests"[^>]*data-requests>.*?<b class="shop-count">1</b>', html, flags=re.S)
    reqs = page(client, "/shop/requests")
    assert "Юра" in reqs and "к субботе" in reqs and "Новая" in reqs
    assert not tg.calls or all("Юра" not in str(c) for c in tg.calls)                  # nothing comes to us
    rid = client_share.requests(conn, "buyer")[0]["id"]
    users.add_user(conn, "buyer2", PASSWORD, NOW, role="client")
    from test_shop_cart import second_client
    other = second_client(app, conn, "buyer3")
    assert "Юра" not in page(other, "/shop/requests")
    post(other, "/shop/requests/%d" % rid, "tok", status="sold")
    assert client_share.requests(conn, "buyer")[0]["status"] == "new"
    assert post(other, "/shop/requests/%d/order" % rid, "tok").status_code == 404
    r = post(client, "/shop/requests/%d/order" % rid, "tok")
    assert r.status_code == 302 and r.headers["Location"].endswith("/shop/cart")
    assert shop_cart.cart(conn, "buyer") == {"77001": 4, "77002": 4} and client_share.requests(conn, "buyer")[0]["status"] == "work"
    post(client, "/shop/requests/%d" % rid, "tok", status="sold")
    assert client_share.requests(conn, "buyer")[0]["status"] == "sold"


def test_the_limits_of_a_public_page():
    clock = iter(range(1000)).__next__
    assert all(routes_client_share.allow("t", "1.2.3.4", 3, 100.0, clock=lambda: 0) for _ in range(3))
    assert not routes_client_share.allow("t", "1.2.3.4", 3, 100.0, clock=lambda: 1)
    assert routes_client_share.allow("t", "1.2.3.4", 3, 100.0, clock=lambda: 200)       # the window passed
    assert routes_client_share.allow("t", "5.6.7.8", 3, 100.0, clock=lambda: 1)
    assert clock() == 0


def test_the_staff_and_the_points_never_use_the_clients_pages(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    owner = app.test_client()
    login(owner)
    for url in ("/shop/shares", "/shop/prices", "/shop/requests"):
        assert owner.get(url).status_code == 403, url


def test_a_switched_off_client_s_links_are_gone_and_come_back_when_on(tmp_path):
    """2026-12-15: «B2B → Выключен» — его подборки не показывают покупателю цены и телефон и не принимают заявки; включили — снова живы."""
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:1])
    token = _token(client)
    buyer = app.test_client()
    assert buyer.get("/p/" + token).status_code == 200
    users.set_active(conn, "buyer", False, NOW, "owner")
    r = buyer.get("/p/" + token)
    assert r.status_code == 404 and "Срок ссылки истёк" in r.get_data(as_text=True)
    r = buyer.post("/p/%s/want" % token, data={"name": "Юра", "phone": "+7 900 555-66-77", "want": ["0"]})
    assert r.status_code == 404 and client_share.requests(conn, "buyer") == []
    users.set_active(conn, "buyer", True, NOW, "owner")
    assert buyer.get("/p/" + token).status_code == 200


def test_a_removed_client_s_links_are_gone(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:1])
    token = _token(client)
    users.remove_user(conn, "buyer", NOW)
    conn.commit()
    r = app.test_client().get("/p/" + token)
    assert r.status_code == 404 and "Срок ссылки истёк" in r.get_data(as_text=True)
