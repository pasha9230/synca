"""«Продажи → B2B»: the money of a B2B client (b2b_money, the owner 2026-12-08): the payment of an order, the balance (an advance pays the
sold orders, the oldest first), the debt (sold unpaid − balance), the limit by the level or by hand, the refusal of a new order over the
limit, the office's list and analytics, «Финансы» untouched, the rights."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, post
from test_shop import page
from test_shop_cart import add, checkout, keys, shop
from test_b2b_clients import as_user
from tires_sync import b2b_money as bm, b2b_program as bp, orders, store, users

NOW = "2026-12-07T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def counted_from(conn, day="2026-12-01"):
    store.set_state(conn, bm.SINCE_KEY, day)


def order(conn, total=10000, pieces=4, created=NOW, login_="buyer", role="new"):
    """A bare order of the client's catalog on the stage of `role` with one line of `total` ₽."""
    orders.ensure_pipeline(conn, created)
    card_id = orders.create_card(conn, {"client_name": login_, "client_phone": "+7 900 000-00-01", "source": "shop"}, created, login_,
                                 require_contact=False, many_open=True)
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (?, 'g', 'x', ?, ?, 1)",
                 (card_id, pieces, total / pieces))
    stage = conn.execute("SELECT id FROM order_stage WHERE role = ? ORDER BY id LIMIT 1", (role,)).fetchone()
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage[0], card_id))
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, ?, ?, 'delivery', 'x')", (card_id, login_, created))
    conn.commit()
    return card_id


def make(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    counted_from(conn)
    return app, buyer, conn


def test_the_payment_of_an_order_and_its_status(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 10000, role="done")
    assert bm.order_pay(conn, o)["pay"] == "unpaid"
    bm.pay(conn, "buyer", o, {"amount": "4000", "source": "manual"}, NOW, "owner")
    got = bm.order_pay(conn, o)
    assert (got["pay"], got["paid"], got["due"], got["pay_word"]) == ("partial", 4000, 6000, "Оплачен частично")
    with pytest.raises(bm.MoneyError):
        bm.pay(conn, "buyer", o, {"amount": "7000"}, NOW, "owner")                  # more than is left
    with pytest.raises(bm.MoneyError):
        bm.pay(conn, "buyer", o, {"source": "balance"}, NOW, "owner")               # nothing on the balance
    bm.pay(conn, "buyer", o, {}, NOW, "owner")                                       # empty: the whole rest
    assert bm.order_pay(conn, o)["pay"] == "paid"
    with pytest.raises(bm.MoneyError):
        bm.pay(conn, "buyer", o, {}, NOW, "owner")
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_money'").fetchone()[0] == 2


def test_an_advance_pays_the_sold_orders_oldest_first_and_the_debt(tmp_path):
    app, buyer, conn = make(tmp_path)
    old = order(conn, 10000, role="done", created="2026-12-02T10:00:00")
    new = order(conn, 8000, role="shipped", created="2026-12-03T10:00:00")
    work = order(conn, 5000, role="new", created="2026-12-04T10:00:00")              # in work: no debt yet, never paid by the balance
    sm = bm.summary(conn, "buyer", "2026-12")
    assert (sm["debt"], sm["unpaid"], sm["balance"]) == (18000, 23000, 0)
    got = bm.deposit(conn, "buyer", {"amount": "15000"}, NOW, "owner", "2026-12-07")
    assert got["paid"] == [old, new]
    assert bm.order_pay(conn, old)["pay"] == "paid" and bm.order_pay(conn, new)["paid"] == 5000
    assert bm.order_pay(conn, work)["pay"] == "unpaid"
    sm = bm.summary(conn, "buyer", "2026-12")
    assert (sm["balance"], sm["debt"], sm["unpaid"]) == (0, 3000, 8000)
    bm.deposit(conn, "buyer", {"amount": "5000"}, NOW, "owner", "2026-12-07")       # 3 000 pays «new», 2 000 stays
    sm = bm.summary(conn, "buyer", "2026-12")
    assert (sm["balance"], sm["debt"]) == (2000, 0)


def test_a_cancelled_order_owes_nothing_and_old_orders_are_not_debts(tmp_path):
    app, buyer, conn = make(tmp_path)
    order(conn, 9000, role="cancel")
    order(conn, 7000, role="done", created="2026-11-20T10:00:00")                    # before «Считать с»
    sm = bm.summary(conn, "buyer", "2026-12")
    assert sm["debt"] == 0 and sm["unpaid"] == 0


def test_undo_and_withdraw(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 10000, role="done")
    bm.deposit(conn, "buyer", {"amount": "4000"}, NOW, "owner")
    entry = conn.execute("SELECT id FROM b2b_money WHERE kind = 'deposit'").fetchone()[0]
    with pytest.raises(bm.MoneyError):
        bm.undo(conn, "buyer", entry, "ошибка", NOW, "owner")                        # its money already paid the order
    pay_id = conn.execute("SELECT id FROM b2b_money WHERE kind = 'balance_pay'").fetchone()[0]
    with pytest.raises(bm.MoneyError):
        bm.undo(conn, "buyer", pay_id, "", NOW, "owner")                             # the reason is needed
    bm.undo(conn, "buyer", pay_id, "не та оплата", NOW, "owner")
    assert bm.balance(conn, "buyer") == 4000 and bm.order_pay(conn, o)["pay"] == "unpaid"
    with pytest.raises(bm.MoneyError):
        bm.withdraw(conn, "buyer", {"amount": "5000", "comment": "возврат"}, NOW, "owner")
    bm.withdraw(conn, "buyer", {"amount": "1000", "comment": "возврат клиенту"}, NOW, "owner")
    assert bm.balance(conn, "buyer") == 3000


def test_the_limit_by_the_level_or_by_hand(tmp_path):
    app, buyer, conn = make(tmp_path)
    assert bm.limit_of(conn, "buyer", "2026-12")["sum"] == 120000                    # no «Продаёт»: the first level, «Старт»
    bp.set_models(conn, "buyer", {"sells": "1"}, NOW, "owner")
    bp.set_pin(conn, "buyer", "flagman", "договор", "2026-12", NOW, "owner")
    assert bm.limit_of(conn, "buyer", "2026-12")["sum"] == 450000
    assert bm.set_limit(conn, "buyer", "50000", NOW, "owner")
    assert bm.limit_of(conn, "buyer", "2026-12") == {"sum": 50000, "manual": True, "level": "flagman"}
    assert bm.set_limit(conn, "buyer", "", NOW, "owner") and bm.limit_of(conn, "buyer", "2026-12")["sum"] == 450000


def test_the_limit_refuses_a_new_order_only_when_switched_on(tmp_path):
    app, buyer, conn = make(tmp_path)
    bm.set_limit(conn, "buyer", "30000", NOW, "owner")
    order(conn, 25000, role="done")
    assert bm.refusal(conn, "buyer", 10000, "2026-12") is None                       # off by default
    bm.save_settings(conn, {"on": "1", "limit_start": "120000", "limit_partner": "200000", "limit_key": "300000",
                            "limit_flagman": "450000"}, NOW, "owner")
    assert bm.refusal(conn, "buyer", 5000, "2026-12") is None                        # 25 000 + 5 000 = the limit: ok
    got = bm.refusal(conn, "buyer", 6000, "2026-12")
    assert got["text"] == bm.REFUSE and got["debt"] == 25000 and got["left"] == 5000
    bm.deposit(conn, "buyer", {"amount": "25000"}, NOW, "owner")
    assert bm.refusal(conn, "buyer", 30000, "2026-12") is None


def test_the_shop_refuses_the_order_over_the_limit(tmp_path):
    app, buyer, conn = make(tmp_path)
    bm.save_settings(conn, {"on": "1", "limit_start": "1000", "limit_partner": "200000", "limit_key": "300000",
                            "limit_flagman": "450000"}, NOW, "owner")
    add(buyer, keys(page(buyer))[0], qty="1")
    before = conn.execute("SELECT COUNT(*) FROM shop_order").fetchone()[0]
    r = checkout(buyer)
    html = r.get_data(as_text=True) if r.status_code != 302 else page(buyer, r.headers["Location"])
    assert conn.execute("SELECT COUNT(*) FROM shop_order").fetchone()[0] == before
    assert bm.REFUSE in html and "data-limit-window" in html and "Мои заказы" in html


def test_the_client_sees_its_payments_balance_and_limit(tmp_path):
    app, buyer, conn = make(tmp_path)
    add(buyer, keys(page(buyer))[0], qty="1")
    r = checkout(buyer)
    order_id = int(re.search(r"/shop/orders/(\d+)", r.headers["Location"]).group(1))
    conn.execute("UPDATE shop_order SET created_at = ? WHERE order_id = ?", (NOW, order_id))
    conn.commit()
    listing = page(buyer, "/shop/orders")
    assert 'data-pay="%d"' % order_id in listing and "Не оплачен" in listing
    bm.pay(conn, "buyer", order_id, {"amount": "100"}, NOW, "owner")
    assert "Оплачен частично" in page(buyer, "/shop/orders/%d" % order_id)
    bm.deposit(conn, "buyer", {"amount": "5000"}, NOW, "owner")
    cab = page(buyer, "/shop/profile").replace(" ", " ").replace(" ", " ")
    assert "data-shop-money" in cab and re.search(r"data-money-balance>5 000", cab)
    for leak in ("12345", "закупк"):
        assert leak not in cab


def test_finance_is_not_touched(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 10000, role="done")
    tables = ("finance_auto", "finance_op", "finance_expense", "sale")
    before = [conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in tables]
    bm.deposit(conn, "buyer", {"amount": "10000"}, NOW, "owner")
    bm.pay(conn, "buyer", order(conn, 3000, role="done"), {}, NOW, "owner")
    assert [conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in tables] == before
    assert bm.order_pay(conn, o)["pay"] == "paid"


def test_the_office_list_card_analytics(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 10000, pieces=4, role="done")
    order(conn, 6000, pieces=2, role="new")
    bm.pay(conn, "buyer", o, {"amount": "4000"}, NOW, "owner", "2026-12-07")
    owner = app.test_client()
    tok = login(owner)
    listing = page(owner, "/b2b")
    assert "Долг" in listing and "Лимит" in listing and "Баланс" in listing
    row = re.search(r'data-client="buyer".*?</tr>', listing, re.S).group(0)
    assert "6 000" in row.replace(" ", " ").replace(" ", " ")
    debtors = page(owner, "/b2b?debt=1")
    assert 'data-client="buyer"' in debtors
    bm.deposit(conn, "buyer", {"amount": "6000"}, NOW, "owner")
    assert 'data-client="buyer"' not in page(owner, "/b2b?debt=1")
    card = page(owner, "/b2b/c/buyer/money")
    assert "Оплаты и авансы" in card and "Зачислить" in card and "№%d" % o in card
    a = page(owner, "/b2b/analytics?from=2026-12-01&to=2026-12-31").replace(" ", " ").replace(" ", " ")
    assert re.search(r"data-total-sum>16 000", a) and re.search(r"data-total-paid>10 000", a)
    assert post(owner, "/b2b/c/buyer/money/deposit", tok, amount="500").status_code == 302 and bm.balance(conn, "buyer") == 500
    assert post(owner, "/b2b/c/buyer/money/limit", tok, limit="70000").status_code == 302
    assert bm.limit_of(conn, "buyer", "2026-12")["sum"] == 70000
    assert post(owner, "/b2b/credit", tok, on="1", limit_start="120000", limit_partner="200000", limit_key="300000",
                limit_flagman="450000", since="2026-12-01").status_code == 302 and bm.settings(conn)["on"]
    journal = page(owner, "/b2b/c/buyer/journal")
    assert "зачислен аванс" in journal and "лимит долга" in journal


@pytest.mark.parametrize("role", ["partner", "chats", "client"])
def test_the_partner_looks_nobody_else(tmp_path, role):
    app, buyer, conn = make(tmp_path)
    if role != "client":
        users.add_user(conn, "who", "длинный-пароль-1", NOW, role=role)
    other = as_user(app, conn, "buyer" if role == "client" else "who")
    pages = ("/b2b/c/buyer/money", "/b2b/analytics")
    assert [other.get(u).status_code for u in pages] == ([200] * 2 if role == "partner" else [403] * 2)
    o = order(conn, 1000, role="done")
    for url, data in (("/b2b/c/buyer/money/deposit", {"amount": "100"}), ("/b2b/c/buyer/money/pay/%d" % o, {}),
                      ("/b2b/c/buyer/money/limit", {"limit": "1"}), ("/b2b/credit", {"on": "1"})):
        assert other.post(url, data=dict(data, csrf="tok")).status_code == 403, url
    assert bm.balance(conn, "buyer") == 0 and bm.order_pay(conn, o)["pay"] == "unpaid"


def test_a_cancelled_or_deleted_paid_order_shows_the_overpayment_and_returns_it(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 10000, role="done")
    bm.pay(conn, "buyer", o, {}, NOW, "owner")
    cancel = conn.execute("SELECT id FROM order_stage WHERE role = 'cancel'").fetchone()[0]
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (cancel, o))
    conn.commit()
    sm = bm.summary(conn, "buyer", "2026-12")
    assert sm["over"] == 10000 and sm["debt"] == 0
    assert bm.refund(conn, "buyer", o, NOW, "owner") == 10000
    assert bm.balance(conn, "buyer") == 10000 and bm.summary(conn, "buyer", "2026-12")["over"] == 0
    with pytest.raises(bm.MoneyError):
        bm.refund(conn, "buyer", o, NOW, "owner")
    gone = order(conn, 3000, role="done")
    bm.pay(conn, "buyer", gone, {"source": "balance"}, NOW, "owner")
    conn.execute("DELETE FROM order_card WHERE id = ?", (gone,))                    # deleted: its payment does not vanish
    conn.commit()
    assert bm.summary(conn, "buyer", "2026-12")["over"] == 3000
    owner = app.test_client()
    tok = login(owner)
    assert "data-overpaid" in page(owner, "/b2b/c/buyer/money")
    assert post(owner, "/b2b/c/buyer/money/refund/%d" % gone, tok).status_code == 302 and bm.balance(conn, "buyer") == 10000


def test_a_failed_payment_writes_nothing(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 1000, role="done")
    before = conn.execute("SELECT COUNT(*) FROM b2b_money").fetchone()[0]
    with pytest.raises(bm.MoneyError):
        bm.pay(conn, "buyer", o, {"amount": "5000"}, NOW, "owner")
    assert conn.execute("SELECT COUNT(*) FROM b2b_money").fetchone()[0] == before and not conn.in_transaction


def test_a_payment_given_back_to_the_balance_is_never_counted_twice(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 1000, role="done")
    bm.deposit(conn, "buyer", {"amount": "1000"}, NOW, "owner")                    # pays the order from the balance
    cancel = conn.execute("SELECT id FROM order_stage WHERE role = 'cancel'").fetchone()[0]
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (cancel, o))
    conn.commit()
    bm.refund(conn, "buyer", o, NOW, "owner")
    assert bm.balance(conn, "buyer") == 1000
    pay_id = conn.execute("SELECT id FROM b2b_money WHERE kind = 'balance_pay'").fetchone()[0]
    assert bm.undo(conn, "buyer", pay_id, "ошибка", NOW, "owner")["refunds"] == 1    # the payment and its return: one operation
    assert bm.balance(conn, "buyer") == 1000                                          # the advance once, never 2 000
    a = bm.analytics(conn, "2026-12-01", "2026-12-31")
    assert a["total"]["paid"] == 0


def test_the_deposit_form_refuses_a_day_before_dds_and_says_why(tmp_path):
    """Аудит 14.12: «Зачислить аванс» с датой раньше начала учёта ДДС — отказ в форме, ничего не записано; поле «Дата» с min/max."""
    import json
    from tires_sync import finance_dds
    app, buyer, conn = make(tmp_path)                                          # the panel's clock of these tests: 2026-10-07
    store.set_state(conn, finance_dds.SETTINGS_KEY, json.dumps({"auto_from": "2026-10-01"}))
    conn.commit()
    owner = app.test_client()
    tok = login(owner)
    card = page(owner, "/b2b/c/buyer/money")
    assert re.search(r'name="day" value="[\d-]+" max="[\d-]+" min="2026-10-01"', card)
    r = post(owner, "/b2b/c/buyer/money/deposit", tok, amount="500", day="2026-09-20")
    assert r.status_code == 302 and bm.balance(conn, "buyer") == 0
    assert "раньше 01.10.2026" in page(owner, "/b2b/c/buyer/money")
    r = post(owner, "/b2b/c/buyer/money/deposit", tok, amount="500", day="2999-01-01")
    assert r.status_code == 302 and bm.balance(conn, "buyer") == 0


def _close(conn, start, end):
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?, ?, '{}', ?, 'owner')",
                 (start, end, NOW))
    conn.commit()


def test_a_closed_period_refuses_the_money_of_the_client_and_names_the_first_open_day(tmp_path):
    """Аудит 14.12: аванс, оплата и возврат датой в закрытом периоде — отказ (закрытый ДДС не меняется), назван первый открытый день;
    ничего не записано; дата в открытом периоде проходит; суммы ДДС до = после."""
    import json
    from tires_sync import finance_dds
    app, buyer, conn = make(tmp_path)
    store.set_state(conn, finance_dds.SETTINGS_KEY, json.dumps({"auto_from": "2026-11-01"}))
    o = order(conn, 10000)                                                               # not sold yet: the advance stays on the balance
    bm.deposit(conn, "buyer", {"amount": "1000", "day": "2026-12-02"}, NOW, "owner")     # dated before the close: kept as it was
    _close(conn, "2026-12-01", "2026-12-05")
    before = (bm.dds_rows(conn, "2026-11-01"), bm.balance(conn, "buyer"), conn.execute("SELECT COUNT(*) FROM b2b_money").fetchone()[0])
    for call in (lambda: bm.deposit(conn, "buyer", {"amount": "500", "day": "2026-12-03"}, NOW, "owner"),
                 lambda: bm.withdraw(conn, "buyer", {"amount": "100", "comment": "возврат", "day": "2026-12-05"}, NOW, "owner"),
                 lambda: bm.pay(conn, "buyer", o, {"amount": "100", "day": "2026-12-01"}, NOW, "owner")):
        with pytest.raises(bm.MoneyError) as err:
            call()
        assert err.value.field == "day" and "закрыт" in str(err.value) and "06.12.2026" in str(err.value)
    entry = conn.execute("SELECT id FROM b2b_money WHERE kind = 'deposit'").fetchone()[0]
    with pytest.raises(bm.MoneyError) as err:                                            # its row of ДДС lies in the closed period
        bm.undo(conn, "buyer", entry, "ошибка", NOW, "owner")
    assert "закрыт" in str(err.value)
    assert (bm.dds_rows(conn, "2026-11-01"), bm.balance(conn, "buyer"), conn.execute("SELECT COUNT(*) FROM b2b_money").fetchone()[0]) == before
    bm.pay(conn, "buyer", o, {"amount": "100", "day": "2026-12-06"}, NOW, "owner")        # the first open day: written
    assert bm.order_pay(conn, o)["paid"] == 100 and bm.balance(conn, "buyer") == 1000
