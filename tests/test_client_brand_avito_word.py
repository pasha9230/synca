"""«Клиент видит» of a brand with no % of ours under «Продаёт» (the owner 2026-12-22): where our Avito price goes first (Pricer.price) the
table and «было → станет» say «по цене Авито», where the client's own % prices it — «по своему %». The prices are the very same as before."""
from __future__ import annotations

from test_b2b_program import switch_on
from test_client_brand_table import TERMS, index, main_form
from test_b2b_fixes_1217 import owner_of
from test_shop import NOW, make_shop, page, prices, set_ours
from tires_sync import channels, client_brands as cb, connections

BRANDS = [("laufenn", "LAUFENN")]
OWN = "показывается по своему % клиента"
AVITO = "показывается по цене Авито (лето); где её нет — по своему % клиента"


def word(conn):
    return cb.rows(conn, "buyer", BRANDS)[0]["sees_word"]


def shop(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(None, None), rows_of=[("laufenn", 12, True, 12, True)])
    connections.create_account(conn, "A1", NOW, "owner")
    connections.set_live(conn, 1, True, NOW, "owner")
    return app, buyer, conn


def avito_rule(conn):
    channels.set_own(conn, "avito:1", {("LAUFENN", "summer"): (20.0, 20.0, True)}, NOW, "owner")    # our Avito price of the brand


def test_the_own_percent_is_said_where_avito_gives_no_price(tmp_path):
    _app, buyer, conn = shop(tmp_path)
    switch_on(conn)
    assert prices(page(buyer)) == [3740] and word(conn) == OWN                                  # 3 333 × 1.12, as before


def test_the_price_of_avito_is_said_where_it_goes_first(tmp_path):
    _app, buyer, conn = shop(tmp_path)
    avito_rule(conn)
    assert prices(page(buyer)) == [3740] and word(conn) == OWN                                  # no program: the own % (the conditions)
    switch_on(conn)
    assert prices(page(buyer)) == [3880] and word(conn) == AVITO                                # 3 333 × 1.2 = 4 000 − the level's 3 %, as before


def test_was_and_becomes_says_the_price_of_avito(tmp_path):
    app, _buyer, conn = shop(tmp_path)
    avito_rule(conn)
    switch_on(conn)
    owner = owner_of(app)
    html = page(owner, TERMS)
    assert AVITO in html
    data = main_form(html)
    data["s_%d" % index(data, "laufenn")], data["step"] = ["15"], ["check"]
    body = owner.post(TERMS, data=data).get_data(as_text=True)
    assert "Было → станет (1)" in body and "клиент: " + AVITO in body


def test_an_own_percent_of_one_diameter_says_the_price_of_avito_there_only(tmp_path):
    _app, _buyer, conn, _ = make_shop(tmp_path, role=(None, None), rows_of=[("laufenn", 12, True, None, False)])
    connections.create_account(conn, "A1", NOW, "owner")
    connections.set_live(conn, 1, True, NOW, "owner")
    avito_rule(conn)
    switch_on(conn)
    assert word(conn) == "показывается по цене Авито (лето до R17); где её нет — по своему % клиента до R17; от R18 — не показывается"
    cb.save(conn, "buyer", {"laufenn": "on"}, NOW, "owner")                                     # «Показывать»: R18 is priced by Avito too
    assert word(conn) == "показывается по цене Авито (лето); где её нет — по своему % клиента до R17; от R18 — цена поставщика"


def test_a_season_of_ours_is_not_said_avito_over_the_own_percent(tmp_path):
    _app, buyer, conn = shop(tmp_path)
    set_ours(conn, {"LAUFENN|winter": (10, 20)})                                               # ours for winter only, Avito for both
    channels.set_own(conn, "avito:1", {("LAUFENN", "summer"): (20.0, 20.0, True)}, NOW, "owner")
    switch_on(conn)
    assert prices(page(buyer)) == [3880] and word(conn) == AVITO                                # summer: Avito before the own %
