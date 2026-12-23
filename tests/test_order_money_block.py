"""The block «Деньги» of the order's card (the owner 2026-12-23, plan «Навигация», step 1): always open above «Дополнительно», the sum / paid /
left and how it is paid; the prepayment's fields moved there from «Дополнительно» (the same names: the same logic); an ordinary order is paid
by itself at the issue — no button «Оплатили»; a B2B order sold and unpaid keeps its «Оплатил». The block only reads: the money, the rows
and ДДС are the same before and after. The names and the sums are made up."""
from __future__ import annotations

import re

import pytest

from panel_helpers import post
from test_entity_card import as_role, new_order, setup as catalog_setup
from test_finance_dds import DEC, base, order, receipt
from tires_sync import finance_dds as fd, finance_ledger as fl, order_money as om, users

MONEY_FIELDS = ("prepay", "prepay_amount", "prepay_way", "prepay_receiver", "prepay_partial")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def snapshot(conn):
    """Every row of every table: what «only reads» must leave as it was."""
    out = {}
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall():
        out[name] = conn.execute("SELECT * FROM \"%s\"" % name).fetchall()
    return out


def test_an_order_sold_at_the_point_is_paid_at_the_issue(tmp_path, monkeypatch):
    """Заказ 10 000 продан 03.12 на «Точка-1», перевод на карту 4 000: оплачено 10 000, осталось 0, при выдаче 6 000 — как в ДДС."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    receipt(conn, 1, 4000)
    fl.dds(conn, *DEC)                                                                 # its own rows written once
    dds = fl.dds(conn, *DEC)
    before = snapshot(conn)
    m = om.summary(conn, 1, 10000, True)
    assert (m["state"], m["paid"], m["rest"], m["at_issue"], m["sale"]["point"], m["sale"]["day"]) == ("sold", 10000, 0, 6000, "Точка-1", "2026-12-03")
    assert snapshot(conn) == before and fl.dds(conn, *DEC) == dds                     # read only: nothing written, ДДС the same
    cash = sum(r["amount"] for r in fd.wanted(conn)["rows"].values() if r["article"] == fd.ART_CASH)
    assert cash == m["at_issue"]                                                       # the same figure ДДС takes at the point


def test_an_open_order_with_a_prepayment_pays_the_rest_at_the_issue(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 2, code="new", prepay=3000)
    m = om.summary(conn, 2, 10000, True)
    assert (m["state"], m["prepay"], m["paid"], m["rest"]) == ("open", 3000, 3000, 7000)
    receipt(conn, 2, 5000)                                                             # more came on a card than the card's prepayment
    assert om.summary(conn, 2, 10000, True)["paid"] == 5000
    assert om.summary(conn, 2, 10000, False)["paid"] == 3000                           # no money right: only the card's prepayment


def test_a_closed_order_without_a_sale_is_no_debt(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 3, code="cancel")
    m = om.summary(conn, 3, 8000, True)
    assert (m["state"], m["rest"]) == ("closed", 0)


def block(page):
    return page[page.index("data-money-block"):page.index('<details class="owin-extra" data-remember="order-extra">')]


def test_the_block_is_open_above_the_extra_fields_and_holds_the_prepayment(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = new_order(owner, tok)
    before = snapshot(conn)
    page = owner.get("/orders/%d" % cid).get_data(as_text=True)
    after = snapshot(conn)
    assert [t for t in before if before[t] != after.get(t)] == ['app_state', 'order_event_seen']   # the look writes no money (only «seen»)
    money = block(page)
    extra = page[page.index('<details class="owin-extra" data-remember="order-extra">'):]
    extra = extra[:extra.index("</details>")]
    assert "<details" not in money and '<h2 class="owin-sec" id="ow-money-h">Деньги</h2>' in money
    for field in MONEY_FIELDS:                                                         # moved, never twice
        assert 'name="%s"' % field in money and 'name="%s"' % field not in extra, field
    assert "Предоплата" not in extra[:extra.index("</summary>")]                       # no badge of it in «Дополнительно» either
    assert "Оплатит при выдаче на точке" in money and "data-receiver-hint" in money
    assert "Оплатили" not in money and "data-money-b2b-paid" not in money             # an ordinary order: paid at the issue by itself
    assert re.search(r'data-money-total>[^<]*\d', money)


def test_the_prepayment_saved_from_the_block_is_the_same_as_before(tmp_path):
    """The fields kept their names: the same POST writes the same card as before the move."""
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = new_order(owner, tok)
    r = post(owner, "/orders/%d/save" % cid, tok, prepay=["1", ""], prepay_amount="2000", prepay_opts="1", prepay_way="cash",
             prepay_partial="1")
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    row = conn.execute("SELECT c.prepay, c.prepay_amount, p.way, p.full FROM order_card c JOIN order_prepay p ON p.order_id = c.id "
                       "WHERE c.id = ?", (cid,)).fetchone()
    assert tuple(row) == (1, 2000.0, "cash", 0)
    money = block(owner.get("/orders/%d" % cid).get_data(as_text=True))
    assert 'data-money-row="prepay"' in money and "наличными, оставил на точке" in money


def test_the_operator_and_the_point_see_the_block_without_the_money_of_the_business(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = new_order(owner, tok)
    chats = as_role(app, conn, "chats")
    money = block(chats.get("/orders/%d" % cid).get_data(as_text=True))
    assert "Деньги" in money and 'name="prepay"' in money and "data-money-refund" not in money


def test_an_order_merged_into_another_counts_there(tmp_path, monkeypatch):
    """Заказ 5 (предоплата 2 000, перевод 1 000) объединён в заказ 4 (не продан, 10 000): у 4 оплачено 2 000, осталось 8 000 — как ДДС
    сложит их при продаже; у 5 — «деньги там», без цифр."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 4, code="new")
    order(conn, 5, code="new", prepay=2000)
    receipt(conn, 5, 1000)
    conn.execute("INSERT INTO order_merge (id, into_order, at, author) VALUES (1, 4, '2026-12-03T12:00:00', 'o')")
    conn.execute("INSERT INTO order_merge_source (merge_id, order_id, stage_id) VALUES (1, 5, 1)")
    conn.commit()
    m = om.summary(conn, 4, 10000, True)
    assert (m["state"], m["prepay"], m["paid"], m["rest"]) == ("open", 2000, 2000, 8000)
    assert (om.summary(conn, 5, 0, True)["state"], om.summary(conn, 5, 0, True)["into"]) == ("merged", 4)


def test_a_closed_order_shows_only_what_is_not_given_back(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 6, code="cancel", prepay=3000)
    receipt(conn, 6, 3000)
    assert om.summary(conn, 6, 3000, True)["paid"] == 3000
    conn.execute("INSERT INTO money_refund (day, order_id, receiver, amount, created_at) VALUES ('2026-12-04', 6, 'anna', 3000, 'x')")
    conn.commit()
    m = om.summary(conn, 6, 3000, True)
    assert (m["state"], m["paid"], m["rest"]) == ("closed", 0, 0)                     # given back: no «Вернуть» more


def test_a_b2b_order_sold_and_unpaid_keeps_its_button_and_hides_its_money_from_the_operator(tmp_path):
    from panel_helpers import login
    from test_b2b_money import make, order as b2b_order
    from test_entity_card import as_role as role_client
    app, buyer, conn = make(tmp_path)
    o = b2b_order(conn, 10000, role="done")
    owner = app.test_client()
    login(owner)
    page = owner.get("/orders/%d" % o).get_data(as_text=True)
    money = block(page)
    assert "Заказ B2B-клиента" in money and "data-money-b2b-paid" in money and 'id="ow-b2b-paid"' in page
    assert re.search(r"data-money-rest class=\"text-err\">10\D000", money)
    chats = role_client(app, conn, "chats")
    money = block(chats.get("/orders/%d" % o).get_data(as_text=True))
    assert "оплаты клиента ведёт администратор" in money and "data-money-sum" not in money and "data-money-b2b-paid" not in money
