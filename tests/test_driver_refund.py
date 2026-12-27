"""«Возместить водителю» (the owner 2026-12-20): the closing of a period gives a driver back his own money spent on the runs («Касса должна
водителю») out of Касса; the expense is in the expenses already — no share, profit nor debt of anybody else changes; a period no longer
closed gives the debt back by itself; a period closed before the rule stays as it was. Names and sums are made up."""
from __future__ import annotations

import json

import pytest

from panel_helpers import post
from test_delivery import NOW, TODAY, as_user, assign, card, first_row, setup
from test_finance_split import setup as split_setup
from tires_sync import delivery, finance, finance_dds, finance_ledger as fl, finance_split as fs, money_cash as mc, period_report as pr, users

A, B = "2026-12-01", "2026-12-17"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def own(conn, amount, driver="drv1", day=TODAY):
    delivery.add_expense(conn, driver, "fuel", str(amount), "own", "", day, NOW, driver, "owner")
    conn.commit()


def kassa(conn):
    return mc.kassa(conn, "2026-12-01", "2026-12-31")["after"]


def test_the_closing_gives_the_driver_his_own_money_back_once(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    own(conn, 700)
    before = kassa(conn)
    people = [(p["share"], p["back"], p["hand"], p["result"]) for p in fs.compute(conn, A, B)["people"]]
    result = fs.compute(conn, A, B)
    assert [(r["name"], r["amount"]) for r in result["driver_refund"]] == [("Водитель Один", 700.0)]
    assert result["expenses_total"] == 700                                         # once: in the expenses, not a second time as a refund
    page = owner.get("/finance/split?from=%s&to=%s" % (A, B)).get_data(as_text=True)
    assert "Возместить водителю Водитель Один" in page
    assert "водителю Водитель Один" in owner.get("/finance/money").get_data(as_text=True)
    fs.close_period(conn, A, B, NOW, "owner")                                     # the closing itself (the button: the wizard, test_close_wizard)
    conn.commit()
    pid, raw = conn.execute("SELECT id, result_json FROM finance_period").fetchone()
    closed = json.loads(raw)
    assert [(p["share"], p["back"], p["hand"], p["result"]) for p in closed["people"]] == people      # nobody's result changed
    assert mc.owed_of(conn, "drv1") == 0 and kassa(conn) == before - 700           # paid out of Касса, the debt is gone
    rows = [r for r in fl.entries(conn, A, B) if r["src"] == "driver_refund"]
    assert [(r["from"], r["amount"], r["kind"]) for r in rows] == [(fl.COMMON, 700.0, "transfer")]
    assert "Возместили водителю Водитель Один" in owner.get("/finance/split/period/%d" % pid).get_data(as_text=True)
    assert "Возместили расходы при закрытии" in as_user(app, conn, "drv1").get("/driver/money").get_data(as_text=True)
    assert "Возместить водителю Водитель Один" in str([c.value for r in fs.act_book(closed)["Раздел прибыли"].iter_rows() for c in r])
    assert fs.compute(conn, "2026-12-18", "2026-12-31")["driver_refund"] == []     # the next period owes nothing for it
    conn.execute("DELETE FROM finance_period")                                     # no longer closed: the debt is back by itself
    conn.commit()
    assert mc.owed_of(conn, "drv1") == -700 and kassa(conn) == before


def test_only_what_is_above_the_money_he_holds_and_never_more_than_now(tmp_path):
    """Собрал 1 000, потратил из своих 1 500 → касса должна 500. После конца периода собрал ещё 200 → возмещаем 300."""
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    b = card(conn, point=point, b2b=True)
    assign(owner, tok, [b])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    delivery.take_money(conn, "drv1", stop, "1000", "cash", "", TODAY, NOW, "drv1", "owner")
    own(conn, 1500)
    assert [r["amount"] for r in mc.drivers_refund(conn, TODAY)] == [500.0]
    delivery.take_money(conn, "drv1", delivery.stop_of(conn, "drv1", first_row(conn, b)), "200", "cash", "", "2026-12-18", NOW, "drv1", "owner")
    conn.commit()
    assert [r["amount"] for r in mc.drivers_refund(conn, TODAY)] == [300.0]
    fs.close_period(conn, A, TODAY, NOW, "owner")
    conn.commit()
    assert mc.owed_of(conn, "drv1") == 0


def test_a_period_closed_before_the_rule_and_no_drivers_stay_as_they_were(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    assert mc.drivers_refund(conn, TODAY) == [] and fs.compute(conn, A, B)["driver_refund"] == []
    own(conn, 400)
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at) VALUES (?, ?, '{}', ?)", (A, B, NOW))
    conn.commit()
    assert mc.owed_of(conn, "drv1") == -400                                        # nothing was given back there
    assert [r for r in fl.entries(conn, A, B) if r["src"] == "driver_refund"] == []
    assert [r["amount"] for r in fs.compute(conn, "2026-12-18", "2026-12-31")["driver_refund"]] == [400.0]      # the next closing pays it


def test_the_report_of_several_periods_sums_the_refunds(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    own(conn, 300, day="2026-12-05")
    first = fs.close_period(conn, "2026-12-01", "2026-12-06", NOW, "owner")
    own(conn, 200, day="2026-12-10")
    second = fs.close_period(conn, "2026-12-07", "2026-12-13", NOW, "owner")
    conn.commit()
    whole = pr.merged([fs.get_period(conn, p)["result"] for p in (first, second)], "2026-12-01", "2026-12-13")
    assert [(r["name"], r["amount"]) for r in whole["driver_refund"]] == [("Водитель Один", 500.0)]
    assert mc.owed_of(conn, "drv1") == 0


def test_only_his_own_expenses_are_given_back_not_another_minus(tmp_path):
    """Принял 1 000 на карту и сдал, офис удалил ошибочную запись → минус 1 000 не расходы: возмещаем только свои 50."""
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    rid = finance.add_receipt(conn, TODAY, "drv1", "1000", "", "", NOW, "owner", {"drv1"}, str, add_paid=False)["id"]
    mc.add_handover(conn, "drv1", TODAY, "1000", "", NOW, "owner", TODAY)
    own(conn, 50)
    finance.delete_receipt(conn, rid, NOW, "owner", str)
    conn.commit()
    assert mc.owed_of(conn, "drv1") == -1050 and [r["amount"] for r in mc.drivers_refund(conn, TODAY)] == [50.0]


def test_a_driver_bound_to_a_participant_later_gets_only_the_expenses_of_the_runs(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    own(conn, 700)
    members = fs.settings(conn)["members"]
    mine = next(m for m in members if m["role"] != "holder")
    fs.save_members(conn, [{"id": m["id"], "name": m["name"], "role": m["role"], "active": m["active"],
                            "logins": list(m["logins"]) + (["drv1"] if m["id"] == mine["id"] else [])} for m in members], NOW, "owner")
    finance.add_expense(conn, TODAY, "Прочее", "5000", "", NOW, "owner", wallet="m:%d" % mine["id"])
    conn.commit()
    assert [r["amount"] for r in fs.compute(conn, A, B)["driver_refund"]] == [700.0]


def test_the_beginning_of_the_counting_moved_after_the_refund_leaves_no_false_debt(tmp_path, monkeypatch):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    own(conn, 700, day="2026-12-05")
    own(conn, 100, day="2026-12-11")
    fs.close_period(conn, "2026-12-01", "2026-12-13", NOW, "owner")
    conn.commit()
    assert mc.owed_of(conn, "drv1") == 0
    real = finance_dds.settings
    monkeypatch.setattr(finance_dds, "settings", lambda c: dict(real(c), auto_from="2026-12-10"))
    assert mc.owed_of(conn, "drv1") == 0 and mc.drivers_refund(conn, TODAY) == []


def test_a_period_closed_already_promises_nothing_and_one_closed_ahead_pays_at_once(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    own(conn, 400)
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at) VALUES (?, ?, '{}', ?)", (A, TODAY, NOW))
    conn.commit()
    saved = owner.get("/finance/split?from=%s&to=%s" % (A, TODAY), follow_redirects=True)      # the closed days: the saved count
    assert saved.status_code == 200 and "Возместить водителю" not in saved.get_data(as_text=True)
    conn.execute("DELETE FROM finance_period")
    fs.close_period(conn, A, "2026-12-31", NOW, "owner")
    conn.commit()
    assert mc.owed_of(conn, "drv1") == 0 and [d["owed"] for d in mc.debtors(conn, TODAY) if d["key"] == "drv1"] == [0]


def test_an_earlier_period_closed_after_a_later_one_pays_its_own_late_expense(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    split_setup(conn)
    own(conn, 300, day="2026-12-05")
    own(conn, 200, day="2026-12-10")
    fs.close_period(conn, "2026-12-07", "2026-12-13", NOW, "owner")
    conn.commit()
    own(conn, 100, day="2026-12-05")
    assert [(r["amount"], r["days"]) for r in mc.drivers_refund(conn, "2026-12-06")] == [(100.0, [["2026-12-05", 100.0]])]
    fs.close_period(conn, "2026-12-01", "2026-12-06", NOW, "owner")
    conn.commit()
    assert mc.owed_of(conn, "drv1") == 0 and mc.drivers_refund(conn, TODAY) == []
