"""The owner's answers of 2026-12-10 on «Пункт выдачи» of a B2B partner: the buyer's cash lies at the partner («Наличные за выдачу»: the sale
is written, the cash row of ДДС is the points' one, «Получено» moves it, «Оставил себе» = «Сняли с кассы»; never twice in ДДС), the tab
«На ОТХ» and «Передал курьеру ТК» of «Выдача» as at our points."""
from __future__ import annotations

import pytest

from panel_helpers import login, post
from test_shop import page
from test_b2b_money import make
from test_b2b_income import _today, pickup, token
from test_vk_commands import _card
from test_finance_split import setup
from tires_sync import b2b_cash, b2b_money, finance_dds, orders, point_cash, users

NOW = "2026-12-10T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def given_out(buyer, conn, pid):
    card = _card(conn, pid, code="at_point")
    tok = token(page(buyer, "/shop/issue?tab=here"), card, "issued")
    post(buyer, "/shop/issue/%d/issued" % card, "tok", token=tok, tab="here", confirm="yes")
    assert orders.get_card(conn, card)["stage"]["code"] == "done"
    return card


def test_the_cash_lies_at_the_partner_until_received(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    card = given_out(buyer, conn, pid)
    rows = [r for r in finance_dds.wanted(conn)["rows"].values() if r["order_id"] == card]
    cash = [r for r in rows if r["key"].endswith(":cash")]
    assert len(cash) == 1 and cash[0]["amount"] == 20000                           # the sale's cash: one row, the points' wallet
    due = b2b_cash.owed_of(conn, "buyer")
    assert (due["cash"], due["due"]) == (20000, 20000)
    point_cash.add(conn, pid, "2026-12-10", 400, "вознаграждение", NOW, "buyer", "2026-12-10")      # its fee kept from the till
    conn.commit()
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 19600
    with pytest.raises(b2b_cash.CashError):
        b2b_cash.receive(conn, "buyer", "20000", "", "2026-12-10", "", NOW, "owner")    # more than owed
    owner = app.test_client()
    tok = login(owner)
    html = page(owner, "/b2b/c/buyer/money")
    assert "Наличные за выдачу" in html and "data-cash-due" in html and "Наличные за выдачу" in page(owner, "/b2b")
    assert "партнёр должен" in page(owner, "/b2b/c/buyer")
    setup(conn)                                                                    # the participants of «Раздел прибыли»
    wallet = b2b_cash.wallets(conn)[0]["key"]
    r = post(owner, "/b2b/cash/received", tok, login="buyer", amount="19600", wallet=wallet, back="/b2b/c/buyer/money")
    assert r.status_code == 302 and b2b_cash.owed_of(conn, "buyer")["due"] == 0
    ops = conn.execute("SELECT kind, amount, wallet_from, wallet_to FROM finance_op WHERE deleted_at = ''").fetchall()
    assert ops == [("transfer", 19600.0, "points", wallet)]                          # a move of the cash, no new income
    cid = b2b_cash.received(conn, "buyer")[0]["id"]
    post(owner, "/b2b/cash/undo/%d" % cid, tok, login="buyer", back="/b2b/c/buyer/money")
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 19600
    assert conn.execute("SELECT COUNT(*) FROM finance_op WHERE deleted_at = ''").fetchone()[0] == 0


def test_the_partner_keeps_its_fee_from_the_cash(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    given_out(buyer, conn, pid)
    assert "Наличные покупателей" in page(buyer, "/shop/income?tab=income")
    post(buyer, "/shop/income/cash", "tok", day="2026-12-10", amount="400")
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 19600


def test_oth_tab_and_the_courier(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    card = _card(conn, pid, code="at_point")
    tok = token(page(buyer, "/shop/issue?tab=here"), card, "refuse")
    post(buyer, "/shop/issue/%d/refuse" % card, "tok", token=tok, tab="here", reason="size")
    assert orders.get_card(conn, card)["stage"]["code"] == "oth"
    assert 'data-issue-card="%d"' % card in page(buyer, "/shop/issue?tab=oth")
    assert "На ОТХ" in page(buyer, "/shop/issue")


def test_hands_over_only_with_the_switch(tmp_path):
    app, buyer, conn = make(tmp_path)
    from tires_sync import b2b_program as bp, b2b_referral as br
    from test_b2b_program import FORM_ON
    bp.save_settings(conn, FORM_ON, NOW, "owner")
    assert not br.may_hand(conn, "buyer")
    bp.set_models(conn, "buyer", {"hands": "1"}, NOW, "owner")
    assert br.may_hand(conn, "buyer")


def test_a_transfer_deleted_in_finance_is_no_more_received(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    given_out(buyer, conn, pid)
    setup(conn)
    from tires_sync import finance_ledger as fl
    b2b_cash.receive(conn, "buyer", "5000", b2b_cash.wallets(conn)[0]["key"], "2026-12-10", "", NOW, "owner")
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 15000
    fl.delete_op(conn, b2b_cash.received(conn, "buyer")[0]["op_id"], NOW, "owner")
    conn.commit()
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 20000                       # the money is not in ДДС: not received
    with pytest.raises(b2b_cash.CashError):
        b2b_cash.receive(conn, "buyer", "20001", b2b_cash.wallets(conn)[0]["key"], "2026-12-10", "", NOW, "owner")


def test_the_cash_goes_to_the_common_cash_by_default(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    given_out(buyer, conn, pid)
    keys = [w["key"] for w in b2b_cash.wallets(conn)]
    assert keys[0] == "common" and "points" not in keys and "none" not in keys and "supplier" not in keys
    with pytest.raises(b2b_cash.CashError):
        b2b_cash.receive(conn, "buyer", "1000", "none", "2026-12-10", "", NOW, "owner")          # «Не указан»: refused
    owner = app.test_client()
    tok = login(owner)
    assert 'value="common" selected>Общая касса' in page(owner, "/b2b/c/buyer/money")
    post(owner, "/b2b/cash/received", tok, login="buyer", amount="20000", wallet="common", back="/b2b/c/buyer/money")
    assert conn.execute("SELECT wallet_from, wallet_to, amount FROM finance_op").fetchall() == [("points", "common", 20000.0)]
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 0
