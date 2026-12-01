"""The owner 2026-11-28: the profit of the Google table's rows takes off what the report does (one count, the KPI and the sums the office
set); «О» / «Н» go by the fact the tyres came («отказ клиента»: «Н» always); «Неблагонадёжный» for an order closed as «Н», kept when it
is back in work (the owner 2026-11-28)."""
from __future__ import annotations

from test_order_reserve import db as order_db, stage
from test_point_income import db, point
from test_point_income_rules import DAY, card, go
from test_point_kpi import NOW, clients as handed_orders

from tires_sync import clients, order_report, order_sheet, orders, point_payouts, sales

START, END = "2026-12-01", "2026-12-31"
OTH_SPLIT = True                     # as the server: «На ОТХ» splits into a record of storage (HANDOFF §7)


def _fee(conn, order_id):
    rows = [r for r in sales.list_sales(conn, START, END) if r["note"] == "Заказ №%d" % order_id]
    return order_report.order_fee(conn, order_id, order_report._counted(conn, rows), keeps_before="2026-11-27")   # the report's own count (the table counts by the terms since 2026-12-01)


def test_the_row_takes_off_the_kpi_the_order_closes_and_adds_up_to_the_report(tmp_path):
    conn = db(tmp_path)
    a, b = point(conn, "Альфа"), point(conn, "Бета")
    handed_orders(conn, a, 10, pieces=4, day="2026-12-05", issued=b)          # 10 clients Альфа handed over: one KPI premium
    fees = {o: _fee(conn, o) for o in range(1, 11)}
    rep = order_report.build(conn, START, END)
    assert rep["kpi"]["fee"] == order_report.KPI_BONUS
    assert round(sum(fees.values()), 2) == rep["total"]["fee"]                   # the rows: the report's fees, bonuses and KPI
    [premium] = rep["kpi"]["premiums"][("id", a)]
    closing = premium["order"]                                                  # 9 × 4 = 36 tyres: «ИЛИ» by the tyres
    assert closing == 9 and fees[9] - fees[1] == order_report.KPI_BONUS and fees[10] == fees[1]
    point_payouts.fix_items(conn, [(a, premium["item"])], "kpi", 1000.0, "проверка", NOW, "owner")
    assert _fee(conn, closing) == fees[closing] - 500                           # the sum the office set, as the report
    assert order_report.build(conn, START, END)["total"]["fee"] == round(sum(_fee(conn, o) for o in range(1, 11)), 2)


def test_o_and_n_go_by_the_tyres_that_came(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    before = card(conn, a, phone="+7 900 000 00 01")
    go(conn, before, "placed", "moving", "cancel")                              # «отменил клиент», the tyres never came: «О»
    after = card(conn, a, phone="+7 900 000 00 02")
    go(conn, after, "placed", "moving", "at_point")
    assert orders.move_card(conn, after, stage(conn, "cancel"), DAY, "o", {"cancel_reason": orders.cancel_reason_of("другое", "передумал")},
                            oth_split=False)                                    # whatever the reason: the tyres came, «Н»
    late = card(conn, a, phone="+7 900 000 00 03")
    go(conn, late, "placed", "moving")                                          # the point never pressed «На точке»
    assert orders.move_card(conn, late, stage(conn, "cancel"), DAY, "o", {"cancel_reason": orders.cancel_reason_of(orders.NO_STATUS, "")},
                            oth_split=False)
    conn.commit()
    got = {cid: order_sheet.realization(orders.get_card(conn, cid), conn) for cid in (before, after, late)}
    assert got == {before: order_sheet.CANCELLED, after: order_sheet.NOT_BOUGHT, late: order_sheet.NOT_BOUGHT}


def _tagged(conn, cid):
    client = clients.client_of_order(conn, cid)
    assert client is not None
    return clients.REFUSED_ORDER_TAG in clients.tags_of(conn, client["id"])


def test_the_mark_is_for_n_only_and_stays_when_the_order_is_back_in_work(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    early = card(conn, a, phone="+7 900 000 00 01")
    go(conn, early, "placed", "moving", "cancel")                               # «О»: «отменил клиент» before the tyres came — no mark
    conn.commit()
    assert not _tagged(conn, early)
    cid = card(conn, a, phone="+7 900 000 00 02")
    go(conn, cid, "placed", "moving", "at_point")
    assert orders.move_card(conn, cid, stage(conn, "cancel"), DAY, "o", {"cancel_reason": orders.cancel_reason_of("другое", "передумал")},
                            oth_split=False)                                    # «Н»: the mark, whatever the reason
    conn.commit()
    assert _tagged(conn, cid)
    assert orders.move_card(conn, cid, stage(conn, "at_point"), "2026-12-11T10:00:00", "o")       # back in work: the mark stays (the owner 2026-11-28)
    conn.commit()
    assert _tagged(conn, cid)


def test_the_refusal_of_the_client_is_n_and_the_mark_even_before_the_tyres_came(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    refused = card(conn, a, phone="+7 900 000 00 07")
    go(conn, refused, "placed", "moving")                                       # the tyres never came
    assert orders.move_card(conn, refused, stage(conn, "cancel"), DAY, "o", {"cancel_reason": orders.cancel_reason_of("отказ клиента", "")},
                            oth_split=False)
    other = card(conn, a, phone="+7 900 000 00 08")
    go(conn, other, "placed", "moving")
    assert orders.move_card(conn, other, stage(conn, "cancel"), DAY, "o", {"cancel_reason": orders.cancel_reason_of("другое", "передумал")},
                            oth_split=False)                                    # any other reason before the tyres came: «О», as before
    conn.commit()
    assert order_sheet.realization(orders.get_card(conn, refused), conn) == order_sheet.NOT_BOUGHT and _tagged(conn, refused)
    assert order_sheet.realization(orders.get_card(conn, other), conn) == order_sheet.CANCELLED and not _tagged(conn, other)


def test_no_mark_for_the_point_that_did_not_pass_the_status(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    cid = card(conn, a)
    go(conn, cid, "placed", "moving", "at_point")
    assert orders.move_card(conn, cid, stage(conn, "cancel"), DAY, "o", {"cancel_reason": orders.cancel_reason_of(orders.NO_STATUS, "")},
                            oth_split=False)
    conn.commit()
    assert order_sheet.realization(orders.get_card(conn, cid), conn) == order_sheet.NOT_BOUGHT and not _tagged(conn, cid)


def test_a_refused_move_puts_no_mark(tmp_path, monkeypatch):
    from tires_sync import oth_sale
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    cid = card(conn, a)
    go(conn, cid, "placed", "moving", "at_point")
    conn.commit()
    monkeypatch.setattr(oth_sale, "holds", lambda conn, order_id: [{"order": 1}])        # tyres held: «Отмена» refused after the checks
    monkeypatch.setattr(oth_sale, "holds_text", lambda held, can: "шины придержаны")
    try:
        orders.move_card(conn, cid, stage(conn, "cancel"), DAY, "o", {"cancel_reason": orders.cancel_reason_of("другое", "передумал")},
                         oth_split=False)
    except orders.OrderError:
        pass
    assert orders.get_card(conn, cid)["stage"]["code"] == "at_point"
    assert not _tagged(conn, cid)


def test_the_tyres_to_the_storage_mark_the_client_even_when_the_point_did_not_pass_the_status(tmp_path):
    from test_oth_storage import split
    conn = order_db(tmp_path)
    cid, _record = split(conn, reason=orders.cancel_reason_of(orders.NO_STATUS, ""))     # the owner 2026-11-28: on «На ОТХ» — «Н» and the mark
    conn.commit()
    tagged = [r[0] for r in conn.execute("SELECT id FROM client").fetchall() if clients.REFUSED_ORDER_TAG in clients.tags_of(conn, r[0])]
    assert len(tagged) == 1 and order_sheet.realization(orders.get_card(conn, cid), conn) == order_sheet.NOT_BOUGHT


def test_the_way_back_from_the_storage_keeps_the_mark(tmp_path):
    import pytest
    from test_oth_storage import split
    conn = order_db(tmp_path)
    cid, _record = split(conn, reason="Отказ клиента на точке: не подошли")      # «На ОТХ» with the split: the order cancelled, «Н»
    conn.commit()
    tagged = [r[0] for r in conn.execute("SELECT id FROM client").fetchall() if clients.REFUSED_ORDER_TAG in clients.tags_of(conn, r[0])]
    assert len(tagged) == 1
    with pytest.raises(orders.OrderError):                                       # back only to «На точке»: refused
        orders.move_card(conn, cid, stage(conn, "moving"), "2026-10-22T10:00:00", "o")
    assert clients.REFUSED_ORDER_TAG in clients.tags_of(conn, tagged[0])
    assert orders.move_card(conn, cid, stage(conn, "at_point"), "2026-10-22T10:00:00", "o")    # the client is back: in work
    conn.commit()
    assert clients.REFUSED_ORDER_TAG in clients.tags_of(conn, tagged[0])          # the owner 2026-11-28: the mark stays


def test_the_kpi_of_a_month_is_counted_once_for_a_pass(tmp_path, monkeypatch):
    conn = db(tmp_path)
    a, b = point(conn, "Альфа"), point(conn, "Бета")
    handed_orders(conn, a, 10, pieces=4, day="2026-12-05", issued=b)
    calls = []
    real = order_report._kpi
    monkeypatch.setattr(order_report, "_kpi", lambda *args: calls.append(1) or real(*args))
    alone = [_fee(conn, o) for o in range(1, 11)]
    assert len(calls) == 10
    calls.clear()
    with order_report.kpi_pass():
        once = [_fee(conn, o) for o in range(1, 11)]
    assert len(calls) == 1 and once == alone
