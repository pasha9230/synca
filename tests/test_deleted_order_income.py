"""The owner 2026-11-28: an order deleted after its tyres came to a point keeps the point's fee «к начислению» (marked «заказ удалён»);
it is counted (75 ₽ a tyre, one fee a chain) when the tyres reach the end: given back to the supplier or sold from «На ОТХ». An order
deleted before its tyres came pays nothing. Made-up data only."""
from __future__ import annotations

from test_oth_point_sale import sale_rule, sell
from test_order_reserve import card_at, db, stage
from tires_sync import order_report, orders, oth_storage, point_arrival, trash

OTH_SPLIT = True
CAME = "2026-11-27T10:00:00"
SPLIT = "2026-11-27T12:00:00"
DELETED = "2026-11-27T15:00:00"
BACK = "2026-11-28T10:00:00"
RETURN = {"return_kind": "supplier", "return_reason": "брак", "return_amount": "100"}


def waiting(conn):
    return {w["order"]: (w["pieces"], w.get("deleted")) for w in point_arrival.waiting(conn)}


def unsold(conn):
    return {u["order"]: (u["pieces"], u["day"], u.get("deleted")) for u in point_arrival.unsold(conn, "2026-11-01", "2026-11-30")}


def delete(conn, cid):
    return trash.delete_order(conn, cid, DELETED, "owner", role="owner")


def test_deleted_on_the_point_waits_marked_deleted(tmp_path):
    conn = db(tmp_path)
    cid = card_at(conn, "at_point", CAME)
    assert waiting(conn) == {cid: (4, False)}
    delete(conn, cid)
    # было: the fee was gone (nothing waits); стало: «к начислению», «заказ удалён», never in the sums
    assert waiting(conn) == {cid: (4, True)} and unsold(conn) == {}
    expected = [w["expected"] for w in order_report.waiting(conn, "2026-11-28") if w["order"] == cid]
    assert expected == [order_report.issue_fee(order_report.list_rates(conn), {}, ("id", 0), "2026-11-28", 4)[0]] and expected[0] > 0


def test_deleted_after_the_split_is_paid_when_the_record_goes_back_to_the_supplier(tmp_path):
    conn = db(tmp_path)
    cid = card_at(conn, "at_point", CAME)
    assert orders.move_card(conn, cid, stage(conn, "oth"), SPLIT, "o", changes={"cancel_reason": "Клиент не пришёл"})
    x = oth_storage.record_of(conn, cid)
    delete(conn, cid)
    assert waiting(conn) == {cid: (4, True)} and unsold(conn) == {}            # the tyres lie on «На ОТХ»: no end yet
    assert orders.move_card(conn, x, stage(conn, "return"), BACK, "o", changes=RETURN, return_exception="поставщик забрал")
    assert waiting(conn) == {} and unsold(conn) == {cid: (4, "2026-11-28", True)}   # the end: counted on the day of the return, once


def test_deleted_after_the_split_a_part_sold_from_oth_the_rest_given_back(tmp_path):
    conn = db(tmp_path)
    sale_rule(conn)
    cid = card_at(conn, "at_point", CAME)
    assert orders.move_card(conn, cid, stage(conn, "oth"), SPLIT, "o", changes={"cancel_reason": "Клиент не пришёл"})
    x = oth_storage.record_of(conn, cid)
    delete(conn, cid)
    sell(conn, x, qty=1)                                                       # 1 sold from «На ОТХ»: that sale is its fee
    assert waiting(conn) == {cid: (3, True)}
    assert orders.move_card(conn, x, stage(conn, "return"), BACK, "o", changes=RETURN, return_exception="поставщик забрал")
    assert waiting(conn) == {} and unsold(conn) == {cid: (3, "2026-11-28", True)}   # the arrival pays the 3 given back


def test_deleted_before_the_tyres_came_pays_nothing(tmp_path):
    conn = db(tmp_path)
    cid = card_at(conn, "moving", CAME)
    assert trash.arrived_info(conn, cid) is None
    delete(conn, cid)
    assert point_arrival.deleted(conn) == {} and waiting(conn) == {} and unsold(conn) == {}


def test_restored_counts_as_a_living_order_again(tmp_path):
    conn = db(tmp_path)
    cid = card_at(conn, "at_point", CAME)
    record = delete(conn, cid)
    trash.restore_order(conn, record, BACK, "owner")
    assert point_arrival.deleted(conn) == {} and waiting(conn) == {cid: (4, False)}


def test_the_warning_says_the_fee_waits(tmp_path):
    conn = db(tmp_path)
    cid = card_at(conn, "at_point", CAME)
    text = trash.arrived_text(trash.arrived_info(conn, cid))
    assert "«К начислению»" in text and "пропадёт" not in text


def test_the_office_page_shows_the_waiting_fee_of_a_deleted_order(tmp_path):
    from test_oth_sale import panel
    app, owner, tok, conn = panel(tmp_path)
    cid = card_at(conn, "at_point", CAME)
    delete(conn, cid)
    page = owner.get("/points/payouts?tab=waiting").get_data(as_text=True)               # «К начислению»: its own tab (2026-12-01)
    assert 'data-waiting="' in page and "data-deleted" in page and "заказ удалён" in page
