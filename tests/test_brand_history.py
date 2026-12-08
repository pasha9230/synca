"""«Бренды и наценки» with dates (the owner 2026-12-04, brand_history.py): «Действует с», the journal, the planned changes applied on
their day, the sign of a brand's % in force on the day of an order or a sale, and a % of 0 counted as a discount (ЁЖ only)."""
from __future__ import annotations

import json

import pytest

from helpers import catalog_xml, commodity_xml, make_offer, settings_dict
from panel_helpers import login, make_app, post
from tires_sync import brand_history, calc_terms, staging, store, terms_recount
from tires_sync.pricing import position_price
from tires_sync.settings_store import active_settings, confirm_draft, get_active, init_settings, rollback

T = "2026-10-07T10:00:00"                     # the panel's now (make_app): 2026-10-07 12:00 UTC → Moscow 2026-10-07
IKON_W = "IKON TYRES|winter"


@pytest.fixture
def conn(tmp_path):
    c = store.connect(tmp_path / "t.db")
    init_settings(c, settings_dict(), T)
    return c


def log(conn, status=None):
    sql = "SELECT pkey, field, old_value, new_value, valid_from, status, author FROM brand_pricing_log"
    rows = conn.execute(sql + (" WHERE status = ?" if status else "") + " ORDER BY id", (status,) if status else ()).fetchall()
    return [tuple(r) for r in rows]


def change(conn, entries, now=T, author="owner"):
    staging.set_brand_state(conn, entries, now)
    return confirm_draft(conn, staging.summary(conn)["draft_id"], now, author)


def feed_prices(conn):
    s = active_settings(conn)
    out = {}
    for brand in ("IKON TYRES", "PIRELLI"):
        for d in (16, 18):
            out[(brand, d)] = position_price(make_offer(brand_key=brand, diameter=d, base_price=5000.0), s)
    return out


# ---- the start: nothing of the feed changes -------------------------------------------------------------------------------------------

def test_the_journal_begins_with_the_current_values_and_the_feed_is_the_same(tmp_path):
    db = tmp_path / "old.db"
    c = store.connect(db)
    init_settings(c, settings_dict(), T)
    c.execute("DELETE FROM brand_pricing_log")                       # a base of before this change: no journal yet
    c.execute("DELETE FROM app_state WHERE key = ?", (brand_history.SEEDED_KEY,))
    c.commit()
    version, raw = get_active(c)
    prices = feed_prices(c)
    c.close()
    c = store.connect(db)                                            # the deploy: the migration seeds the journal
    assert get_active(c) == (version, raw) and feed_prices(c) == prices
    assert all(p is not None for p in prices.values())
    start = log(c, "start")
    assert (IKON_W, "pct_small", None, -3.82, "", "start", "система") in start and len(start) == 2 * len(raw["pricing"])
    assert brand_history.apply_due(c, "2030-01-01", T) is None       # nothing planned: no new version
    c.close()
    c = store.connect(db)                                            # a second start writes nothing again
    assert len(log(c, "start")) == len(start) and get_active(c)[0] == version and feed_prices(c) == prices


def test_a_change_of_today_is_journaled_with_who_and_from_when(conn):
    change(conn, [("IKON TYRES", "winter", -2.0, -4.28, None)], now="2026-11-30T22:00:00")      # 01:00 Moscow on 01.12
    assert log(conn, "done") == [(IKON_W, "pct_small", -3.82, -2.0, "2026-12-01", "done", "owner")]
    vid = get_active(conn)[0]
    rollback(conn, 1, "2026-12-02T10:00:00", "partner")
    assert log(conn, "done")[-1] == (IKON_W, "pct_small", -2.0, -3.82, "2026-12-02", "done", "partner")
    assert get_active(conn)[0] != vid


# ---- planned changes --------------------------------------------------------------------------------------------------------------------

def test_a_planned_change_waits_for_its_day_then_applies_itself(conn):
    version, raw = get_active(conn)
    prices = feed_prices(conn)
    n = brand_history.plan(conn, [("IKON TYRES", "winter", 2.0, -4.28)], raw["pricing"], "2026-11-01", "2026-10-07", 15, T, "owner")
    assert n == 1                                                    # only the field that changes
    assert get_active(conn)[0] == version and feed_prices(conn) == prices
    assert brand_history.apply_due(conn, "2026-10-31", "2026-10-31T10:00:00") is None
    assert get_active(conn)[0] == version and feed_prices(conn) == prices
    vid = brand_history.apply_due(conn, "2026-11-01", "2026-10-31T21:40:00")
    assert vid and get_active(conn)[0] == vid
    assert get_active(conn)[1]["pricing"][IKON_W] == {"pct_small": 2.0, "pct_large": -4.28}
    assert get_active(conn)[1]["pricing"]["PIRELLI|winter"] == raw["pricing"]["PIRELLI|winter"]
    assert log(conn, "done") == [(IKON_W, "pct_small", -3.82, 2.0, "2026-11-01", "done", "owner")]
    assert brand_history.apply_due(conn, "2026-11-02", T) is None    # applied once


def test_a_planned_change_can_be_cancelled_and_then_never_applies(conn):
    raw = get_active(conn)[1]
    brand_history.plan(conn, [("IKON TYRES", "winter", 2.0, 3.0)], raw["pricing"], "2026-11-01", "2026-10-07", 15, T, "owner")
    rid = brand_history.planned(conn)[0]["id"]
    brand_history.cancel(conn, rid, T, "partner")
    with pytest.raises(ValueError):
        brand_history.cancel(conn, rid, T, "partner")
    assert len(brand_history.planned(conn)) == 1
    version = get_active(conn)[0]
    brand_history.apply_due(conn, "2026-11-01", T)
    assert get_active(conn)[1]["pricing"][IKON_W] == {"pct_small": -3.82, "pct_large": 3.0}
    assert get_active(conn)[0] != version


def test_a_plan_is_refused_in_the_past_or_over_the_limit(conn):
    raw = get_active(conn)[1]
    with pytest.raises(ValueError):
        brand_history.plan(conn, [("IKON TYRES", "winter", 2.0, 3.0)], raw["pricing"], "2026-10-07", "2026-10-07", 15, T, "owner")
    with pytest.raises(ValueError):
        brand_history.plan(conn, [("IKON TYRES", "winter", 20.0, 3.0)], raw["pricing"], "2026-11-01", "2026-10-07", 15, T, "owner")
    assert brand_history.planned(conn) == []


def test_the_working_draft_survives_a_planned_change(conn):
    raw = get_active(conn)[1]
    brand_history.plan(conn, [("IKON TYRES", "winter", 2.0, -4.28), ("PIRELLI", "winter", 1.0, 1.0)], raw["pricing"], "2026-11-01",
                       "2026-10-07", 15, T, "owner")
    staging.set_brand_state(conn, [("PIRELLI", "winter", -1.0, -1.0, None)], T)      # pending in the draft, not applied
    brand_history.apply_due(conn, "2026-11-01", T)
    s = staging.summary(conn)
    assert not s["stale"] and s["count"] == 1
    assert s["changes"]["pricing"][IKON_W] == {"pct_small": 2.0, "pct_large": -4.28}           # the plan kept
    confirm_draft(conn, s["draft_id"], "2026-11-01T10:00:00", "owner")
    pricing = get_active(conn)[1]["pricing"]
    assert pricing[IKON_W]["pct_small"] == 2.0 and pricing["PIRELLI|winter"] == {"pct_small": -1.0, "pct_large": -1.0}


# ---- the sign on the day --------------------------------------------------------------------------------------------------------------

def test_the_sign_is_the_one_in_force_on_the_day_of_the_order(conn):
    change(conn, [("IKON TYRES", "winter", 5.0, 5.0, None)], now="2026-12-01T08:00:00")    # markdown → markup from 01.12
    p = calc_terms.pricing_of(conn)
    assert calc_terms.kind_of(p, "IKON TYRES", "winter", 16, "2026-11-20") == "bonus"
    assert calc_terms.kind_of(p, "IKON TYRES", "winter", 16, "2026-12-01") == "discount"
    assert calc_terms.kind_of(p, "IKON TYRES", "winter", 16) == "discount"
    term = {"id": 1, "brand_key": "IKON TYRES", "season": "", "radius": 0, "supplier_pct": 9.0, "our_pct": 10.0, "valid_from": "2026-10-01"}
    item = {"brand_key": "IKON TYRES", "season": "winter", "diameter": 16, "qty": 1, "supplier_price": 1000.0}
    assert calc_terms.expected_margin(item, [term], "2026-11-20", p)["pct"] == 19.0
    assert calc_terms.expected_margin(item, [term], "2026-12-02", p)["pct"] == 10.0


def test_a_brand_added_later_is_unknown_before_it(conn):
    change(conn, [("KUMHO", "summer", 3.0, 3.0, None)], now="2026-12-01T08:00:00")
    p = calc_terms.pricing_of(conn)
    assert calc_terms.kind_of(p, "KUMHO", "summer", 16, "2026-11-30") == "bonus"
    assert calc_terms.kind_of(p, "KUMHO", "summer", 16, "2026-12-01") == "discount"


def test_zero_and_a_brand_not_priced_are_a_bonus():
    p = {"B|winter": {"pct_small": 0, "pct_large": 0}, "M|winter": {"pct_small": 0, "pct_large": -1}}
    assert calc_terms.kind_of(p, "B", "winter", 16) == "bonus" and calc_terms.kind_of(p, "B", "winter", 0) == "bonus"   # (bonus − 0) + ЁЖ (the owner 2026-12-04)
    assert calc_terms.kind_of(p, "M", "winter", 18) == "bonus" and calc_terms.kind_of(p, "M", "winter", 0) == "bonus"
    assert calc_terms.kind_of(p, "Z", "winter", 16) == "bonus"


def test_the_recount_takes_the_sign_of_the_sale_day(conn):
    for day, sid in (("2026-12-01", 1), ("2026-12-05", 2)):
        conn.execute("INSERT INTO sale (id, day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total,"
                     " cost_total, bonus_total, monthly_total, fee_total, promo_total, margin_total, account_id, point, note, source,"
                     " created, author) VALUES (?,?,'1','IKON TYRES','winter',16,'x','single',1,1000,1200,910,90,100,0,0,390,1,'','',"
                     "'manual',?,'t')", (sid, day, T))
    conn.commit()
    change(conn, [("IKON TYRES", "winter", 5.0, 5.0, None)], now="2026-12-04T08:00:00")
    rows = terms_recount.plan(conn)["rows"]
    assert [r["id"] for r in rows] == [2]                            # the sale of 01.12 was a bonus brand that day: untouched


# ---- the page -----------------------------------------------------------------------------------------------------------------------

ROWS = (commodity_xml(NNOMMODIF="1", SMNFCODE="C1"),)


def panel(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    tok = login(client)
    open(app.config["UNLOAD_PATH"], "wb").write(catalog_xml(*ROWS))
    return app, client, tok, store.connect(app.config["DB_PATH"])


def test_the_page_plans_shows_and_cancels(tmp_path):
    app, client, tok, conn = panel(tmp_path)
    html = client.get("/settings/channels/general").get_data(as_text=True)
    assert 'name="valid_from"' in html and 'value="2026-10-07"' in html and "История наценок" in html
    version = get_active(conn)[0]
    r = post(client, "/settings/pricing", tok, scope="brand", supplier="1", brand="IKON TYRES", winter_small="1", winter_large="-4.28",
             valid_from="2026-11-01")
    assert r.status_code == 302
    assert staging.summary(conn)["draft_id"] is None and get_active(conn)[0] == version      # planned, not in the draft
    plans = brand_history.planned(conn)
    assert [(p["pkey"], p["field"], p["old_value"], p["new_value"], p["valid_from"]) for p in plans] == [
        (IKON_W, "pct_small", -3.82, 1.0, "2026-11-01")]
    html = client.get("/settings/channels/general").get_data(as_text=True)
    assert "data-brand-plans" in html and "01.11.2026" in html and "/settings/brands/plan/%d/cancel" % plans[0]["id"] in html
    card = client.get("/settings/channels/general/card?supplier=1&brand=IKON+TYRES").get_data(as_text=True)
    assert "data-brand-plans" in card and 'name="valid_from"' in card
    r = post(client, "/settings/brands/plan/%d/cancel" % plans[0]["id"], tok)
    assert r.status_code == 302 and brand_history.planned(conn) == []
    html = client.get("/settings/channels/general").get_data(as_text=True)
    assert "отменено" in html


def test_the_page_refuses_a_past_day_and_today_goes_to_the_draft(tmp_path):
    app, client, tok, conn = panel(tmp_path)
    post(client, "/settings/pricing", tok, scope="brand", supplier="1", brand="IKON TYRES", winter_small="1", winter_large="1",
         valid_from="2026-10-01")
    assert staging.summary(conn)["draft_id"] is None and brand_history.planned(conn) == []
    post(client, "/settings/pricing", tok, scope="brand", supplier="1", brand="IKON TYRES", winter_small="1", winter_large="1",
         valid_from="2026-10-07")
    assert staging.summary(conn)["changes"]["pricing"][IKON_W] == {"pct_small": 1.0, "pct_large": 1.0}
    assert brand_history.planned(conn) == []


def test_the_journal_rows_are_never_a_value_turned_empty_by_a_plan(conn):
    raw = get_active(conn)[1]
    brand_history.plan(conn, [("KUMHO", "summer", 2.0, 3.0)], raw["pricing"], "2026-11-01", "2026-10-07", 15, T, "owner")
    brand_history.apply_due(conn, "2026-11-01", T)
    pricing = get_active(conn)[1]["pricing"]
    assert pricing["KUMHO|summer"] == {"pct_small": 2.0, "pct_large": 3.0}
    assert all(r[3] is not None for r in log(conn))
    assert json.loads(conn.execute("SELECT detail FROM audit WHERE action = 'brand_pct_plan_applied'").fetchone()[0])["rows"]


def test_an_order_and_its_sale_take_the_sign_of_the_orders_day(tmp_path):
    from test_terms_kind import MIM, OLD_PROFIT, SALE, _kumho_order, add_kumho_term, set_pricing
    from tires_sync import orders, sales
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    set_pricing(conn, dict(get_active(conn)[1]["pricing"], **{"KUMHO|summer": {"pct_small": -1.0, "pct_large": -1.0}}))  # a bonus brand
    add_kumho_term(conn)
    card = _kumho_order(conn)                                                                     # made 02.12
    change(conn, [("KUMHO", "summer", 5.0, 5.0, None)], now="2026-12-02T22:00:00")                # a markup from 03.12
    got = orders.get_card(conn, card)
    assert got["items"][0]["money"]["margin"] == OLD_PROFIT and calc_terms.for_card(conn, got)["margin"] == 2108.69
    done = next(s for s in orders.list_stages(conn) if s["code"] == "done")
    orders.move_card(conn, card, done["id"], "2026-12-04T15:00:00", "o")
    if not orders.get_card(conn, card)["sale_ids"]:
        orders.record_sales(conn, card, "2026-12-04", "2026-12-04T15:00:00", "o", "2026-12-04")
    [sale] = sales.list_sales(conn)
    assert sale["margin_total"] == OLD_PROFIT and sale["bonus_total"] > 0 and MIM < SALE               # sold on 04.12, counted as on 02.12
    assert terms_recount.plan(conn)["rows"] == []                                                 # the recount leaves it a bonus


def test_a_plan_left_with_one_percent_is_cancelled_and_an_applied_one_cannot_be(conn):
    raw = get_active(conn)[1]
    brand_history.plan(conn, [("KUMHO", "summer", 2.0, 3.0)], raw["pricing"], "2026-11-01", "2026-10-07", 15, T, "owner")
    brand_history.cancel(conn, brand_history.planned(conn)[0]["id"], T, "owner")
    assert brand_history.apply_due(conn, "2026-11-01", T) is None
    assert brand_history.planned(conn) == [] and "KUMHO|summer" not in get_active(conn)[1]["pricing"]
    brand_history.plan(conn, [("IKON TYRES", "winter", 2.0, -4.28)], raw["pricing"], "2026-11-01", "2026-10-07", 15, T, "owner")
    rid = brand_history.planned(conn)[0]["id"]
    brand_history.apply_due(conn, "2026-11-01", T)
    with pytest.raises(ValueError):
        brand_history.cancel(conn, rid, T, "owner")
