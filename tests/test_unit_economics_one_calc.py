"""The unit economics count the one expected profit (calc_terms.profit_parts, the owner 2026-12-07) and «Позиции без условий поставщика»
(the settings page, one line of the Dashboard): only shown, nothing filled in by itself."""
from __future__ import annotations

import random

import pytest

from panel_helpers import login
from tires_sync import calc_terms, economics, finance_dash as fd, sales, store, terms as terms_store
from test_finance import app_of

NOW = "2026-12-08T10:00:00"
TODAY = "2026-12-08"
BONUS_PRICING = {"IKON|winter": {"pct_small": -2.0, "pct_large": -3.0}}       # a markdown: a bonus brand
DISCOUNT_PRICING = {"IKON|winter": {"pct_small": 2.0, "pct_large": 3.0}}      # a markup: the discount is inside the price MIM


def term(supplier=7.0, our=10.0, brand="IKON", season="", radius=0, start="2026-11-01", id=1):
    return {"id": id, "brand_key": brand, "season": season, "radius": radius, "size_class": "", "supplier_pct": supplier, "our_pct": our,
            "discount_pct": None, "bonus_pct": None, "valid_from": start}


def both(price, sale_unit, qty, terms, pricing, brand="IKON"):
    """(the card's position_profit, the unit economics' margin) of one position, the term picked as each page picks it."""
    item = {"brand_key": brand, "season": "winter", "diameter": 16, "qty": qty, "supplier_price": price, "sale_unit": sale_unit}
    card = calc_terms.position_profit(item, terms, TODAY, pricing)
    found = economics.pick_terms([calc_terms.as_unit(t) for t in terms], brand, "winter", 16, TODAY, pricing)
    return card, economics.unit(price, sale_unit, found, 0, 0, qty)


# ---- было → станет: the reference examples ------------------------------------------------------------------------------------------

def test_a_bonus_brand_card_and_unit_economics_agree():
    card, unit = both(5000.0, 5500.0, 4, [term(7, 10)], BONUS_PRICING)
    # (22 000 − 20 000) + 20 000 × (7 % + 10 %) = 2 000 + 1 400 + 2 000
    assert card["profit"] == 5400.0 and unit["margin"] == 5400.0 and unit["bonus"] == 1400.0 and unit["monthly"] == 2000.0


def test_a_discount_brand_counts_only_the_ezh_in_both():
    card, unit = both(5000.0, 5500.0, 4, [term(7, 10)], DISCOUNT_PRICING)
    # the supplier's 7 % is inside the price MIM: (22 000 − 20 000) + 20 000 × 10 %
    assert card["profit"] == 4000.0 and unit["margin"] == 4000.0 and unit["bonus"] == 0.0 and unit["cost"] == 20000.0


def test_a_brand_without_a_term_no_profit_in_the_card_the_bare_difference_in_the_unit_economics():
    card, unit = both(5000.0, 5500.0, 4, [term(7, 10, brand="NOKIAN")], BONUS_PRICING)
    assert card is None                                       # no term: no value (as before)
    assert unit["margin"] == 2000.0 and unit["has_terms"] is False   # as before: the sale less the purchase, flagged «без условий»


def test_a_concession_below_the_purchase_takes_its_part_off_the_bonus():
    card, unit = both(5000.0, 4800.0, 4, [term(7, 10)], BONUS_PRICING)
    # (19 200 − 20 000) + 3 400 = −800 + 3 400
    assert card["diff"] == -800.0 and card["profit"] == 2600.0 and unit["margin"] == 2600.0


def test_kopecks_of_the_reference_order():
    card, unit = both(4321.17, 4999.0, 4, [term(6.5, 2.25)], BONUS_PRICING)
    # (19 996 − 17 284.68) + 17 284.68 × 8.75 % = 2 711.32 + 1 123.50 + 388.91
    assert card["profit"] == 4223.73 and unit["margin"] == 4223.73


def test_a_moved_row_with_a_discount_at_purchase_counts_as_before():
    moved = calc_terms.as_unit(dict(term(5, 3), discount_pct=2.0, bonus_pct=3.0))
    money = economics.unit(10000.0, 10500.0, moved, 0, 0, 1)
    # cost 9 800 (the discount at purchase), bonus 300, ЕЖ 300: 10 500 − 9 800 + 300 + 300
    assert money["cost"] == 9800.0 and money["bonus"] == 300.0 and money["margin"] == 1300.0


def test_the_commission_and_the_promotion_stay_lines_of_their_own():
    money = economics.unit(5000.0, 6000.0, calc_terms.as_unit(term(7, 10)), 5.0, 2.0, 1)
    # 1 000 + 350 + 500 − 300 (комиссия) − 120 (продвижение)
    assert money["fee"] == 300.0 and money["promo"] == 120.0 and money["margin"] == 1430.0


def _old_unit_margin(price, sale, d, b, m, fee, promo, pieces):
    """economics.unit's margin before the one formula, word for word."""
    cost = price * (1 - d / 100.0)
    return round((sale - cost + price * b / 100.0 + price * m / 100.0 - sale * fee / 100.0 - sale * promo / 100.0) * pieces, 2)


def test_not_a_kopeck_changed_against_the_old_formula():
    rnd = random.Random(7)
    for _ in range(20000):
        price, sale = round(rnd.uniform(1000, 30000), rnd.choice([0, 2])), round(rnd.uniform(800, 35000), rnd.choice([0, 2]))
        d, b, m = rnd.choice([0, 0, 1.5, 3]), round(rnd.uniform(-8, 12), rnd.choice([0, 1, 2])), rnd.choice([0, 1, 2, 3.5])
        fee, promo, pieces = rnd.choice([0, 5, 7.5]), rnd.choice([0, 2]), rnd.choice([1, 4])
        got = economics.unit(price, sale, {"discount_pct": d, "bonus_pct": b, "monthly_pct": m}, fee, promo, pieces)["margin"]
        assert got == _old_unit_margin(price, sale, d, b, m, fee, promo, pieces)


# ---- «Позиции без условий поставщика» -------------------------------------------------------------------------------------------------

def _db(tmp_path):
    return store.connect(str(tmp_path / "x.db"))


def _sale(conn, day, brand, pieces=4, season="winter", diameter=16):
    sales.add_sale(conn, day=day, goods_id="g-" + brand + day, brand_key=brand, season=season, diameter=diameter, name=brand, ad_kind="single",
                   pieces=pieces, sale_total=20000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, account_id=None, point="",
                   note="", now=NOW, author="o", today=TODAY, source="manual")


def _in_feed(conn, goods, brand, season="summer", diameter=17):
    import json
    conn.execute("INSERT INTO catalog_item (goods_id, data, first_seen, last_seen) VALUES (?,?,?,?)",
                 (goods, json.dumps({"brand_key": brand, "season": season, "diameter": diameter}), NOW, NOW))
    conn.execute("INSERT INTO published_state (account_id, goods_id, price, base_price, point, snapshot) VALUES (1,?,1,1,'','')", (goods,))
    conn.commit()


def _add_term(conn, brand, season="", radius="", start="2026-11-01"):
    calc_terms.add_term(conn, {"brand_key": brand, "season": season, "radius": radius, "supplier_pct": "5", "our_pct": "2",
                               "valid_from": start}, NOW, "o")


def test_the_list_sold_in_30_days_or_in_the_feed_without_a_term_today(tmp_path):
    conn = _db(tmp_path)
    _add_term(conn, "IKON")
    _sale(conn, "2026-12-01", "IKON")                              # has a term: not listed
    _sale(conn, "2026-12-02", "NOKIAN", pieces=4)
    _sale(conn, "2026-12-03", "NOKIAN", pieces=2, diameter=17)
    _sale(conn, "2026-11-01", "OLD")                               # more than 30 days ago: not listed
    _in_feed(conn, "s1-1", "KUMHO")
    _in_feed(conn, "s1-2", "KUMHO", diameter=18)
    _in_feed(conn, "s1-3", "IKON")
    got = calc_terms.without_terms(conn, TODAY)
    assert [(m["label"], m["sold"], m["feed"]) for m in got] == [("NOKIAN", 6, 0), ("KUMHO", 0, 2)]
    assert got[0]["sizes"] == ["Зима R16, R17"] and got[1]["sizes"] == ["Лето R17, R18"]
    assert calc_terms.list_terms(conn) and len(calc_terms.list_terms(conn)) == 1     # only shown: nothing was written


def test_a_reversed_sale_and_a_term_planned_later_and_an_exact_term(tmp_path):
    conn = _db(tmp_path)
    _sale(conn, "2026-12-02", "NOKIAN")
    sid = conn.execute("SELECT id FROM sale").fetchone()[0]
    sales.reverse_sale(conn, sid, NOW, "o")
    assert calc_terms.without_terms(conn, TODAY) == []                # a reversed sale is not a sale
    _sale(conn, "2026-12-03", "KUMHO", season="summer", diameter=18)
    _add_term(conn, "KUMHO", start="2027-01-01")                     # not in force today: still listed
    assert [m["label"] for m in calc_terms.without_terms(conn, TODAY)] == ["KUMHO"]
    _add_term(conn, "KUMHO", season="winter")                        # another season: still listed
    assert [m["label"] for m in calc_terms.without_terms(conn, TODAY)] == ["KUMHO"]
    _add_term(conn, "KUMHO", season="summer", radius="18")           # the exact one: gone at once
    assert calc_terms.without_terms(conn, TODAY) == []


def test_the_supplier_prefix_is_cut_in_the_label_and_kept_in_the_link(tmp_path):
    conn = _db(tmp_path)
    _sale(conn, "2026-12-02", "S2:Кама")
    got = calc_terms.without_terms(conn, TODAY)
    assert got[0]["brand"] == "S2:Кама" and got[0]["label"] == "Кама"


def test_the_dashboard_has_one_line_with_a_link_and_none_when_all_have_terms(tmp_path):
    conn = _db(tmp_path)
    assert fd.terms_signal(conn, TODAY) == []
    for brand in ("A1", "A2", "A3", "A4", "A5", "A6"):
        _sale(conn, "2026-12-02", brand)
    got = fd.terms_signal(conn, TODAY)
    assert len(got) == 1 and got[0]["key"] == "no_terms" and got[0]["href"] == "/settings/calc-terms#calc-terms-missing"
    assert got[0]["title"] == "Позиции без условий поставщика: 6 брендов" and "и ещё 1" in got[0]["text"] and "продано 24 шин" in got[0]["text"]


def test_the_pages_show_the_list_and_the_signal(tmp_path):
    from datetime import timedelta
    from tires_sync.panel.common import local_today
    app, conn = app_of(tmp_path)
    with app.app_context():
        today = local_today()                            # the pages count from the app's day
    sales.add_sale(conn, day=(today - timedelta(days=2)).isoformat(), goods_id="g1", brand_key="NOKIAN", season="winter", diameter=16,
                   name="NOKIAN", ad_kind="single", pieces=4, sale_total=20000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0,
                   account_id=None, point="", note="", now=NOW, author="o", today=today.isoformat(), source="manual")
    owner = app.test_client()
    login(owner)
    html = owner.get("/settings/calc-terms").get_data(as_text=True)
    assert "Позиции без условий поставщика" in html and 'data-calc-missing-brand="NOKIAN"' in html
    assert "/settings/calc-terms?brand=NOKIAN#calc-terms-new" in html
    dash = owner.get("/dashboard?p=week").get_data(as_text=True)
    assert 'data-signal="no_terms"' in dash and 'href="/settings/calc-terms#calc-terms-missing"' in dash


@pytest.mark.parametrize("n, word", [(1, "бренд"), (2, "бренда"), (5, "брендов"), (11, "брендов"), (21, "бренд"), (22, "бренда")])
def test_the_word(n, word):
    assert fd._brands_word(n) == word
