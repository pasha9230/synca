"""«Частичная выдача» (order_partial, №78, the owner 2026-12-03): the order keeps the pieces given and goes to «Выполнено» (its sale on them),
the rest is a new order on «На ОТХ» tied to it; the fee of the point is paid once a tyre."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app, post
from test_mypoint import manager

from tires_sync import order_chain, order_intercity, order_oth, order_partial, order_report, order_sheet, orders, point_arrival, sales, store
from tires_sync import order_points as points

DAY = "2026-12-10T10:00:00"
NOW = "2026-12-10T15:00:00"
START, END = "2026-12-01", "2026-12-31"


def stage(conn, code):
    return next(s["id"] for s in orders.list_stages(conn) if s["code"] == code)


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    return conn


def card(conn, pid, qty=4, name="Иван", phone="+7 900 000 00 01", second=0):
    cid = orders.create_card(conn, dict(client_name=name, client_phone=phone, point_id=pid, delivery_date="2026-12-10"), DAY, "o", many_open=True)
    orders.add_item(conn, cid, goods_id="1", name="Nokian 205/55 R16", brand_key="nokian", season="winter", diameter=16, territory="1",
                    qty=qty, sale_unit=5000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, now=DAY, author="o")
    if second:
        orders.add_item(conn, cid, goods_id="2", name="Ikon 195/65 R15", brand_key="ikon", season="winter", diameter=15, territory="1",
                        qty=second, sale_unit=4000, supplier_price=3000, terms=None, fee_pct=0, promo_pct=0, now=DAY, author="o")
    conn.execute("UPDATE order_card SET webmim_number = '5300001', transfer_number = '26R-0000001' WHERE id = ?", (cid,))
    conn.commit()
    for code in ("placed", "moving", "at_point"):
        assert orders.move_card(conn, cid, stage(conn, code), DAY, "o", oth_split=False), code
    return cid


def live(conn, cid):
    return [r for r in sales.list_sales(conn, "2026-01-01", "2026-12-31") if r["source"] == "order" and r["note"] == "Заказ №%d" % cid]


def setup(tmp_path, **kw):
    conn = db(tmp_path)
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    cid = card(conn, pid, **kw)
    return conn, pid, cid


def item(conn, cid):
    return orders.get_card(conn, cid)["items"][0]["id"]


def test_two_of_four_the_order_is_done_with_two_the_rest_on_oth_with_two(tmp_path):
    conn, pid, a = setup(tmp_path)
    n = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "менеджер")
    ca, cn = orders.get_card(conn, a), orders.get_card(conn, n)
    assert ca["stage"]["code"] == "done" and [i["qty"] for i in ca["items"]] == [2]
    assert [(r["pieces"], r["sale_total"]) for r in live(conn, a)] == [(2, 10000.0)]          # the sale of the pieces given only
    assert cn["stage"]["code"] == "oth" and [(i["qty"], i["supplier_price"], i["sale_unit"]) for i in cn["items"]] == [(2, 4000.0, 5000.0)]
    assert live(conn, n) == [] and cn["point_id"] == pid
    assert (cn["webmim_number"], cn["transfer_number"], cn["webmim_id"]) == ("5300001", "26R-0000001", "")    # the numbers stay, not the id
    assert (cn["client_name"], cn["client_phone"]) == ("", "") and cn["avito_chat"] == ""         # none by default (the owner 04.12)
    assert orders.open_order_conflict(conn, "+7 900 000 00 01", pid) is None                     # the client's next order is not held
    assert order_chain.chat_order(conn, n) != a                                                  # the rest never writes to the order's chat
    assert order_partial.TAG in ca["tags"] and order_partial.TAG in cn["tags"]
    assert [o["id"] for o in order_chain.others(conn, a)] == [n] and [o["id"] for o in order_chain.others(conn, n)] == [a]
    assert any("Частичная выдача: клиент забрал 2 шт из 4" in e["text"] and "№%d" % n in e["text"] for e in orders.list_events(conn, a))
    assert any("Остаток заказа №5300001" in e["text"] for e in orders.list_events(conn, n))
    assert any(e["text"] == orders.OTH_ENTERED for e in orders.list_events(conn, n))
    assert order_sheet.oth_sold_note(conn, a) == "Купили часть заказа: выдано 2 шт из 4, остаток 2 шт на ОТХ (заказ №%d)" % n
    assert order_sheet.oth_sold_note(conn, n) == "Остаток заказа №5300001: 2 шт на ОТХ"
    assert order_sheet.listed(conn, n)


def test_the_fee_is_paid_once_a_tyre_the_rest_waits_then_its_return_pays(tmp_path):
    conn, pid, a = setup(tmp_path)
    n = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "менеджер")
    rep = order_report.build(conn, START, END)
    assert rep["fees"]["issue"] == 2 * 75                                                  # the sale: 2 tyres
    assert [(w["order"], w["pieces"]) for w in order_report.waiting(conn, "2026-12-10", pid)] == [(n, 2)]     # «к начислению»: the rest
    assert orders.move_card(conn, n, stage(conn, "return_agree"), "2026-12-14T10:00:00", "o")
    conn.execute("INSERT INTO oth_return_plan (order_id, agreed_at, agreed_by, return_date) VALUES (?,?,?,?)", (n, NOW, "o", "2026-12-15"))
    conn.commit()
    assert orders.move_card(conn, n, stage(conn, "return_given"), "2026-12-15T10:00:00", "o")
    assert [(u["order"], u["pieces"]) for u in point_arrival.unsold(conn, START, END)] == [(n, 2)]
    assert order_report.build(conn, START, END)["fees"]["issue"] == 4 * 75                  # 4 tyres, each once
    assert order_report.waiting(conn, "2026-12-15", pid) == []


def test_the_rest_sold_from_oth_pays_by_its_sale_its_arrival_nothing(tmp_path):
    conn, pid, a = setup(tmp_path)
    n = order_partial.issue(conn, a, {item(conn, a): "1"}, NOW, "менеджер")
    outcome, answer, done = order_oth.sell(conn, orders.get_card(conn, n), "менеджер Альфа", "2026-12-12T15:00:00")
    assert done, answer
    assert [r["pieces"] for r in live(conn, n)] == [3]
    assert point_arrival.unsold(conn, START, END) == [] and order_report.waiting(conn, "2026-12-12", pid) == []
    rep = order_report.build(conn, START, END)
    assert rep["fees"]["issue"] == 4 * 75


def test_the_sale_reversed_counts_the_given_part_only_no_double(tmp_path):
    conn, pid, a = setup(tmp_path)
    n = order_partial.issue(conn, a, {item(conn, a): "3"}, NOW, "менеджер")
    assert orders.move_card(conn, a, stage(conn, "at_point"), "2026-12-11T10:00:00", "o")    # back from «Выполнено»: the sale reversed
    assert live(conn, a) == []
    assert sorted((w["order"], w["pieces"]) for w in order_report.waiting(conn, "2026-12-11", pid)) == sorted([(a, 3), (n, 1)])


def test_two_positions_one_left_whole_and_the_client_typed_for_the_rest(tmp_path):
    conn, pid, a = setup(tmp_path, second=2)
    first, second = [i["id"] for i in orders.get_card(conn, a)["items"]]
    n = order_partial.issue(conn, a, {first: 4, second: 0}, NOW, "o", client_name="Пётр", client_phone="+7 900 000 00 09")
    ca, cn = orders.get_card(conn, a), orders.get_card(conn, n)
    assert [(i["name"], i["qty"]) for i in ca["items"]] == [("Nokian 205/55 R16", 4), ("Ikon 195/65 R15", 0)]
    assert [(i["name"], i["qty"]) for i in cn["items"]] == [("Ikon 195/65 R15", 2)]
    assert (cn["client_name"], cn["client_phone"]) == ("Пётр", "+7 900 000 00 09")
    assert [r["pieces"] for r in live(conn, a)] == [4]


def test_the_sheet_rows_follow_the_pieces_given_no_double_count(tmp_path):
    conn, pid, a = setup(tmp_path, second=2)
    first, second = [i["id"] for i in orders.get_card(conn, a)["items"]]
    n = order_partial.issue(conn, a, {first: 1, second: 0}, NOW, "o")
    keys = order_sheet.followed(conn, a)
    assert order_sheet.key(a, first) in keys and order_sheet.key(a, second) in keys     # a row already written takes the new count
    rows_a = order_sheet.rows_of(conn, a, "2026-12-10")
    rows_n = order_sheet.rows_of(conn, n, "2026-12-10")
    assert sorted(r["Кол-во"] for r in rows_a.values()) == [0, 1] and sorted(r["Кол-во"] for r in rows_n.values()) == [2, 3]


def test_a_prepayment_is_split_now_special_terms_still_by_hand(tmp_path):
    """The owner 2026-12-14: an order with a prepayment is given in part (its part over the tyres given goes to the rest,
    test_prepay_answers); special terms — still the office by hand."""
    conn, pid, a = setup(tmp_path)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 5000 WHERE id = ?", (a,))
    conn.commit()
    assert order_partial.why_not(conn, orders.get_card(conn, a)) is None
    conn.execute("UPDATE order_card SET special_terms = 'долгий резерв' WHERE id = ?", (a,))
    conn.commit()
    assert "особые условия" in order_partial.why_not(conn, orders.get_card(conn, a))


@pytest.mark.parametrize("given, why", [({}, order_partial.ALL_GIVEN), ({"x": 0}, order_partial.NONE_GIVEN), ({"x": 5}, "не больше 4"),
                                        ({"x": "-1"}, "целое число")])
def test_refused_and_nothing_changed(tmp_path, given, why):
    conn, pid, a = setup(tmp_path)
    given = {item(conn, a) if k == "x" else k: v for k, v in given.items()}
    with pytest.raises(order_partial.PartialError, match=re.escape(why)):
        order_partial.issue(conn, a, given, NOW, "o")
    assert orders.get_card(conn, a)["stage"]["code"] == "at_point" and [i["qty"] for i in orders.get_card(conn, a)["items"]] == [4]
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1


def test_not_for_one_tyre_another_city_nor_a_closed_order(tmp_path):
    conn = db(tmp_path)
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    one = card(conn, pid, qty=1, phone="+7 900 000 00 02")
    assert "одна шина" in order_partial.why_not(conn, orders.get_card(conn, one))
    far = card(conn, pid, phone="+7 900 000 00 03")
    order_intercity.save(conn, far, {"enabled": "1", "city": "Город", "carrier": "ПЭК", "track": ""}, DAY, "o")
    assert "другой город" in order_partial.why_not(conn, orders.get_card(conn, far))
    done = card(conn, pid, phone="+7 900 000 00 04")
    assert orders.move_card(conn, done, stage(conn, "done"), DAY, "o")
    assert order_partial.why_not(conn, orders.get_card(conn, done))


def test_the_rest_lives_by_the_rules_of_oth_the_seventh_day(tmp_path):
    conn, pid, a = setup(tmp_path)
    order_oth.ask_seventh_day(conn, "2026-12-09T10:00:00")                     # the rule is on (its first tick)
    n = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "o")
    order_oth.ask_seventh_day(conn, "2026-12-16T13:00:00")
    assert orders.get_card(conn, n)["stage"]["code"] == "return_agree"
    assert orders.get_card(conn, a)["stage"]["code"] == "done"


@pytest.mark.parametrize("new_view", [False, True])
def test_the_point_gives_in_part_on_its_workplace(tmp_path, new_view):
    from datetime import datetime
    from tires_sync.panel import routes_design
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    a = card(conn, pid)
    if new_view:                                                                      # the point's screens of the new design (point2/)
        store.set_state(conn, routes_design.UI_KEY % "point", "all")
        conn.commit()
    mine = manager(app, conn, pid)
    page = mine.get("/my-point?tab=here").get_data(as_text=True)
    assert 'href="/my-point/%d/partial"' % a in page and "Частично" in page
    window = mine.get("/my-point/%d/partial" % a).get_data(as_text=True)
    tok = re.search(r'name="token" value="([0-9a-f]+)"', window).group(1)
    line = orders.get_card(conn, a)["items"][0]["id"]
    got = post(mine, "/my-point/%d/partial" % a, "tok", token=tok, name="", phone="", **{"qty_%d" % line: "2"})
    assert got.status_code == 302
    ca = orders.get_card(conn, a)
    assert ca["stage"]["code"] == "done" and [i["qty"] for i in ca["items"]] == [2]
    rest = order_partial.of(conn, a)["other"]
    assert orders.get_card(conn, rest)["stage"]["code"] == "oth" and orders.get_card(conn, rest)["client_name"] == ""
    again = post(mine, "/my-point/%d/partial" % a, "tok", token=tok, **{"qty_%d" % line: "1"})     # the same press twice: nothing more
    assert again.status_code == 302 and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 2
    office = app.test_client()
    tok_o = login(office)
    hist = office.get("/history/points").get_data(as_text=True)
    assert "выдал часть заказа" in hist


def test_the_office_gives_in_part_from_the_card(tmp_path):
    from datetime import datetime
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    office = app.test_client()
    tok = login(office)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    a = card(conn, pid)
    assert 'href="/orders/%d/partial-issue"' % a in office.get("/orders/%d" % a).get_data(as_text=True)
    assert "Клиент забрал, шт" in office.get("/orders/%d/partial-issue" % a).get_data(as_text=True)
    line = orders.get_card(conn, a)["items"][0]["id"]
    bad = post(office, "/orders/%d/partial-issue" % a, tok, **{"qty_%d" % line: "4"})
    assert bad.status_code == 400 and "все шины" in bad.get_data(as_text=True)
    got = post(office, "/orders/%d/partial-issue" % a, tok, **{"qty_%d" % line: "3"})
    assert got.status_code == 302
    assert orders.get_card(conn, a)["stage"]["code"] == "done"
    rest = orders.get_card(conn, order_partial.of(conn, a)["other"])
    assert rest["client_name"] == ""                                              # the fields not sent: no client
    assert 'href="/orders/%d/partial-issue"' % a not in office.get("/orders/%d" % a).get_data(as_text=True)    # closed: no button


def test_the_rest_with_no_client_is_sold_by_the_point_and_by_the_office_the_money_and_the_sheet_work(tmp_path):
    conn, pid, a = setup(tmp_path)
    n = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "o")
    outcome, answer, done = order_oth.sell(conn, orders.get_card(conn, n), "менеджер Альфа", "2026-12-12T15:00:00")   # «Продать» of the point
    assert done, answer
    sold = orders.get_card(conn, n)
    assert sold["stage"]["code"] == "done" and (sold["client_name"], sold["client_phone"]) == ("", "")
    assert [r["pieces"] for r in live(conn, n)] == [2]
    assert order_report.build(conn, START, END)["fees"]["issue"] == 4 * 75
    rows = order_sheet.rows_of(conn, n, "2026-12-10")
    assert [(r["Имя"], r["Телефон"], r["Кол-во"]) for r in rows.values()] == [("", "", 2)]
    b = card(conn, pid, phone="+7 900 000 00 05")
    m = order_partial.issue(conn, b, {item(conn, b): "3"}, NOW, "o")
    assert orders.move_card(conn, m, stage(conn, "done"), "2026-12-12T16:00:00", "owner")         # the office's «Выполнено» from «На ОТХ»
    assert [r["pieces"] for r in live(conn, m)] == [1]


def test_an_ordinary_order_still_needs_its_client_for_done(tmp_path):
    conn, pid, a = setup(tmp_path)
    conn.execute("UPDATE order_card SET client_name = '', client_phone = '' WHERE id = ?", (a,))
    conn.commit()
    with pytest.raises(orders.OrderError, match="телефон клиента, имя клиента"):
        orders.move_card(conn, a, stage(conn, "done"), NOW, "o")
