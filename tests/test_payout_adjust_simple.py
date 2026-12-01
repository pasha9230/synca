"""«Пункты выдачи → Корректировки» одной формой (the owner 2026-12-01): the points checked, «Начислить» / «Удержать», a sum or the tyres ×
the point's rate, the day and the period it is for, a reason picked + its text, the window «было → станет» before anything is written,
«Отменить корректировку» (its sum 0, kept) and «Вернуть», a closed period of «Раздел прибыли» refused («отнести к следующему периоду»),
«Полностью рассчитать выбранные точки» through the closing. Made-up data only."""
from __future__ import annotations

import re

import pytest

from panel_helpers import post
from test_point_income import NOW, TODAY, base, db, panel

from tires_sync import order_report, point_payouts


def _close_finance(conn, start, end):
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?,?,?,?,?)",
                 (start, end, "{}", NOW, "owner"))
    conn.commit()


def _due(conn, pid):
    return point_payouts.balance(conn, pid, TODAY)["total"]


# ---- the plan and the write ----------------------------------------------------------------------------------------------------------------

def test_add_and_hold_a_sum_to_several_points_preview_then_write(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    assert (_due(conn, a), _due(conn, b)) == (1550, 300)
    plan = point_payouts.adjust_plan(conn, [a, b], "add", 200, None, "2026-12-14", "Разовый бонус", TODAY)
    # было → станет by point; nothing written yet
    assert [(r["point"], r["amount"], r["before"], r["after"]) for r in plan["points"]] == [("Альфа", 200, 1550, 1750), ("Бета", 200, 300, 500)]
    assert plan["total"] == 400 and not conn.execute("SELECT COUNT(*) FROM point_adjust").fetchone()[0]
    with pytest.raises(point_payouts.PayoutError):                                     # no window seen: nothing
        point_payouts.adjust_many(conn, [a, b], "add", 200, None, "2026-12-14", "Разовый бонус", NOW, "owner", None)
    with pytest.raises(point_payouts.PayoutError):                                     # another sum than the one seen: nothing
        point_payouts.adjust_many(conn, [a, b], "add", 200, None, "2026-12-14", "Разовый бонус", NOW, "owner", {a: 200, b: 100})
    assert not conn.execute("SELECT COUNT(*) FROM point_adjust").fetchone()[0]
    done = point_payouts.adjust_many(conn, [a, b], "add", 200, None, "2026-12-14", "Разовый бонус", NOW, "owner", {a: 200, b: 200})
    conn.commit()
    assert done["count"] == 2 and (_due(conn, a), _due(conn, b)) == (1750, 500)
    # «Удержать»: the same sum without a minus, written below 0
    point_payouts.adjust_many(conn, [b], "hold", 100, None, "2026-12-14", "Недостача / не приехало", NOW, "owner", {b: -100})
    conn.commit()
    assert _due(conn, b) == 400
    assert sorted(r[0] for r in conn.execute("SELECT amount FROM point_adjust")) == [-100, 200, 200]
    with pytest.raises(point_payouts.PayoutError):                                     # the sign is the switch, not «−»
        point_payouts.adjust_plan(conn, [a], "hold", -100, None, "2026-12-14", "x", TODAY)
    for bad in ([], [999]):
        with pytest.raises(point_payouts.PayoutError):
            point_payouts.adjust_plan(conn, bad, "add", 100, None, "2026-12-14", "x", TODAY)
    with pytest.raises(point_payouts.PayoutError):                                     # the old call: a minus with the tyres, not «Удержать»
        point_payouts.adjust(conn, a, -150, "x", "2026-12-14", NOW, "owner", pieces=2)
    with pytest.raises(point_payouts.PayoutError):                                     # after today
        point_payouts.adjust_plan(conn, [a], "add", 100, None, "2026-12-16", "x", TODAY)


def test_the_tyres_times_each_points_own_rate(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    order_report.set_point_rates(conn, b, "2026-12-01", "2026-12-01", NOW, "owner", {"point_fee": 80})
    plan = point_payouts.adjust_plan(conn, [a, b], "add", None, 4, "2026-12-14", "Ручной подсчёт шин", TODAY)
    assert {r["point"]: (r["rate"], r["amount"]) for r in plan["points"]} == {"Альфа": (75, 300), "Бета": (80, 320)}
    point_payouts.adjust_many(conn, [a, b], "hold", None, 4, "2026-12-14", "Ручной подсчёт шин", NOW, "owner", {a: -300, b: -320})
    rows = conn.execute("SELECT point_id, amount, reason FROM point_adjust ORDER BY point_id").fetchall()
    assert rows == [(a, -300, "по ручному подсчёту 4 шт.: Ручной подсчёт шин"), (b, -320, "по ручному подсчёту 4 шт.: Ручной подсчёт шин")]


def test_the_reason_picked_its_text_and_the_period(tmp_path):
    assert point_payouts.adjust_reason("bonus", "за выдачу", ("2026-10-23", "2026-11-25")) == "Разовый бонус: за выдачу (за 23.10.2026–25.11.2026)"
    assert point_payouts.adjust_reason("short", "", ("", "")) == "Недостача / не приехало"
    assert point_payouts.adjust_reason("", "сверка") == "сверка"
    for kind, text in (("other", ""), ("", ""), ("nope", "x")):
        with pytest.raises(point_payouts.PayoutError):
            point_payouts.adjust_reason(kind, text)


# ---- the closed period of «Раздел прибыли» --------------------------------------------------------------------------------------------------

def test_a_closed_period_refuses_and_offers_the_next_open_day(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    adj = point_payouts.adjust(conn, a, 400, "разовый бонус", "2026-12-05", NOW, "owner")       # before the period was closed
    _close_finance(conn, "2026-12-01", "2026-12-07")
    _close_finance(conn, "2026-12-08", "2026-12-10")                                           # closed one after the other
    with pytest.raises(point_payouts.ClosedPeriod) as err:
        point_payouts.adjust_plan(conn, [a], "add", 100, None, "2026-12-05", "x", TODAY)
    assert err.value.next_day == "2026-12-11" and "11.12.2026" in str(err.value)
    with pytest.raises(point_payouts.ClosedPeriod):                                            # the old way too
        point_payouts.adjust(conn, a, 100, "x", "2026-12-09", NOW, "owner")
    assert point_payouts.adjust_plan(conn, [a], "add", 100, None, "2026-12-11", "x", TODAY)["points"][0]["after"] == 2050
    with pytest.raises(point_payouts.ClosedPeriod):                                            # its cancel changes a closed day
        point_payouts.cancel_adjust(conn, [(a, "adj:%d" % adj)], "ошибка", NOW, "owner")
    with pytest.raises(point_payouts.ClosedPeriod):                                            # nor «Изменить сумму» of the list
        point_payouts.fix_items(conn, [(a, "adj:%d" % adj)], "adj", 100, "x", NOW, "owner")
    assert _due(conn, a) == 1950


# ---- the cancel ----------------------------------------------------------------------------------------------------------------------------

def test_cancel_and_restore_a_correction_paid_or_not(tmp_path):
    conn = db(tmp_path)
    a, b = base(conn)
    one = point_payouts.adjust(conn, a, 400, "разовый бонус", "2026-12-14", NOW, "owner")
    two = point_payouts.adjust(conn, b, 200, "бонус", "2026-12-14", NOW, "owner", hold=True)
    assert (_due(conn, a), _due(conn, b)) == (1950, 100)
    with pytest.raises(point_payouts.PayoutError):                                             # a reason is required
        point_payouts.cancel_adjust(conn, [(a, "adj:%d" % one)], "", NOW, "owner")
    with pytest.raises(point_payouts.PayoutError):                                             # only the corrections
        point_payouts.cancel_adjust(conn, [(a, "order:1")], "x", NOW, "owner")
    assert point_payouts.cancel_adjust(conn, [(a, "adj:%d" % one), (b, "adj:%d" % two)], "ошибка", NOW, "owner") == 2
    assert (_due(conn, a), _due(conn, b)) == (1550, 300)                                       # both sums out, the rows kept
    assert conn.execute("SELECT COUNT(*) FROM point_adjust").fetchone()[0] == 2
    with pytest.raises(point_payouts.PayoutError):                                             # twice: refused
        point_payouts.cancel_adjust(conn, [(a, "adj:%d" % one)], "ещё раз", NOW, "owner")
    assert point_payouts.restore_adjust(conn, [(a, "adj:%d" % one)], NOW, "owner") == 1
    assert _due(conn, a) == 1950
    # paid, then cancelled: a hold-back of what was paid, never lost
    point_payouts.settle(conn, [(a, "adj:%d" % one)], "2026-12-01", "2026-12-31", NOW, "owner")
    assert _due(conn, a) == 1550
    point_payouts.cancel_adjust(conn, [(a, "adj:%d" % one)], "ошибка", NOW, "owner")
    [e] = [e for e in point_payouts.items(conn, point_payouts.LEDGER_FROM, TODAY, a) if e["item"] == "adj:%d" % one]
    assert (e["total"], e["due"], e["status"]) == (0, -400, "over") and _due(conn, a) == 1150
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'point_adjust_cancel'").fetchone()[0] == 2


# ---- the page -----------------------------------------------------------------------------------------------------------------------------

def test_the_page_form_window_and_write(tmp_path):
    app, owner, tok, conn, a, b = panel(tmp_path)
    page = owner.get("/points/payouts?tab=adjust").get_data(as_text=True)
    assert 'name="points" value="%d"' % a in page and 'name="mode" value="hold"' in page and 'name="how" value="count"' in page
    assert 'data-rate="75' in page and "Разовый бонус" in page and "data-adjust-preview" in page
    form = {"points": [str(a), str(b)], "mode": "hold", "how": "sum", "amount": "150", "day": TODAY, "reason_kind": "short", "reason": "касса"}
    shown = owner.get("/points/payouts/adjust/preview", query_string=form).get_data(as_text=True).replace("\xa0", " ")
    assert re.search(r'data-adjust-row="%d"><td>Альфа</td><td data-adjust-sum><b>−150 ₽</b></td><td data-adjust-before>1 550 ₽</td>'
                     r'<td data-adjust-after><b>1 400 ₽</b>' % a, shown)
    assert not conn.execute("SELECT COUNT(*) FROM point_adjust").fetchone()[0]                  # the window writes nothing
    post(owner, "/points/payouts/adjust", tok, **form)                                          # no «Записать» of the window: nothing
    assert not conn.execute("SELECT COUNT(*) FROM point_adjust").fetchone()[0]
    post(owner, "/points/payouts/adjust", tok, confirm="1", **{"expect_%d" % a: "-150.00", "expect_%d" % b: "-150.00"}, **form)
    assert sorted(conn.execute("SELECT point_id, amount, reason FROM point_adjust").fetchall()) == [
        (a, -150, "Недостача / не приехало: касса"), (b, -150, "Недостача / не приехало: касса")]
    listed = owner.get("/points/payouts?tab=adjust").get_data(as_text=True)
    assert "Удержано" in listed and "Отменить корректировку" in listed
    adj = conn.execute("SELECT id FROM point_adjust WHERE point_id = ?", (a,)).fetchone()[0]
    post(owner, "/points/payouts/adjust/cancel", tok, item="%d|adj:%d" % (a, adj), reason="ошибся точкой")
    assert point_payouts.balance(conn, a, TODAY)["total"] == 1550
    assert "data-adjust-off" in owner.get("/points/payouts?tab=adjust").get_data(as_text=True)
    post(owner, "/points/payouts/adjust/restore", tok, item="%d|adj:%d" % (a, adj))
    assert point_payouts.balance(conn, a, TODAY)["total"] == 1400


def test_the_window_offers_the_next_period_when_closed(tmp_path):
    app, owner, tok, conn, a, b = panel(tmp_path)
    _close_finance(conn, "2026-12-01", "2026-12-10")
    form = {"points": str(a), "mode": "add", "amount": "100", "day": "2026-12-05", "reason_kind": "bonus"}
    shown = owner.get("/points/payouts/adjust/preview", query_string=form).get_data(as_text=True)
    assert "data-adjust-move" in shown and "day=2026-12-11" in shown and "data-adjust-confirm" not in shown
    post(owner, "/points/payouts/adjust", tok, confirm="1", **{"expect_%d" % a: "100.00"}, **form)
    assert not conn.execute("SELECT COUNT(*) FROM point_adjust").fetchone()[0]


# ---- «Полностью рассчитать выбранные точки» -------------------------------------------------------------------------------------------------

def test_settle_the_checked_points_fully_one_closing_each(tmp_path):
    app, owner, tok, conn, a, b = panel(tmp_path)
    c = conn.execute("INSERT INTO point (name, channel) VALUES ('Гамма', '')").lastrowid
    conn.commit()
    page = owner.get("/points/payouts/close?full=1&p=%d&p=%d" % (a, b)).get_data(as_text=True).replace("\xa0", " ")
    assert "Полностью рассчитать по" in page and "Альфа, Бета" in page and 'name="p" value="%d"' % c not in page
    assert owner.get("/points/payouts/close?full=1").headers["Location"].endswith("/points/payouts")      # none checked: refused
    post(owner, "/points/payouts/close", tok, upto=TODAY, p=[str(a), str(b)], confirm="1", **{"expect_%d" % a: "1550.00", "expect_%d" % b: "300.00"})
    assert (point_payouts.balance(conn, a, TODAY)["total"], point_payouts.balance(conn, b, TODAY)["total"]) == (0, 0)
    found = point_payouts.closings(conn)
    assert sorted((x["point_id"], x["amount"]) for x in found) == [(a, 1550), (b, 300)]
    point_payouts.cancel_close(conn, [x for x in found if x["point_id"] == b][0]["id"], NOW, "owner")
    conn.commit()
    assert (point_payouts.balance(conn, a, TODAY)["total"], point_payouts.balance(conn, b, TODAY)["total"]) == (0, 300)
    # again with Альфа (all closed already) and Бета: no empty closing for Альфа
    post(owner, "/points/payouts/close", tok, upto=TODAY, p=[str(a), str(b)], confirm="1", **{"expect_%d" % a: "0.00", "expect_%d" % b: "300.00"})
    assert sorted(x["point_id"] for x in point_payouts.closings(conn) if not x["cancelled_at"]) == [a, b]
