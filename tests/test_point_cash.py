"""«Сняли с кассы» (ТЗ стр. 107, the owner 2026-12-08): the point writes a day and any sum, «К выплате» falls at once; no more than «К выплате»
(the owner 2026-12-27; a debt made before, below 0, is covered by the next accruals — the tests make one with OVER); the office confirms or cancels
with a reason; a closed period refuses; the DDS reads it as a payment to the point. Made-up data only."""
from __future__ import annotations

import pytest

from panel_helpers import post
from test_mypoint import manager
from test_point_income import NOW, TODAY, base, db, panel, sell, switch
from test_payout_adjust_simple import _close_finance

from tires_sync import finance_ledger, point_cash, point_payouts, users


def _due(conn, pid):
    return point_payouts.balance(conn, pid, TODAY)["total"]


def test_a_withdrawal_lowers_the_balance_at_once_and_is_a_payment_of_its_day(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    before = _due(conn, a)
    assert before == 1550
    done = point_cash.add(conn, a, "2026-12-14", 500, "  на сдачу ", NOW, "gamma", today=TODAY)
    conn.commit()
    assert done["total"] == 1050 and _due(conn, a) == 1050
    assert _due(conn, b) == point_payouts.balance(conn, b, TODAY)["total"]                    # the other point untouched
    pays = [p for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == a]
    assert [(p["day"], p["amount"]) for p in pays] == [("2026-12-14", 500)]                   # the DDS: a payment to the point on its day
    row = point_cash.listing(conn, "2026-12-01", TODAY, a)[0]
    assert (row["comment"], row["state"], row["settled"]) == ("на сдачу", "wait", False)
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'point_cash'").fetchone()[0] == 1


def test_more_than_owed_is_refused(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    conn.execute("INSERT INTO app_state (key, value) VALUES ('point_cash_over', '3000.0')")    # the threshold of before: not read
    conn.commit()
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.add(conn, a, TODAY, 1550.01, "", NOW, "gamma", today=TODAY)              # 1 550 + 1 коп.
    assert "не больше 1 550 ₽" in str(err.value)
    assert not conn.execute("SELECT COUNT(*) FROM point_cash").fetchone()[0] and _due(conn, a) == 1550
    point_cash.add(conn, a, TODAY, 1550, "", NOW, "gamma", today=TODAY)                       # exactly «К выплате»: allowed
    conn.commit()
    assert _due(conn, a) == 0
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.add(conn, a, TODAY, 1, "", NOW, "gamma", today=TODAY)
    assert "к выплате 0 ₽" in str(err.value)
    with pytest.raises(point_payouts.PayoutError):
        point_cash.add(conn, b, TODAY, _due(conn, b) + 0.01, "", NOW, "gamma", today=TODAY)
    for bad in (0, -5, "x"):
        with pytest.raises(point_payouts.PayoutError):
            point_cash.add(conn, b, TODAY, bad, "", NOW, "gamma", today=TODAY)
    with pytest.raises(point_payouts.PayoutError):
        point_cash.add(conn, b, "2026-12-16", 1, "", NOW, "gamma", today=TODAY)              # a day after today


def test_the_debt_is_covered_by_the_next_accruals(tmp_path, monkeypatch):
    monkeypatch.setattr(point_cash, "OVER", 3000.0)                                           # a debt made before 2026-12-27
    conn = db(tmp_path)
    a, b = base(conn)
    point_cash.add(conn, a, TODAY, 2550, "", NOW, "gamma", today=TODAY)
    conn.commit()
    debt = point_payouts.balance(conn, a, TODAY)
    assert (debt["total"], debt["cash"], debt["due"]) == (-1000, -2550, 1550)
    sell(conn, 9, a, day=TODAY)                                                               # a new issue: +300 ₽
    sell(conn, 10, a, day=TODAY)
    conn.commit()
    assert _due(conn, a) == -400
    for n in (11, 12):
        sell(conn, n, a, day=TODAY)
    conn.commit()
    assert _due(conn, a) == 200                                                               # the debt is covered, the point is owed again


def test_the_settle_of_the_office_nets_the_withdrawal(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    cash = point_cash.add(conn, a, TODAY, 500, "", NOW, "gamma", today=TODAY)
    conn.commit()
    found = point_payouts.close_preview(conn, TODAY, a, TODAY)
    assert found["amount"] == 1050                                                            # the closing pays only the rest
    point_payouts.close_period(conn, TODAY, a, "2026-12-15T13:00:00", "owner", {a: 1050}, today=TODAY)
    conn.commit()
    assert _due(conn, a) == 0
    assert sum(p["amount"] for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == a) == 1550   # paid in all: no double
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.cancel(conn, cash["id"], "ошибка", NOW, "owner")
    assert "сначала отмените" in str(err.value)
    point_payouts.cancel_close(conn, point_payouts.last_close(conn, a)["id"], "2026-12-15T14:00:00", "owner")
    conn.commit()
    assert _due(conn, a) == 1050                                                              # the closing cancelled: the withdrawal stays
    assert point_cash.cancel(conn, cash["id"], "ошибка", NOW, "owner") == 500
    conn.commit()
    assert _due(conn, a) == 1550


def test_unsettle_of_a_withdrawal_only_takes_back_the_settle(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    cash = point_cash.add(conn, a, TODAY, 500, "", NOW, "gamma", today=TODAY)
    conn.commit()
    item = "cash:%d" % cash["id"]
    with pytest.raises(point_payouts.PayoutError):
        point_payouts.unsettle(conn, a, item, NOW, "owner")
    with pytest.raises(point_payouts.PayoutError):                                           # alone: nothing to net it against
        point_payouts.settle(conn, [(a, item)], "2026-10-23", TODAY, "2026-12-15T13:00:00", "owner", today=TODAY)
    with pytest.raises(point_payouts.PayoutError):                                           # «Вернуть в долг» skips the withdrawal itself
        point_payouts.unsettle_many(conn, [(a, item)], NOW, "owner")
    point_payouts.settle(conn, [(a, item), (a, "order:1")], "2026-10-23", TODAY, "2026-12-15T13:00:00", "owner", today=TODAY)
    conn.commit()
    assert _due(conn, a) == 1050                                                              # order:1 (300) covered by the withdrawal
    assert point_payouts.balance(conn, a, TODAY)["cash"] == -200                              # 200 of it is still against the point
    done = point_payouts.unsettle_many(conn, [(a, item), (a, "order:1")], "2026-12-15T14:00:00", "owner")
    conn.commit()
    assert done["count"] == 2 and _due(conn, a) == 1050 and point_cash.listing(conn, TODAY, TODAY, a)[0]["state"] == "wait"


def test_a_settle_or_a_closing_never_writes_off_the_debt(tmp_path, monkeypatch):
    monkeypatch.setattr(point_cash, "OVER", 3000.0)                                           # a debt made before 2026-12-27
    conn = db(tmp_path)
    a, b = base(conn)
    point_cash.add(conn, a, TODAY, 4550, "", NOW, "gamma", today=TODAY)
    conn.commit()
    assert _due(conn, a) == -3000
    found = point_payouts.close_preview(conn, TODAY, a, TODAY)
    assert found["amount"] == 0                                                               # 1 550 owed − 1 550 of the withdrawal
    point_payouts.close_period(conn, TODAY, a, "2026-12-15T13:00:00", "owner", {a: 0}, today=TODAY)
    conn.commit()
    assert _due(conn, a) == -3000                                                             # the debt stays, nothing returned in the DDS
    assert sum(p["amount"] for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == a) == 4550
    sell(conn, 9, a, day=TODAY)
    conn.commit()
    assert _due(conn, a) == -2700                                                             # an accrual covers it


def test_the_office_confirms_and_cancels_with_a_reason(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    one = point_cash.add(conn, a, TODAY, 300, "", NOW, "gamma", today=TODAY)
    two = point_cash.add(conn, a, TODAY, 200, "", NOW, "gamma", today=TODAY)
    conn.commit()
    assert point_cash.confirm(conn, [one["id"]], NOW, "owner") == 1
    with pytest.raises(point_payouts.PayoutError):
        point_cash.cancel(conn, two["id"], "  ", NOW, "owner")                               # no reason: refused
    assert point_cash.cancel(conn, two["id"], "ввели дважды", NOW, "owner") == 200
    conn.commit()
    assert _due(conn, a) == 1250
    states = {c["id"]: (c["state"], c["cancel_reason"]) for c in point_cash.listing(conn, TODAY, TODAY, a)}
    assert states == {one["id"]: ("ok", ""), two["id"]: ("off", "ввели дважды")}
    assert [c["id"] for c in point_cash.listing(conn, TODAY, TODAY, a, "off")] == [two["id"]]
    with pytest.raises(point_payouts.PayoutError):
        point_cash.cancel(conn, two["id"], "ещё раз", NOW, "owner")
    with pytest.raises(point_payouts.PayoutError):
        point_cash.confirm(conn, [two["id"]], NOW, "owner")                                  # a cancelled one is never confirmed
    assert not [p for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == a and p["amount"] == 200]
    actions = {r[0] for r in conn.execute("SELECT action FROM audit WHERE action LIKE 'point_cash%'")}
    assert actions == {"point_cash", "point_cash_confirm", "point_cash_cancel"}


def test_a_closed_period_refuses_the_withdrawal_and_its_cancel(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    cash = point_cash.add(conn, a, "2026-12-05", 100, "", NOW, "gamma", today=TODAY)
    conn.commit()
    _close_finance(conn, "2026-12-01", "2026-12-07")
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.add(conn, a, "2026-12-06", 100, "", NOW, "gamma", today=TODAY)
    assert "закрыт" in str(err.value) and "06.12.2026" in str(err.value)
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.cancel(conn, cash["id"], "ошибка", NOW, "owner")
    assert "закрыт" in str(err.value)
    point_cash.add(conn, a, "2026-12-08", 100, "", NOW, "gamma", today=TODAY)                 # the first open day: fine
    # the point's closing («Закрыть расчёт по дату»): a day up to it is refused too
    point_payouts.close_period(conn, "2026-12-12", a, "2026-12-15T13:00:00", "owner",
                               {a: point_payouts.close_preview(conn, "2026-12-12", a, TODAY)["amount"]}, today=TODAY)
    conn.commit()
    with pytest.raises(point_payouts.PayoutError) as err:
        point_cash.add(conn, a, "2026-12-12", 100, "", NOW, "gamma", today=TODAY)
    assert "Расчёт с точкой закрыт по 12.12.2026" in str(err.value)


def test_the_pages_the_rights_and_the_setting(tmp_path):
    app, owner, tok, conn, a, b = panel(tmp_path)
    mine = manager(app, conn, a)
    assert post(mine, "/my-point/income/cash", "tok", day=TODAY, amount="100").status_code == 404     # the switch off: no page
    switch(owner, tok, True)
    page = mine.get("/my-point/income").get_data(as_text=True).replace("\xa0", " ")
    assert "data-cash-form" in page and "Можно снять до <b>1 550 ₽</b>" in page
    assert post(mine, "/my-point/income/cash", "tok", day=TODAY, amount="1 550,01", comment="x").status_code == 302
    assert not conn.execute("SELECT COUNT(*) FROM point_cash").fetchone()[0]
    post(mine, "/my-point/income/cash", "tok", day=TODAY, amount="1 200", comment="аванс", p=str(b))  # its own point whatever is sent
    assert conn.execute("SELECT point_id, amount FROM point_cash").fetchall() == [(a, 1200)]
    page = mine.get("/my-point/income").get_data(as_text=True).replace("\xa0", " ")
    assert "Можно снять до <b>350 ₽</b>" in page
    assert 'data-cash-state="wait"' in page
    office = owner.get("/points/payouts?tab=cash").get_data(as_text=True).replace("\xa0", " ")
    assert "data-cash-rows" in office and "аванс" in office and "1 200 ₽" in office and 'data-ptab="cash"' in office
    cash_id = conn.execute("SELECT id FROM point_cash").fetchone()[0]
    for role in ("chats", "point"):                                                           # only the money right confirms or cancels
        other = manager(app, conn, a, login_="u" + role) if role == "point" else None
        if other is None:
            users.add_user(conn, "uchats", "Secret-pass-123", NOW, role="chats")
            conn.commit()
            other = app.test_client()
            from tires_sync import store
            with other.session_transaction() as session:
                session["user"], session["epoch"], session["csrf"] = "uchats", store.get_session_epoch(conn, "uchats"), "tok"
        assert post(other, "/points/payouts/cash/confirm", "tok", cash=str(cash_id)).status_code == 403
        assert post(other, "/points/payouts/cash/%d/cancel" % cash_id, "tok", reason="x").status_code == 403
    post(owner, "/points/payouts/cash/confirm", tok, cash=str(cash_id), tab="cash")
    assert conn.execute("SELECT confirmed_by FROM point_cash").fetchone()[0] == "owner"
    post(owner, "/points/payouts/cash/%d/cancel" % cash_id, tok, reason="не снимали", tab="cash")
    assert conn.execute("SELECT cancel_reason FROM point_cash").fetchone()[0] == "не снимали"
    money = owner.get("/orders/settings/money").get_data(as_text=True)
    assert "data-cash-over-form" not in money and "точка может снять не больше «К выплате»" in money


def test_the_withdrawal_is_a_dds_expense_from_the_points_cash_and_is_in_the_journals(tmp_path):
    """The owner 2026-12-09: an expense of «наличные у точек» on the day the point typed, seen in «Финансы → журнал операций», in the
    point's history and in «Пункты выдачи»; a «Рассчитан» netted to 0 ₽ is not shown as a payment."""
    import json
    from tires_sync import point_log
    conn = db(tmp_path)
    a, b = base(conn)
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (finance_ledger.SETTINGS_KEY, json.dumps({"points_wallet": "supplier"})))
    conn.commit()
    cash = point_cash.add(conn, a, "2026-12-14", 300, "на сдачу", NOW, "gamma", today=TODAY)
    conn.commit()
    pay = [p for p in finance_ledger.point_payments(conn, TODAY) if p["point_id"] == a]
    assert [(p["day"], p["amount"], p["wallet"], p["author"]) for p in pay] == [("2026-12-14", 300, finance_ledger.POINTS, "gamma")]
    rows = [r for r in finance_ledger.entries(conn, "2026-12-01", TODAY) if r["src"] == "point"]
    assert [(r["day"], r["kind"], r["amount"], r["from"], r["author"]) for r in rows] == [("2026-12-14", "expense", 300, finance_ledger.POINTS, "gamma")]
    assert "сняли с кассы — на сдачу" in rows[0]["comment"] and rows[0]["in_dds"]
    point_cash.cancel(conn, cash["id"], "ошибка", NOW, "owner")
    conn.commit()
    assert not [r for r in finance_ledger.entries(conn, "2026-12-01", TODAY) if r["src"] == "point"]
    kinds = [(h["kind"], h["author"]) for h in point_log.journal(conn, a)]
    assert ("cash", "gamma") in kinds and ("cash_cancel", "owner") in kinds
    # a «Рассчитан» that the withdrawal covers whole: 0 ₽, not in «История расчётов»
    point_cash.add(conn, a, TODAY, 300, "", NOW, "gamma", today=TODAY)
    conn.commit()
    item = [e["item"] for e in point_payouts.items(conn, "2026-10-23", TODAY, a) if e["kind"] == "cash" and e["due"]][0]
    point_payouts.settle(conn, [(a, item), (a, "order:1")], "2026-10-23", TODAY, "2026-12-15T13:00:00", "owner", today=TODAY)
    conn.commit()
    shown = point_payouts.payments(conn, "2026-10-23", TODAY, a)
    live = [g for g in shown if not g["cancelled"]]
    assert [(g["amount"], g["cash"]) for g in live] == [(300, True)]                          # the 0 ₽ press is not shown
    assert [g["cancelled"] for g in shown if g not in live] == [True]                         # the cancelled withdrawal stays, marked
