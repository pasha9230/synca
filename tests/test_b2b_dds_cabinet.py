"""The owner's answers of 2026-12-09: a B2B payment comes into ДДС on the day the office marked it, into the wallet chosen then, and the
order's sale is no longer counted as cash (never twice); an overpayment goes back to the balance by itself; merged orders keep their debt
and payments; the first month is «Старт»; «Мой уровень», the progress and «Передать клиента» in the cabinet while the programs are on."""
from __future__ import annotations

import pytest

from tires_sync import b2b_money as bm, b2b_program as bp, finance_ledger as fl, store
from test_finance_dds import DEC, base, order, stage, wallets_of
from test_finance_split import NOW

PAY_NOW = "2026-12-10T12:00:00"     # the money is written after its day (a day in the future is refused, 2026-12-14)


def shop(conn, oid, login="buyer", day="2026-12-03"):
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, ?, ?, 'delivery', 'x')", (oid, login, day + "T09:00:00"))
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (?, 'g', 'x', 4, 2500, 1750)", (oid,))
    store.set_state(conn, bm.SINCE_KEY, "2026-12-01")
    conn.commit()


def test_a_b2b_payment_comes_into_dds_on_its_day_and_wallet_and_the_sale_is_not_cash(tmp_path, monkeypatch):
    """B2B-заказ 10 000 продан 03.12 (закупка 7 000). Было бы: наличные у точек 10 000. Стало: наличных нет; аванс 6 000 (05.12, кошелёк А)
    и «оплачен отдельно» 4 000 (06.12, наличные у точек) — пришло ровно 10 000, закупка — долг поставщику как раньше."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    shop(conn, 1)
    r = fl.dds(conn, *DEC)
    assert r["total"]["in"] == 0 and wallets_of(r)["points"]["end"] == 0           # sold, not paid yet: no money
    assert r["supplier"]["bought"] == 7000
    wallet_a = "m:%d" % a
    bm.deposit(conn, "buyer", {"amount": "6000", "day": "2026-12-05", "wallet": wallet_a}, PAY_NOW, "owner")   # pays the order from the balance
    assert bm.order_pay(conn, 1)["paid"] == 6000
    bm.pay(conn, "buyer", 1, {"amount": "4000", "day": "2026-12-06", "wallet": "points"}, PAY_NOW, "owner")
    r = fl.dds(conn, *DEC)
    w = wallets_of(r)
    assert (r["total"]["in"], w[wallet_a]["end"], w["points"]["end"]) == (10000, 6000, 4000)
    autos = {(e["article"], e["amount"], e["day"]) for e in fl.entries(conn, *DEC) if e["src"] == "auto"}
    assert ("Аванс B2B-клиента", 6000, "2026-12-05") in autos and ("Оплата B2B-заказа", 4000, "2026-12-06") in autos
    assert not any(a_ == "Наличные на точке" for a_, _x, _d in autos)
    # undone payment: its money leaves ДДС; a return to the client goes out of its wallet
    pid = conn.execute("SELECT id FROM b2b_money WHERE kind = 'pay'").fetchone()[0]
    bm.undo(conn, "buyer", pid, "ошибка", NOW, "owner")
    assert fl.dds(conn, *DEC)["total"]["in"] == 6000


def test_a_not_b2b_order_is_counted_as_before(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    store.set_state(conn, bm.SINCE_KEY, "2026-12-01")
    assert wallets_of(fl.dds(conn, *DEC))["points"]["end"] == 10000


def test_an_overpayment_goes_back_to_the_balance_by_itself(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    shop(conn, 1)
    bm.pay(conn, "buyer", 1, {"wallet": "points"}, PAY_NOW, "owner")
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = 1", (stage(conn, "cancel"),))
    conn.commit()
    assert bm.settle_all(conn, NOW, "2026-12-07") == 0
    assert bm.balance(conn, "buyer") == 10000 and bm.summary(conn, "buyer", "2026-12")["over"] == 0


def test_merged_orders_keep_their_debt_and_payments(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, code="new")
    shop(conn, 1)
    bm.pay(conn, "buyer", 1, {"amount": "3000", "wallet": "points", "day": "2026-12-04"}, PAY_NOW, "owner")
    order(conn, 2, code="new")
    shop(conn, 2)
    order(conn, 3, sale=20000, cost=14000)                                            # the merged order, not of the catalog itself
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (3, 'g', 'x', 8, 2500, 1750)")
    mid = conn.execute("INSERT INTO order_merge (into_order, at, author) VALUES (3, ?, 'owner')", (NOW,)).lastrowid
    for src in (1, 2):
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, "cancel"), src))
        conn.execute("INSERT INTO order_merge_source (merge_id, order_id, stage_id) VALUES (?, ?, ?)", (mid, src, stage(conn, "new")))
    conn.commit()
    rows = bm.orders(conn, "buyer")
    assert [(o["id"], o["paid"], o["due"], o["ids"]) for o in rows] == [(3, 3000, 17000, [1, 2, 3])]
    assert bm.summary(conn, "buyer", "2026-12")["debt"] == 17000 and bm.summary(conn, "buyer", "2026-12")["over"] == 0
    assert bm.pay_words(conn, "buyer") == {1: "Оплачен частично", 2: "Оплачен частично", 3: "Оплачен частично"}
    bm.pay(conn, "buyer", 2, {"wallet": "points", "day": "2026-12-05"}, PAY_NOW, "owner")                   # a merged order's number pays the order it lives in
    assert bm.order_pay(conn, 3)["pay"] == "paid"
    r = fl.dds(conn, *DEC)
    assert r["total"]["in"] == 20000 and wallets_of(r)["points"]["end"] == 20000     # 3 000 + 17 000 paid, the sale not counted again


def test_the_first_month_is_start():
    assert bp.DEFAULTS["first"] == "start"


def test_the_cabinet_shows_my_level_and_hand_over_while_the_programs_are_on(tmp_path):
    from test_shop import make_shop, page
    from test_b2b_program import FORM_ON
    app, buyer, conn, _ = make_shop(tmp_path)
    html = page(buyer, "/shop/profile")
    assert "data-shop-level" not in html and "data-shop-referral" not in html            # off: nothing
    bp.save_settings(conn, dict(FORM_ON, first="start"), NOW, "owner")                     # on, no tick on the client
    html = page(buyer, "/shop/profile")
    assert "data-shop-level" in html and "Мой уровень" in html and "Старт" in html and "До «Партнёр»" in html
    assert "data-shop-referral" not in html                                                # the owner 2026-12-10: only with «Передаёт клиентов»
    bp.set_models(conn, "buyer", {"hands": "1"}, NOW, "owner")
    html = page(buyer, "/shop/profile")
    assert "data-shop-referral" in html and "Передать клиента" in html
    assert "Скидка от рекомендованной" not in html.split("data-shop-level")[1].split("</section>")[0]   # no «Продаёт»: no discount


def test_wallet_must_be_known(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    with pytest.raises(bm.MoneyError):
        bm.deposit(conn, "buyer", {"amount": "100", "wallet": "supplier"}, PAY_NOW, "owner")


def test_a_transfer_on_a_card_or_a_prepayment_pays_the_b2b_order_once(tmp_path, monkeypatch):
    """B2B-заказ 10 000 продан; перевод «Получено на карту» 4 000 (журнал). Заказ: оплачено 4 000, долг 6 000; приход в ДДС — 4 000, не 8 000."""
    from test_finance_dds import receipt
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    shop(conn, 1)
    receipt(conn, 1, 4000)
    assert (bm.order_pay(conn, 1)["paid"], bm.summary(conn, "buyer", "2026-12")["debt"]) == (4000, 6000)
    assert fl.dds(conn, *DEC)["total"]["in"] == 4000
    with pytest.raises(bm.MoneyError):
        bm.pay(conn, "buyer", 1, {"amount": "7000", "wallet": "points", "day": "2026-12-05"}, PAY_NOW, "owner")
    bm.pay(conn, "buyer", 1, {"wallet": "points", "day": "2026-12-05"}, PAY_NOW, "owner")       # the rest 6 000
    assert fl.dds(conn, *DEC)["total"]["in"] == 10000
    order(conn, 2, sale=10000, cost=7000, prepay=10000)                                       # a card's prepayment: one income
    shop(conn, 2)
    assert bm.order_pay(conn, 2)["pay"] == "paid" and fl.dds(conn, *DEC)["total"]["in"] == 20000


def test_the_money_of_an_unmerged_order_stays_with_the_client(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, code="new")
    shop(conn, 1)
    order(conn, 3, code="new")
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (3, 'g', 'x', 4, 2500, 1750)")
    mid = conn.execute("INSERT INTO order_merge (into_order, at, author) VALUES (3, ?, 'owner')", (NOW,)).lastrowid
    conn.execute("INSERT INTO order_merge_source (merge_id, order_id, stage_id) VALUES (?, 1, ?)", (mid, stage(conn, "new")))
    conn.commit()
    bm.pay(conn, "buyer", 1, {"amount": "3000", "wallet": "points", "day": "2026-12-04"}, PAY_NOW, "owner")    # written on the order 3
    conn.execute("UPDATE order_merge SET undone_at = ? WHERE id = ?", (NOW, mid))                          # «Разъединить»
    conn.commit()
    rows = {o["id"]: o for o in bm.orders(conn, "buyer")}
    assert rows[3]["paid"] == 3000 and rows[3]["over"] == 3000                     # the order is not the client's now: its money — back
    bm.settle_all(conn, NOW, "2026-12-07")
    assert bm.balance(conn, "buyer") == 3000 and bm.order_pay(conn, 1)["paid"] == 0


def test_a_prepayment_counts_as_dds_counts_it(tmp_path, monkeypatch):
    """Предоплата 15 000 при заказе 10 000 — оплачено 10 000 (не 15 000); отменённый заказ с предоплатой — ничего на баланс (в ДДС её нет)."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000, prepay=15000)
    shop(conn, 1)
    assert bm.order_pay(conn, 1)["paid"] == 10000 and bm.summary(conn, "buyer", "2026-12")["over"] == 0
    order(conn, 2, code="cancel", prepay=5000)
    shop(conn, 2)
    bm.settle_all(conn, NOW, "2026-12-07")
    assert bm.balance(conn, "buyer") == 0


def test_an_unmerged_order_brings_no_money_of_another_buyer(tmp_path, monkeypatch):
    from test_finance_dds import receipt
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, code="new")
    shop(conn, 1)
    order(conn, 3, code="new")
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (3, 'g', 'x', 4, 2500, 1750)")
    mid = conn.execute("INSERT INTO order_merge (into_order, at, author) VALUES (3, ?, 'owner')", (NOW,)).lastrowid
    conn.execute("INSERT INTO order_merge_source (merge_id, order_id, stage_id) VALUES (?, 1, ?)", (mid, stage(conn, "new")))
    conn.commit()
    bm.pay(conn, "buyer", 1, {"amount": "1000", "wallet": "points", "day": "2026-12-04"}, PAY_NOW, "owner")
    conn.execute("UPDATE order_merge SET undone_at = ? WHERE id = ?", (NOW, mid))
    conn.commit()
    receipt(conn, 3, 5000)                                                          # another buyer paid the order 3 on a card
    rows = {o["id"]: o for o in bm.orders(conn, "buyer")}
    assert rows[3]["paid"] == 1000 and rows[3]["over"] == 1000


def test_a_wrong_payment_of_a_cancelled_order_is_undone_with_its_return_and_stays_undone(tmp_path, monkeypatch):
    """Оплата 10 000 по ошибке, заказ отменён, тик вернул 10 000 на баланс. «Отменить оплату» снимает и оплату, и возврат; тик потом
    ничего не возвращает; в ДДС прихода нет (сторно той же записи)."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    shop(conn, 1)
    bm.pay(conn, "buyer", 1, {"wallet": "points", "day": "2026-12-04"}, PAY_NOW, "owner")
    assert fl.dds(conn, *DEC)["total"]["in"] == 10000
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = 1", (stage(conn, "cancel"),))
    conn.commit()
    bm.settle_all(conn, NOW, "2026-12-05")
    assert bm.balance(conn, "buyer") == 10000
    pid = conn.execute("SELECT id FROM b2b_money WHERE kind = 'pay'").fetchone()[0]
    with pytest.raises(bm.MoneyError):
        bm.undo(conn, "buyer", pid, "", NOW, "owner")                                # the reason is needed
    got = bm.undo(conn, "buyer", pid, "оплата по ошибке", NOW, "owner")
    assert got["refunds"] == 1 and bm.balance(conn, "buyer") == 0
    bm.settle_all(conn, NOW, "2026-12-06")
    assert bm.balance(conn, "buyer") == 0 and bm.order_pay(conn, 1)["paid"] == 0
    assert fl.dds(conn, *DEC)["total"]["in"] == 0
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_money_undo'").fetchone()[0] == 1


def test_the_undo_is_refused_when_the_returned_money_paid_another_order(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    shop(conn, 1)
    bm.pay(conn, "buyer", 1, {"wallet": "points", "day": "2026-12-04"}, PAY_NOW, "owner")
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = 1", (stage(conn, "cancel"),))
    order(conn, 2, sale=10000, cost=7000)
    shop(conn, 2)
    bm.settle_all(conn, NOW, "2026-12-05")                                           # back to the balance, then it pays the order 2
    assert bm.order_pay(conn, 2)["pay"] == "paid" and bm.balance(conn, "buyer") == 0
    pid = conn.execute("SELECT id FROM b2b_money WHERE kind = 'pay'").fetchone()[0]
    with pytest.raises(bm.MoneyError):
        bm.undo(conn, "buyer", pid, "ошибка", NOW, "owner")
    assert conn.execute("SELECT COUNT(*) FROM b2b_money WHERE undone_at != ''").fetchone()[0] == 0     # nothing changed


def test_a_payment_date_is_not_before_dds_nor_in_the_future_old_rows_untouched(tmp_path, monkeypatch):
    """Аудит 14.12: дата аванса / оплаты отдельно / возврата клиенту — не раньше начала учёта ДДС (01.12) и не позже сегодня (10.12 МСК).
    Было: 25.11 записывалось и пропадало из ДДС, 20.12 уходило в будущий период. Стало: отказ с понятным текстом в поле «Дата»;
    оплата с баланса деньги не двигает — ей начало ДДС не мешает; старая запись 25.11 остаётся как была."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    conn.execute("INSERT INTO app_state (key, value) VALUES ('finance_dds_settings', '{\"auto_from\": \"2026-12-01\"}')")   # «Считать с» 01.12
    order(conn, 1, sale=10000, cost=7000)
    shop(conn, 1)
    wallet_a = "m:%d" % a
    conn.execute("INSERT INTO b2b_money (login, kind, amount, order_id, day, comment, at, author, wallet) "
                 "VALUES ('buyer', 'deposit', 500, NULL, '2026-11-25', 'старая', ?, 'owner', ?)", (NOW, wallet_a))
    conn.commit()
    for call in (lambda d: bm.deposit(conn, "buyer", {"amount": "1000", "day": d, "wallet": wallet_a}, PAY_NOW, "owner", "2026-12-10"),
                 lambda d: bm.pay(conn, "buyer", 1, {"amount": "1000", "day": d, "wallet": "points"}, PAY_NOW, "owner", "2026-12-10"),
                 lambda d: bm.withdraw(conn, "buyer", {"amount": "100", "day": d, "comment": "возврат", "wallet": wallet_a}, PAY_NOW, "owner",
                                       "2026-12-10")):
        with pytest.raises(bm.MoneyError, match="раньше 01.12.2026") as err:
            call("2026-11-30")
        assert err.value.field == "day"
        with pytest.raises(bm.MoneyError, match="позже сегодняшней"):
            call("2026-12-11")
    assert conn.execute("SELECT COUNT(*) FROM b2b_money").fetchone()[0] == 1                       # nothing written
    assert conn.execute("SELECT day, amount FROM b2b_money").fetchone() == ("2026-11-25", 500)    # the old row as it was
    bm.deposit(conn, "buyer", {"amount": "1000", "day": "2026-12-01", "wallet": wallet_a}, PAY_NOW, "owner", "2026-12-10")   # the bounds
    bm.pay(conn, "buyer", 1, {"amount": "1000", "day": "2026-12-10", "wallet": "points"}, PAY_NOW, "owner", "2026-12-10")    # themselves: ok
    assert bm._day("2026-11-30", "2026-12-10") == "2026-11-30"          # from the balance (no conn): no money moves, ДДС does not bound it
    assert bm._day("2026-11-20", "2026-11-25", conn) == "2026-11-20"    # ДДС not begun yet (today before 01.12): its opening balances hold it
    fl.dds(conn, *DEC)                                                   # ДДС refreshes its automatic rows
    autos = {(e["article"], e["amount"], e["day"]) for e in fl.entries(conn, *DEC) if e["src"] == "auto" and "B2B" in e["article"]}
    assert autos == {("Аванс B2B-клиента", 1000, "2026-12-01"), ("Оплата B2B-заказа", 1000, "2026-12-10")}
