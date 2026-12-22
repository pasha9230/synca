"""A driver's expense of a run (#325) in ДДС: it is paid from the driver's money, so it leaves the wallet where «Получатели денег» puts
his money (the same wallet his «Получено на карту», «Забрал у точки» and «Возместить водителю» use), not «Не указан». A driver bound to
nothing keeps «Не указан» (his money is there too); a row of a closed period stays as it was; Касса and «Деление прибыли» do not move.
Names and sums are made up."""
from __future__ import annotations

import pytest

from test_delivery import NOW, TODAY, assign, card, first_row, setup
from test_finance_split import setup as split_setup
from tires_sync import delivery, finance_ledger as fl, finance_split as fs, money_cash as mc, users

A, B = "2026-12-01", "2026-12-31"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def _expense_rows(conn):
    ids = {r[0] for r in conn.execute("SELECT expense_id FROM driver_expense")}
    return sorted((r for r in fl.entries(conn, A, B) if r["src"] == "expense" and r["id"] in ids), key=lambda r: r["id"])


def _bind(conn, driver, member_id):
    members = fs.settings(conn)["members"]
    fs.save_members(conn, [{"id": m["id"], "name": m["name"], "role": m["role"], "active": m["active"],
                            "logins": list(m["logins"]) + ([driver] if m["id"] == member_id else [])} for m in members], NOW, "owner")
    conn.commit()


def _balance(conn, wallet):
    rows = [r for r in fl.entries(conn, A, B) if r["in_dds"]]
    return round(sum(r["amount"] for r in rows if r["to"] == wallet) - sum(r["amount"] for r in rows if r["from"] == wallet), 2)


def _money(conn):
    split = fs.compute(conn, A, B)
    return (mc.kassa(conn, A, B)["after"], [(p["share"], p["back"], p["hand"], p["result"]) for p in split["people"]],
            split["expenses_total"], [r["amount"] for r in split["driver_refund"]])


def test_a_driver_bound_to_nothing_keeps_his_expense_in_not_named(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    delivery.add_expense(conn, "drv1", "fuel", "700", "own", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    assert [(r["from"], r["amount"]) for r in _expense_rows(conn)] == [(fl.NONE, 700.0)]


def test_the_expense_leaves_the_wallet_his_collected_money_lies_in(tmp_path):
    """Собрал 1 000 у клиента, заправился на 300 из собранных и на 200 из своих; потом водителя привязали к кошельку партнёра Б:
    его деньги в ДДС у Б — и расходы рейса тоже из кошелька Б, «Не указан» пуст."""
    app, owner, tok, conn, point = setup(tmp_path)
    a, b, v = split_setup(conn)
    order = card(conn, point=point, b2b=True)
    assign(owner, tok, [order])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, order))
    delivery.take_money(conn, "drv1", stop, "1000", "cash", "", TODAY, NOW, "drv1", "owner")
    delivery.add_expense(conn, "drv1", "fuel", "300", "collected", "", TODAY, NOW, "drv1", "owner")
    delivery.add_expense(conn, "drv1", "parking", "200", "own", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    before = _money(conn)
    _bind(conn, "drv1", b)
    after_bind = _money(conn)
    rows = _expense_rows(conn)
    assert [(r["from"], r["amount"]) for r in rows] == [("m:%d" % b, 300.0), ("m:%d" % b, 200.0)]
    assert _balance(conn, fl.NONE) == 0                                    # nothing of the driver is left in «Не указан»
    assert _balance(conn, "m:%d" % b) == 500.0                             # 1 000 taken − 300 − 200 spent
    assert after_bind[0] == before[0]                                       # Касса: Б is not a holder, nothing of Касса moved
    assert after_bind[2:] == before[2:]                                     # the expenses of the split and the refund to the driver: as before


def test_a_closed_period_keeps_its_result_and_the_expense_follows_the_wallet_like_his_other_rows(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    a, b, v = split_setup(conn)
    delivery.add_expense(conn, "drv1", "fuel", "700", "own", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    fs.close_period(conn, A, TODAY, NOW, "owner")
    conn.commit()
    stored = conn.execute("SELECT result_json FROM finance_period").fetchone()[0]
    _bind(conn, "drv1", b)
    assert [(r["from"], r["amount"]) for r in _expense_rows(conn)] == [("m:%d" % b, 700.0)]
    assert conn.execute("SELECT result_json FROM finance_period").fetchone()[0] == stored      # the closed period: not recounted


def test_a_driver_bound_later_to_the_holder_moves_nothing_of_kassa(tmp_path):
    """Водителя потом привязали к держателю активов (это Касса): его расходы рейса Кассу не уменьшают — как и раньше."""
    app, owner, tok, conn, point = setup(tmp_path)
    a, b, v = split_setup(conn)
    order = card(conn, point=point, b2b=True)
    assign(owner, tok, [order])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, order))
    delivery.take_money(conn, "drv1", stop, "1000", "cash", "", TODAY, NOW, "drv1", "owner")
    delivery.add_expense(conn, "drv1", "fuel", "300", "collected", "", TODAY, NOW, "drv1", "owner")
    delivery.add_expense(conn, "drv1", "parking", "200", "own", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    _bind(conn, "drv1", a)
    bound = mc.kassa(conn, A, B)["after"]
    conn.execute("DELETE FROM driver_expense")                              # the same rows as plain expenses of «Не указан» (master)
    conn.commit()
    assert [(r["from"]) for r in fl.entries(conn, A, B) if r["src"] == "expense"] == [fl.NONE, fl.NONE]
    assert mc.kassa(conn, A, B)["after"] == bound


def test_an_expense_with_its_wallet_chosen_by_hand_keeps_it(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    a, b, v = split_setup(conn)
    eid = delivery.add_expense(conn, "drv1", "fuel", "700", "own", "", TODAY, NOW, "drv1", "owner")
    conn.execute("UPDATE finance_expense SET wallet = ? WHERE id = ?", (fl.COMMON, eid))
    conn.commit()
    _bind(conn, "drv1", b)
    assert [(r["from"], r["amount"]) for r in _expense_rows(conn)] == [(fl.COMMON, 700.0)]
