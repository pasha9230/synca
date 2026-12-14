"""«Предоплата» whole by default, «Частичная оплата» and the client's debt, the rest confirmed at the issue (order_prepay, the owner
2026-12-14). The names and the sums are made up."""
from __future__ import annotations

import re
from datetime import datetime

import pytest

from panel_helpers import login, make_app, post
from test_mypoint import manager
from test_order_partial import card as point_card, db as pdb, stage

from tires_sync import clients, finance, finance_dds as fd, order_prepay as op, orders, store
from tires_sync import order_points as points

NOW = "2026-12-10T15:00:00"


def names(key):
    return key


def apply(conn, oid, **form):
    return op.apply(conn, oid, form, NOW, "owner", NOW[:10], {"anna"}, names)


def setup(tmp_path, qty=4):
    conn = pdb(tmp_path)
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    return conn, pid, point_card(conn, pid, qty=qty)                       # 4 × 5 000 = 20 000, on «На точке»


def prepaid(conn, cid, amount, partial=True, way="cash"):
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": str(amount)}, NOW, "owner")
    apply(conn, cid, prepay_way=way, **({"prepay_partial": "1"} if partial else {}))


def test_a_whole_prepayment_is_the_sum_of_the_order_and_follows_it(tmp_path):
    conn, pid, cid = setup(tmp_path)
    prepaid(conn, cid, 1, partial=False)
    assert orders._row(conn, cid)["prepay_amount"] == 20000.0 and op.get(conn, cid)["full"]
    assert op.debts(conn, [cid]) == {}
    item = orders.get_card(conn, cid)["items"][0]["id"]
    orders.update_item(conn, item, "2", "5000", NOW, "owner")              # the order changed: 10 000
    assert op.follow(conn, cid, NOW, "owner", NOW[:10], {"anna"}, names)
    assert orders._row(conn, cid)["prepay_amount"] == 10000.0
    assert op.follow(conn, cid, NOW, "owner", NOW[:10], {"anna"}, names) is None    # nothing more to do


def test_a_whole_transfer_moves_its_receipt_with_the_order(tmp_path):
    conn, pid, cid = setup(tmp_path)
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": "1"}, NOW, "owner")
    apply(conn, cid, prepay_way="card", prepay_receiver="anna")
    assert [r["amount"] for r in finance.list_receipts(conn, "2026-12-01", "2026-12-31")] == [20000.0]
    item = orders.get_card(conn, cid)["items"][0]["id"]
    orders.update_item(conn, item, "3", "5000", NOW, "owner")
    op.follow(conn, cid, NOW, "owner", NOW[:10], {"anna"}, names)
    assert [r["amount"] for r in finance.list_receipts(conn, "2026-12-01", "2026-12-31")] == [15000.0]


def test_a_partial_prepayment_leaves_the_rest_as_the_clients_debt_until_the_issue(tmp_path):
    conn, pid, cid = setup(tmp_path)
    prepaid(conn, cid, 5000)
    assert op.debts(conn, [cid]) == {cid: 15000.0}
    assert op.rests(conn, [cid]) == {cid: {"prepay": 5000.0, "rest": 15000.0}}
    client_id = conn.execute("SELECT client_id FROM client_order WHERE order_id = ?", (cid,)).fetchone()[0]
    assert op.client_debt(conn, client_id) == {"total": 15000.0, "orders": [{"id": cid, "debt": 15000.0}]}
    # «Выполнено» without the rest confirmed: refused, nothing moved
    with pytest.raises(orders.OrderError, match="остаток 15 000"):
        orders.move_card(conn, cid, stage(conn, "done"), NOW, "o")
    assert orders.get_card(conn, cid)["stage"]["code"] == "at_point"
    assert orders.move_card(conn, cid, stage(conn, "done"), NOW, "o", rest_paid=True)
    assert op.debts(conn, [cid]) == {}
    assert any("Остаток 15 000 ₽ получен" in e["text"] for e in orders.list_events(conn, cid))


def test_the_sale_takes_the_rest_as_cash_at_the_point_money_before_after(tmp_path, monkeypatch):
    """Заказ 10 000, предоплата 4 000 наличными на точке, частичная. До правки (#279) и после: в ДДС «Предоплата» 4 000 + «Наличные на
    точке» 6 000 в «Наличные у точек», всего 10 000 — подтверждение остатка денег не добавляет."""
    from test_finance_dds import DEC, base, order, wallets_of
    from tires_sync import finance_ledger as fl
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000, prepay=4000)
    apply(conn, 1, prepay_way="cash", prepay_partial="1")
    r = fl.dds(conn, *DEC)
    assert (wallets_of(r)["points"]["end"], r["total"]["in"]) == (10000, 10000)
    autos = {(e["article"], e["amount"]) for e in fl.entries(conn, *DEC) if e["src"] == "auto" and e["to"] == "points"}
    assert autos == {("Предоплата", 4000), ("Наличные на точке", 6000)}
    assert op.debts(conn, [1]) == {}                                        # sold («Выполнено»): no debt


def test_old_orders_keep_their_sums(tmp_path):
    """До = после: старый заказ с «Оплачен полностью» (full = 1) остаётся полным с той же суммой; старый со вписанной суммой (строки нет)
    — частичная оплата, его сумма сама не меняется; сохранение карточки как её показывает окно сумм не трогает."""
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    old_full, old_part = point_card(conn, pid), point_card(conn, pid, name="Пётр", phone="+7 900 000 00 02")
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 20000 WHERE id = ?", (old_full,))
    conn.execute("INSERT INTO order_prepay (order_id, way, full, km_auto) VALUES (?, 'cash', 1, 1)", (old_full,))
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 3000 WHERE id = ?", (old_part,))
    conn.commit()
    office = app.test_client()
    tok = login(office)
    html = office.get("/orders/%d" % old_part).get_data(as_text=True)
    assert re.search(r'name="prepay_partial" value="1" checked', html) and "Долг клиента по заказу" in html
    assert not re.search(r'name="prepay_partial" value="1" checked', office.get("/orders/%d" % old_full).get_data(as_text=True))
    post(office, "/orders/%d/save" % old_part, tok, prepay="1", prepay_amount="3000", prepay_opts="1", prepay_way="", prepay_partial="1")
    post(office, "/orders/%d/save" % old_full, tok, prepay="1", prepay_amount="20000", prepay_opts="1", prepay_way="cash")
    assert orders._row(conn, old_part)["prepay_amount"] == 3000.0 and orders._row(conn, old_full)["prepay_amount"] == 20000.0
    assert op.debts(conn, [old_part, old_full]) == {old_part: 17000.0}
    # «Есть долг клиента» in «Заказы»; the client's debt in CRM
    page = office.get("/orders?view=list&debt=1").get_data(as_text=True)
    assert "Есть долг клиента" in page
    from tires_sync.panel.routes_orders import flag_ids
    assert flag_ids(conn, {"debt": "1"}) == {old_part}
    client_id = conn.execute("SELECT client_id FROM client_order WHERE order_id = ?", (old_part,)).fetchone()[0]
    assert "Долг клиента по заказам" in office.get("/clients/%d" % client_id).get_data(as_text=True)


def test_ticking_prepay_fills_the_sum_of_the_order(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    cid = point_card(conn, pid)
    office = app.test_client()
    tok = login(office)
    assert post(office, "/orders/%d/save" % cid, tok, prepay="1", prepay_amount="", prepay_opts="1", prepay_way="cash").status_code == 302
    assert orders._row(conn, cid)["prepay_amount"] == 20000.0 and op.get(conn, cid)["full"]
    empty = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+7 900 000-00-09"}, NOW, "o", many_open=True)
    post(office, "/orders/%d/save" % empty, tok, prepay="1", prepay_amount="", prepay_opts="1", prepay_way="")
    assert not orders._row(conn, empty)["prepay"]                           # no positions: «Частичная оплата» or positions first


def test_the_point_confirms_the_rest_or_nothing_is_issued(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    cid = point_card(conn, pid)
    prepaid(conn, cid, 5000)
    mine = manager(app, conn, pid)
    page = mine.get("/my-point?tab=here").get_data(as_text=True)
    assert "остаток 15" in page and "data-point-rest" in page
    assert "получили остаток от клиента?" in page and "Да, остаток получен — выдал" in page   # the window of the button says it too
    tok = "a" * 24
    asked = post(mine, "/my-point/%d/issued" % cid, "tok", token=tok, confirm="yes")
    assert asked.status_code == 200 and "data-issue-rest" in asked.get_data(as_text=True)
    assert orders.get_card(conn, cid)["stage"]["code"] == "at_point"
    done = post(mine, "/my-point/%d/issued" % cid, "tok", token=tok, confirm="yes", rest_paid="yes")
    assert done.status_code == 302 and orders.get_card(conn, cid)["stage"]["code"] == "done"


def test_the_office_move_asks_the_rest_first(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    cid = point_card(conn, pid)
    prepaid(conn, cid, 5000)
    office = app.test_client()
    tok = login(office)
    r = post(office, "/orders/%d/move" % cid, tok, stage_id=str(stage(conn, "done")))
    assert r.status_code == 302 and "/rest-confirm" in r.headers["Location"]
    assert orders.get_card(conn, cid)["stage"]["code"] == "at_point"
    window = office.get(r.headers["Location"]).get_data(as_text=True)
    assert "получили остаток от клиента" in window and 'name="rest_paid" value="yes"' in window
    post(office, "/orders/%d/move" % cid, tok, stage_id=str(stage(conn, "done")), rest_paid="yes")
    assert orders.get_card(conn, cid)["stage"]["code"] == "done"
    assert orders._row(conn, cid)["codes_written_off_at"] == ""            # no KM mark of its own


def test_a_vk_word_cannot_issue_an_order_with_a_debt(tmp_path):
    from tires_sync import order_manager as mgr
    conn, pid, cid = setup(tmp_path)
    prepaid(conn, cid, 5000)
    outcome, answer = mgr.apply(conn, orders.get_card(conn, cid), stage(conn, "done"), "менеджер Альфа", NOW, None)
    assert outcome.startswith("не выполнено") and "остаток" in answer
    assert orders.get_card(conn, cid)["stage"]["code"] == "at_point"


def test_a_b2b_catalog_order_owes_by_its_balance_not_cash_at_the_issue(tmp_path, monkeypatch):
    """Заказ каталога B2B-клиента: остаток — долг «Ждут оплаты» (баланс), а не наличные на выдаче: нет «долга клиента», нет вопроса."""
    from test_finance_dds import base
    from test_order_prepay import b2b_order
    conn, a, b, v = base(tmp_path, monkeypatch)
    oid = b2b_order(conn)                                                   # 10 000, предоплата 3 000
    assert op.debts(conn, [oid]) == {}


def test_a_refused_prepayment_gives_the_old_sum_back(tmp_path, monkeypatch):
    """Карточка: была частичная 5 000 наличными; «Частичная оплата» сняли, но финансы отказали — сумма остаётся 5 000 (ДДС не видит
    денег, которых не было)."""
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    cid = point_card(conn, pid)
    prepaid(conn, cid, 5000)
    office = app.test_client()
    tok = login(office)
    monkeypatch.setattr(finance, "add_receipt", lambda *a, **k: (_ for _ in ()).throw(finance.FinanceError("период закрыт")))
    post(office, "/orders/%d/save" % cid, tok, prepay="1", prepay_amount="5000", prepay_opts="1", prepay_way="card", prepay_receiver="owner")
    assert orders._row(conn, cid)["prepay_amount"] == 5000.0 and op.get(conn, cid)["way"] == "cash"
