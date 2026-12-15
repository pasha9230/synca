"""The owner's answers of 2026-12-14 on «Предоплата»: the operator's prepayment is whole by default, «Отправлен в ТК» asks no rest, the
prepayment over the tyres given in part goes to the rest, the transfers to the card of a B2B «Пункт выдачи» are its cash. The names and the
sums are made up."""
from __future__ import annotations

import re
from datetime import datetime

from panel_helpers import make_app, post
from test_order_partial import card as point_card, item, stage

from tires_sync import finance, finance_dds as fd, finance_ledger as fl, order_oth, order_partial, order_prepay as op, orders, store, users
from tires_sync import order_points as points

NOW = "2026-12-10T15:00:00"


def names(key):
    return key


def operator(app, conn):
    users.add_user(conn, "masha", "pass-word-1", NOW, role="chats")
    conn.commit()
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = "masha"
        session["epoch"] = store.get_session_epoch(conn, "masha")
        session["csrf"] = "tok"
    return client


def office_app(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 12, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    return app, conn, pid


# --- 1. the operator: whole by default, «Частичная оплата» his too ------------------------------------------------------------------------

def test_the_operators_prepayment_is_whole_by_default(tmp_path):
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)                                                     # 4 × 5 000 = 20 000
    masha = operator(app, conn)
    html = masha.get("/orders/%d" % cid).get_data(as_text=True)
    # the partial tick and, since 2026-12-15, the way and the receiver (obligatory: money without a receiver is not counted)
    assert 'name="prepay_part_opts"' in html and 'name="prepay_way"' in html and 'name="prepay_receiver"' in html
    assert post(masha, "/orders/%d/save" % cid, "tok", prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="", prepay_part_opts="1").status_code == 302
    assert orders._row(conn, cid)["prepay_amount"] == 20000.0 and op.get(conn, cid)["full"] and op.debts(conn, [cid]) == {}
    other = point_card(conn, pid, name="Пётр", phone="+7 900 000 00 02")
    post(masha, "/orders/%d/save" % other, "tok", prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="6000", prepay_part_opts="1", prepay_partial="1")
    assert orders._row(conn, other)["prepay_amount"] == 6000.0 and op.debts(conn, [other]) == {other: 14000.0}


def test_the_operator_keeps_the_way_the_owner_chose(tmp_path):
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": "1"}, NOW, "owner")
    op.apply(conn, cid, {"prepay_way": "card", "prepay_receiver": "anna"}, NOW, "owner", NOW[:10], {"anna"}, names)
    assert [r["amount"] for r in finance.list_receipts(conn, "2026-12-01", "2026-12-31")] == [20000.0]
    masha = operator(app, conn)
    assert not re.search(r'name="prepay_partial" value="1" checked', masha.get("/orders/%d" % cid).get_data(as_text=True))
    html = masha.get("/orders/%d" % cid).get_data(as_text=True)                   # the window shows the owner's choice: it is sent back
    assert '<option value="card" selected>' in html and '<option value="anna" selected>' in html
    post(masha, "/orders/%d/save" % cid, "tok", prepay="1", prepay_way="card", prepay_receiver="anna", prepay_how="1", prepay_amount="20000",
         prepay_part_opts="1", comment="позвонить")
    got = op.get(conn, cid)
    assert (got["way"], got["receiver"], got["full"]) == ("card", "anna", True)
    assert [r["amount"] for r in finance.list_receipts(conn, "2026-12-01", "2026-12-31")] == [20000.0]


def test_old_operator_orders_keep_their_sums(tmp_path):
    """До = после: заказ, где оператор раньше вписал сумму (строки order_prepay нет) — частичная оплата, сохранение окна как его
    показывает окно ничего не меняет; галочку «Предоплата» оператор снимает как раньше, записи «Финансов» не трогаются."""
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 3000 WHERE id = ?", (cid,))
    conn.commit()
    debts = op.debts(conn, [cid])
    masha = operator(app, conn)
    html = masha.get("/orders/%d" % cid).get_data(as_text=True)
    assert re.search(r'name="prepay_partial" value="1" checked', html)
    post(masha, "/orders/%d/save" % cid, "tok", prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000", prepay_part_opts="1", prepay_partial="1")
    assert orders._row(conn, cid)["prepay_amount"] == 3000.0 and op.debts(conn, [cid]) == debts == {cid: 17000.0}


# --- 2. «Отправлен в ТК»: no confirmation of the rest ----------------------------------------------------------------------------------------

def test_shipped_needs_no_confirmation_of_the_rest(tmp_path):
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": "5000"}, NOW, "owner")
    op.apply(conn, cid, {"prepay_way": "cash", "prepay_partial": "1"}, NOW, "owner", NOW[:10], set(), names)
    assert op.debts(conn, [cid]) == {cid: 15000.0}
    from tires_sync import order_intercity
    order_intercity.save(conn, cid, {"enabled": "1", "city": "Город", "carrier": order_intercity.CARRIERS[0], "track": "A-1"}, NOW, "owner")
    conn.commit()
    assert orders.move_card(conn, cid, stage(conn, "shipped"), NOW, "owner")         # no rest_paid: moved all the same
    assert orders.get_card(conn, cid)["stage"]["code"] == "shipped" and op.debts(conn, [cid]) == {}


# --- 3. a partial issue: the prepayment over the tyres given goes to the rest ---------------------------------------------------------------

def _dds(tmp_path, monkeypatch):
    from test_finance_dds import base
    conn, a, b, v = base(tmp_path, monkeypatch)
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    return conn, pid


def _money(conn):
    """The clients' money ДДС counts now: auto rows by article + the transfers on a card."""
    fd.refresh(conn)
    conn.commit()
    autos = [e for e in fl.entries(conn, "2026-12-01", "2026-12-31") if e["src"] == "auto" and e["kind"] == "income"]
    cards = [e for e in fl.entries(conn, "2026-12-01", "2026-12-31") if e["src"] == "receipt"]
    return round(sum(e["amount"] for e in autos) + sum(e["amount"] for e in cards), 2), autos, cards


def test_a_whole_cash_prepayment_is_split_and_counted_once(tmp_path, monkeypatch):
    """Заказ 20 000, предоплата полная 20 000 наличными. Клиент забрал 2 из 4: заказ — предоплата 10 000 (продажа 10 000, наличных к
    доплате нет); остаток — предоплата 10 000 «наличные», полная. Остаток продан с ОТХ: в ДДС ровно 20 000 — не больше и не меньше."""
    conn, pid = _dds(tmp_path, monkeypatch)
    a = point_card(conn, pid)
    orders.update_card(conn, a, {"prepay": "1", "prepay_amount": "1"}, NOW, "owner")
    op.apply(conn, a, {"prepay_way": "cash"}, NOW, "owner", NOW[:10], set(), names)
    assert orders._row(conn, a)["prepay_amount"] == 20000.0
    assert order_partial.why_not(conn, orders.get_card(conn, a)) is None              # allowed now
    n = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "менеджер")
    assert orders.get_card(conn, a)["stage"]["code"] == "done"
    assert orders._row(conn, a)["prepay_amount"] == 10000.0 and orders._row(conn, n)["prepay_amount"] == 10000.0
    assert orders._row(conn, n)["prepay"] and op.get(conn, n)["way"] == "cash" and op.get(conn, n)["full"]
    assert any("перенесено в заказ остатка №%d" % n in e["text"] for e in orders.list_events(conn, a))
    total, autos, _ = _money(conn)
    assert total == 10000 and {(e["article"], e["amount"]) for e in autos} == {("Предоплата", 10000)}
    outcome, answer, done = order_oth.sell(conn, orders.get_card(conn, n), "менеджер Альфа", "2026-12-12T15:00:00")
    assert done, answer
    total, autos, _ = _money(conn)
    assert total == 20000                                                           # the prepayment 20 000: once, all of it


def test_a_card_prepayment_splits_its_receipt(tmp_path, monkeypatch):
    """Перевод на карту 20 000 (одна запись «Получено на карту»): после частичной выдачи 3 из 4 — две записи того же дня и получателя,
    15 000 (заказ) + 5 000 (остаток); в ДДС 20 000, «переплаты» нет; после продажи остатка — те же 20 000."""
    conn, pid = _dds(tmp_path, monkeypatch)
    a = point_card(conn, pid)
    orders.update_card(conn, a, {"prepay": "1", "prepay_amount": "1"}, NOW, "owner")
    op.apply(conn, a, {"prepay_way": "card", "prepay_receiver": "anna"}, "2026-12-05T10:00:00", "owner", "2026-12-05", {"anna"}, names)
    n = order_partial.issue(conn, a, {item(conn, a): "3"}, NOW, "менеджер")
    got = sorted((r["order_id"], r["amount"], r["day"], r["receiver"]) for r in finance.list_receipts(conn, "2026-12-01", "2026-12-31"))
    assert got == [(a, 15000.0, "2026-12-05", "anna"), (n, 5000.0, "2026-12-05", "anna")]
    assert (orders._row(conn, a)["prepay_amount"], orders._row(conn, n)["prepay_amount"]) == (15000.0, 5000.0)
    assert op.get(conn, n)["way"] == "card" and op.get(conn, n)["receipt_id"]
    total, autos, cards = _money(conn)
    assert total == 20000 and autos == [] and not fd.wanted(conn)["overpaid"]
    order_oth.sell(conn, orders.get_card(conn, n), "менеджер Альфа", "2026-12-12T15:00:00")
    assert _money(conn)[0] == 20000


def test_a_partial_prepayment_below_the_tyres_given_moves_nothing(tmp_path, monkeypatch):
    """Предоплата 5 000 (частичная), клиент забрал 2 шины на 10 000: переносить нечего, остаток 5 000 подтверждается при выдаче."""
    conn, pid = _dds(tmp_path, monkeypatch)
    a = point_card(conn, pid)
    orders.update_card(conn, a, {"prepay": "1", "prepay_amount": "5000"}, NOW, "owner")
    op.apply(conn, a, {"prepay_way": "cash", "prepay_partial": "1"}, NOW, "owner", NOW[:10], set(), names)
    try:
        order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "менеджер")
        raise AssertionError("the rest was not confirmed")
    except order_partial.PartialError as err:
        assert "остаток 5 000" in str(err)
    assert orders.get_card(conn, a)["stage"]["code"] == "at_point" and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1
    n = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "менеджер", rest_paid=True)
    assert orders._row(conn, a)["prepay_amount"] == 5000.0 and not orders._row(conn, n)["prepay"]
    total, autos, _ = _money(conn)
    assert {(e["article"], e["amount"]) for e in autos} == {("Предоплата", 5000), ("Наличные на точке", 5000)}


def test_still_refused_from_the_balance_and_a_closed_receipt(tmp_path, monkeypatch):
    conn, pid = _dds(tmp_path, monkeypatch)
    a = point_card(conn, pid)
    orders.update_card(conn, a, {"prepay": "1", "prepay_amount": "1"}, NOW, "owner")
    op.apply(conn, a, {"prepay_way": "card", "prepay_receiver": "anna"}, "2026-12-02T10:00:00", "owner", "2026-12-02", {"anna"}, names)
    from test_finance_dds import close
    close(conn, "2026-12-01", "2026-12-07")
    assert "закрытом периоде" in order_partial.why_not(conn, orders.get_card(conn, a))
    b = point_card(conn, pid, name="Пётр", phone="+7 900 000 00 02")
    orders.update_card(conn, b, {"prepay": "1", "prepay_amount": "20000"}, NOW, "owner")
    conn.execute("INSERT INTO order_prepay (order_id, way, full) VALUES (?, 'balance', 1)", (b,))
    conn.commit()
    assert "баланса" in order_partial.why_not(conn, orders.get_card(conn, b))


# --- 4. a B2B «Пункт выдачи»: the transfers to its card are its cash ---------------------------------------------------------------------

def test_transfers_to_the_partners_card_count_as_its_cash(tmp_path, monkeypatch):
    """Заказ 20 000 выдан партнёром; клиент перевёл 5 000 на карту партнёра (по заказу) и 3 000 без заказа. Наличные 15 000 + переводы
    8 000 = долг 23 000; «Получено» 23 000 → 0."""
    from test_b2b_income import _today, pickup
    from test_b2b_money import make
    from test_b2b_partner_cash import given_out
    from test_finance_split import setup
    from tires_sync import b2b_cash
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    card = given_out(buyer, conn, pid)
    key = "point:%d" % pid
    finance.add_receipt(conn, "2026-12-10", key, "5000", str(card), "", NOW, "owner", {key}, names)
    finance.add_receipt(conn, "2026-12-10", key, "3000", "", "", NOW, "owner", {key}, names)
    conn.commit()
    due = b2b_cash.owed_of(conn, "buyer")
    assert (due["cash"], due["card"], due["due"]) == (15000, 8000, 23000)
    setup(conn)
    wallet = b2b_cash.wallets(conn)[0]["key"]
    b2b_cash.receive(conn, "buyer", "23000", wallet, "2026-12-10", "", NOW, "owner")
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 0
    from test_b2b_partner_cash import NOW as _n  # noqa: F401
    from panel_helpers import login
    owner = app.test_client()
    login(owner)
    assert "data-cash-card" in owner.get("/b2b/c/buyer/money").get_data(as_text=True)


def test_refused_when_the_card_and_its_transfer_differ(tmp_path, monkeypatch):
    """Перевод исправили в «Финансах» на 15 000, в карточке осталось 20 000: делить нечего достоверно — отказ, ничего не меняется."""
    conn, pid = _dds(tmp_path, monkeypatch)
    a = point_card(conn, pid)
    orders.update_card(conn, a, {"prepay": "1", "prepay_amount": "1"}, NOW, "owner")
    op.apply(conn, a, {"prepay_way": "card", "prepay_receiver": "anna"}, NOW, "owner", NOW[:10], {"anna"}, names)
    conn.execute("UPDATE finance_card_receipt SET amount = 15000")
    conn.commit()
    assert "не совпадает" in order_partial.why_not(conn, orders.get_card(conn, a))
