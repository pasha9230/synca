"""«Настройки → Условия расчёта» (calc_terms, the owner 2026-11-30): the choice of a term by the day and the priority, no term = no value,
the history of versions, who may, the line of the order's card."""
from __future__ import annotations

import pytest

from panel_helpers import login, make_app
from tires_sync import calc_terms, economics, orders, order_points as points, store, terms, users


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
    assert calc_terms.prepare(good) == {"brand_key": "IKON", "season": "winter", "radius": 17, "size_class": "", "supplier_pct": 7.5,
                                        "our_pct": 10.0, "valid_from": "2026-12-01"}
    assert calc_terms.prepare(dict(good, radius="small"))["size_class"] == "small"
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


def test_a_size_class_sits_between_one_radius_and_any():
    rows = [term(1), dict(term(3), size_class="small"), term(4, radius=16)]
    assert calc_terms.pick(rows, "IKON", "winter", 16, "2026-11-15")["id"] == 4
    assert calc_terms.pick(rows[:2], "IKON", "winter", 16, "2026-11-15")["id"] == 3
    assert calc_terms.pick(rows[:2], "IKON", "winter", 18, "2026-11-15")["id"] == 1        # «до R17» is not for R18


# ---- the move of «Условия поставщика» of «Юнит-экономика» (supplier_terms) -------------------------------------------------------------

OLD = [   # (brand, season, size, markdown, discount, bonus, ЕЖ, valid_from) as the owner keeps them, the tricky orders of days among them
    ("GISLAVED", "summer", "small", -8.5, 0, 13, 10, "2026-09-01"),
    ("GISLAVED", "summer", "all", -9, 0, 11, 10, "2026-10-01"),          # a later «все радиусы»: it replaced the older «до R17»
    ("GISLAVED", "summer", "large", -9.2, 2, 9, 10, "2026-11-01"),
    ("GISLAVED", "summer", "all", -9.5, 0, 12, 8, "2026-11-01"),         # the same day as «выше R17»: the exact size kept winning
    ("GISLAVED", "summer", "small", -7, 1, 14, 10, "2026-11-20"),
    ("GISLAVED", "winter", "all", -3, 0, 7, 10, "2026-09-01"),
    ("NEXEN", "winter", "small", 3, 9, 0, 10, "2026-10-15"),
    ("NEXEN", "winter", "large", 2, 8, 1, 10, "2026-12-01"),              # a future one
    ("NEXEN", "all", "all", 1, 5, 5, 0, "2026-09-01"),
]


def _old_pick(rows, brand, season, diameter, day):
    """The choice of «Юнит-экономика» before 2026-11-30 (economics.pick_terms of then): the latest day wins, on one day the exact size."""
    wanted = "small" if diameter <= 17 else "large"
    best, best_key = None, None
    for row in rows:
        if row["brand_key"] != brand or row["season"] != season or row["valid_from"] > day or row["size_class"] not in (wanted, "all"):
            continue
        key = (row["valid_from"], row["size_class"] == wanted)
        if best_key is None or key > best_key:
            best, best_key = row, key
    return best


def _base_with_old_rows(tmp_path):
    conn = store.connect(tmp_path / "t.db")                 # a fresh base is moved already (nothing); the old rows come as on the server
    for brand, season, size, markdown, discount, bonus, monthly, start in OLD:
        conn.execute("INSERT INTO supplier_terms (supplier_id, brand_key, season, size_class, markdown_pct, discount_pct, bonus_pct, monthly_pct,"
                     " valid_from, created, author) VALUES (1,?,?,?,?,?,?,?,?,?,?)",
                     (brand, season, size, markdown, discount, bonus, monthly, start, "2026-10-09T10:00:00", "owner"))
    conn.execute("DELETE FROM app_state WHERE key = ?", (calc_terms.MOVED_KEY,))
    conn.commit()
    cols = "brand_key, season, size_class, markdown_pct, discount_pct, bonus_pct, monthly_pct, valid_from"
    old = [dict(zip(cols.split(", "), r)) for r in conn.execute("SELECT %s FROM supplier_terms" % cols)]
    return conn, old


def test_the_unit_economics_count_the_same_before_and_after_the_move(tmp_path):
    conn, old = _base_with_old_rows(tmp_path)
    assert calc_terms.move_supplier_terms(conn, "2026-11-30T12:00:00")["rows"] == len(OLD)
    new = terms.list_terms(conn)
    days = ("2026-08-31", "2026-09-01", "2026-09-15", "2026-10-01", "2026-10-20", "2026-11-01", "2026-11-19", "2026-11-20", "2026-12-05")
    checked = 0
    for brand in ("GISLAVED", "NEXEN"):
        for season in ("summer", "winter", "all", "unknown"):
            for diameter in (13, 16, 17, 18, 21):
                for day in days:
                    before = _old_pick(old, brand, season, diameter, day)
                    after = economics.pick_terms(new, brand, season, diameter, day)
                    one = economics.unit(5000.0, 4800.0, before, fee_pct=5, promo_pct=2, pieces=4)
                    two = economics.unit(5000.0, 4800.0, after, fee_pct=5, promo_pct=2, pieces=4)
                    assert one == two, (brand, season, diameter, day, before, after)
                    if before is not None:
                        assert after["markdown_pct"] == before["markdown_pct"]
                        checked += 1
    assert checked > 50
    for day in ("2026-10-02", "2026-11-25", "2026-12-05"):                                   # «Применить уценки к ценам» the same too
        assert terms.pricing_from_terms(new, day)[0] == _old_pricing(old, day)


def _old_pricing(old, day):
    out = {}
    for brand, season in sorted({(r["brand_key"], r["season"]) for r in old}):
        small, large = _old_pick(old, brand, season, 15, day), _old_pick(old, brand, season, 18, day)
        if small and large:
            out["%s|%s" % (brand, season)] = {"pct_small": float(small["markdown_pct"]), "pct_large": float(large["markdown_pct"])}
    return out


def test_the_move_is_made_once_keeps_the_old_table_and_reports_was_and_will_be(tmp_path):
    conn, old = _base_with_old_rows(tmp_path)
    result = calc_terms.move_supplier_terms(conn, "2026-11-30T12:00:00")
    assert calc_terms.move_supplier_terms(conn, "2026-11-30T13:00:00") is None                  # once
    assert store.connect(tmp_path / "t.db").execute("SELECT COUNT(*) FROM calc_terms").fetchone()[0] == result["written"]
    assert conn.execute("SELECT COUNT(*) FROM supplier_terms").fetchone()[0] == len(OLD)         # the old table stays as it was
    first = [r for r in result["report"] if r["было"].startswith("GISLAVED · summer · small: уценка -8.5")][0]
    assert first["было"] == "GISLAVED · summer · small: уценка -8.5 %, скидка 0.0 %, бонус 13.0 %, ЕЖ 10.0 %, с 2026-09-01"
    assert first["станет"] == "GISLAVED · Лето · до R17 вкл.: поставщик 13.0 % (скидка 0.0 + бонус 13.0), ЁЖ 10.0 %, уценка -8.5 %, с 2026-09-01"
    rows = calc_terms.list_terms(conn)
    assert all(r["source"].startswith("supplier_terms:") for r in rows)
    nexen = [r for r in rows if r["brand_key"] == "NEXEN" and r["season"] == "winter" and r["size_class"] == "small"][0]
    assert (nexen["supplier_pct"], nexen["our_pct"], nexen["valid_from"]) == (9.0, 10.0, "2026-10-15")
    assert store.list_audit(conn, 1)[0]["action"] == "calc_terms_moved"


def test_an_old_row_without_a_day_takes_the_day_it_was_made_else_the_first_of_october():
    assert calc_terms.moved_row({"brand_key": "A", "season": "winter", "valid_from": "", "created": "2026-10-05T10:00:00"})["valid_from"] == "2026-10-05"
    assert calc_terms.moved_row({"brand_key": "A", "season": "winter", "valid_from": "", "created": ""})["valid_from"] == "2026-10-01"


def test_a_typed_term_never_reaches_the_prices(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    calc_terms.add_term(conn, {"brand_key": "IKON", "season": "winter", "radius": "", "supplier_pct": "7", "our_pct": "10",
                               "valid_from": "2026-11-01"}, "2026-11-01T10:00:00", "o")
    assert terms.pricing_from_terms(terms.list_terms(conn), "2026-11-15") == ({}, [])


def test_the_page_groups_by_brand_now_planned_history_and_finds_a_brand(tmp_path, monkeypatch):
    _allow_brand(monkeypatch)
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    for supplier, start in (("5", "2026-01-01"), ("7", "2026-02-01"), ("8", "2099-01-01")):
        calc_terms.add_term(conn, {"brand_key": "IKON", "season": "", "radius": "", "supplier_pct": supplier, "our_pct": "10",
                                   "valid_from": start}, "2026-01-01T10:00:00", "o")
    calc_terms.add_term(conn, {"brand_key": "NOKIAN", "season": "winter", "radius": "", "supplier_pct": "3", "our_pct": "10",
                               "valid_from": "2026-01-01"}, "2026-01-01T10:00:00", "o")
    owner = app.test_client()
    login(owner)
    html = owner.get("/settings/calc-terms").get_data(as_text=True)
    assert "Точное условие (бренд + сезон / радиус) главнее общего" in html and "Добавить условие" in html
    assert "можно одно на все сезоны или отдельно лето и зима" in html
    ikon = html.split('data-calc-brand="IKON"')[1].split("data-calc-brand=")[0]
    now_part, rest = ikon.split("Запланировано")
    assert "17,00 %" in now_part and "Все сезоны" in now_part
    planned, history = rest.split("data-calc-history")
    assert "18,00 %" in planned and "15,00 %" in history
    found = owner.get("/settings/calc-terms?q=nok").get_data(as_text=True)
    assert 'data-calc-brand="NOKIAN"' in found and 'data-calc-brand="IKON"' not in found
    assert 'href="/settings/calc-terms"' in owner.get("/finance").get_data(as_text=True)
