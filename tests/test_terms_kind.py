"""Bonus or discount brand (the owner 2026-12-03, calc_terms.kind_of / counted): a brand with a markdown in «Бренды и наценки» gets the
supplier's % as a bonus (supplier % + ЁЖ %), a brand with a markup has its discount inside «Цена MIM» already (ЁЖ % only); unknown → bonus,
as before. One rule everywhere: the sheet, the card's line, the position's money, the sale, the dashboard; and the recount of the sales
since 01.12 (terms_recount: «было → станет», a second confirm, November and closed periods untouched)."""
from __future__ import annotations

import json

import pytest

from panel_helpers import login, make_app
from tires_sync import (calc_terms, economics, finance_dash, order_sheet, orders, sales, store, terms as terms_store, terms_recount,
                        users)
from tires_sync.settings_store import get_active
from test_webmim_create import point

NOW = "2026-12-03T10:00:00"
DISCOUNT_PRICING = {"KUMHO|summer": {"pct_small": 6.0, "pct_large": 5.0}, "IKON|winter": {"pct_small": -3.0, "pct_large": -4.0}}
# the owner's example: Kumho 255/60 R18, 1 pc, MIM 11098.36, sale 11400, Kumho 9 % + ЕЖ 10 % → 301.64 + 1109.84 = 1411.48 ₽, 12.4 %
MIM, SALE, OLD_PROFIT, NEW_PROFIT = 11098.36, 11400.0, 2410.33, 1411.48


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def set_pricing(conn, pricing):
    vid, raw = get_active(conn)
    raw.pop("version", None)
    raw["pricing"] = pricing
    conn.execute("UPDATE settings_version SET json = ? WHERE id = ?", (json.dumps(raw), vid))
    conn.commit()


def add_kumho_term(conn, supplier="9", our="10"):
    calc_terms.add_term(conn, {"brand_key": "KUMHO", "season": "", "radius": "", "supplier_pct": supplier, "our_pct": our,
                               "valid_from": "2026-11-01"}, NOW, "owner")


@pytest.fixture
def app_conn(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    set_pricing(conn, DISCOUNT_PRICING)
    add_kumho_term(conn)
    return app, conn


def kumho(**kw):
    return dict({"brand_key": "KUMHO", "season": "summer", "diameter": 18, "qty": 1, "supplier_price": MIM}, **kw)


# ---- the rule --------------------------------------------------------------------------------------------------------------------------

def test_the_sign_of_the_brand_percent_tells_the_kind():
    p = {"A|summer": {"pct_small": -2, "pct_large": 3}, "B|winter": {"pct_small": 0, "pct_large": 0},
         "C|winter": {"pct_small": 4, "pct_large": 4}, "C|summer": {"pct_small": 2, "pct_large": 2},
         "D|winter": {"pct_small": 4, "pct_large": 4}, "D|summer": {"pct_small": -1, "pct_large": 4}, "S2:A|summer": {"pct_small": 5, "pct_large": 5}}
    k = calc_terms.kind_of
    assert k(p, "A", "summer", 16) == "bonus" and k(p, "A", "summer", 18) == "discount"          # ≤ R17 small, > R17 large
    assert k(p, "A", "summer", 0) == "bonus"                                                     # the size unknown, two signs
    assert k(p, "B", "winter", 16) == "bonus"                                                    # exactly 0: (bonus − 0) + ЁЖ (the owner 2026-12-04)
    assert k(p, "Z", "winter", 16) == "bonus" and k({}, "A", "summer", 18) == "bonus" and k(None, "A", "summer", 18) == "bonus"
    assert k(p, "C", "all", 16) == "discount"                                                    # the season not priced, the others all +
    assert k(p, "D", "all", 16) == "bonus" and k(p, "D", "all", 18) == "discount"                # mixed signs → bonus
    assert k(p, "S2:A", "summer", 16) == "discount" and k(p, "A", "summer", 16) == "bonus"       # another warehouse is its own brand


def test_the_owners_kumho_example_counts_only_the_ezh():
    rows = calc_terms.list_terms  # noqa: F841 - the pure functions below take the rows themselves
    term = {"id": 1, "brand_key": "KUMHO", "season": "", "radius": 0, "supplier_pct": 9.0, "our_pct": 10.0, "valid_from": "2026-11-01"}
    old = calc_terms.expected_margin(kumho(), [term], "2026-12-02")                               # no pricing: as before (bonus)
    assert old["margin"] == 2108.69 and old["kind"] == "bonus"
    new = calc_terms.expected_margin(kumho(), [term], "2026-12-02", DISCOUNT_PRICING)
    assert new["kind"] == "discount" and new["pct"] == 10.0 and new["margin"] == 1109.84
    assert round(SALE - MIM + new["margin"], 2) == NEW_PROFIT
    bonus = calc_terms.expected_margin(kumho(brand_key="IKON", season="winter"), [dict(term, brand_key="IKON")], "2026-12-02", DISCOUNT_PRICING)
    assert bonus["kind"] == "bonus" and bonus["margin"] == 2108.69


def test_counted_is_idempotent_and_zeroes_a_moved_split():
    moved = calc_terms.as_unit({"brand_key": "KUMHO", "supplier_pct": 9.0, "our_pct": 10.0, "discount_pct": 5.0, "bonus_pct": 4.0})
    once = calc_terms.counted(moved, DISCOUNT_PRICING, "KUMHO", "summer", 18)
    assert (once["discount_pct"], once["bonus_pct"], once["supplier_counted"], once["monthly_pct"]) == (0.0, 0.0, 0.0, 10.0)
    assert calc_terms.counted(once, DISCOUNT_PRICING, "KUMHO", "summer", 18) == once
    money = economics.unit(MIM, SALE, once)
    assert (money["cost"], money["bonus"], money["margin"]) == (MIM, 0.0, NEW_PROFIT)
    assert economics.unit(MIM, SALE, moved)["margin"] == OLD_PROFIT                               # the old double count, for the record


# ---- every path, the same numbers ------------------------------------------------------------------------------------------------------

def test_the_sheet_row_of_a_discount_brand(app_conn):
    _app, conn = app_conn
    card = {"id": 1, "created_at": "2026-12-02T10:00:00", "items": [dict(kumho(), id=7, sale_unit=SALE)]}
    assert order_sheet._profits(conn, card, True) == {7: (NEW_PROFIT, 12.4, 0.0, 1109.84)}      # «Условие ₽» = 0
    set_pricing(conn, {})                                                                         # the brand not priced: bonus, as before
    assert order_sheet._profits(conn, card, True) == {7: (OLD_PROFIT, 21.1, 998.85, 1109.84)}


def _kumho_order(conn):
    orders.ensure_pipeline(conn, "2026-11-01T10:00:00")
    card = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+7 900 000-00-01", "delivery_date": "2026-12-02",
                                     "point_id": point(conn), "tags": "тест"}, "2026-12-02T12:00:00", "o")
    kept = economics.pick_terms(terms_store.list_terms(conn), "KUMHO", "summer", 18, "2026-12-02")      # as order_offers keeps it
    assert kept["bonus_pct"] == 9.0                                                                  # kept as typed
    orders.add_item(conn, card, goods_id="100", name="Kumho 255/60 R18", brand_key="KUMHO", season="summer", diameter=18, territory="",
                    qty=1, sale_unit=SALE, supplier_price=MIM, terms=kept, fee_pct=0.0, promo_pct=0.0, now="2026-12-02T12:00:00", author="o")
    return card


def test_the_card_the_position_the_sale_and_the_dashboard_agree(app_conn):
    _app, conn = app_conn
    card = _kumho_order(conn)
    got = orders.get_card(conn, card)
    assert got["items"][0]["money"]["margin"] == NEW_PROFIT                                       # the position's money
    assert got["items"][0]["terms"]["bonus_pct"] == 9.0                                           # the kept term is not rewritten
    assert calc_terms.for_card(conn, got)["margin"] == 1109.84                                    # the card's line: ЕЖ only
    done = next(s for s in orders.list_stages(conn) if s["code"] == "done")
    orders.move_card(conn, card, done["id"], "2026-12-02T15:00:00", "o")
    if not orders.get_card(conn, card)["sale_ids"]:
        orders.record_sales(conn, card, "2026-12-02", "2026-12-02T15:00:00", "o", "2026-12-03")
    [sale] = sales.list_sales(conn)
    assert (sale["cost_total"], sale["bonus_total"], sale["monthly_total"], sale["margin_total"]) == (MIM, 0.0, 1109.84, NEW_PROFIT)
    assert finance_dash.orders_terms(conn, "2026-12-01", "2026-12-03")["margin"] == 1109.84


def test_a_bonus_brand_keeps_its_bonus_in_the_sale(app_conn):
    _app, conn = app_conn
    set_pricing(conn, {"KUMHO|summer": {"pct_small": -1.0, "pct_large": -1.0}})
    sales.add_sale(conn, day="2026-12-02", goods_id="1", brand_key="KUMHO", season="summer", diameter=18, name="K", ad_kind="single",
                   pieces=1, sale_total=SALE, supplier_price=MIM, terms=terms_store.list_terms(conn)[0], fee_pct=0.0, promo_pct=0.0,
                   account_id=None, point="", note="", now=NOW, author="o", today="2026-12-03")
    assert sales.list_sales(conn)[0]["margin_total"] == OLD_PROFIT


# ---- the recount of the sales since 01.12 ----------------------------------------------------------------------------------------------

def _old_sale(conn, day):
    """A sale as the old rule wrote it (the pricing not telling the kind yet)."""
    keep = get_active(conn)[1]["pricing"]
    set_pricing(conn, {})
    sid = sales.add_sale(conn, day=day, goods_id="1", brand_key="KUMHO", season="summer", diameter=18, name="Kumho 255/60 R18",
                         ad_kind="single", pieces=1, sale_total=SALE, supplier_price=MIM, terms=terms_store.list_terms(conn)[0],
                         fee_pct=0.0, promo_pct=0.0, account_id=None, point="", note="Заказ №%s" % day[-2:], now=NOW, author="o",
                         today="2026-12-03")
    set_pricing(conn, keep)
    return sid


def _margins(conn):
    return {r["id"]: r["margin_total"] for r in sales.list_sales(conn, include_reversed=True)}


def test_the_recount_shows_first_and_writes_only_the_list_shown(app_conn):
    _app, conn = app_conn
    nov, dec, closed, gone = (_old_sale(conn, d) for d in ("2026-11-28", "2026-12-02", "2026-12-01", "2026-12-03"))
    sales.reverse_sale(conn, gone, NOW, "o")
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at) VALUES ('2026-12-01', '2026-12-01', '{}', ?)", (NOW,))
    conn.commit()
    before = _margins(conn)
    assert set(before.values()) == {OLD_PROFIT}
    found = terms_recount.plan(conn)
    assert [(r["id"], r["was"]["margin"], r["will"]["margin"]) for r in found["rows"]] == [(dec, OLD_PROFIT, NEW_PROFIT)]
    assert found["skipped_closed"] == 1 and found["diff"] == round(NEW_PROFIT - OLD_PROFIT, 2)
    assert _margins(conn) == before                                                               # the preview writes nothing
    with pytest.raises(terms_recount.RecountError):
        terms_recount.apply(conn, "wrong", NOW, "owner")
    assert _margins(conn) == before
    done = terms_recount.apply(conn, found["token"], NOW, "owner")
    assert done["changed"] == 1
    after = _margins(conn)
    assert after == {**before, dec: NEW_PROFIT}                                             # November, closed, reversed: as they were
    row = next(r for r in sales.list_sales(conn) if r["id"] == dec)
    assert (row["cost_total"], row["bonus_total"]) == (MIM, 0.0)
    assert store.list_audit(conn, 5)[0]["action"] == "sales_terms_recount"
    assert terms_recount.plan(conn)["rows"] == []                                                 # once: nothing left
    with pytest.raises(terms_recount.RecountError):
        terms_recount.apply(conn, found["token"], NOW, "owner")


def test_the_recount_page_is_the_owners_only(app_conn):
    app, conn = app_conn
    dec = _old_sale(conn, "2026-12-02")
    owner = app.test_client()
    login(owner)
    text = owner.get("/settings/calc-terms/recount").get_data(as_text=True)
    assert "data-terms-recount-rows" in text and "Заказ №02" in text
    assert "/settings/calc-terms/recount" in owner.get("/settings/calc-terms").get_data(as_text=True)
    users.add_user(conn, "partner1", "длинный-пароль-1", NOW, role="partner")
    partner = app.test_client()
    with partner.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "partner1", store.get_session_epoch(conn, "partner1"), "tok"
    assert partner.get("/settings/calc-terms/recount").status_code == 403
    token = terms_recount.plan(conn)["token"]
    assert partner.post("/settings/calc-terms/recount", data={"csrf": "tok", "token": token, "confirm": "1"}).status_code == 403
    with owner.session_transaction() as s:
        csrf = s["csrf"]
    owner.post("/settings/calc-terms/recount", data={"csrf": csrf, "token": token})                # no confirm: nothing
    assert _margins(conn)[dec] == OLD_PROFIT
    owner.post("/settings/calc-terms/recount", data={"csrf": csrf, "token": token, "confirm": "1"})
    assert _margins(conn)[dec] == NEW_PROFIT


# ---- the whole profit of the card (the owner 2026-12-07, order №726) ------------------------------------------------------------------
# Kumho 185/60 R15 WI51 (a discount brand: bonus 0, ЕЖ 10 %), MIM 4 130, sale 4 250 → 4 250 − 4 130 + 4 130 × 10 % = 533 ₽

def _order_726(conn, brand="KUMHO", supplier="0"):
    set_pricing(conn, {"KUMHO|winter": {"pct_small": 6.0, "pct_large": 5.0}, "IKON|winter": {"pct_small": -3.0, "pct_large": -4.0}})
    calc_terms.add_term(conn, {"brand_key": brand, "season": "winter", "radius": "", "supplier_pct": supplier, "our_pct": "10",
                               "valid_from": "2026-11-01"}, NOW, "owner")
    orders.ensure_pipeline(conn, "2026-11-01T10:00:00")
    card = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+7 900 000-00-01", "delivery_date": "2026-12-02",
                                     "point_id": point(conn), "tags": "тест"}, "2026-12-02T12:00:00", "o")
    kept = economics.pick_terms(terms_store.list_terms(conn), brand, "winter", 15, "2026-12-02")
    orders.add_item(conn, card, goods_id="726", name="%s 185/60 R15" % brand, brand_key=brand, season="winter", diameter=15, territory="",
                    qty=1, sale_unit=4250.0, supplier_price=4130.0, terms=kept, fee_pct=0.0, promo_pct=0.0, now="2026-12-02T12:00:00", author="o")
    return card


def _sold_margin(conn, card):
    done = next(s for s in orders.list_stages(conn) if s["code"] == "done")
    orders.move_card(conn, card, done["id"], "2026-12-02T15:00:00", "o")
    if not orders.get_card(conn, card)["sale_ids"]:
        orders.record_sales(conn, card, "2026-12-02", "2026-12-02T15:00:00", "o", "2026-12-03")
    [sale] = sales.list_sales(conn)
    return sale["margin_total"]


def test_the_owners_order_726_discount_brand_profit_533(app_conn):
    app, conn = app_conn
    card = _order_726(conn)
    got = orders.get_card(conn, card)
    line = calc_terms.for_card(conn, got)
    assert (line["kind"], line["diff"], line["ezh"], line["bonus"], line["profit"]) == ("discount", 120.0, 413.0, 0.0, 533.0)
    assert got["items"][0]["money"]["margin"] == 533.0                                            # the position's money
    owner = app.test_client()
    login(owner)
    text = owner.get("/orders/%d" % card).get_data(as_text=True)
    assert "Прибыль: <b data-profit>533\u00a0₽</b> = продажа 4\u00a0250\u00a0₽ − закупка 4\u00a0130\u00a0₽ + ЕЖ 10\u00a0% 413\u00a0₽" in text
    assert "Бонус и ЕЖ поставщика" not in text
    assert _sold_margin(conn, card) == 533.0                                                      # the sale: «Раздел прибыли», Дашборд
    assert finance_dash.orders_terms(conn, "2026-12-01", "2026-12-03")["margin"] == 413.0


def test_the_owners_order_726_as_a_bonus_brand(app_conn):
    app, conn = app_conn
    card = _order_726(conn, brand="IKON", supplier="7")                                          # 120 + 4 130 × 17 % = 120 + 702.10
    line = calc_terms.for_card(conn, orders.get_card(conn, card))
    assert (line["kind"], line["bonus"], line["ezh"], line["profit"]) == ("bonus", 289.1, 413.0, 822.1)
    owner = app.test_client()
    login(owner)
    text = owner.get("/orders/%d" % card).get_data(as_text=True)
    assert "Прибыль: <b data-profit>822,10\u00a0₽</b> = продажа 4\u00a0250\u00a0₽ − закупка 4\u00a0130\u00a0₽ + бонус/ЕЖ 17\u00a0% 702,10\u00a0₽" in text
    assert _sold_margin(conn, card) == 822.1


def test_a_loss_on_the_price_shows_the_minus_and_several_positions_sum_up():
    rows = [{"id": 1, "brand_key": "KUMHO", "season": "", "radius": 0, "supplier_pct": 0.0, "our_pct": 10.0, "valid_from": "2026-11-01"}]
    one = {"brand_key": "KUMHO", "season": "winter", "diameter": 15, "qty": 1, "supplier_price": 4130.0, "name": "A"}
    pricing = {"KUMHO|winter": {"pct_small": 6.0, "pct_large": 5.0}}
    line = calc_terms.order_margin([dict(one, sale_unit=4000.0), dict(one, sale_unit=4250.0, qty=2)], rows, "2026-12-02", pricing)
    assert line["diff"] == -130.0 + 240.0 and line["ezh"] == 1239.0 and line["profit"] == 1349.0
    assert [x["profit"] for x in line["lines"]] == [283.0, 1066.0]
    nosale = calc_terms.order_margin([dict(one, sale_unit=0)], rows, "2026-12-02", pricing)
    assert nosale["profit"] is None and nosale["no_sale"] == 1 and nosale["ezh"] == 413.0


# ---- the owner's order №730 (2026-12-07): Ikon Autograph Ice C4 205/75/16, 6 pcs, a concession below the purchase -----------
# purchase 85 362, sale 81 900, bonus + ЕЖ 17 % → (81 900 − 85 362) + 85 362 × 17 % = −3 462 + 14 511.54 = 11 049.54 ₽

def _order_730(conn):
    set_pricing(conn, {"IKON|winter": {"pct_small": -3.0, "pct_large": -4.0}})                    # a markdown: a bonus brand
    calc_terms.add_term(conn, {"brand_key": "IKON", "season": "winter", "radius": "", "supplier_pct": "7", "our_pct": "10",
                               "valid_from": "2026-11-01"}, NOW, "owner")
    orders.ensure_pipeline(conn, "2026-11-01T10:00:00")
    card = orders.create_card(conn, {"client_name": "Пётр", "client_phone": "+7 900 000-00-02", "delivery_date": "2026-12-08",
                                     "point_id": point(conn), "tags": "тест"}, "2026-12-07T12:00:00", "o")
    kept = economics.pick_terms(terms_store.list_terms(conn), "IKON", "winter", 16, "2026-12-07")
    orders.add_item(conn, card, goods_id="730", name="Ikon Autograph Ice C4 205/75 R16", brand_key="IKON", season="winter", diameter=16,
                    territory="", qty=6, sale_unit=13650.0, supplier_price=14227.0, terms=kept, fee_pct=0.0, promo_pct=0.0,
                    now="2026-12-07T12:00:00", author="o")
    return card


def test_the_owners_order_730_a_concession_is_taken_off_the_bonus(app_conn):
    app, conn = app_conn
    card = _order_730(conn)
    line = calc_terms.for_card(conn, orders.get_card(conn, card))
    assert (line["sale"], line["purchase"], line["diff"], round(line["bonus"] + line["ezh"], 2), line["profit"]) == (
        81900.0, 85362.0, -3462.0, 14511.54, 11049.54)
    owner = app.test_client()
    login(owner)
    text = owner.get("/orders/%d" % card).get_data(as_text=True)
    assert ("Прибыль: <b data-profit>11\u00a0049,54\u00a0₽</b> = продажа 81\u00a0900\u00a0₽ − закупка 85\u00a0362\u00a0₽ "
            "<span data-concession") in text
    assert "(уступка −3\u00a0462\u00a0₽)</span> + бонус/ЕЖ 17\u00a0% 14\u00a0511,54\u00a0₽" in text
    assert "Бонус и ЕЖ поставщика" not in text


@pytest.mark.parametrize("make, want", [(_order_730, (11049.54, 13.5, 5975.34, 8536.2)), (_order_726, (533.0, 12.5, 0.0, 413.0))])
def test_the_table_counts_the_profit_by_the_same_function(app_conn, make, want):
    """order_sheet._profits (a sold order: «Р»/«Б») = calc_terms.position_profit: №730 and №726 to the kopeck; not sold: empty."""
    app, conn = app_conn
    card = orders.get_card(conn, make(conn))
    assert list(order_sheet._profits(conn, card, True).values()) == [want]
    assert order_sheet._profits(conn, card, False) == {}
