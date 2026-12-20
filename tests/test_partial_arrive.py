"""«Получил частично» (order_arrive, the owner 2026-12-20): a part of the tyres came, the rest stays on the way; one function for the point and
the driver; the fee of the point once a tyre; the client is told when the rest comes. Names, numbers and sums are made up."""
from __future__ import annotations

import json
import re
from datetime import datetime

import pytest

from panel_helpers import login, make_app, post
from test_delivery import NOW as DNOW, TODAY, as_user, assign, card as plain, first_row, setup as dsetup, token as dtoken
from test_mypoint import manager
from test_order_partial import DAY, END, NOW, START, db, stage
from tires_sync import b2b_money, b2b_program, bot_notify, calc_terms, delivery, order_arrive, order_arrived, order_call, order_chain, order_manager as mgr, order_partial, \
    order_points as points, order_report, order_sheet, orders, point_arrival, sales, site_api, site_orders, \
    stock_places, store, trash, users, webmim_cabinet, webmim_invoice, webmim_match


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def order(conn, pid, qty=4, second=0, code="moving"):
    cid = orders.create_card(conn, dict(client_name="Иван", client_phone="+7 900 000 00 01", point_id=pid, delivery_date="2026-12-10"), DAY, "o", many_open=True)
    for gid, n, price in (("1", qty, 5000), ("2", second, 4000)):
        if n:
            orders.add_item(conn, cid, goods_id=gid, name="Шина %s" % gid, brand_key="nokian", season="winter", diameter=16, territory="1", qty=n,
                            sale_unit=price, supplier_price=price - 1000, terms=None, fee_pct=0, promo_pct=0, now=DAY, author="o")
    conn.execute("UPDATE order_card SET webmim_number = '5300001', transfer_number = '26R-0000001' WHERE id = ?", (cid,))
    conn.commit()
    for step in ("placed", "moving")[:1 if code == "placed" else 2]:
        orders.move_card(conn, cid, stage(conn, step), DAY, "o")
    return cid


def base(tmp_path, **kw):
    conn = db(tmp_path)
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    return conn, pid, order(conn, pid, **kw)


def ids(conn, cid):
    return [i["id"] for i in orders.get_card(conn, cid)["items"]]


def code(conn, cid):
    return orders.get_card(conn, cid)["stage"]["code"]


def come(conn, cid, now=NOW):
    return mgr.apply(conn, orders.get_card(conn, cid), stage(conn, "at_point"), "точка", now, None)


def issue(conn, cid, now):
    assert orders.move_card(conn, cid, stage(conn, "done"), now, "точка")


def test_two_of_four_are_at_the_point_two_stay_on_the_way_then_come_the_same_way(tmp_path):
    conn, pid, a = base(tmp_path)
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    ca, cn = orders.get_card(conn, a), orders.get_card(conn, n)
    assert ca["stage"]["code"] == "at_point" and [i["qty"] for i in ca["items"]] == [2]
    assert cn["stage"]["code"] == "moving" and [(i["qty"], i["supplier_price"], i["sale_unit"]) for i in cn["items"]] == [(2, 4000.0, 5000.0)]
    assert (cn["point_id"], cn["webmim_number"], cn["webmim_id"], cn["client_phone"]) == (pid, "5300001", "", ca["client_phone"])
    assert [(r["order_id"], r["kind"], r["qty"]) for r in sorted(stock_places.rows(conn, kinds=("at_point", "transit")), key=lambda r: r["order_id"])] == [
        (a, "at_point", 2), (n, "transit", 2)]
    assert [x["text"] for x in order_arrive.lines(conn, a)] == ["Приехало 2 шт из 4, остаток 2 шт — заказ №%d («Едет на точку»)" % n]
    assert "Приехало частями: 2 шт из 4" in order_sheet.oth_sold_note(conn, a) and "Остаток заказа №5300001" in order_sheet.oth_sold_note(conn, n)
    # the client: nothing now, no call, no alarm, no reservation running; the rest writes to the same chat
    assert ca["reserve_until"] == "" and order_arrive.waiting(conn, a) and order_arrive.quiet(conn, a)
    assert mgr.tell_client_arrived(conn, a, None, NOW, "точка") == (False, order_arrive.WAITING_NOTE)
    assert order_call.arrived(conn, a, NOW) is None and order_arrived.untold(conn, "2026-12-11T15:00:00") == []
    assert site_api.buyer_status(conn, a) == "processing"
    # the rest comes by the ordinary «Приехал»
    assert mgr.apply(conn, cn, stage(conn, "at_point"), "точка", "2026-12-12T12:00:00", None)[0].startswith("заказ перенесён")
    assert orders.get_card(conn, a)["reserve_until"] == orders.get_card(conn, n)["reserve_until"] == "2026-12-15"     # both from the day the rest came
    assert not order_arrive.waiting(conn, a) and site_api.buyer_status(conn, a) != "processing"
    assert [x["card"]["id"] for x in order_arrived.untold(conn, "2026-12-13T15:00:00")] in ([], [n])                 # one message: the rest's


def test_the_fee_is_paid_once_a_tyre_and_the_sum_is_the_same_as_of_one_order(tmp_path):
    conn, pid, a = base(tmp_path)
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "3"}, NOW, "точка")
    assert dict(conn.execute("SELECT order_id, pieces FROM order_arrival")) == {a: 3}
    come(conn, n, "2026-12-12T12:00:00")
    assert dict(conn.execute("SELECT order_id, pieces FROM order_arrival")) == {a: 3, n: 1}
    for cid in (a, n):
        issue(conn, cid, "2026-12-13T12:00:00")
    rep = order_report.build(conn, START, END)
    assert rep["fees"]["issue"] == 4 * 75 and rep["total"]["pieces"] == 4 and rep["total"]["sale"] == 20000.0
    assert point_arrival.unsold(conn, START, END) == []


def test_the_rest_itself_may_come_in_part_and_then_be_issued_in_part(tmp_path):
    conn, pid, a = base(tmp_path, second=4)
    one, two = ids(conn, a)
    n = order_arrive.arrive(conn, a, {one: "4", two: "0"}, NOW, "точка")                       # a whole position late
    assert [i["qty"] for i in orders.get_card(conn, a)["items"] if i["qty"]] == [4] and [i["qty"] for i in orders.get_card(conn, n)["items"]] == [4]
    m = order_arrive.arrive(conn, n, {ids(conn, n)[0]: "1"}, "2026-12-11T10:00:00", "точка")
    assert (code(conn, a), code(conn, n), code(conn, m)) == ("at_point", "at_point", "moving")
    assert order_arrive.roots(conn) == {n: a, m: a} and order_arrive.waiting(conn, a) and order_arrive.waiting(conn, n)
    come(conn, m, "2026-12-12T10:00:00")
    assert {orders.get_card(conn, x)["reserve_until"] for x in (a, n, m)} == {"2026-12-15"}
    rest = order_partial.issue(conn, m, {ids(conn, m)[0]: "2"}, "2026-12-13T10:00:00", "точка")
    assert code(conn, m) == "done" and code(conn, rest) == "oth" and order_partial.origins(conn)[rest] == a


@pytest.mark.parametrize("came, why", [("0", "Не приехало ни одной"), ("4", "Приехали все"), ("5", "не больше 4"), ("x", "целое число")])
def test_refused_and_nothing_changed(tmp_path, came, why):
    conn, pid, a = base(tmp_path)
    with pytest.raises(orders.OrderError, match=why):
        order_arrive.arrive(conn, a, {ids(conn, a)[0]: came}, NOW, "точка")
    assert code(conn, a) == "moving" and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1


def test_not_twice_and_not_from_another_stage(tmp_path):
    conn, pid, a = base(tmp_path)
    item = ids(conn, a)[0]
    order_arrive.arrive(conn, a, {item: "2"}, NOW, "точка")
    with pytest.raises(orders.OrderError, match="едет на точку"):
        order_arrive.arrive(conn, a, {item: "1"}, NOW, "точка")
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 2


def test_the_rest_cancelled_the_first_part_lives_on(tmp_path):
    conn, pid, a = base(tmp_path)
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    assert orders.move_card(conn, n, stage(conn, "cancel"), "2026-12-11T10:00:00", "o", {"cancel_reason": "нет у поставщика"})
    assert not order_arrive.quiet(conn, a) and orders.get_card(conn, a)["reserve_until"] == "2026-12-14"
    assert [x["card"]["id"] for x in order_arrived.untold(conn, "2026-12-11T15:00:00")] == ([a] if order_arrived.untold(conn, "2026-12-11T15:00:00") else [])


def test_a_prepayment_over_the_tyres_that_came_goes_with_the_rest(tmp_path):
    conn, pid, a = base(tmp_path)
    orders.update_card(conn, a, {"prepay": "1", "prepay_amount": "20000"}, DAY, "o")
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    assert (orders.get_card(conn, a)["prepay_amount"], orders.get_card(conn, n)["prepay_amount"]) == (10000.0, 10000.0)
    assert order_partial.origins(conn)[n] == a
    assert any("за приехавшие шины" in e["text"] for e in orders.list_events(conn, a))


def test_the_number_of_both_names_the_one_the_word_fits(tmp_path):
    conn, pid, a = base(tmp_path)
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    both = mgr.find_orders(conn, 5300001)
    assert both == [a, n]
    assert order_arrive.meant(conn, both, "at_point") == [n] and order_arrive.meant(conn, both, "done") == [a]
    come(conn, n, "2026-12-12T10:00:00")
    assert order_arrive.meant(conn, both, "done") == both                                       # two at the point: the administrator decides
    other = order(conn, pid)
    assert order_arrive.meant(conn, [a, n, other], "at_point") == [a, n, other]                 # not one order's parts


def test_a_client_order_counts_once_in_the_level_with_all_its_tyres(tmp_path):
    conn, pid, a = base(tmp_path)
    conn.execute("UPDATE order_card SET source = 'shop' WHERE id = ?", (a,))
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'buyer', ?, 'point', 'Альфа')", (a, DAY))
    b2b_program.record_lines(conn, a, "buyer", [("1", 5100, 5000, False)], "partner", DAY)
    conn.commit()
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "1"}, NOW, "точка")
    assert conn.execute("SELECT login, way FROM shop_order WHERE order_id = ?", (n,)).fetchone() == ("buyer", "point")
    assert conn.execute("SELECT rec_unit, price_unit FROM b2b_program_line WHERE order_id = ?", (n,)).fetchone() == (5100, 5000)
    come(conn, n, "2026-12-12T10:00:00")
    issue(conn, a, "2026-12-12T12:00:00")
    issue(conn, n, "2026-12-13T12:00:00")
    assert b2b_program.counts(conn, "buyer", "2026-12") == (1, 4)


def test_a_client_a_point_handed_over_keeps_its_bonus_and_one_order_in_the_kpi(tmp_path):
    conn, pid, a = base(tmp_path)
    home = points.save_point(conn, {"name": "Бета", "channel": ""})
    conn.execute("INSERT INTO order_source_point (order_id, point_id, at, author) VALUES (?, ?, ?, 'o')", (a, home, DAY))
    conn.commit()
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    come(conn, n, "2026-12-12T10:00:00")
    for cid in (a, n):
        issue(conn, cid, "2026-12-13T12:00:00")
    handed, _ = order_report.handed_points(conn)
    assert handed[a] == handed[n] == ("id", home)
    rates = order_report.list_rates(conn)
    progress = order_report._kpi(conn, handed, rates, {}, START, END)[1]
    assert [(v["orders"], v["tyres"]) for v in progress[("id", home)].values()] == [(1, 4)]


def test_the_bot_tells_the_client_once_when_the_rest_comes(tmp_path):
    conn, pid, a = base(tmp_path)
    did = conn.execute("INSERT INTO bot_dialog (transport, chat_id, created_at, updated_at) VALUES ('telegram', '77', ?, ?)", (DAY, DAY)).lastrowid
    conn.execute("INSERT INTO bot_order (token, dialog_id, order_id, created_at, told) VALUES ('t1', ?, ?, ?, 1)", (did, a, DAY))
    conn.commit()
    sent = []
    tick = lambda now: bot_notify.tick(conn, now, lambda _t: lambda chat, text, *rest, **kw: sent.append(text) or True)
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    tick(NOW)
    issue(conn, a, "2026-12-11T10:00:00")                                     # the first part is taken: no «выдан» while the rest is on the way
    tick("2026-12-11T10:05:00")
    assert sent == []
    come(conn, n, "2026-12-12T10:00:00")
    tick("2026-12-12T10:05:00")
    tick("2026-12-12T10:10:00")
    assert len(sent) == 1 and "выдан" not in str(sent)
    issue(conn, n, "2026-12-13T10:00:00")
    tick("2026-12-13T10:05:00")
    assert len(sent) == 2 and "выдан" in str(sent[1])


def test_the_point_marks_it_on_its_workplace(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    a = order(conn, pid)
    mine = manager(app, conn, pid)
    home = mine.get("/my-point?tab=moving").get_data(as_text=True)
    link = re.search(r'<a class="([^"]*)" href="/my-point/%d/partial-arrive"[^>]*>Получил частично</a>' % a, home)
    assert link and "btn" not in link.group(1) and "Приехал" in home                            # quiet, beside the big «Приехал»
    window = mine.get("/my-point/%d/partial-arrive" % a).get_data(as_text=True)
    assert "4000" not in window                                                                  # never the purchase
    tok = re.search(r'name="token" value="([0-9a-f]+)"', window).group(1)
    line = ids(conn, a)[0]
    assert post(mine, "/my-point/%d/partial-arrive" % a, "tok", token=tok, **{"qty_%d" % line: "9"}).status_code == 400
    assert post(mine, "/my-point/%d/partial-arrive" % a, "tok", token=tok, **{"qty_%d" % line: "2"}).status_code == 302
    post(mine, "/my-point/%d/partial-arrive" % a, "tok", token=tok, **{"qty_%d" % line: "1"})      # a second tap: nothing more
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 2 and code(conn, a) == "at_point"
    n = max(order_arrive.below(conn, a))
    assert 'href="/my-point/%d/partial-arrive"' % n in mine.get("/my-point?tab=moving").get_data(as_text=True)
    stranger = manager(app, conn, points.save_point(conn, {"name": "Бета", "channel": ""}), login_="delta")
    assert stranger.get("/my-point/%d/partial-arrive" % n).status_code in (302, 403, 404)
    assert code(conn, n) == "moving"
    office = app.test_client()
    login(office)
    assert "Приехало частично: 2 шт из 4" in str(office.get("/alerts/feed").get_json())             # the bell: read once the order is opened
    assert "Приехало 2 шт из 4" in office.get("/orders/%d" % a).get_data(as_text=True)
    assert "получил часть заказа" in office.get("/history/points").get_data(as_text=True)


def test_the_driver_unloads_a_part_and_keeps_the_rest_in_the_car(tmp_path):
    app, owner, tok, conn, point = dsetup(tmp_path)
    a = plain(conn, role="moving", point_id=point)
    assign(owner, tok, [a])
    d = as_user(app, conn, "drv1")
    url = "/driver/stop/%d" % first_row(conn, a)
    assert "Выгрузил часть" in d.get(url).get_data(as_text=True)
    t = dtoken(d, url)
    for _ in range(2):                                                                           # a double tap
        post(d, url + "/partial-unload", "tok", token=t, row=str(first_row(conn, a)), **{"qty_%d" % ids(conn, a)[0]: "2"})
    [n] = order_arrive.below(conn, a)
    assert (code(conn, a), code(conn, n)) == ("at_point", "moving")
    assert [(r["order_id"], r["pieces"]) for r in delivery.in_car(conn, "drv1")] == [(n, 2)]
    assert [(r["kind"], r["qty"]) for r in stock_places.rows(conn, kinds=("driver",))] == [("driver", 2)]
    assert [a_["kind"] for a_ in delivery.alerts(conn, "2026-12-18")] == ["late"]                 # not brought in its day: the office sees it
    assert as_user(app, conn, "drv2").post(url + "/partial-unload", data={"csrf": "tok"}).status_code == 404
    url = "/driver/stop/%d" % first_row(conn, n)
    post(d, url + "/delivered", "tok", token=dtoken(d, url))                                       # the rest the next time: the ordinary mark
    assert code(conn, n) == "at_point" and delivery.in_car(conn) == []
    assert dict(conn.execute("SELECT order_id, pieces FROM order_arrival")) == {a: 2, n: 2}


def test_the_point_marks_a_part_of_what_a_driver_carried_the_rest_is_on_him(tmp_path):
    app, owner, tok, conn, point = dsetup(tmp_path)
    a = plain(conn, role="moving", point_id=point)
    assign(owner, tok, [a])
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "3"}, DNOW, "pa")
    assert [(r["order_id"], r["pieces"], r["driver"]) for r in delivery.in_car(conn)] == [(n, 1, "drv1")]
    come(conn, n, DNOW)                                                                          # the point's own «Приехал» of the rest
    assert delivery.in_car(conn) == [] and delivery.alerts(conn, "2026-12-18") == []


def test_discs_count_as_tyres_in_the_fee_of_the_point_and_the_level_of_the_client(tmp_path):
    conn, pid, a = base(tmp_path)
    conn.execute("UPDATE order_item SET goods_id = 'w9', name = 'Диск Brand 6,5x16', brand_key = '', season = 'all', diameter = 16 WHERE order_id = ?", (a,))
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'buyer', ?, 'point', 'Альфа')", (a, DAY))
    b2b_program.record_lines(conn, a, "buyer", [("w9", 5100, 5000, False)], "partner", DAY)
    conn.commit()
    come(conn, a)
    issue(conn, a, "2026-12-12T12:00:00")
    assert [r["pieces"] for r in sales.list_sales(conn, START, END)] == [4]
    assert order_report.build(conn, START, END)["fees"]["issue"] == 4 * 75
    assert b2b_program.counts(conn, "buyer", "2026-12") == (1, 4)


# ---- the money and the numbers of the parts are those of the one order (the review of the branch) ---------------------------------------

def _both_ways(tmp_path, prepare):
    """The total of the report of one order issued whole and of the same one that came and was issued in two parts."""
    out = []
    for split in (False, True):
        folder = tmp_path / str(split)
        folder.mkdir()
        conn, pid, a = base(folder)
        prepare(conn, a)
        conn.commit()
        if split:
            n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
            come(conn, n, "2026-12-12T10:00:00")
            issue(conn, n, "2026-12-13T12:00:00")
        else:
            come(conn, a)
        issue(conn, a, "2026-12-13T12:00:00")
        t = order_report.build(conn, START, END)["total"]
        out.append((t["sale"], t["cost"], t["margin"], t["net"], t["pieces"]))
    return out


def webmim_row(conn):
    conn.execute("INSERT INTO webmim_order (server, id, number, items, seen_at, items_at, create_date) VALUES ('prod', 'w1', '5300001', ?, ?, ?, "
                 "'2026-12-10T09:00:00')", (json.dumps([{"goods_id": "1", "price": 4300, "qty": 4, "name": "x"}]), NOW, NOW))
    conn.commit()


def test_the_price_of_webmim_counts_for_both_parts(tmp_path):
    whole, parts = _both_ways(tmp_path, lambda conn, a: webmim_row(conn))
    assert whole == parts and whole[1] == 4300 * 4


def test_the_terms_are_of_the_day_of_the_one_order(tmp_path):
    def prepare(conn, a):
        conn.execute("UPDATE order_card SET created_at = '2026-12-01T10:00:00' WHERE id = ?", (a,))
        for day, pct in (("2026-11-01", "10"), ("2026-12-05", "2")):
            calc_terms.add_term(conn, {"brand_key": "nokian", "supplier_pct": pct, "our_pct": "0", "valid_from": day, "kind": calc_terms.BONUS,
                                       "season": "", "size": ""}, NOW, "o")
    whole, parts = _both_ways(tmp_path, prepare)
    assert whole == parts


def test_webmim_sees_one_order_and_its_number_goes_to_both_parts(tmp_path):
    conn, pid, a = base(tmp_path)
    webmim_row(conn)
    conn.execute("UPDATE order_card SET transfer_number = '' WHERE id = ?", (a,))
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    snap = webmim_match.snapshot(conn, "prod")
    assert webmim_match.shared(conn, snap) == {} and webmim_match.taken(conn, snap) == {"w1": a}
    assert [webmim_match.card_block(conn, orders.get_card(conn, x))["differences"] for x in (a, n)] == [[], []]
    [target] = webmim_invoice._targets(conn, "prod", {"w1": snap[0]}).values()
    assert sorted(c[0] for c in target["cards"]) == [a, n]
    assert webmim_cabinet._targets(conn, "prod") == {5300001: a} or list(webmim_cabinet._targets(conn, "prod").values()) == [a]
    conn.execute("UPDATE order_card SET transfer_number = '26R-0000001' WHERE id = ?", (a,))
    assert list(webmim_cabinet._targets(conn, "prod").values()) == [n]                             # then the other part
    other = order(conn, pid)                                                                       # a number typed into another order: as before
    assert list(webmim_match.shared(conn, snap)) == ["w1"] and webmim_cabinet._targets(conn, "prod") == {} and other


def test_a_paid_client_order_leaves_no_debt_on_the_rest(tmp_path):
    conn, pid, a = base(tmp_path)
    users.add_user(conn, "buyer", "длинный-пароль-1", DAY, role="client")
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'buyer', ?, 'point', 'Альфа')", (a, DAY))
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, '2026-12-01')", (b2b_money.SINCE_KEY,))
    conn.commit()
    b2b_money._add(conn, "buyer", "pay", 15000.0, a, DAY[:10], "", DAY, "o")                       # a part of 20 000 paid apart
    conn.commit()
    dds, owed = b2b_money.dds_rows(conn, "2026-12-01"), b2b_money.order_pay(conn, a)["due"]
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    one, rest = b2b_money.order_pay(conn, a), b2b_money.order_pay(conn, n)
    assert (one["due"], one["over"], rest["paid"], rest["due"]) == (0.0, 0.0, 5000.0, 5000.0) and owed == 5000.0
    assert b2b_money.balance(conn, "buyer") == 0 and b2b_money.dds_rows(conn, "2026-12-01") == dds       # no money moved


def test_the_rest_deleted_starts_the_reservation_of_the_first_part(tmp_path):
    conn, pid, a = base(tmp_path)
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    trash.delete_order(conn, n, "2026-12-11T10:00:00", "o")
    assert orders.get_card(conn, a)["reserve_until"] == "2026-12-14"


def test_the_first_part_marked_again_still_waits_for_the_rest(tmp_path):
    conn, pid, a = base(tmp_path)
    order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    orders.move_card(conn, a, stage(conn, "moving"), "2026-12-10T16:00:00", "o")
    come(conn, a, "2026-12-11T10:00:00")
    assert orders.get_card(conn, a)["reserve_until"] == ""


def test_the_site_shows_one_order_until_all_is_taken(tmp_path):
    conn, pid, a = base(tmp_path, second=4)
    one, two = ids(conn, a)
    see = lambda: site_orders._state(conn, orders.get_card(conn, a))
    n = order_arrive.arrive(conn, a, {one: "4", two: "0"}, NOW, "точка")
    s = see()
    assert (s["stage"]["code"], s["status"], s["total"]) == ("moving", "placed", 36000) and [(l["goodsId"], l["qty"]) for l in s["lines"]] == [("1", 4), ("2", 4)]
    assert "Едет" in s["stage"]["name"]
    issue(conn, a, "2026-12-11T12:00:00")
    assert see()["status"] == "placed"
    come(conn, n, "2026-12-12T10:00:00")
    s = see()
    assert (s["status"], s["reserveUntil"]) == ("ready", "2026-12-15") and site_api.buyer_status(conn, a) == site_api.STAGE_STATUS["at_point"]
    issue(conn, n, "2026-12-13T12:00:00")
    assert see()["status"] == "done"


def test_a_cancelled_order_in_the_car_still_alarms(tmp_path):
    app, owner, tok, conn, point = dsetup(tmp_path)
    a = plain(conn, role="moving", point_id=point)
    assign(owner, tok, [a])
    conn.execute("UPDATE delivery SET status = 'picked' WHERE order_id = ?", (a,))
    orders.move_card(conn, a, stage(conn, "cancel"), DNOW, "o", {"cancel_reason": "клиент передумал"})
    assert [x["kind"] for x in delivery.alerts(conn, "2026-12-18")] == ["late"]


def test_the_site_gets_the_time_of_the_part_the_status_is_of(tmp_path):
    conn, pid, a = base(tmp_path)
    conn.execute("INSERT INTO site_order_sync (order_id, version, rev, hash, status, history, updated_at) VALUES (?, 1, 1, '', 'placed', ?, ?)",
                 (a, json.dumps([{"status": "placed", "at": "2026-12-01T10:00:00+03:00"}]), NOW))
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "2"}, NOW, "точка")
    issue(conn, a, "2026-12-11T10:00:00")
    come(conn, n, "2026-12-12T10:00:00")
    site_orders.sync(conn, "2026-12-12T10:05:00", [a], emit=False)
    issue(conn, n, "2026-12-13T10:00:00")
    site_orders.sync(conn, "2026-12-13T10:05:00", [a], emit=False)
    history = json.loads(conn.execute("SELECT history FROM site_order_sync WHERE order_id = ?", (a,)).fetchone()[0])
    assert [(h["status"], h["at"][:10]) for h in history[1:]] == [("ready", "2026-12-12"), ("done", "2026-12-13")]


def test_the_middle_rest_deleted_the_last_one_is_still_waited_for(tmp_path):
    conn, pid, a = base(tmp_path)
    n = order_arrive.arrive(conn, a, {ids(conn, a)[0]: "1"}, NOW, "точка")
    order_arrive.arrive(conn, n, {ids(conn, n)[0]: "1"}, "2026-12-11T10:00:00", "точка")
    trash.delete_order(conn, n, "2026-12-11T12:00:00", "o")
    assert order_arrive.waiting(conn, a) and orders.get_card(conn, a)["reserve_until"] == ""
