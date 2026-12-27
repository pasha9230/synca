"""«Сняли с кассы» не больше «К выплате» (the owner 2026-12-27): «было → станет» on an example. Юнона is owed 1 550 ₽: takes 500 (К выплате
1 550 → 1 050), then the rest 1 050 (→ 0); 1 ₽ more is refused; the same press sent twice writes one withdrawal; a cancel gives the sum back
to «К выплате» and takes it out of the DDS; the other point is never touched. Made-up data only."""
from __future__ import annotations

import pytest

from test_point_income import NOW, TODAY, base, db

from tires_sync import finance_ledger, form_once, point_cash, point_payouts


def due(conn, pid):
    return point_payouts.balance(conn, pid, TODAY)["total"]


def paid(conn, pid):
    return round(sum(p["amount"] for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == pid), 2)


def test_part_then_the_whole_then_nothing_more(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    other = due(conn, b)
    assert (due(conn, a), paid(conn, a)) == (1550, 0)
    point_cash.add(conn, a, "2026-12-14", 500, "", NOW, "gamma", today=TODAY)
    assert (due(conn, a), paid(conn, a)) == (1050, 500)                            # было 1 550 → стало 1 050; ДДС: выплата 500
    point_cash.add(conn, a, TODAY, 1050, "остаток", NOW, "gamma", today=TODAY)
    assert (due(conn, a), paid(conn, a)) == (0, 1550)                              # вся сумма: 1 050 → 0
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.add(conn, a, TODAY, 1, "", NOW, "gamma", today=TODAY)
    assert "к выплате 0 ₽" in str(err.value) and due(conn, a) == 0
    assert due(conn, b) == other and paid(conn, b) == 0                           # the other point untouched


def test_more_than_the_rest_is_refused_whole(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    point_cash.add(conn, a, TODAY, 1000, "", NOW, "gamma", today=TODAY)
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.add(conn, a, TODAY, 600, "", NOW, "gamma", today=TODAY)       # 550 left
    assert "не больше 550 ₽" in str(err.value)
    assert conn.execute("SELECT COUNT(*) FROM point_cash").fetchone()[0] == 1 and due(conn, a) == 550


def test_the_same_press_twice_writes_one(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    once = "0123456789abcdef0123456789abcdef"
    point_cash.add(conn, a, TODAY, 400, "", NOW, "gamma", today=TODAY, once=once)
    with pytest.raises(form_once.Repeated):
        point_cash.add(conn, a, TODAY, 400, "", NOW, "gamma", today=TODAY, once=once)
    assert conn.execute("SELECT COUNT(*) FROM point_cash").fetchone()[0] == 1 and due(conn, a) == 1150


def test_a_cancel_gives_the_sum_back_and_takes_it_out_of_the_dds(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    first = point_cash.add(conn, a, TODAY, 1550, "", NOW, "gamma", today=TODAY)
    assert (due(conn, a), paid(conn, a)) == (0, 1550)
    assert point_cash.cancel(conn, first["id"], "ошиблись суммой", NOW, "owner") == 1550
    assert (due(conn, a), paid(conn, a)) == (1550, 0)                             # 0 → 1 550 again, the DDS without it
    point_cash.add(conn, a, TODAY, 1550, "", NOW, "gamma", today=TODAY)            # the whole may be taken again
    assert due(conn, a) == 0


def test_a_debt_of_before_lets_nothing_be_taken(tmp_path, monkeypatch):
    conn = db(tmp_path)
    a, b = base(conn)
    monkeypatch.setattr(point_cash, "OVER", 3000.0)                                # the rule of before made a debt of 1 000
    point_cash.add(conn, a, TODAY, 2550, "", NOW, "gamma", today=TODAY)
    monkeypatch.setattr(point_cash, "OVER", 0.0)
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.add(conn, a, TODAY, 1, "", NOW, "gamma", today=TODAY)
    assert "долг точки 1 000 ₽" in str(err.value) and due(conn, a) == -1000
