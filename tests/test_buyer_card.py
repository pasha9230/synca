"""The owner's review of the client's panel (2026-12-09): the card of a tyre by its brand and any part of its name, «Подробнее» of a brand
(the Shinteka site's texts, the two countries only where the plant is known — the supplier's mark or the owner's word in «B2B →
Настройки»), one «Рекомендованная цена»; the buyer's page: the big photo with ← →, «Хочу эту» with a quantity on each tyre, no country,
and the whole path of a request to the client's «Заявки покупателей» with the count in its header."""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from helpers import no_catalog_script
from panel_helpers import login, post
from test_client_share import _share, _token
from test_shop import page
from test_shop_cart import keys, shop
from test_shop_new_view import new_view
from tires_sync import brand_info, client_share, origin, shop_cart, store
from tires_sync.panel import routes_client_share

NOW = "2026-10-07T12:00:00"


@pytest.fixture(autouse=True)
def _fresh_limits():
    routes_client_share._hits.clear()
    yield
    routes_client_share._hits.clear()


def _item(brand="PIRELLI", country="ИТАЛИЯ", model="Ice Zero", name="Pirelli Ice Zero 205/55 R16"):
    offer = SimpleNamespace(brand_key=brand.lower(), country=country, model_raw=model, name_orig=name)
    return SimpleNamespace(offer=offer, brand=brand.lower(), brand_label=brand.title())


# ---- the brand and its countries --------------------------------------------------------------------------------------------------

def test_the_site_texts_of_a_brand():
    assert brand_info.key_of("IKON TYRES") == "ikon" and brand_info.key_of("Nokian Tyres") == "nokian" and brand_info.key_of("КАМА") == "kama"
    assert brand_info.texts("PIRELLI")["tagline"].startswith("Итальянский") and brand_info.texts("PIRELLI")["about"]
    assert brand_info.texts("Нет такого бренда") is None


def test_the_plant_only_where_it_is_known(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    lands = brand_info.Countries(conn)
    assert lands.line(_item()) == "Бренд: Италия"                                            # no mark, no word: the brand only
    assert lands.line(_item(name="Pirelli Ice Zero 205/55 R16 CN")) == "Бренд: Италия · Производство: Китай"   # the supplier's mark
    brand_info.add_rule(conn, {"brand": "Pirelli", "country": "Россия"}, NOW, "owner")
    brand_info.add_rule(conn, {"brand": "Pirelli", "model": "Cinturato", "country": "Румыния"}, NOW, "owner")
    lands = brand_info.Countries(conn)
    assert lands.line(_item()) == "Бренд: Италия · Производство: Россия"
    assert lands.line(_item(model="Cinturato")) == "Бренд: Италия · Производство: Румыния"            # the model's word first
    assert lands.line(_item(brand="KUMHO", country="")) == ""
    assert origin.made_in("Pirelli Ice Zero 205/55 R16") == ""                                      # the feed's rule never reads the word


def test_the_owner_keeps_the_words_of_the_plant(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    owner = app.test_client()
    login(owner)
    assert "Страна производства" in page(owner, "/b2b/settings")
    assert post(owner, "/b2b/settings/made", "tok", brand="Pirelli", model="", country="Россия").status_code == 302
    post(owner, "/b2b/settings/made", "tok", brand="", country="Россия")                         # no brand: refused
    assert brand_info.rules(conn) == [{"brand": "Pirelli", "model": "", "country": "Россия"}]
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_made_rule'").fetchone()[0] == 1
    client.post("/b2b/settings/made", data={"csrf": "tok", "brand": "X", "country": "Y"})            # a client: never
    post(owner, "/b2b/settings/made", "tok", drop="0")
    assert brand_info.rules(conn) == []


# ---- the client's catalog ---------------------------------------------------------------------------------------------------------

def test_the_card_opens_by_the_brand_and_the_name_and_more_shows_the_brand(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    new_view(conn)
    html = page(client, "/shop?v=table")
    assert re.search(r'<a class="shop2-open shop2-name-link" href="#tire-1"><div class="shop2-name"><b>[^<]+</b> [^<]+</div>', html)     # the brand and the model in one line open the card
    assert re.search(r'<a class="shop2-open shop2-name-link" href="#tire-1"><div class="shop2-name">.*?<div class="shop2-sub">.*?</div></a>', html, flags=re.S)
    assert 'href="#about-1" data-more>Подробнее</a>' in html and 'id="about-1"' in html
    about = html[html.index('id="about-1"'):]
    about = about[:about.index("</div></div>")]
    assert brand_info.texts("IKON TYRES")["tagline"] in about                     # no country in the test unload: no line
    assert "Рекомендованная цена" in html and "Ваша цена" not in html.replace("Ваша цена за 1 шт", "")       # «Ваша цена» is only what the client pays
    assert "<script" not in no_catalog_script(html)


def test_the_old_view_has_more_and_the_same_price(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    new_view(conn, "off")
    html = page(client)
    assert "data-more>Подробнее</a>" in html and "Рекомендованная цена" in html and "Ваша цена" not in html.replace("Ваша цена за 1 шт", "")       # «Ваша цена» is only what the client pays


# ---- the buyer's page and the whole path of a request -----------------------------------------------------------------------------

def test_the_buyer_sees_the_photos_the_cards_and_no_country(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:2])
    token = _token(client)
    html = app.test_client().get("/p/" + token).get_data(as_text=True)
    assert 'id="ph-1"' in html and 'id="ph-2"' in html and 'href="#ph-2" data-next' in html and 'href="#ph-1" data-prev' in html
    assert html.count("data-open") == 2 and 'href="#ab-1" data-more' in html
    for country in ("Страна", "Бренд:", "Производство", "Корея", "data-countries", "data-origin"):
        assert country not in html, country
    assert 'style="' not in html                                                        # the CSP of /p/: styles of our files only
    assert html.count('name="want"') == 2 and html.count("data-want") == 2 and 'form="want-form"' in html
    assert "<script" not in no_catalog_script(html)


def test_the_whole_path_of_a_request_to_the_client(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:2])
    token = _token(client)
    buyer = app.test_client()
    r = buyer.post("/p/%s/want" % token, data={"name": "Юра", "phone": "+7 900 555-66-77"})            # two tyres, none ticked
    assert r.status_code == 400 and "Отметьте «Хочу эту»" in r.get_data(as_text=True)
    r = buyer.post("/p/%s/want" % token, data={"name": "Юра", "phone": "+7 900 555-66-77", "want": "1", "qty_1": "2", "qty_0": "9"})
    assert r.status_code == 302 and "Set-Cookie" not in r.headers
    html = page(client)                                                                                  # the bell and its count
    assert re.search(r'href="/shop/requests"[^>]*data-requests>.*?<b class="shop-count">1</b>', html, flags=re.S)
    assert "Новых заявок покупателей: <b>1</b>" in page(client, "/shop/profile")
    reqs = page(client, "/shop/requests")
    lines = reqs[reqs.index("data-request-lines"):]
    lines = lines[:lines.index("</ul>")]
    assert "245/45 R18" in lines and "<b>2 шт.</b>" in lines and "205/55 R16" not in lines           # only the chosen tyre, its quantity
    rid = client_share.requests(conn, "buyer")[0]["id"]
    post(client, "/shop/requests/%d/order" % rid, "tok")
    assert shop_cart.cart(conn, "buyer") == {"77002": 2}
    assert client_share.new_count(conn, "buyer") == 0 and client_share.requests(conn, "buyer")[0]["status"] == "work"


def test_one_tyre_in_the_set_is_wanted_by_itself(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:1])
    token = _token(client)
    r = app.test_client().post("/p/%s/want" % token, data={"name": "Юра", "phone": "+7 900 555-66-77"})
    assert r.status_code == 302
    assert [(l["size"], l["qty"]) for l in client_share.requests(conn, "buyer")[0]["lines"]] == [("205/55 R16", 4)]
