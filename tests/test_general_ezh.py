"""«ЕЖ для всех товаров» (the owner 2026-12-24: «ЕЖ есть для всех»): a position with no term of «Условия расчёта» (Viatti, DoubleStar,
Кама…) still gets our ЕЖ (10 %), its bonus 0, «бонус не задан»; a brand's term keeps its own numbers. Never on the days already counted:
before 27.11, the verified import, a closed period. The sales written: a recount with «было → станет» (terms_recount)."""
from __future__ import annotations

import pytest

from panel_helpers import login, make_app
from tires_sync import calc_terms, finance_file, orders, sales, store, terms_recount, users
from test_calc_terms import as_user

NOW = "2026-12-24T10:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def app_conn(tmp_path):
    app = make_app(tmp_path)
    return app, store.connect(app.config["DB_PATH"])


def viatti(**kw):
    return dict({"brand_key": "VIATTI", "season": "winter", "diameter": 16, "qty": 2, "supplier_price": 5000.0, "sale_unit": 5500.0}, **kw)


def close(conn, start, end):
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?, ?, '{}', ?, 'owner')",
                 (start, end, NOW))
    conn.commit()


def sale(conn, day, brand="VIATTI", terms=None, today="2026-12-24"):
    return sales.add_sale(conn, day=day, goods_id="1", brand_key=brand, season="winter", diameter=16, name="%s 205/55 R16" % brand,
                          ad_kind="single", pieces=2, sale_total=11000.0, supplier_price=5000.0, terms=terms, fee_pct=0.0, promo_pct=0.0,
                          account_id=None, point="", note="Заказ", now=NOW, author="o", today=today)


def money(conn, sid):
    return dict(zip(("cost", "bonus", "monthly", "margin"), conn.execute(
        "SELECT cost_total, bonus_total, monthly_total, margin_total FROM sale WHERE id = ?", (sid,)).fetchone()))


# ---- the rule ---------------------------------------------------------------------------------------------------------------------------

def test_no_term_gets_the_general_ezh_bonus_zero(app_conn):
    _app, conn = app_conn
    pricing = calc_terms.pricing_of(conn)
    one = calc_terms.position_profit(viatti(), [], "2026-12-10", pricing)
    # было: no value (sale − purchase only); станет: 11 000 − 10 000 + 10 % × 10 000 = 2 000
    assert one["bonus"] == 0 and one["ezh"] == 1000.0 and one["profit"] == 2000.0 and one["general"] is True
    line = calc_terms.order_margin([viatti()], [], "2026-12-10", pricing)
    assert line["missing"] == 0 and line["no_bonus"] == 1 and line["profit"] == 2000.0
    for brand in ("DOUBLESTAR", "KAMA", "MAGNETTO"):                     # any brand, a disc too: no settings needed
        assert calc_terms.expected_margin(viatti(brand_key=brand), [], "2026-12-10", pricing)["ezh"] == 1000.0


def test_a_brand_term_keeps_its_own_numbers(app_conn):
    _app, conn = app_conn
    terms = [{"id": 1, "brand_key": "VIATTI", "season": "", "radius": 0, "supplier_pct": 7.0, "our_pct": 9.0, "valid_from": "2026-11-01"}]
    one = calc_terms.position_profit(viatti(), terms, "2026-12-10", calc_terms.pricing_of(conn))
    assert one["bonus"] == 700.0 and one["ezh"] == 900.0 and not one["general"]


def test_not_on_the_days_counted_already(app_conn):
    _app, conn = app_conn
    conn.execute("INSERT INTO finance_verified_row (batch_id, line, day, account) VALUES (1, 1, '2026-11-26', 'A')")
    conn.commit()
    close(conn, "2026-12-01", "2026-12-07")
    calc_terms.add_general_ezh(conn, "10", "2026-10-01", NOW, "owner")                  # a day as early as the owner types: still guarded
    pricing = calc_terms.pricing_of(conn)
    assert calc_terms.expected_margin(viatti(), [], "2026-11-20", pricing) is None       # the verified import 23.10–26.11
    assert calc_terms.expected_margin(viatti(), [], "2026-11-26", pricing) is None
    assert calc_terms.expected_margin(viatti(), [], "2026-12-03", pricing) is None       # a closed period
    assert calc_terms.expected_margin(viatti(), [], "2026-11-28", pricing)["ezh"] == 1000.0
    assert calc_terms.expected_margin(viatti(), [], "2026-12-10", {}) is None            # no pricing of the panel: as before


def test_the_verified_import_yield_does_not_change(app_conn, monkeypatch):
    _app, conn = app_conn
    monkeypatch.setattr(finance_file, "state_of", lambda row, codes: finance_file.SOLD)
    monkeypatch.setattr(finance_file, "_positions", lambda conn, rows: {1: ("VIATTI", "winter", 16)})
    rows = [{"i": 1, "day": "2026-11-20", "qty": 2, "sum_mim": 10000.0}]
    assert finance_file.terms_yield(conn, rows, {}) is None                   # as before: the import counts its own ЕЖ
    assert finance_file.terms_yield(conn, [dict(rows[0], day="2026-12-10")], {})["margin"] == 1000.0


# ---- the sales --------------------------------------------------------------------------------------------------------------------------

def test_a_new_sale_without_a_term_writes_the_ezh(app_conn):
    _app, conn = app_conn
    got = money(conn, sale(conn, "2026-12-10"))
    assert got == {"cost": 10000.0, "bonus": 0.0, "monthly": 1000.0, "margin": 2000.0}


def test_the_recount_shows_was_and_will_and_leaves_closed_and_november(app_conn):
    _app, conn = app_conn
    close(conn, "2026-12-01", "2026-12-07")
    old = {}
    for day in ("2026-11-25", "2026-11-28", "2026-12-10"):           # written before 24.12: no ЕЖ (sale − purchase)
        sid = sale(conn, day)
        conn.execute("UPDATE sale SET monthly_total = 0, margin_total = 1000 WHERE id = ?", (sid,))
        old[day] = sid
    closed_sid = conn.execute("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total,"
                              " cost_total, bonus_total, monthly_total, fee_total, promo_total, margin_total, point, note, source, created,"
                              " author) VALUES ('2026-12-03', '1', 'VIATTI', 'winter', 16, 'V', 'single', 2, 10000, 11000, 10000, 0, 0, 0, 0,"
                              " 1000, '', '', 'manual', ?, 'o')", (NOW,)).lastrowid
    conn.commit()
    found = terms_recount.plan(conn)
    rows = {r["id"]: r for r in found["rows"]}
    assert set(rows) == {old["2026-11-28"], old["2026-12-10"]}
    assert rows[old["2026-12-10"]]["was"]["margin"] == 1000.0 and rows[old["2026-12-10"]]["will"]["margin"] == 2000.0
    assert "бонус не задан" in rows[old["2026-12-10"]]["kind"]
    terms_recount.apply(conn, found["token"], NOW, "owner")
    assert money(conn, old["2026-12-10"])["margin"] == 2000.0 and money(conn, old["2026-12-10"])["monthly"] == 1000.0
    assert money(conn, old["2026-11-25"])["margin"] == 1000.0                  # before 27.11: not a rouble
    assert money(conn, closed_sid)["margin"] == 1000.0                         # a closed period: not a rouble
    assert terms_recount.plan(conn)["rows"] == []
    calc_terms.add_general_ezh(conn, "12", "2026-12-08", NOW, "owner")          # a new ЕЖ from a past day: the recount shows it
    rows = terms_recount.plan(conn)["rows"]
    assert [(r["id"], r["was"]["margin"], r["will"]["margin"]) for r in rows] == [(old["2026-12-10"], 2000.0, 2200.0)]
    assert "ЕЖ 12 %" in rows[0]["kind"]


def test_the_recount_leaves_a_brand_with_a_term(app_conn):
    _app, conn = app_conn
    calc_terms.add_term(conn, {"brand_key": "VIATTI", "season": "", "radius": "", "supplier_pct": "0", "our_pct": "0",
                               "valid_from": "2026-11-01"}, NOW, "owner")
    sid = sale(conn, "2026-12-10", terms=calc_terms.list_terms(conn)[0])
    assert money(conn, sid)["margin"] == 1000.0                    # the owner's own term (0 %) is kept
    assert terms_recount.plan(conn)["rows"] == []


# ---- the page and the card ---------------------------------------------------------------------------------------------------------------

def test_the_owner_sets_the_general_ezh_with_a_day_history_and_undo_the_partner_cannot(app_conn):
    app, conn = app_conn
    owner = as_user(app, conn, "owner1", "owner")
    page = owner.get("/settings/calc-terms").get_data(as_text=True)
    assert "data-calc-general-form" in page and "data-calc-general-version=\"1\"" in page
    assert owner.post("/settings/calc-terms/general", data={"csrf": "tok", "pct": "8", "valid_from": "2026-12-15"}).status_code == 302
    pricing = calc_terms.pricing_of(conn)
    assert calc_terms.general_on(pricing, "2026-12-14") == 10.0 and calc_terms.general_on(pricing, "2026-12-15") == 8.0
    got = calc_terms.general_ezh(conn, "2026-12-20")
    assert got["pct"] == 8.0 and [v["state"] for v in got["versions"]] == ["current", "old"]
    assert "calc_terms_general_ezh" in str(conn.execute("SELECT action FROM audit").fetchall())
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.post("/settings/calc-terms/general", data={"csrf": "tok", "pct": "5", "valid_from": "2026-12-15"}).status_code == 403
    assert partner.post("/settings/calc-terms/general/2/undo", data={"csrf": "tok"}).status_code == 403
    assert owner.post("/settings/calc-terms/general/2/undo", data={"csrf": "tok"}).status_code == 302
    assert calc_terms.general_on(calc_terms.pricing_of(conn), "2026-12-20") == 10.0                  # the one before counts again
    assert [v["state"] for v in calc_terms.general_ezh(conn, "2026-12-20")["versions"]] == ["undone", "current"]
    with pytest.raises(ValueError):                                                                    # the only one left: a new one replaces it
        calc_terms.undo_general_ezh(conn, 1, NOW, "owner")


def test_the_card_shows_the_profit_with_ezh_and_no_bonus(app_conn):
    app, conn = app_conn
    orders.ensure_pipeline(conn, "2026-12-01T10:00:00")
    card = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+7 900 000-00-01"}, "2026-12-10T12:00:00", "o")
    orders.add_item(conn, card, goods_id="100", name="Viatti 205/55 R16", brand_key="VIATTI", season="winter", diameter=16,
                    territory="", qty=2, sale_unit=5500.0, supplier_price=5000.0, terms={}, fee_pct=0.0, promo_pct=0.0,
                    now="2026-12-10T12:00:00", author="o")
    owner = app.test_client()
    login(owner)
    text = owner.get("/orders/%d" % card).get_data(as_text=True)
    line = text.split("data-terms-margin", 1)[1].split("</p>", 1)[0]
    assert "+ ЕЖ 10" in line and "бонус/ЕЖ" not in line and "бонус не задан: 1 поз." in line and "data-profit>2" in line
