"""«Сняли с кассы» together with «Учесть в следующем периоде» (2026-12-27): a withdrawal is a payment, never an accrual, so the late sum of a
closed period, the closed count and the profit do not move by it, and the point's balance does not move by the correction."""
from __future__ import annotations

import pytest

from tires_sync import finance_ledger, finance_split as fs, point_cash, point_payouts
from test_points_after_close import NEXT, NOW, WEEK, accrue, world  # noqa: F401  (a fixture)

GENERAL_EZH = False
TODAY = NOW[:10]


def test_a_withdrawal_and_the_late_accrual_are_counted_once_each(world):  # noqa: F811
    conn, _client, period = world
    a = conn.execute("SELECT id FROM point WHERE name = 'Точка-1'").fetchone()[0]

    def due():
        return point_payouts.balance(conn, a, TODAY)["total"]

    def state():
        return (fs.get_period(conn, period)["result"], round(sum(x["net"] for x in fs.compute(conn, *NEXT)["accounts"]), 2))
    base, (closed, net) = due(), state()
    accrue(conn, 200)
    assert due() == base + 200 and [x["amount"] for x in fs.points_late(conn)] == [200]
    with pytest.raises(point_payouts.PayoutError):
        point_cash.add(conn, a, TODAY, base + 200.01, "", NOW, "m", today=TODAY)
    with pytest.raises(point_payouts.PayoutError):
        point_cash.add(conn, a, WEEK[1], 1, "", NOW, "m", today=TODAY)                # a day of the closed period
    took = point_cash.add(conn, a, TODAY, base + 200, "", NOW, "m", today=TODAY)
    conn.commit()
    assert due() == 0 and [x["amount"] for x in fs.points_late(conn)] == [200] and state() == (closed, net)
    fs.count_points_late(conn, period, 200, NOW, "owner")
    assert due() == 0 and fs.points_late(conn) == [] and state() == (closed, round(net - 200, 2))
    paid = [p["amount"] for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == a]
    assert paid == [base + 200]                                                        # the correction is no payment of ДДС
    point_cash.cancel(conn, took["id"], "ошибка", NOW, "owner")
    conn.commit()
    assert due() == base + 200 and fs.points_late(conn) == [] and state() == (closed, round(net - 200, 2))
    assert not [p for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == a]
