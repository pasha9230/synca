"""A closed period never changes (the owner; the audit 2026-12-04): every action that changes money back-dated — the reversal of a sale
(of an order or by hand), a sale written into a closed day, «Рассчитан» / «Отменить расчёт», a sum of an article set by the office and its
take-back, «Отменить возврат поставщику» — is refused in a closed period with the first open day named; an open period works as before.
The operator («Менеджер чатов») agrees a return with the supplier and marks it «Вернули поставщику». Made-up data only."""
from __future__ import annotations

import pytest

from panel_helpers import make_app, post
from test_order_autosale import NOW, db as order_db, live, order, stage
from test_point_income import NOW as PNOW, TODAY as PTODAY, base, db as point_db
from tires_sync import finance, orders, point_payouts, sales, store, users


def close(conn, start, end):
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?,?,?,?,?)",
                 (start, end, "{}", NOW, "owner"))
    conn.commit()


# ---- the one check -----------------------------------------------------------------------------------------------------------------------

def test_the_first_open_day_skips_the_periods_closed_one_after_the_other(tmp_path):
    conn = order_db(tmp_path)
    assert finance.next_open_day(conn, "2026-12-02") == "2026-12-02" and finance.closed_text(conn, "2026-12-02", "x") is None
    close(conn, "2026-11-30", "2026-12-06")
    close(conn, "2026-12-07", "2026-12-13")
    assert finance.next_open_day(conn, "2026-12-02") == "2026-12-14"
    assert finance.next_open_day(conn, "2026-12-02", today="2026-12-10") is None
    text = finance.closed_text(conn, "2026-12-02", "сторно продажи", "2026-12-20")
    assert "30.11.2026–06.12.2026 закрыт" in text and "сторно продажи с датой 02.12.2026" in text and "Первый открытый день — 14.12.2026" in text


# ---- the sales ---------------------------------------------------------------------------------------------------------------------------

def test_the_sale_of_a_closed_week_is_not_reversed_by_the_button_nor_by_the_move(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    assert len(live(conn, cid)) == 1
    close(conn, "2026-11-30", "2026-12-06")
    with pytest.raises(orders.OrderError, match="закрыт: сторно продажи с датой 02.12.*Корректировка"):
        orders.reverse_sales(conn, cid, "2026-12-08T10:00:00", "owner")
    with pytest.raises(orders.OrderError, match="закрыт: сторно продажи"):
        orders.move_card(conn, cid, stage(conn, "cancel"), "2026-12-08T10:00:00", "owner", {"cancel_reason": "передумал"})
    assert len(live(conn, cid)) == 1 and orders.get_card(conn, cid)["stage"]["code"] == "done"
    sale_id = live(conn, cid)[0]["id"]
    with pytest.raises(ValueError, match="закрыт"):
        sales.reverse_sale(conn, sale_id, "2026-12-08T10:00:00", "owner", from_order=True)


def test_an_open_period_reverses_as_before(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    close(conn, "2026-11-23", "2026-11-29")                                       # an earlier week closed: this sale is open
    assert orders.reverse_sales(conn, cid, "2026-12-03T10:00:00", "owner") == 1
    assert live(conn, cid) == []


def _manual(conn, day, today="2026-12-20"):
    return sales.add_sale(conn, day=day, goods_id="g1", brand_key="nokian", season="winter", diameter=16, name="Nokian", ad_kind="single",
                          pieces=4, sale_total=20000.0, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, account_id=None, point="",
                          note="", now=today + "T10:00:00", author="o", today=today)


def test_a_sale_by_hand_is_neither_written_nor_reversed_in_a_closed_period(tmp_path):
    conn = order_db(tmp_path)
    kept = _manual(conn, "2026-12-03")
    close(conn, "2026-11-30", "2026-12-06")
    with pytest.raises(ValueError, match="запись продажи с датой 04.12.*первого открытого дня.*07.12"):
        _manual(conn, "2026-12-04")
    with pytest.raises(ValueError, match="сторно продажи"):
        sales.reverse_sale(conn, kept, "2026-12-20T10:00:00", "o")
    assert _manual(conn, "2026-12-07")                                            # the first open day: written
    with pytest.raises(ValueError, match="уже сторнирована"):                     # a reversed one: the old answer, not «закрыт»
        sales.reverse_sale(conn, _reversed(conn), "2026-12-20T10:00:00", "o")


def _reversed(conn):
    sid = _manual(conn, "2026-12-08")
    sales.reverse_sale(conn, sid, "2026-12-20T10:00:00", "o")
    conn.execute("UPDATE sale SET day = '2026-12-02' WHERE id = ?", (sid,))
    return sid


def test_the_button_record_sale_refuses_a_closed_day(tmp_path, monkeypatch):
    from tires_sync import order_autosale
    monkeypatch.setattr(order_autosale, "on_enter", lambda *a, **k: None)
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    close(conn, "2026-11-30", "2026-12-06")
    with pytest.raises(orders.OrderError, match="запись продажи"):
        orders.record_sales(conn, cid, "2026-12-02", NOW, "owner", "2026-12-02")
    assert orders.get_card(conn, cid)["sale_ids"] == [] and live(conn, cid) == []
    assert orders.record_sales(conn, cid, "2026-12-07", "2026-12-07T10:00:00", "owner", "2026-12-07")


def test_the_card_button_shows_the_refusal(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    from panel_helpers import login
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    close(conn, "2026-12-01", "2026-12-31")
    page = post(client, "/orders/%d/sale/reverse" % cid, tok)
    assert page.status_code == 302
    shown = client.get(page.headers["Location"]).get_data(as_text=True)
    assert "закрыт: сторно продажи" in shown and len(live(conn, cid)) == 1


# ---- the points' payments ----------------------------------------------------------------------------------------------------------------

def test_the_payments_and_the_sums_of_the_points_in_a_closed_period(tmp_path):
    conn = point_db(tmp_path)
    a, _ = base(conn)
    item = (a, "order:1")
    assert point_payouts.settle(conn, [item], "2026-12-01", "2026-12-31", PNOW, "owner", today=PTODAY)["count"] == 1
    point_payouts.fix_items(conn, [(a, "order:3")], "issue", 100, "сверка", PNOW, "owner", today=PTODAY)
    close(conn, "2026-12-01", "2026-12-15")
    with pytest.raises(point_payouts.PayoutError, match="отмена расчёта.*15.12.*Корректировк"):
        point_payouts.unsettle(conn, a, "order:1", "2026-12-16T10:00:00", "owner")
    with pytest.raises(point_payouts.PayoutError, match="отмена расчёта"):
        point_payouts.unsettle_many(conn, [item], "2026-12-16T10:00:00", "owner")
    with pytest.raises(point_payouts.PayoutError, match="изменение начисления точке с датой 10.12"):
        point_payouts.fix_items(conn, [(a, "order:4")], "issue", 0, "сверка", "2026-12-16T10:00:00", "owner", today="2026-12-16")
    with pytest.raises(point_payouts.PayoutError, match="возврат начисления"):
        point_payouts.unfix_items(conn, [(a, "order:3")], "2026-12-16T10:00:00", "owner")
    with pytest.raises(point_payouts.PayoutError, match="выплата точке с датой 15.12"):
        point_payouts.settle(conn, [(a, "order:4")], "2026-12-01", "2026-12-31", PNOW, "owner", today=PTODAY)
    assert point_payouts.paid_items(conn).get(item)                               # still paid
    assert conn.execute("SELECT COUNT(*) FROM point_item_fix WHERE undone_at IS NULL").fetchone()[0] == 1


def test_the_payments_of_an_open_period_as_before(tmp_path):
    conn = point_db(tmp_path)
    a, _ = base(conn)
    point_payouts.settle(conn, [(a, "order:1")], "2026-12-01", "2026-12-31", PNOW, "owner", today=PTODAY)
    point_payouts.fix_items(conn, [(a, "order:3")], "issue", 100, "сверка", PNOW, "owner", today=PTODAY)
    close(conn, "2026-11-01", "2026-11-30")
    assert point_payouts.unsettle(conn, a, "order:1", PNOW, "owner") > 0
    assert point_payouts.unfix_items(conn, [(a, "order:3")], PNOW, "owner") == 1


# ---- «Отменить возврат поставщику» -------------------------------------------------------------------------------------------------------

def test_the_undo_of_a_return_of_a_closed_period_is_refused(tmp_path, monkeypatch):
    from test_returns_undo_delete import RETURN, on_oth
    from test_order_reserve import db as reserve_db, stage as rstage
    from tires_sync import oth_storage
    monkeypatch.setattr(oth_storage, "SPLIT", True)                              # as production (conftest: OTH_SPLIT)
    conn = reserve_db(tmp_path)
    x = on_oth(conn, "2026-11-27T10:00:00", "2026-11-27T12:00:00")
    assert orders.move_card(conn, x, rstage(conn, "return"), "2026-11-27T13:00:00", "o", changes=RETURN, return_exception="ошибка")
    close(conn, "2026-11-23", "2026-11-29")
    with pytest.raises(orders.OrderError, match="отмена возврата поставщику с датой 27.11"):
        oth_storage.undo_return(conn, x, "2026-12-01T10:00:00", "o")
    assert orders.get_card(conn, x)["stage"]["code"] == "return"


def test_a_move_that_would_change_a_closed_fee_of_the_point_is_refused(tmp_path):
    from test_order_reserve import card_at, db as reserve_db, stage as rstage
    conn = reserve_db(tmp_path)
    cid = card_at(conn, "at_point", "2026-11-24T10:00:00")
    assert orders.move_card(conn, cid, rstage(conn, "cancel"), "2026-11-27T12:00:00", "o", {"cancel_reason": "передумал"})
    left = conn.execute("SELECT left_at FROM order_arrival WHERE order_id = ?", (cid,)).fetchone()[0]
    assert left == "2026-11-27T12:00:00"                                        # the end of the chain: the point's fee on 27.11
    close(conn, "2026-11-23", "2026-11-29")
    with pytest.raises(orders.OrderError, match="изменение дохода точки за заказ №%d с датой 27.11" % cid):
        orders.move_card(conn, cid, rstage(conn, "at_point"), "2026-12-01T10:00:00", "o")
    assert orders.get_card(conn, cid)["stage"]["code"] == "cancel"
    assert conn.execute("SELECT left_at FROM order_arrival WHERE order_id = ?", (cid,)).fetchone()[0] == left


def test_the_same_move_in_an_open_period_as_before(tmp_path):
    from test_order_reserve import card_at, db as reserve_db, stage as rstage
    conn = reserve_db(tmp_path)
    cid = card_at(conn, "at_point", "2026-11-24T10:00:00")
    assert orders.move_card(conn, cid, rstage(conn, "cancel"), "2026-11-27T12:00:00", "o", {"cancel_reason": "передумал"})
    close(conn, "2026-11-16", "2026-11-22")                                     # an earlier week: the fee of 27.11 is open
    assert orders.move_card(conn, cid, rstage(conn, "at_point"), "2026-12-01T10:00:00", "o")
    assert conn.execute("SELECT left_at FROM order_arrival WHERE order_id = ?", (cid,)).fetchone()[0] is None


# ---- the operator and the return ---------------------------------------------------------------------------------------------------------

def test_the_operator_agrees_the_return_and_marks_it_given_back(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    for role in ("chats", "viewer"):
        users.add_user(conn, role + "1", "Пароль-проверки-1", NOW, role=role, point_id=None)
    assert users.has_right("chats", "oth_return") and users.has_right("partner", "oth_return") and users.has_right("owner", "oth_return")
    assert not users.has_right("viewer", "oth_return") and not users.has_right("point", "oth_return")
    assert not users.has_right("chats", "supplier")                               # only these two routes, not the supplier's orders

    def answer(login, url):
        client = app.test_client()
        with client.session_transaction() as session:
            session["user"] = login
            session["epoch"] = store.get_session_epoch(conn, login)
            session["csrf"] = "tok"
        return client.post(url, data={"csrf": "tok"}).status_code

    assert answer("chats1", "/orders/999999/oth-agreed") == 404                    # let in: no such order
    assert answer("chats1", "/oth/sent-back") == 302                               # let in: nothing ticked
    assert answer("chats1", "/oth/return-act/orders") != 403                      # «Согласованы» of several orders: let in
    assert answer("viewer1", "/orders/999999/oth-agreed") == 403
    assert answer("chats1", "/orders/999999/oth-unagree") == 403                   # «Отменить согласование» stays the owner's and the partner's


# ---- «Шины не приезжали» / «Вернуть отметку» (the audit 2026-12-04) ----------------------------------------------------------------------

def fees(conn, today="2026-12-08"):
    report = point_payouts.ledger_report(conn, point_payouts.LEDGER_FROM, "2099-12-31", today)
    return {(e["item"], e["day"], e["total"]) for e in point_payouts.items(conn, point_payouts.LEDGER_FROM, "2099-12-31", report=report)}


def ended(tmp_path, code="cancel"):
    """An order came to the point on 30.11 and its chain ended on 02.12 (cancelled, or given back to the supplier): the fee 300 ₽ on 02.12."""
    from test_order_reserve import card_at, db as reserve_db, stage as rstage
    from test_returns_undo_delete import RETURN
    conn = reserve_db(tmp_path)
    cid = card_at(conn, "at_point", "2026-11-30T10:00:00")
    if code == "return":
        assert orders.move_card(conn, cid, rstage(conn, "return"), "2026-12-02T12:00:00", "o", changes=RETURN, return_exception="ошибка")
    else:
        assert orders.move_card(conn, cid, rstage(conn, "cancel"), "2026-12-02T12:00:00", "o", {"cancel_reason": "передумал"})
    assert fees(conn) == {("order:%d" % cid, "2026-12-02", 300.0)}
    return conn, cid


def test_the_marks_of_no_arrival_never_change_a_closed_fee_of_the_point(tmp_path):
    from tires_sync import point_arrival
    conn, cid = ended(tmp_path)
    close(conn, "2026-11-30", "2026-12-06")
    with pytest.raises(orders.OrderError, match="06.12.2026 закрыт: отметка «шины не приезжали» по заказу №%d с датой 02.12.*Корректировк"
                       ".*Первый открытый день — 07.12.2026" % cid):
        point_arrival.mark_none(conn, cid, "2026-12-08T10:00:00", "o")
    assert point_arrival.none_refusal(conn, cid, "2026-12-08")
    conn.commit()
    assert fees(conn) == {("order:%d" % cid, "2026-12-02", 300.0)} and not point_arrival.state(conn, cid)["none"]
    assert not [t for (t,) in conn.execute("SELECT text FROM order_event WHERE order_id = ?", (cid,)) if t == point_arrival.NONE]


def test_the_undo_of_the_mark_never_gives_a_fee_back_into_a_closed_period(tmp_path):
    from tires_sync import point_arrival
    conn, cid = ended(tmp_path)
    assert point_arrival.mark_none(conn, cid, "2026-12-03T10:00:00", "o")
    conn.commit()
    assert fees(conn) == set()
    close(conn, "2026-11-30", "2026-12-06")
    with pytest.raises(orders.OrderError, match="закрыт: снятие отметки «шины не приезжали» по заказу №%d с датой 02.12" % cid):
        point_arrival.unmark_none(conn, cid, "2026-12-08T10:00:00", "o")
    conn.commit()
    assert fees(conn) == set() and point_arrival.state(conn, cid)["none"]


def test_the_marks_of_no_arrival_in_an_open_period_as_before(tmp_path):
    from tires_sync import point_arrival
    conn, cid = ended(tmp_path)
    close(conn, "2026-11-23", "2026-11-29")                                     # an earlier week: the fee of 02.12 is open
    assert point_arrival.none_refusal(conn, cid, "2026-12-08") is None
    assert point_arrival.mark_none(conn, cid, "2026-12-08T10:00:00", "o")
    conn.commit()
    assert fees(conn) == set()
    assert point_arrival.unmark_none(conn, cid, "2026-12-08T11:00:00", "o")
    conn.commit()
    assert fees(conn) == {("order:%d" % cid, "2026-12-02", 300.0)}


def test_the_cancel_with_no_arrival_and_the_undo_button_show_the_refusal(tmp_path, monkeypatch):
    from panel_helpers import login
    from test_order_reserve import card_at, stage as rstage
    from test_returns_undo_delete import RETURN
    from tires_sync import point_arrival
    from tires_sync.panel import routes_orders
    monkeypatch.setattr(routes_orders, "local_iso", lambda: "2026-12-08T10:00:00")
    app = make_app(tmp_path)
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    cid = card_at(conn, "at_point", "2026-11-30T10:00:00")
    assert orders.move_card(conn, cid, rstage(conn, "return"), "2026-12-02T12:00:00", "o", changes=RETURN, return_exception="ошибка")
    close(conn, "2026-11-30", "2026-12-06")
    page = post(client, "/orders/%d/move" % cid, tok, stage_id=str(rstage(conn, "cancel")), cancel_kind="другое", cancel_reason="проверка",
                no_arrival="yes")
    shown = client.get(page.headers["Location"]).get_data(as_text=True)
    assert "закрыт: отметка «шины не приезжали»" in shown
    assert orders.get_card(conn, cid)["stage"]["code"] == "return" and not point_arrival.state(conn, cid)["none"]   # nothing moved
    conn.execute("UPDATE order_arrival SET none_at = '2026-12-02T13:00:00', none_by = 'o' WHERE order_id = ?", (cid,))
    conn.commit()                                                                # marked back then (before the close)
    page = post(client, "/orders/%d/arrival-back" % cid, tok)
    shown = client.get(page.headers["Location"]).get_data(as_text=True)
    assert "закрыт: снятие отметки" in shown and point_arrival.state(conn, cid)["none"]


def test_the_delete_after_the_arrival_keeps_the_closed_fee_as_it_was(tmp_path):
    """No refusal needed: the deleted order keeps its arrival (order_arrival stays, point_arrival.deleted) — the sum and its day are the
    same after the delete and after the restore (the proof of the audit 2026-12-04)."""
    from tires_sync import trash
    conn, cid = ended(tmp_path)
    close(conn, "2026-11-30", "2026-12-06")
    record = trash.delete_order(conn, cid, "2026-12-08T10:00:00", "o", role="owner")
    assert fees(conn) == {("order:%d" % cid, "2026-12-02", 300.0)}
    trash.restore_order(conn, record, "2026-12-08T11:00:00", "o")
    assert fees(conn) == {("order:%d" % cid, "2026-12-02", 300.0)}


def route_order(tmp_path, monkeypatch):
    """The panel, an order given back to the supplier on 02.12 (its fee 300 ₽ on 02.12), the clock on 08.12."""
    from panel_helpers import login
    from test_order_reserve import card_at, stage as rstage
    from test_returns_undo_delete import RETURN
    from tires_sync.panel import routes_orders
    monkeypatch.setattr(routes_orders, "local_iso", lambda: "2026-12-08T10:00:00")
    app = make_app(tmp_path)
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    cid = card_at(conn, "at_point", "2026-11-30T10:00:00")
    assert orders.move_card(conn, cid, rstage(conn, "return"), "2026-12-02T12:00:00", "o", changes=RETURN, return_exception="ошибка")

    def cancel():
        page = post(client, "/orders/%d/move" % cid, tok, stage_id=str(rstage(conn, "cancel")), cancel_kind="другое",
                    cancel_reason="проверка", no_arrival="yes")
        return client.get(page.headers["Location"]).get_data(as_text=True)
    return conn, cid, cancel


def test_an_order_far_from_the_closed_period_is_not_counted_and_cancels_as_before(tmp_path, monkeypatch):
    from tires_sync import point_arrival
    conn, cid, cancel = route_order(tmp_path, monkeypatch)
    close(conn, "2026-11-16", "2026-11-22")                                     # a period is closed, the order's days are not in it
    counted = []
    real = point_arrival.closed_fees
    monkeypatch.setattr(point_arrival, "closed_fees", lambda *a, **k: counted.append(1) or real(*a, **k))
    shown = cancel()
    assert "Шины не приезжали: начисление точке за выдачу снято" in shown
    assert orders.get_card(conn, cid)["stage"]["code"] == "cancel" and point_arrival.state(conn, cid)["none"]
    assert counted == [] and fees(conn) == set()                                 # the whole count skipped


def test_the_refusal_after_the_move_keeps_the_cancel_and_says_why(tmp_path, monkeypatch):
    """The check before the move passed, the mark itself refused: the order stays cancelled, the message says the mark was not set."""
    from tires_sync import point_arrival
    conn, cid, cancel = route_order(tmp_path, monkeypatch)
    close(conn, "2026-11-30", "2026-12-06")
    monkeypatch.setattr(point_arrival, "none_refusal", lambda *a, **k: None)
    shown = cancel()
    assert "Отметка «шины не приезжали» не поставлена" in shown and "закрыт: отметка «шины не приезжали»" in shown
    assert orders.get_card(conn, cid)["stage"]["code"] == "cancel" and not point_arrival.state(conn, cid)["none"]
    assert fees(conn) == {("order:%d" % cid, "2026-12-02", 300.0)}


# ---- «Какая точка передала клиента» of a sold order; «Вернуть на ОТХ», «Новый клиент» (the audit 2026-12-04) -----------------------------

def sold_handed(conn):
    """An order «Передал ПВЗ» sold on 02.12 (its issue 300 ₽ to its point on 02.12), a second point to name as the one that handed it."""
    from tires_sync import order_points
    cid = order(conn)
    other = order_points.save_point(conn, {"name": "Альфа"})
    orders.update_card(conn, cid, {"source": "pvz"}, NOW, "owner")
    assert orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner") and live(conn, cid)[0]["day"] == "2026-12-02"
    return cid, other


def test_the_point_that_handed_the_client_of_a_closed_sale_is_not_changed(tmp_path):
    from tires_sync import order_report
    conn = order_db(tmp_path)
    cid, other = sold_handed(conn)
    was = fees(conn)
    close(conn, "2026-11-30", "2026-12-06")
    with pytest.raises(point_payouts.PayoutError, match="06.12.2026 закрыт: смена точки, передавшей клиента, по заказу №%d с датой 02.12"
                       ".*Корректировк.*Первый открытый день — 07.12.2026" % cid):
        point_payouts.set_source_point(conn, cid, str(other), "", "2026-12-08T10:00:00", "owner")
    conn.commit()
    assert order_report.source_point(conn, cid) is None and fees(conn) == was                # no bonus of the handoff appeared
    assert not [e for e in orders.list_events(conn, cid) if "передала точка" in e["text"]]


def test_the_point_that_handed_the_client_is_taken_off_a_closed_sale_neither(tmp_path):
    from tires_sync import order_report
    conn = order_db(tmp_path)
    cid, other = sold_handed(conn)
    assert point_payouts.set_source_point(conn, cid, str(other), "", "2026-12-03T10:00:00", "owner")
    conn.commit()
    was = fees(conn)
    assert ("order:%d" % cid, "2026-12-02", 200.0) in was                                     # the bonus of the handoff, 02.12
    close(conn, "2026-11-30", "2026-12-06")
    with pytest.raises(point_payouts.PayoutError, match="закрыт: смена точки, передавшей клиента"):
        point_payouts.set_source_point(conn, cid, "", str(other), "2026-12-08T10:00:00", "owner")
    conn.commit()
    assert order_report.source_point(conn, cid) == other and fees(conn) == was


def test_the_point_that_handed_the_client_in_an_open_period_as_before(tmp_path):
    from tires_sync import order_report
    conn = order_db(tmp_path)
    cid, other = sold_handed(conn)
    close(conn, "2026-11-16", "2026-11-22")                                     # a period is closed, the sale of 02.12 is not in it
    assert point_payouts.set_source_point(conn, cid, str(other), "", "2026-12-08T10:00:00", "owner")
    conn.commit()
    assert order_report.source_point(conn, cid) == other
    assert ("order:%d" % cid, "2026-12-02", 200.0) in fees(conn)


def test_the_order_window_shows_the_refusal_of_the_handing_point(tmp_path, monkeypatch):
    from panel_helpers import login
    from tires_sync import order_report
    from tires_sync.panel import routes_orders
    monkeypatch.setattr(routes_orders, "local_iso", lambda: "2026-12-08T10:00:00")
    app = make_app(tmp_path)
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    cid, other = sold_handed(conn)
    close(conn, "2026-11-30", "2026-12-06")
    page = post(client, "/orders/%d/save" % cid, tok, source_point=str(other), source_point_was="")
    shown = client.get(page.headers["Location"]).get_data(as_text=True)
    assert "закрыт: смена точки, передавшей клиента" in shown and order_report.source_point(conn, cid) is None


def _came_to_oth(conn):
    from test_order_reserve import card_at, stage as rstage
    a = card_at(conn, "at_point", "2026-11-30T10:00:00")
    assert orders.move_card(conn, a, rstage(conn, "oth"), "2026-12-01T10:00:00", "o", changes={"cancel_reason": "Клиент не пришёл"})
    return a


@pytest.mark.parametrize("split", [False, True])
def test_the_tyres_given_back_to_oth_never_change_a_closed_fee(tmp_path, monkeypatch, split):
    """No refusal needed (the proof): «Вернуть на ОТХ» works only while the order that took the tyres is before «Заказ оформлен» — the chain
    of the tyres waits («к начислению», in no closed sum) before and after; a source with the return agreed refuses it by itself."""
    from test_order_reserve import db as reserve_db
    from tires_sync import oth_sale, oth_storage, point_arrival
    monkeypatch.setattr(oth_storage, "SPLIT", split)
    conn = reserve_db(tmp_path)
    a = _came_to_oth(conn)
    x = oth_storage.record_of(conn, a) or a
    b = orders.create_card(conn, dict(client_name="Пётр", client_phone="+7 900 555 66 77", point_id=orders.get_card(conn, a)["point_id"],
                                      delivery_date="2026-12-10"), "2026-12-02T09:00:00", "o", many_open=True)
    orders.add_item(conn, b, goods_id="1", name="Nokian 205/55 R16", brand_key="nokian", season="winter", diameter=16, territory="1",
                    qty=4, sale_unit=5000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, now="2026-12-02T09:00:00", author="o")
    assert oth_sale.take(conn, b, orders.get_card(conn, b)["items"][0]["id"], orders.get_card(conn, x)["items"][0]["id"],
                         "2026-12-02T10:00:00", "o") == 4
    close(conn, "2026-11-30", "2026-12-06")
    was, waits = fees(conn), [w["order"] for w in point_arrival.waiting(conn)]
    assert waits == [a]
    assert oth_sale.untake(conn, b, orders.get_card(conn, b)["items"][0]["id"], "2026-12-08T10:00:00", "o") == 4
    assert fees(conn) == was and [w["order"] for w in point_arrival.waiting(conn)] == waits


def test_a_new_client_on_the_tyres_of_oth_never_changes_a_closed_fee(tmp_path):
    """No refusal needed (the proof): «Новый клиент» works only on an order on «На ОТХ» with no sale — its chain waits before and after."""
    from test_order_reserve import db as reserve_db
    from tires_sync import oth_swap, point_arrival
    conn = reserve_db(tmp_path)
    a = _came_to_oth(conn)
    close(conn, "2026-11-30", "2026-12-06")
    was = fees(conn)
    assert [w["order"] for w in point_arrival.waiting(conn)] == [a]
    oth_swap.to_client(conn, a, "Пётр", "+7 900 555 66 77", "2026-12-08T10:00:00", "o")
    assert orders.get_card(conn, a)["stage"]["code"] == "at_point"
    assert fees(conn) == was and [w["order"] for w in point_arrival.waiting(conn)] == [a]


def test_the_handing_point_of_an_open_day_never_moves_a_kpi_premium_of_a_later_closed_week(tmp_path):
    """The review of #181: the KPI premiums of a month run by the days of the sales — the order X sold on 02.12 (open) made the 10th order
    of the point, its premium falls on 10.12 in the closed week 08–14 (a week closed «через дырку»): refused, though no day of X is closed."""
    from test_point_income import handed
    from test_point_kpi import clients
    conn = order_db(tmp_path)
    cid, other = sold_handed(conn)
    clients(conn, other, 9, first=100, pieces=3, day="2026-12-10")                  # 9 handed orders, 27 tyres: no premium yet
    was = fees(conn, "2026-12-16")
    assert not [k for k in was if k[0].startswith("kpi:")]
    close(conn, "2026-12-08", "2026-12-14")
    with pytest.raises(point_payouts.PayoutError, match="закрыт: смена точки, передавшей клиента, по заказу №%d с датой 10.12" % cid):
        point_payouts.set_source_point(conn, cid, str(other), "", "2026-12-16T10:00:00", "owner")
    conn.commit()
    assert fees(conn, "2026-12-16") == was
