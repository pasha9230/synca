"""«Повтор импорта» (import_link, the owner 2026-12-24): an order of the checked import (by the day of its invoice) given after it is not
counted a second time — the profit, the tyres, the split, the Dashboard, the points' fee; «Касса» keeps its money. «Невыкуп» paid at the
point in the import: a later sale from «На ОТХ» counts, the point is not paid again. Two orders that fit: «Требует решения», the owner
chooses, the choice can be undone. The import itself never changes."""
from __future__ import annotations

import pytest

from panel_helpers import make_app
from tires_sync import finance_dds, finance_split, import_link, order_report, orders, point_payouts, sales, store, users
from tires_sync import order_points as points
from test_calc_terms import as_user

MADE = "2026-11-26T10:00:00"
GIVEN = "2026-11-28T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def stage(conn, code):
    return next(s["id"] for s in orders.list_stages(conn) if s["code"] == code)


def make_order(conn, pid, qty=4, sale=5000.0, phone="+7 900 000 00 01", size="205/55 R16"):
    cid = orders.create_card(conn, dict(client_name="Иван", client_phone=phone, point_id=pid, delivery_date="2026-11-27"), MADE, "o",
                             many_open=True)
    orders.add_item(conn, cid, goods_id="1", name="Nokian %s" % size, brand_key="nokian", season="winter", diameter=16, territory="1",
                    qty=qty, sale_unit=sale, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, now=MADE, author="o")
    for code in ("placed", "moving", "at_point"):
        assert orders.move_card(conn, cid, stage(conn, code), "2026-11-27T10:00:00", "o", oth_split=False), code
    return cid


def give(conn, cid, when=GIVEN):
    assert orders.move_card(conn, cid, stage(conn, "done"), when, "o")


def add_import(conn, rows):
    cur = conn.execute("INSERT INTO finance_import (title, start_day, end_day, verified, created_at) VALUES "
                       "('Проверенный период', '2026-10-23', '2026-11-26', 'owner', ?)", (MADE,))
    for i, r in enumerate(rows, start=1):
        conn.execute("INSERT INTO finance_verified_row (batch_id, line, day, account, brand, size, qty, sum_mim, sum_sale, profit, point, result,"
                     " sold_qty, pay_qty) VALUES (?, ?, ?, 'A', 'Nokian', ?, ?, ?, ?, ?, 'Альфа', ?, ?, ?)",
                     (cur.lastrowid, i, r.get("day", "2026-11-26"), r.get("size", "205/55R16"), r.get("qty", 4), r.get("mim", 16000.0),
                      r.get("sale", 20000.0), r.get("profit", 4000.0), r.get("result", "Продано"), r.get("sold", 4), r.get("pay", 4)))
    conn.commit()


@pytest.fixture
def base(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-01T10:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    return app, conn, pid


def panel_sold(conn):
    got = finance_split.compute(conn, "2026-11-27", "2026-12-31")
    return sum(a["sold"] for a in got["accounts"]), round(sum(a["profit"] for a in got["accounts"]), 2)


def test_an_order_sold_in_the_import_is_not_counted_again_but_its_money_stays(base):
    _app, conn, pid = base
    a = make_order(conn, pid)
    give(conn, a)
    other = make_order(conn, pid, phone="+7 900 000 00 02", size="195/65 R15")    # not in the import: counted as always
    give(conn, other)
    before_sold, before_profit = panel_sold(conn)
    before_fee = order_report.build(conn, "2026-11-27", "2026-12-31")["fees"]["issue"]
    add_import(conn, [{}])
    assert import_link.repeats(conn)["sales"] == {a: {"2055516": "2026-11-26"}}
    sold, profit = panel_sold(conn)
    assert (before_sold, sold) == (8, 4) and profit == round(before_profit - 4000.0, 2)          # было → станет: 8 → 4 шины
    assert order_report.build(conn, "2026-11-27", "2026-12-31")["fees"]["issue"] == before_fee - 4 * 75
    assert a in finance_dds._orders(conn, dict(finance_dds.settings(conn), auto_from="2026-11-27"))   # «Касса»: the money came, kept
    assert [r["pieces"] for r in sales.list_sales(conn) if r["note"] == "Заказ №%d" % a] == [4]      # the sale itself is not changed
    rows = conn.execute("SELECT COUNT(*), SUM(profit) FROM finance_verified_row").fetchone()
    assert rows == (1, 4000.0)                                                                       # the import: not a rouble


def test_not_bought_and_paid_in_the_import_its_later_sale_counts_the_point_is_not_paid_twice(base):
    _app, conn, pid = base
    a = make_order(conn, pid)
    give(conn, a)
    add_import(conn, [{"result": "Невыкуп", "sold": 0, "pay": 4}])
    got = import_link.repeats(conn)
    assert got["sales"] == {} and got["fees"] == {a: "2026-11-26"}
    assert panel_sold(conn)[0] == 4                                                                  # the sale counts
    assert order_report.build(conn, "2026-11-27", "2026-12-31")["fees"]["issue"] == 0               # no second issue fee


def test_two_orders_fit_the_owner_chooses_and_can_undo(base):
    app, conn, pid = base
    a = make_order(conn, pid)
    b = make_order(conn, pid, phone="+7 900 000 00 02")
    give(conn, a)
    give(conn, b)
    add_import(conn, [{}])
    got = import_link.links(conn)
    assert got["tied"] == {} and [sorted(c["id"] for c in o["candidates"]) for o in got["open"]] == [sorted([a, b])]
    assert panel_sold(conn)[0] == 8                                                                  # never guessed
    owner = as_user(app, conn, "owner1", "owner")
    row = got["open"][0]["row"]["id"]
    assert "Требует решения: 1" in owner.get("/finance/split/repeats").get_data(as_text=True)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.post("/finance/split/repeats/%d" % row, data={"csrf": "tok", "order": str(b)}).status_code == 403
    assert owner.post("/finance/split/repeats/%d" % row, data={"csrf": "tok", "order": str(b)}).status_code == 302
    assert import_link.links(conn)["tied"] == {row: b} and panel_sold(conn)[0] == 4
    assert "finance_import_link" in str(conn.execute("SELECT action FROM audit").fetchall())
    assert owner.post("/finance/split/repeats/%d/undo" % row, data={"csrf": "tok"}).status_code == 302
    assert import_link.links(conn)["tied"] == {} and panel_sold(conn)[0] == 8


def test_another_size_or_day_does_not_tie_another_count_waits_for_the_owner(base):
    _app, conn, pid = base
    a = make_order(conn, pid)
    give(conn, a)
    add_import(conn, [{"size": "195/65R15"}, {"day": "2026-11-25"}])
    assert import_link.links(conn)["tied"] == {} and import_link.links(conn)["open"] == []
    add_import(conn, [{"qty": 3, "sale": 15000.0, "mim": 12000.0}])                        # «почти»: the pieces differ — never guessed
    got = import_link.links(conn)
    assert got["tied"] == {} and [(o["near"], [c["id"] for c in o["candidates"]]) for o in got["open"]] == [(True, [a])]


def test_two_rows_of_one_size_sold_and_not_bought_tie_the_order_its_sale_is_not_left_out(base):
    _app, conn, pid = base
    a = make_order(conn, pid)
    give(conn, a)
    add_import(conn, [{"qty": 2, "sale": 10000.0, "mim": 8000.0, "sold": 2, "pay": 2},
                      {"qty": 2, "sale": 10000.0, "mim": 8000.0, "result": "Невыкуп", "sold": 0, "pay": 2}])
    got = import_link.repeats(conn)
    assert len(import_link.links(conn)["tied"]) == 2 and got["sales"] == {} and a in got["fees"]
    assert panel_sold(conn)[0] == 4                                     # a mix: the sale stays (the owner decides), the point not paid twice


def test_an_order_of_two_sizes_ties_both_rows_and_leaves_out_only_the_size_sold(base):
    _app, conn, pid = base
    a = make_order(conn, pid)
    orders.move_card(conn, a, stage(conn, "at_point"), "2026-11-27T10:00:00", "o")
    orders.add_item(conn, a, goods_id="2", name="Ikon 195/65 R15", brand_key="ikon", season="winter", diameter=15, territory="1",
                    qty=2, sale_unit=4000, supplier_price=3000, terms=None, fee_pct=0, promo_pct=0, now=MADE, author="o")
    give(conn, a)
    add_import(conn, [{}, {"size": "195/65R15", "qty": 2, "sale": 8000.0, "mim": 6000.0, "result": "Невыкуп", "sold": 0, "pay": 2}])
    assert len(import_link.links(conn)["tied"]) == 2 and import_link.links(conn)["open"] == []
    assert import_link.repeats(conn)["sales"] == {a: {"2055516": "2026-11-26"}}
    assert panel_sold(conn)[0] == 2                                     # the R15 pair sold after the import counts, the R16 four do not


def test_the_sizes_as_the_import_and_webmim_write_them_tyres_and_discs(base):
    """The checked file writes «185/65/15» and a disc «R16»; WebMIM names «Ikon Tyres 185/65/15 T 92 …», a disc «… 6,5\\R16 5*139,7 …»."""
    _app, conn, pid = base
    a = make_order(conn, pid, qty=6, sale=6000.0, size="215/65/16")
    conn.execute("UPDATE order_item SET name = 'VIATTI 215/65/16 T 98 Bosco Nordico' WHERE order_id = ?", (a,))
    orders.move_card(conn, a, stage(conn, "at_point"), "2026-11-27T10:00:00", "o")
    orders.add_item(conn, a, goods_id="d1", name="Magnetto Нива 4x4 16024 S AM 6,5\\R16 5*139,7 ET40 d98,1 silver", brand_key="magnetto",
                    season="", diameter=16, territory="1", qty=4, sale_unit=2500, supplier_price=2539.35, terms=None, fee_pct=0, promo_pct=0,
                    now=MADE, author="o")
    give(conn, a)
    add_import(conn, [{"size": "215/65/16", "qty": 6, "sale": 36000.0, "mim": 34809.12},
                      {"size": "R16", "qty": 4, "sale": 10000.0, "mim": 10157.4}])
    assert len(import_link.links(conn)["tied"]) == 2
    assert import_link.repeats(conn)["sales"] == {a: {"2156516": "2026-11-26", "R16": "2026-11-26"}}
    assert panel_sold(conn)[0] == 0


def test_two_orders_of_one_size_one_row_each_tie_row_by_row(base):
    _app, conn, pid = base
    a = make_order(conn, pid, sale=6450.0)
    b = make_order(conn, pid, sale=5700.0, phone="+7 900 000 00 02")
    give(conn, a)
    give(conn, b)
    add_import(conn, [{"sale": 25800.0, "mim": 1.0}, {"sale": 22800.0, "mim": 1.0}])
    got = import_link.links(conn)
    assert sorted(got["tied"].values()) == sorted([a, b]) and got["open"] == []
    assert panel_sold(conn)[0] == 0


def test_a_fee_paid_in_the_import_and_again_in_the_panel_is_written_off_not_held_back(base):
    """The owner 2026-12-24 «списать»: the issue of an order paid in the checked import and once more by «Рассчитан» in the panel shows
    neither «к выплате» nor «к удержанию» after the tie."""
    _app, conn, pid = base
    a = make_order(conn, pid)
    give(conn, a)
    assert point_payouts.settle(conn, [(pid, "order:%d" % a)], "2026-11-27", "2026-12-31", "2026-11-29T10:00:00", "owner",
                                today="2026-11-29")["count"] == 1
    add_import(conn, [{}])
    mine = [e for e in point_payouts.items(conn, "2026-11-27", "2026-12-31") if e["order"] == a]
    assert mine == []
    assert point_payouts.balance(conn, pid, "2026-12-31")["over"] == 0


def test_the_dashboard_opens_with_an_order_of_the_import_and_leaves_it_out_of_the_terms(base):
    """/dashboard fell 500 on the server (2026-12-25): repeats()["sales"] is {order: {size: day}}, the terms of orders compared a day with
    the dict. The order of the import is left out of «Условия расчёта» by its size; the other order counts."""
    from tires_sync import finance_dash
    app, conn, pid = base
    a = make_order(conn, pid)
    give(conn, a)
    other = make_order(conn, pid, phone="+7 900 000 00 02", size="195/65 R15")
    give(conn, other)
    before = {oid for oid, _got in finance_dash._terms_of_orders(conn, "2026-11-27", "2026-12-31")}
    add_import(conn, [{}])
    after = {oid for oid, _got in finance_dash._terms_of_orders(conn, "2026-11-27", "2026-12-31")}
    assert a not in after and after == before - {a}
    finance_dash.terms_by_account(conn, "2026-11-27", "2026-12-31")
    owner = as_user(app, conn, "boss", "owner")
    assert owner.get("/dashboard").status_code == 200
    assert owner.get("/dashboard?from=2026-11-27&to=2026-12-31").status_code == 200
