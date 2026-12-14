"""«Предоплата» of the card: who and how got it (a transfer on a card, cash at the point, the B2B balance) (the owner 2026-12-12); whole by
default, «Частичная оплата» with the client's debt, the rest confirmed at the issue; no «Списать КМ при выдаче» (the owner 2026-12-14).
ДДС counts every rouble once. The names and the sums are made up."""
from __future__ import annotations

from tires_sync import b2b_money as bm, finance, finance_dds as fd, finance_ledger as fl, order_prepay as op
from tires_sync import orders, store
from test_finance_dds import DEC, base, order, wallets_of

NOW = "2026-12-03T12:00:00"


def names(key):
    return {"anna": "Анна"}.get(key, key)


def apply(conn, oid, **form):
    return op.apply(conn, oid, form, NOW, "owner", NOW[:10], {"anna", "boris"}, names)


def test_a_transfer_on_a_card_is_one_row_of_finance_and_the_sale_brings_the_rest(tmp_path, monkeypatch):
    """Заказ 10 000, предоплата 4 000 переводом Анне (участник А). Было бы без способа: 4 000 в «Не указан». Стало: запись «Получено на
    карту» 4 000 Анне, кошелёк А 4 000, наличные у точки 6 000, всего пришло 10 000 — без двойного счёта."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000, prepay=4000)
    apply(conn, 1, prepay_way="card", prepay_receiver="anna", prepay_partial="1")
    rows = finance.list_receipts(conn, "2026-12-01", "2026-12-31")
    assert [(r["receiver"], r["amount"], r["order_id"], r["comment"]) for r in rows] == [("anna", 4000.0, 1, op.RECEIPT_COMMENT)]
    card = orders._row(conn, 1)
    assert (card["prepay"], card["prepay_amount"]) == (1, 4000.0) and "Оплачено" not in (card["comment"] or "")   # partial: no «Оплачено»
    r = fl.dds(conn, *DEC)
    w = wallets_of(r)
    assert (w["m:%d" % a]["end"], w["points"]["end"], r["total"]["in"]) == (4000, 6000, 10000)
    # pressed again: still one row; the sum changed in the card: our row follows
    apply(conn, 1, prepay_way="card", prepay_receiver="anna", prepay_partial="1")
    conn.execute("UPDATE order_card SET prepay_amount = 5000 WHERE id = 1")
    conn.commit()
    apply(conn, 1, prepay_way="card", prepay_receiver="anna", prepay_partial="1")
    assert [r["amount"] for r in finance.list_receipts(conn, "2026-12-01", "2026-12-31")] == [5000.0]
    assert wallets_of(fl.dds(conn, *DEC))["points"]["end"] == 5000
    # «Наличные — оставил на точке» instead: our row goes, the prepayment is the points' cash at the sale, still 10 000 in all
    apply(conn, 1, prepay_way="cash", prepay_partial="1")
    assert finance.list_receipts(conn, "2026-12-01", "2026-12-31") == []
    r = fl.dds(conn, *DEC)
    w = wallets_of(r)
    assert (w["m:%d" % a]["end"], w["points"]["end"], r["total"]["in"]) == (0, 10000, 10000)
    autos = {(e["article"], e["amount"]) for e in fl.entries(conn, *DEC) if e["src"] == "auto" and e["to"] == "points"}
    assert autos == {("Предоплата", 5000), ("Наличные на точке", 5000)}


def test_the_receiver_must_be_of_the_list_and_finance_rows_win(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, prepay=4000)
    import pytest
    with pytest.raises(op.PrepayError, match="Кто получил"):
        apply(conn, 1, prepay_way="card", prepay_receiver="stranger", prepay_partial="1")
    finance.add_receipt(conn, "2026-12-02", "anna", "1000", "1", "", NOW, "owner", {"anna"}, names)
    conn.commit()
    with pytest.raises(op.PrepayError, match="уже есть"):
        apply(conn, 1, prepay_way="card", prepay_receiver="boris", prepay_partial="1")
    assert op.get(conn, 1)["way"] == ""


def test_paid_in_full_takes_the_sum_of_the_order_and_the_sale_brings_nothing(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=8000, cost=5000, prepay=1)
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (1, 'g', 'x', 4, 2000, 1)")
    conn.commit()
    said = apply(conn, 1, prepay_way="card", prepay_receiver="anna")                # no «Частичная оплата»: the whole order
    assert "8000" in said and orders._row(conn, 1)["prepay_amount"] == 8000.0
    assert "Оплачено" in orders._row(conn, 1)["comment"]                             # paid in full: «Оплачено», as a receipt writes it
    r = fl.dds(conn, *DEC)
    w = wallets_of(r)
    assert (w["m:%d" % a]["end"], w["points"]["end"], r["total"]["in"]) == (8000, 0, 8000)


def test_untick_prepay_drops_our_row(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, prepay=4000)
    apply(conn, 1, prepay_way="card", prepay_receiver="anna", prepay_partial="1")
    conn.execute("UPDATE order_card SET prepay = 0, prepay_amount = 0 WHERE id = 1")
    conn.commit()
    apply(conn, 1)
    assert finance.list_receipts(conn, "2026-12-01", "2026-12-31") == []
    assert op.get(conn, 1)["way"] == "" and not op.get(conn, 1)["full"]


def b2b_order(conn, total=10000):
    store.set_state(conn, bm.SINCE_KEY, "2026-12-01")
    card_id = orders.create_card(conn, {"client_name": "buyer", "client_phone": "+7 900 000-00-01", "source": "shop"}, NOW, "buyer",
                                 require_contact=False, many_open=True)
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (?, 'g', 'x', 4, ?, 1)",
                 (card_id, total / 4))
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'buyer', ?, 'delivery', 'x')", (card_id, NOW))
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 3000 WHERE id = ?", (card_id,))
    conn.commit()
    return card_id


def test_a_b2b_prepayment_from_the_balance_is_its_payment_never_twice(tmp_path, monkeypatch):
    """Аванс клиента 10 000. Предоплата 3 000 «С баланса». Стало: баланс 7 000, заказ оплачен на 3 000 (не 6 000), в ДДС — только аванс."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    oid = b2b_order(conn)
    bm.deposit(conn, "buyer", {"amount": "10000", "wallet": "m:%d" % a}, NOW, "owner", NOW[:10])
    apply(conn, oid, prepay_way="balance", prepay_partial="1")
    assert bm.balance(conn, "buyer") == 7000
    got = bm.order_pay(conn, oid)
    assert (got["paid"], got["due"]) == (3000, 7000)
    apply(conn, oid, prepay_way="balance", prepay_partial="1")                                          # again: nothing more
    assert bm.balance(conn, "buyer") == 7000
    keys = set(fd.wanted(conn)["rows"])
    assert not any(k.startswith("o:%d:prepay" % oid) for k in keys)
    # the sum changed: the old payment is undone, the new one made
    conn.execute("UPDATE order_card SET prepay_amount = 4000 WHERE id = ?", (oid,))
    conn.commit()
    apply(conn, oid, prepay_way="balance", prepay_partial="1")
    assert bm.balance(conn, "buyer") == 6000 and bm.order_pay(conn, oid)["paid"] == 4000
    # «С баланса» for an order that is not a client's is refused
    order(conn, 50, prepay=1000)
    import pytest
    with pytest.raises(op.PrepayError, match="B2B"):
        apply(conn, 50, prepay_way="balance", prepay_partial="1")


def test_km_is_never_marked_by_the_prepayment_nor_the_issue(tmp_path):
    """«Списать КМ при выдаче» is gone (the owner 2026-12-14): a prepaid order issued keeps «Коды маркировки списаны» empty — the mark is
    «Списание КМ»'s only; even an old row with km_auto = 1 does nothing."""
    from test_order_autosale import db as adb, order as aorder, stage
    conn = adb(tmp_path)
    cid = aorder(conn)
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": "38400"}, NOW, "owner")
    apply(conn, cid, prepay_way="cash")
    conn.execute("UPDATE order_prepay SET km_auto = 1 WHERE order_id = ?", (cid,))
    conn.commit()
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    assert orders._row(conn, cid)["codes_written_off_at"] == ""
    assert not hasattr(op, "km_on_sold") and not hasattr(op, "KM_EVENT")


def test_the_card_shows_the_choice_to_the_owner(tmp_path):
    from datetime import datetime
    from panel_helpers import login, make_app, post
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 12, 9, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    cid = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+7 900 000-00-02"}, NOW, "o")
    client = app.test_client()
    tok = login(client)
    html = client.get("/orders/%d?tab=main" % cid).get_data(as_text=True)
    assert 'name="prepay_way"' in html and 'name="prepay_partial"' in html and "С баланса B2B" not in html
    assert "Списать КМ" not in html and "Оплачен полностью" not in html
    r = post(client, "/orders/%d/save" % cid, tok, prepay="1", prepay_amount="1500", prepay_opts="1", prepay_way="card",
             prepay_receiver="owner", prepay_partial="1")
    assert r.status_code == 302
    assert op.get(conn, cid)["way"] == "card" and not op.get(conn, cid)["full"]
    assert [x["amount"] for x in finance.list_receipts(conn, "2026-12-01", "2026-12-31")] == [1500.0]


def test_a_transfer_needs_its_receiver(tmp_path, monkeypatch):
    import pytest
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, prepay=4000)
    with pytest.raises(op.PrepayError, match="кто получил"):
        apply(conn, 1, prepay_way="card", prepay_receiver="", prepay_partial="1")
    assert finance.list_receipts(conn, "2026-12-01", "2026-12-31") == []


def test_a_balance_payment_undone_in_the_client_card_is_never_made_again_by_itself(tmp_path, monkeypatch):
    import pytest
    conn, a, b, v = base(tmp_path, monkeypatch)
    oid = b2b_order(conn)
    bm.deposit(conn, "buyer", {"amount": "10000", "wallet": "m:%d" % a}, NOW, "owner", NOW[:10])
    apply(conn, oid, prepay_way="balance", prepay_partial="1")
    bm.undo(conn, "buyer", op.get(conn, oid)["b2b_entry"], "ошибка", NOW, "owner")
    assert bm.balance(conn, "buyer") == 10000
    with pytest.raises(op.PrepayError, match="отменили"):
        apply(conn, oid, prepay_way="balance", prepay_partial="1")
    assert bm.balance(conn, "buyer") == 10000 and op.get(conn, oid)["way"] == ""
    with pytest.raises(op.PrepayError, match="меньше"):                            # the balance is checked before anything is undone
        conn.execute("UPDATE order_card SET prepay_amount = 20000 WHERE id = ?", (oid,))
        conn.commit()
        apply(conn, oid, prepay_way="balance", prepay_partial="1")


def test_a_refusal_of_finance_on_the_page_is_a_message_not_an_error(tmp_path, monkeypatch):
    from datetime import datetime
    from panel_helpers import login, make_app, post
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 12, 9, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    cid = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+7 900 000-00-02"}, NOW, "o")
    client = app.test_client()
    tok = login(client)
    monkeypatch.setattr(finance, "add_receipt", lambda *a, **k: (_ for _ in ()).throw(finance.FinanceError("период закрыт")))
    r = post(client, "/orders/%d/save" % cid, tok, prepay="1", prepay_amount="1500", prepay_opts="1", prepay_way="card",
             prepay_receiver="owner", prepay_partial="1")
    assert r.status_code == 302
    assert "период закрыт" in client.get(r.headers["Location"]).get_data(as_text=True)
