"""«B2B → Программы», model 1 «Продаёт» (the owner 2026-12-07): the price = our Avito price − the level's discount (settings), the hidden
guard of our earning, the levels by the tyres bought (the first month, the recount of the 1st, down one step at most, a hand change with a
reason), off = the prices as before byte for byte, the cabinet shows the client's price / the recommended one / the gain and never the
purchase nor our earning, the cabinet and the office agree to the rouble, «Одна шина — одна оплата», the rights."""
from __future__ import annotations

import json
import re

import pytest

from panel_helpers import login, post
from test_shop import make_shop, page, prices
from test_shop_cart import add, checkout, keys, shop
from test_b2b_clients import as_user
from tires_sync import b2b_program as bp, orders, store, users
from tires_sync.panel import shop_photos

NOW = "2026-12-07T12:00:00"
FORM_ON = dict(on="1", name_start="Старт", name_partner="Партнёр", name_key="Ключевой", name_flagman="Флагман", from_partner="12",
               from_key="36", from_flagman="72", orders_partner="5", orders_key="10", orders_flagman="20",
               pct_start="2", pct_partner="3", pct_key="4", pct_flagman="5", first="partner", guard_pct="3", hand_bonus="")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def switch_on(conn, sells=True, login_="buyer"):
    bp.save_settings(conn, FORM_ON, NOW, "owner")
    if sells:
        bp.set_models(conn, login_, {"sells": "1"}, NOW, "owner")


def sell(conn, order_id, pieces, day):
    """A sale of the order (as record_sales leaves it): a row of «Продажи» and its id on the card."""
    cur = conn.execute("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                       "bonus_total, monthly_total, fee_total, promo_total, margin_total, created, author) VALUES "
                       "(?, 'g', 'IKON TYRES', 'winter', 16, 'x', 'single', ?, 0, 0, 0, 0, 0, 0, 0, 0, ?, 't')", (day, pieces, NOW))
    ids = json.loads(conn.execute("SELECT sale_ids FROM order_card WHERE id = ?", (order_id,)).fetchone()[0] or "[]")
    conn.execute("UPDATE order_card SET sale_ids = ? WHERE id = ?", (json.dumps(ids + [cur.lastrowid]), order_id))
    conn.commit()
    return cur.lastrowid


def shop_order(conn, login_="buyer", created=NOW, program=True):
    """A bare order of the client's catalog (for the counts of the levels); `program`: priced by «Продаёт» (a line of b2b_program_line)."""
    orders.ensure_pipeline(conn, created)
    card_id = orders.create_card(conn, {"client_name": login_, "client_phone": "+7 900 000-00-01", "source": "shop"}, created, login_,
                                 require_contact=False, many_open=True)
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, ?, ?, 'delivery', 'x')", (card_id, login_, created))
    if program:
        bp.record_lines(conn, card_id, login_, [("g", 1000, 970, False)], "partner", created)
    conn.commit()
    return card_id


# ---- the price -------------------------------------------------------------------------------------------------------------------

def test_the_price_is_avito_minus_the_level_up_to_tens_and_never_above_avito():
    assert bp.program_price(9560, 8300, 2, 0, 3) == (9370, False)       # 9560 × 0.98 = 9368.8 → 9370
    assert bp.program_price(9560, 8300, 3, 0, 3) == (9280, False)       # 9273.2 → 9280
    assert bp.program_price(9560, 8300, 4, 0, 3) == (9180, False)       # 9177.6 → 9180
    assert bp.program_price(None, 8300, 3, 0, 3) is None and bp.program_price(9560, 0, 3, 0, 3) is None


def test_the_guard_shrinks_the_discount_of_a_brand_with_a_small_earning():
    # Avito 10 000, MIM 9 500, no bonus: 4 % → 9 600, our earning 100 < 3 % of 9 500 = 285 → the floor 9 785 → 9 790
    assert bp.program_price(10000, 9500, 4, 0, 3) == (9790, True)
    # the same brand with a bonus of 5 % of the terms: earning at 9 600 = 100 + 475 ≥ 285 → the discount stays
    assert bp.program_price(10000, 9500, 4, 5, 3) == (9600, False)
    # Avito below the floor (an old or an own price): not sold by the program at all
    assert bp.program_price(9700, 9500, 4, 0, 3) is None
    # never below the purchase, even with a big bonus: Avito 10 000, MIM 9 800, bonus+ЕЖ 10 %, level 4 % → 9 800, not 9 600
    assert bp.program_price(10000, 9800, 4, 10, 3) == (9800, True)
    assert bp.program_price(9790, 9800, 4, 10, 3) is None
    price, _ = bp.program_price(10000, 9500, 4, 0, 3)
    assert (price - 9500) + 9500 * 0 / 100 >= 9500 * 3 / 100


def test_the_settings_are_checked_and_journaled(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert bp.settings(conn)["on"] is False and not bp.sells(conn, "buyer")
    with pytest.raises(bp.ProgramError):
        bp.save_settings(conn, dict(FORM_ON, from_key="10"), NOW, "owner")              # 10 < 12: the thresholds must grow
    with pytest.raises(bp.ProgramError):
        bp.save_settings(conn, dict(FORM_ON, pct_key="99"), NOW, "owner")
    assert bp.save_settings(conn, FORM_ON, NOW, "owner") and bp.settings(conn)["hand_bonus"] == ""
    assert not bp.save_settings(conn, FORM_ON, NOW, "owner")
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_program_settings'").fetchone()[0] == 1


# ---- the catalog --------------------------------------------------------------------------------------------------------------------

def test_off_the_prices_are_as_before_byte_for_byte(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    page(buyer)
    shop_photos.drain()                                                 # the photos are fetched after the first page: then it stays
    before = page(buyer)
    bp.set_models(conn, "buyer", {"sells": "1"}, NOW, "owner")          # the tick alone: the switch is off
    assert page(buyer) == before
    bp.save_settings(conn, dict(FORM_ON), NOW, "owner")
    bp.set_models(conn, "buyer", {}, NOW, "owner")                      # the switch alone: the tick is off
    # the menu gets «Доход» while the programs are on (the owner 2026-12-10: the level is there); the catalog is as before
    no_menu = lambda html: re.sub(r'<nav class="shop-nav".*?</nav>', "", html, flags=re.S)     # noqa: E731
    assert no_menu(page(buyer)) == no_menu(before) and 'href="/shop/income"' in page(buyer)
    assert "data-rec" not in before and sorted(prices(before)) == sorted([13580, 65190, 3670])


def test_on_the_catalog_shows_the_program_price_and_the_recommended_one(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)                                                     # first month: «Партнёр», 3 %
    html = page(buyer)
    # our Avito price (the feed's rule, up to 50): 12345×1.1 → 13 600, 54321×1.2 → 65 200, 3333×1.1 → 3 700; − 3 %, up to tens
    assert sorted(prices(html)) == sorted([13200, 63250, 3590])
    assert html.count("data-rec") == 3 and "13 600" in html.replace(" ", " ").replace(" ", " ")
    for leak in ("12345", "12 345", "54321", "3333", "Итого %", "закупк"):
        assert leak not in html.replace(" ", " ").replace(" ", " ")


def test_the_guard_acts_on_a_brand_with_a_small_markup(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(3, 3))           # our % 3: Avito 12345×1.03 → 12 750; 3 % → 12 370 < 12 345×1.03 = 12 720
    switch_on(conn)
    assert 12720 in prices(page(buyer)) and 12370 not in prices(page(buyer))


# ---- the levels -------------------------------------------------------------------------------------------------------------------

def test_first_month_is_partner_then_the_recount_by_bought_and_down_one_step_at_most(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    assert bp.tier_of(conn, "buyer", "2026-12")["code"] == "partner"
    assert bp.tier_of(conn, "buyer", "2026-12")["source"] == "first"
    o = shop_order(conn)
    sell(conn, o, 40, "2026-12-20")                                    # 40 in December → «Ключевой» in January
    assert bp.bought(conn, "buyer", "2026-12") == 40
    assert bp.tier_of(conn, "buyer", "2027-01")["code"] == "key"
    rows = bp.recount(conn, "2027-01", "2027-01-01T00:05:00")
    assert rows[0]["now"] == "key" and bp.tier_of(conn, "buyer", "2027-01")["stored"]
    # nothing in January: «Ключевой» → «Партнёр» (one step), not «Старт»
    assert bp.tier_of(conn, "buyer", "2027-02")["code"] == "partner"
    assert bp.tier_of(conn, "buyer", "2027-03")["code"] == "start"
    # up any number of steps: 36 in March → «Ключевой» in April from «Старт»
    sell(conn, o, 36, "2027-03-03")
    assert bp.tier_of(conn, "buyer", "2027-04")["code"] == "key"


def test_a_reversed_sale_does_not_count_and_the_recount_keeps_a_hand_change(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    o = shop_order(conn)
    sid = sell(conn, o, 40, "2026-12-20")
    conn.execute("UPDATE sale SET reversed_at = ? WHERE id = ?", (NOW, sid))
    conn.commit()
    assert bp.bought(conn, "buyer", "2026-12") == 0
    with pytest.raises(bp.ProgramError):
        bp.set_tier(conn, "buyer", "key", "", "2027-01", NOW, "owner")          # the reason is needed
    bp.set_tier(conn, "buyer", "key", "договорились на старте", "2027-01", NOW, "owner")
    bp.recount(conn, "2027-01", "2027-01-01T00:05:00")
    t = bp.tier_of(conn, "buyer", "2027-01")
    assert (t["code"], t["source"], t["reason"]) == ("key", "manual", "договорились на старте")
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_program_tier'").fetchone()[0] == 1


def test_check_on_last_month_writes_nothing(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    before = conn.execute("SELECT COUNT(*) FROM b2b_program_month").fetchone()[0]
    rows = bp.recount(conn, "2027-01", NOW, apply=False)
    assert rows[0]["computed"]["code"] == "start"                      # nothing bought in December: «Партнёр» → «Старт»
    assert conn.execute("SELECT COUNT(*) FROM b2b_program_month").fetchone()[0] == before


# ---- the orders, the cabinet and the office ---------------------------------------------------------------------------------------

def test_an_order_keeps_the_prices_and_the_cabinet_agrees_with_the_office(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    switch_on(conn)
    html = page(buyer)
    add(buyer, keys(html)[0], qty="2")
    r = checkout(buyer)
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    order_id = int(re.search(r"/shop/orders/(\d+)", r.headers["Location"]).group(1))
    view = bp.order_view(conn, order_id)
    assert view["rec"] - view["price"] == view["gain"] > 0
    assert bp.payout_refused(conn, order_id) and bp.is_program_order(conn, order_id)
    cab = page(buyer, "/shop/orders")
    assert "Ваш уровень" in cab and "Партнёр" in cab
    gain_cab = int(re.sub(r"\D", "", re.search(r"data-sum-gain>([^<]+)<", cab).group(1)))
    owner = app.test_client()
    tok = login(owner)
    office = page(owner, "/b2b/programs")
    gain_office = int(re.sub(r"\D", "", re.search(r"data-gain>([^<]+)<", office).group(1)))
    card = page(owner, "/b2b/c/buyer/program")
    gain_card = int(re.sub(r"\D", "", re.search(r"data-sum-gain>([^<]+)<", card).group(1)))
    assert gain_cab == gain_office == gain_card == view["gain"]
    one = page(buyer, "/shop/orders/%d" % order_id)
    assert "Ваша выгода по заказу" in one
    flat = (cab + one).replace(" ", " ").replace(" ", " ")
    for leak in ("12345", "12 345", "закупк", "MIM", "Итого %", "заработ"):
        assert leak not in flat


def test_an_order_off_the_program_has_no_program_figures(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    add(buyer, keys(page(buyer))[0], qty="1")
    r = checkout(buyer)
    order_id = int(re.search(r"/shop/orders/(\d+)", r.headers["Location"]).group(1))
    assert bp.order_view(conn, order_id) is None and bp.payout_refused(conn, order_id) is None
    assert "Ваш уровень" not in page(buyer, "/shop/orders")


# ---- the office: the pages and the rights -----------------------------------------------------------------------------------------

def test_the_owner_changes(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    html = page(owner, "/b2b/programs")
    assert "Программы включены" in html and "Проверить на прошлом месяце" in html
    assert post(owner, "/b2b/programs", tok, **FORM_ON).status_code == 302 and bp.enabled(conn)
    assert post(owner, "/b2b/c/buyer/program/models", tok, sells="1", hands="1").status_code == 302
    assert bp.models(conn, "buyer")["sells"] and bp.models(conn, "buyer")["hands"] and not bp.models(conn, "buyer")["issues"]
    assert post(owner, "/b2b/c/buyer/program/tier", tok, tier="key", reason="тест").status_code == 302
    assert "data-check-row" in page(owner, "/b2b/programs?check=1")
    journal = page(owner, "/b2b/c/buyer/journal")
    assert "Продаёт, Передаёт" in journal and "Ключевой" in journal


@pytest.mark.parametrize("role", ["partner", "chats", "viewer", "client"])
def test_the_partner_looks_nobody_else(tmp_path, role):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    if role != "client":
        users.add_user(conn, "who", "длинный-пароль-1", NOW, role=role)
    other = as_user(app, conn, "buyer" if role == "client" else "who")
    pages = ("/b2b/programs", "/b2b/programs?check=1", "/b2b/c/buyer/program")
    assert [other.get(u).status_code for u in pages] == ([200] * len(pages) if role == "partner" else [403] * len(pages))
    for url, data in (("/b2b/programs", dict(FORM_ON, on="")), ("/b2b/c/buyer/program/models", {}),
                      ("/b2b/c/buyer/program/tier", dict(tier="start", reason="х"))):
        assert other.post(url, data=dict(data, csrf="tok")).status_code == 403, url
    assert bp.enabled(conn) and bp.models(conn, "buyer")["sells"] and bp.tier_of(conn, "buyer", NOW[:7])["code"] == "partner"
    if role == "partner":
        html = page(other, "/b2b/programs") + page(other, "/b2b/c/buyer/program")
        assert "ro-form" in html and 'action="/b2b/programs"' not in html and "/program/models" not in html and "/program/tier" not in html


def test_the_first_month_starts_when_the_program_really_acts_and_only_program_orders_count(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bp.set_models(conn, "buyer", {"sells": "1"}, "2026-11-10T10:00:00", "owner")      # the tick while the switch is off: no start
    assert conn.execute("SELECT COUNT(*) FROM b2b_program_month").fetchone()[0] == 0
    bp.save_settings(conn, FORM_ON, "2026-12-03T10:00:00", "owner")                    # the switch on: the start is December
    t = bp.tier_of(conn, "buyer", "2026-12")
    assert (t["code"], t["source"], t["stored"]) == ("partner", "first", True) and bp.models(conn, "buyer")["sells_since"] == "2026-12-03"
    sell(conn, shop_order(conn, program=False), 40, "2026-12-20")                       # an order priced by its conditions: not counted
    assert bp.bought(conn, "buyer", "2026-12") == 0
    sell(conn, shop_order(conn), 12, "2026-12-21")
    assert bp.bought(conn, "buyer", "2026-12") == 12


def test_a_price_raised_above_avito_never_shows_a_negative_gain(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    switch_on(conn)
    add(buyer, keys(page(buyer))[0], qty="2")
    order_id = int(re.search(r"/shop/orders/(\d+)", checkout(buyer).headers["Location"]).group(1))
    rec = bp.order_view(conn, order_id)["rec"] // 2
    conn.execute("UPDATE order_item SET sale_unit = ? WHERE order_id = ?", (rec + 500, order_id))
    conn.commit()
    view = bp.order_view(conn, order_id)
    assert view["gain"] == 0 and all(i["gain"] == 0 for i in view["items"])
    assert "−" not in page(buyer, "/shop/orders/%d" % order_id).split("Ваша выгода по заказу")[1][:600]


def test_the_level_of_an_order_is_the_one_of_its_prices(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    switch_on(conn)
    month = conn.execute("SELECT month FROM b2b_program_month").fetchone()[0]
    add(buyer, keys(page(buyer))[0], qty="1")
    order_id = int(re.search(r"/shop/orders/(\d+)", checkout(buyer).headers["Location"]).group(1))
    assert conn.execute("SELECT tier FROM b2b_program_line WHERE order_id = ?", (order_id,)).fetchone()[0] == bp.tier_of(conn, "buyer", month)["code"]


def test_avito_below_the_floor_hides_the_position_and_the_office_sees_it(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(1, 20))       # IKON R16: Avito 12345×1.01 → 12 500 < the floor 12 345×1.03 → 12 720
    switch_on(conn)
    shown = prices(page(buyer))
    assert shown == [63250]                                       # R18 (20 %) stays; IKON R16 and LAUFENN (1 %) are not shown
    owner = app.test_client()
    login(owner)
    html = page(owner, "/b2b/programs")
    assert "data-below-floor" in html and "Не показываются партнёрам" in html and "— 2</h3>" in html


# ---- 2026-12-08: four levels by orders OR tyres, «Закрепить», the price by the conditions of the Avito channel ---------------------

def test_the_defaults_are_the_owners_figures_of_2026_12_08_and_the_program_is_off(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    s = bp.settings(conn)
    assert s["on"] is False and s["guard_pct"] == 3.0
    assert [(t["code"], t["orders"], t["from"], t["pct"]) for t in s["tiers"]] == [
        ("start", 0, 0, 1.5), ("partner", 5, 20, 3.0), ("key", 10, 36, 4.0), ("flagman", 20, 72, 5.0)]


def test_old_saved_settings_of_three_levels_keep_their_figures(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    old = {"on": False, "tiers": [{"code": "start", "name": "Старт", "from": 0, "pct": 2.0}, {"code": "partner", "name": "П", "from": 12, "pct": 3.0},
                                  {"code": "key", "name": "К", "from": 36, "pct": 4.0}], "first": "partner", "guard_pct": 3.0, "hand_bonus": ""}
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (bp.SETTINGS_KEY, json.dumps(old)))
    conn.commit()
    tiers = bp.settings(conn)["tiers"]
    assert [t["code"] for t in tiers] == list(bp.CODES) and tiers[1]["from"] == 12 and tiers[1]["name"] == "П" and tiers[3]["from"] == 72
    old["tiers"][2]["from"] = 80                                         # «Ключевой» above the default «Флагман»: still growing
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (bp.SETTINGS_KEY, json.dumps(old)))
    conn.commit()
    assert [t["from"] for t in bp.settings(conn)["tiers"]] == [0, 12, 80, 81]


def test_a_level_by_orders_or_by_tyres(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    s = bp.settings(conn)
    assert bp.tier_by_count(s, 0, 0) == "start" and bp.tier_by_count(s, 19, 4) == "start"
    assert bp.tier_by_count(s, 20, 0) == "partner" and bp.tier_by_count(s, 4, 5) == "partner"
    assert bp.tier_by_count(s, 4, 10) == "key" and bp.tier_by_count(s, 36, 1) == "key"
    assert bp.tier_by_count(s, 72, 0) == "flagman" and bp.tier_by_count(s, 8, 20) == "flagman"


def test_five_small_orders_give_the_next_level(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)                                                      # FORM_ON: «Партнёр» from 5 orders OR 12 tyres
    for day in ("2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14"):
        sell(conn, shop_order(conn), 2, day)                            # 5 orders, 10 tyres
    assert bp.counts(conn, "buyer", "2026-12") == (5, 10)
    t = bp.tier_of(conn, "buyer", "2027-01")
    assert t["code"] == "partner" and t["orders"] == 5 and t["count"] == 10


def test_the_settings_need_growing_thresholds_of_orders_too(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    with pytest.raises(bp.ProgramError):
        bp.save_settings(conn, dict(FORM_ON, orders_key="5"), NOW, "owner")
    with pytest.raises(bp.ProgramError):
        bp.save_settings(conn, dict(FORM_ON, orders_partner=""), NOW, "owner")
    assert bp.save_settings(conn, FORM_ON, NOW, "owner")
    assert bp.settings(conn)["tiers"][3] == {"code": "flagman", "name": "Флагман", "from": 72, "orders": 20, "pct": 5.0}


def test_a_pinned_level_beats_the_recount_and_unpinning_goes_on_from_it(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    with pytest.raises(bp.ProgramError):
        bp.set_pin(conn, "buyer", "flagman", "", "2026-12", NOW, "owner")          # the reason is needed
    assert bp.set_pin(conn, "buyer", "flagman", "крупный партнёр", "2026-12", NOW, "owner")
    assert bp.tier_of(conn, "buyer", "2026-12")["code"] == "flagman"
    assert bp.tier_of(conn, "buyer", "2027-02")["code"] == "flagman"                # nothing bought: still pinned
    bp.recount(conn, "2027-01", "2027-01-01T00:05:00")
    assert bp.tier_of(conn, "buyer", "2027-01")["source"] == "pinned"
    with pytest.raises(bp.ProgramError):
        bp.set_tier(conn, "buyer", "start", "x", "2027-01", NOW, "owner")          # a pinned level is not changed month by month
    assert bp.progress(conn, "buyer", "2027-01-15")["goals"] == []
    assert bp.set_pin(conn, "buyer", "", "", "2027-01", "2027-01-15T10:00:00", "owner")
    assert bp.tier_of(conn, "buyer", "2027-01")["code"] == "flagman"                # the month stays
    assert bp.tier_of(conn, "buyer", "2027-02")["code"] == "key"                    # then down one step at most
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_program_pin'").fetchone()[0] == 2


def test_the_pin_page_owner_only(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    owner = app.test_client()
    tok = login(owner)
    assert "data-pin-form" in page(owner, "/b2b/c/buyer/program")
    assert post(owner, "/b2b/c/buyer/program/pin", tok, pin="key", pin_reason="договор").status_code == 302
    assert bp.pin_of(conn, "buyer")["code"] == "key"
    assert "закреплён" in page(owner, "/b2b/c/buyer/journal")
    users.add_user(conn, "who", "длинный-пароль-1", NOW, role="partner")
    other = as_user(app, conn, "who")
    assert other.post("/b2b/c/buyer/program/pin", data=dict(action="unpin", csrf="tok")).status_code == 403
    assert post(owner, "/b2b/c/buyer/program/pin", tok, action="unpin").status_code == 302 and bp.pin_of(conn, "buyer") is None


def test_the_level_discount_is_of_the_price(tmp_path):
    from tires_sync import channels
    assert channels.b2b_level_pct(10.0) == 10.0 and channels.b2b_level_pct(10.0, 0) == 10.0
    assert channels.b2b_level_pct(10.0, 1.5) == pytest.approx(8.35)               # 1.10 × 0.985 − 1
    assert bp.level_price(13600, 1.5) == 13400                                       # 13 396 → 13 400


def test_a_brand_switched_on_with_no_condition_goes_at_the_supplier_price(tmp_path):
    from tires_sync import channels
    app, buyer, conn, _ = make_shop(tmp_path, role=(None, None))
    switch_on(conn)
    assert prices(page(buyer)) == []                                                 # no % of ours: nothing, as before
    channels.set_offs(conn, channels.B2B, {"brands_on": ["LAUFENN"]}, NOW, "owner")
    conn.commit()
    shown = prices(page(buyer))
    assert shown == [3440]                                                           # LAUFENN: 3 333 → 3 340, the guard 3 333 × 1.03 → 3 440
