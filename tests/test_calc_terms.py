"""«Настройки → Условия расчёта» (calc_terms, the owner 2026-11-30): the choice of a term by the day and the priority, no term = no value,
the history of versions, who may, the line of the order's card."""
from __future__ import annotations

import pytest

from panel_helpers import login, make_app
from tires_sync import calc_terms, orders, order_points as points, store, users


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def term(id, brand="IKON", season="", radius=0, supplier=7.0, our=10.0, start="2026-11-01"):
    return {"id": id, "brand_key": brand, "season": season, "radius": radius, "supplier_pct": supplier, "our_pct": our, "valid_from": start}


def item(brand="IKON", season="winter", diameter=16, qty=4, price=5000.0):
    return {"brand_key": brand, "season": season, "diameter": diameter, "qty": qty, "supplier_price": price}


# ---- the pure choice --------------------------------------------------------------------------------------------------------------------

def test_the_owners_example_ikon_winter_17_percent():
    terms = [term(1, season="winter", supplier=7, our=10)]
    one = calc_terms.expected_margin(item(qty=4, price=5000), terms, "2026-11-15")
    assert one["purchase"] == 20000 and one["pct"] == 17 and one["margin"] == 3400


def test_no_term_is_no_value_not_zero():
    assert calc_terms.expected_margin(item(brand="NOKIAN"), [term(1)], "2026-11-15") is None
    assert calc_terms.order_margin([item(brand="NOKIAN")], [term(1)], "2026-11-15") is None
    assert calc_terms.expected_margin(item(price=0), [term(1)], "2026-11-15") is None          # the purchase not known
    assert calc_terms.expected_margin(item(), [term(1, season="summer")], "2026-11-15") is None  # another season only


def test_a_term_from_a_later_day_does_not_hold_yet():
    terms = [term(1, start="2026-12-01")]
    assert calc_terms.expected_margin(item(), terms, "2026-11-30") is None
    assert calc_terms.expected_margin(item(), terms, "2026-12-01")["pct"] == 17


def test_the_version_in_force_on_the_day_wins():
    terms = [term(1, supplier=7, start="2026-11-01"), term(2, supplier=5, start="2026-12-01")]
    assert calc_terms.pick(terms, "IKON", "winter", 16, "2026-11-20")["id"] == 1
    assert calc_terms.pick(terms, "IKON", "winter", 16, "2026-12-05")["id"] == 2
    assert calc_terms.pick(terms, "IKON", "winter", 16, "2026-10-31") is None
    same_day = terms + [term(3, supplier=6, start="2026-12-01")]                      # the same day saved again: the last one
    assert calc_terms.pick(same_day, "IKON", "winter", 16, "2026-12-05")["id"] == 3


@pytest.mark.parametrize("have, wanted", [
    ((1, 2, 3, 4), 4),          # brand+season+radius
    ((1, 2, 3), 3),             # brand+season
    ((1, 2), 2),                # brand+radius
    ((1,), 1),                  # brand
])
def test_the_priority_brand_season_radius_then_season_then_radius_then_brand(have, wanted):
    all_terms = {1: term(1), 2: term(2, radius=16), 3: term(3, season="winter"), 4: term(4, season="winter", radius=16)}
    assert calc_terms.pick([all_terms[i] for i in have], "IKON", "winter", 16, "2026-11-15")["id"] == wanted


def test_a_newer_general_term_does_not_override_an_exact_one_in_force():
    terms = [term(1, season="winter", supplier=7, start="2026-11-01"), term(2, supplier=3, start="2026-11-10")]
    assert calc_terms.pick(terms, "IKON", "winter", 16, "2026-11-15")["id"] == 1
    assert calc_terms.pick(terms, "IKON", "summer", 16, "2026-11-15")["id"] == 2


def test_the_order_sums_the_counted_positions_and_counts_the_missing():
    terms = [term(1, season="winter", supplier=7, our=10)]
    line = calc_terms.order_margin([item(qty=4, price=5000), item(brand="NOKIAN"), item(qty=2, price=1000)], terms, "2026-11-15")
    assert line == {"margin": 3740.0, "pct": 17.0, "counted": 2, "missing": 1, "day": "2026-11-15"}
    zero = calc_terms.order_margin([item(qty=4, price=5000), item(qty=0), item(price=0)], terms, "2026-11-15")
    assert zero["counted"] == 1 and zero["missing"] == 0                 # no purchase: not «без условий»


def test_next_month_start():
    assert calc_terms.next_month_start("2026-11-30") == "2026-12-01"
    assert calc_terms.next_month_start("2026-12-05") == "2027-01-01"


def test_prepare_refuses_wrong_values():
    good = {"brand_key": "IKON", "season": "winter", "radius": "R17", "supplier_pct": "7,5", "our_pct": "10 %", "valid_from": "2026-12-01"}
    assert calc_terms.prepare(good) == {"brand_key": "IKON", "season": "winter", "radius": 17, "supplier_pct": 7.5, "our_pct": 10.0,
                                        "valid_from": "2026-12-01"}
    for bad in ({"brand_key": ""}, {"season": "spring"}, {"radius": "abc"}, {"supplier_pct": ""}, {"our_pct": "100"},
                {"valid_from": "01.12.2026"}, {"valid_from": "2026-02-30"}):
        with pytest.raises(ValueError):
            calc_terms.prepare(dict(good, **bad))
    with pytest.raises(ValueError):
        calc_terms.prepare(good, brand_keys=["NOKIAN"])


# ---- the base: versions only added -----------------------------------------------------------------------------------------------------

def test_a_new_version_keeps_the_old_one_and_the_history_shows_the_states(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    row = {"brand_key": "IKON", "season": "winter", "radius": "", "supplier_pct": "7", "our_pct": "10", "valid_from": "2026-11-01"}
    first = calc_terms.add_term(conn, row, "2026-10-30T10:00:00", "o")
    second = calc_terms.add_term(conn, dict(row, supplier_pct="5"), "2026-10-30T11:00:00", "o")            # the same day again
    third = calc_terms.add_term(conn, dict(row, supplier_pct="6", valid_from="2026-12-01"), "2026-11-30T10:00:00", "o")
    saved = calc_terms.list_terms(conn)
    assert sorted(t["id"] for t in saved) == [first, second, third]
    assert {t["id"]: t["supplier_pct"] for t in saved} == {first: 7.0, second: 5.0, third: 6.0}
    states = {t["id"]: t["state"] for t in calc_terms.with_state(saved, "2026-11-30")}
    assert states == {first: "old", second: "current", third: "future"}
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'calc_term_added'").fetchone()[0] == 3


# ---- the pages --------------------------------------------------------------------------------------------------------------------------

def as_user(app, conn, login_name, role, point_id=None):
    users.add_user(conn, login_name, "длинный-пароль-1", "2026-11-01T10:00:00", role=role, point_id=point_id)
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = login_name, store.get_session_epoch(conn, login_name), "tok"
    return client


FORM = {"csrf": "tok", "brand_key": "IKON", "season": "winter", "radius": "", "supplier_pct": "7", "our_pct": "10", "valid_from": "2026-11-01"}


def _allow_brand(monkeypatch):
    from tires_sync.panel import routes_calc_terms
    monkeypatch.setattr(routes_calc_terms, "brand_choices", lambda conn, path: [{"value": "IKON", "label": "IKON"}])


def test_the_owner_and_the_partner_add_and_see_the_tab(tmp_path, monkeypatch):
    _allow_brand(monkeypatch)
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    owner = app.test_client()
    login(owner)
    page = owner.get("/settings/calc-terms")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "Условия расчёта" in text and 'name="valid_from" value="' in text
    assert owner.post("/settings/calc-terms/add", data=FORM).status_code == 302
    partner = as_user(app, conn, "partner1", "partner")
    assert 'href="/settings/calc-terms"' in partner.get("/settings/calc-terms").get_data(as_text=True)
    assert partner.post("/settings/calc-terms/add", data=dict(FORM, supplier_pct="5", valid_from="2026-12-01")).status_code == 302
    assert [t["supplier_pct"] for t in calc_terms.list_terms(conn)] == [5.0, 7.0]
    listing = partner.get("/settings/calc-terms").get_data(as_text=True)
    assert "17,00 %" in listing and "15,00 %" in listing


@pytest.mark.parametrize("role", ["viewer", "chats"])
def test_the_others_get_403(tmp_path, role, monkeypatch):
    _allow_brand(monkeypatch)
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    other = as_user(app, conn, "u" + role, role)
    assert other.get("/settings/calc-terms").status_code == 403
    assert other.post("/settings/calc-terms/add", data=FORM).status_code == 403
    assert calc_terms.list_terms(conn) == []


def test_a_point_gets_403(tmp_path, monkeypatch):
    _allow_brand(monkeypatch)
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    point_id = points.save_point(conn, {"name": "Точка А", "manager_name": "А", "channel": "panel"})
    point = as_user(app, conn, "p1", "point", point_id)
    assert point.get("/settings/calc-terms").status_code == 403
    assert point.post("/settings/calc-terms/add", data=FORM).status_code == 403
    assert calc_terms.list_terms(conn) == []


def _order(conn):
    orders.ensure_pipeline(conn, "2026-11-01T10:00:00")
    card =orders.create_card(conn, {"client_name": "Иван", "client_phone": "+7 900 000-00-01"}, "2026-11-15T12:00:00", "o")
    orders.add_item(conn, card, goods_id="100", name="Ikon Autograph 205/55 R16", brand_key="IKON", season="winter", diameter=16,
                    territory="", qty=4, sale_unit=4800.0, supplier_price=5000.0, terms={}, fee_pct=0.0, promo_pct=0.0,
                    now="2026-11-15T12:00:00", author="o")
    return card


def test_the_card_shows_the_line_to_the_owner_and_the_partner_only(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    card = _order(conn)
    owner = app.test_client()
    login(owner)
    assert "Доходность по условиям" not in owner.get("/orders/%d" % card).get_data(as_text=True)     # no term: no line, not 0
    calc_terms.add_term(conn, {"brand_key": "IKON", "season": "winter", "radius": "", "supplier_pct": "7", "our_pct": "10",
                               "valid_from": "2026-11-01"}, "2026-11-01T10:00:00", "o")
    text = owner.get("/orders/%d" % card).get_data(as_text=True)
    assert "Доходность по условиям: <b>3" in text and "(17%)" in text
    partner = as_user(app, conn, "partner1", "partner")
    assert "Доходность по условиям" in partner.get("/orders/%d" % card).get_data(as_text=True)
    chats = as_user(app, conn, "chats1", "chats")
    assert "Доходность по условиям" not in chats.get("/orders/%d" % card).get_data(as_text=True)


def test_the_card_takes_the_term_of_the_day_the_order_was_made(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    card = _order(conn)                                     # made 2026-11-15, no WebMIM invoice
    calc_terms.add_term(conn, {"brand_key": "IKON", "season": "", "radius": "", "supplier_pct": "5", "our_pct": "10",
                               "valid_from": "2026-12-01"}, "2026-11-20T10:00:00", "o")
    assert calc_terms.for_card(conn, orders.get_card(conn, card)) is None
    calc_terms.add_term(conn, {"brand_key": "IKON", "season": "", "radius": "", "supplier_pct": "7", "our_pct": "10",
                               "valid_from": "2026-11-01"}, "2026-11-20T10:00:00", "o")
    line = calc_terms.for_card(conn, orders.get_card(conn, card))
    assert line["day"] == "2026-11-15" and line["pct"] == 17.0 and line["margin"] == 3400.0
