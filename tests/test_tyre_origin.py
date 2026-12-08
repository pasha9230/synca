"""One rule of the country of a tyre (origin.py, the owner 2026-12-08): the country of the brand (the supplier's SBRANDCOUNTRY, the owner's
word for some brands) and the country it was made in by the supplier's mark at the end of the name («CN», «China», «Китай»). The Avito
feed ({country}, {made_in}) and the client's catalog (the card of a tyre, no column «Страна») read the same rule. And the phone for
questions of the client's panel («B2B → Настройки»): in «Личный кабинет» and at the bottom of every page, a link to call."""
from __future__ import annotations

import pytest

from helpers import commodity_xml, make_offer
from panel_helpers import login, post
from test_shop import make_shop, page
from test_shop_new_view import new_view
from tires_sync import b2b_clients as b2b, origin
from tires_sync.candidates import Candidate
from tires_sync.description import render_description
from tires_sync.panel import client_catalog as cc

MADE_IN = "Страна производства: КНР"
PHONE = "+7 900 000-11-22"                          # made up (the repository is public)


def kumho(name_orig, country="КОРЕЯ, РЕСПУБЛИКА"):
    offer = make_offer(name_orig=name_orig, brand_raw="Kumho", brand_key="KUMHO", country=country)
    return Candidate(offer.goods_id, offer, 4810, "Kumho", "WinterCraft WI51")


# ---- the rule ---------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, made", [
    ("Kumho 205/55/16 H 91 WI51 CN", "КНР"),
    ("Kumho 205/55/16 H 91 WI51 (CN)", "КНР"),
    ("Kumho 205/55/16 H 91 WI51 CHINA", "КНР"),
    ("Nexen 205/55/16 H 91 N'blue China", "КНР"),
    ("Nexen 205/55/16 H 91 N'blue (China)", "КНР"),
    ("Kumho 205/55/16 H 91 WI51 Китай", "КНР"),
    ("Kumho 205/55/16 H 91 WI51 КИТАЙ.", "КНР"),
    ("Kumho 215/60/17 T 100 WI32 XL China старше 3-х лет", "КНР"),       # before the supplier's age note
    ("Kumho 205/55/16 H 91 WI51", ""),
    ("Kumho 205/55/16 H 91 WI51 cn", ""),                                # a lower «cn» is not the supplier's mark (as before)
    ("Kumho 205/55/16 H 91 China WI51", ""),                             # not at the end
    ("Kumho 205/55/16 H 91 WI51 Chinas", ""),                            # part of another word
    ("Kumho 205/55/16 H 91 WI51 Китайская", ""),
])
def test_made_in_by_the_mark_at_the_end_of_the_name(name, made):
    assert origin.made_in(name) == made


@pytest.mark.parametrize("brand_c, made, line", [
    ("Корея", "КНР", "Бренд: Kumho (Корея) · Произведено: Китай"),
    ("Корея", "", "Страна: Корея"),
    ("КНР", "КНР", "Страна: Китай"),                                     # the same country: one line
    ("", "КНР", "Произведено: Китай"),
    ("", "", ""),                                                        # nothing made up
])
def test_the_line_of_the_card(brand_c, made, line):
    assert origin.card_line("Kumho", brand_c, made) == line


# ---- the feed: one rule, what changes -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, before, after", [          # было → станет of {made_in} (the PR's list)
    ("Kumho 205/55/16 H 91 WI51 CN", MADE_IN, MADE_IN),
    ("Kumho 205/55/16 H 91 WI51", "", ""),
    ("Kumho 205/55/16 H 91 WI51 cn", "", ""),
    ("Kumho 205/55/16 H 91 WI51 China", "", MADE_IN),       # changed: «China» at the end is the supplier's mark too
    ("Kumho 205/55/16 H 91 WI51 Китай", "", MADE_IN),       # changed
])
def test_the_made_in_line_of_the_feed(name, before, after):
    text = render_description("▸ Страна происхождения бренда: {country}\n{made_in}", kumho(name), 4810)
    assert text == "▸ Страна происхождения бренда: Корея" + ("\n" + after if after else "")


# ---- the client's catalog ---------------------------------------------------------------------------------------------------------

ROWS = (commodity_xml(NNOMMODIF="100", SMODIFNAME_ORIG="Ikon 205/55/16 T 94 Test Model CN", SBRANDCOUNTRY="КОРЕЯ, РЕСПУБЛИКА"),
        commodity_xml(NNOMMODIF="101", SMODIFNAME_ORIG="Ikon 215/55/17 T 94 Test Model", SDIAMETR="17", SWIDTH="215",
                      SBRANDCOUNTRY="КОРЕЯ, РЕСПУБЛИКА"))


def test_no_column_country_and_the_card_says_it(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    assert "country" not in dict(cc.COLUMNS)
    new_view(conn)
    html = page(client)
    assert "<th>Страна</th>" not in html and 'class="c-country"' not in html
    cards = html[html.index('class="shop2-sheet"'):]
    assert "Бренд: Ikon Tyres (Корея) · Произведено: Китай" in cards
    assert "Страна: Корея" in cards
    assert "Страна, год" not in cards


def test_the_old_view_has_no_column_country_too(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    html = page(client)
    assert "<th>Страна</th>" not in html and 'class="c-country"' not in html


# ---- the phone for questions -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("typed, href", [
    ("+7 900 000-11-22", "tel:+79000001122"), ("8 (900) 000-11-22", "tel:+79000001122"), ("900 000 11 22", "tel:+79000001122"),
    ("звоните", ""), ("123", ""),
])
def test_phone_href(typed, href):
    assert b2b.phone_href(typed) == href


def test_not_set_no_line_and_the_cabinet_is_named(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    for url in ("/shop", "/shop/profile"):
        html = page(client, url)
        assert "Личный кабинет" in html and "При возникновении вопросов" not in html


def test_the_owner_sets_the_phone_and_the_client_sees_it_everywhere(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    owner = app.test_client()
    login(owner)
    assert "Телефон для вопросов" in page(owner, "/b2b/settings")
    assert post(owner, "/b2b/settings", "tok", support_phone=PHONE).status_code == 302
    assert b2b.support_phone(conn) == {"phone": PHONE, "href": "tel:+79000001122"}
    line = 'При возникновении вопросов: <a class="shop-support-tel" href="tel:+79000001122">%s</a> (WhatsApp/Telegram)' % PHONE
    for view in ("off", "all"):
        new_view(conn, view)
        for url in ("/shop", "/shop/cart", "/shop/orders", "/shop/profile"):
            html = page(client, url)
            assert html.count(line) == (2 if url == "/shop/profile" else 1), (view, url)     # the cabinet and the bottom of the page
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_support_phone'").fetchone()[0] == 1


def test_a_wrong_phone_is_refused_and_empty_clears(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    owner = app.test_client()
    login(owner)
    post(owner, "/b2b/settings", "tok", support_phone=PHONE)
    post(owner, "/b2b/settings", "tok", support_phone="звоните")
    assert b2b.support_phone(conn)["phone"] == PHONE
    post(owner, "/b2b/settings", "tok", support_phone="")
    assert b2b.support_phone(conn) == {"phone": "", "href": ""}
    assert "При возникновении вопросов" not in page(client)


def test_the_client_cannot_set_the_phone(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    assert client.post("/b2b/settings", data={"csrf": "tok", "support_phone": PHONE}).status_code in (302, 403)
    assert b2b.support_phone(conn)["phone"] == ""
