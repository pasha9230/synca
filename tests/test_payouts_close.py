"""«Пункты выдачи → Закрыть расчёт по дату (обнулить)» (the owner 2026-12-01): everything owed with its day up to the date gets «Рассчитан»
in one press (the rows of settle), after a window of the sums by point; «К начислению» stays; «Отменить закрытие» cancels only its rows;
the point sees «Рассчитано по …». Made-up data only."""
from __future__ import annotations

import re

from panel_helpers import post
from test_mypoint import manager
from test_point_income_rules import card, go
from test_point_income import NOW, TODAY, panel, sell, switch

from tires_sync import order_report, point_payouts, store, users

UPTO = "2026-12-12"                     # the sales of base() are on 2026-12-10; LATE is after the date of the closing
LATE = "2026-12-13"


def _setup(tmp_path):
    app, owner, tok, conn, a, b = panel(tmp_path)
    sell(conn, 7, a, day=LATE)                                          # after the date: stays owed
    for n in range(9):                                                  # past the orders base() sold (№1–8)
        card(conn, b, phone="+7 900 000 01 %02d" % n)
    waits = card(conn, b, phone="+7 900 000 00 77")                      # Бета: tyres came, no end yet — «к начислению»
    go(conn, waits, "placed", "moving", "at_point")
    conn.commit()
    return app, owner, tok, conn, a, b, waits


def _owed(conn, pid):
    return {e["item"]: e["due"] for e in point_payouts.items(conn, point_payouts.LEDGER_FROM, TODAY, pid) if e["due"]}


def test_the_closing_marks_only_what_is_owed_up_to_the_date(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    before_a, before_b = _owed(conn, a), _owed(conn, b)
    assert set(before_a) == {"order:1", "order:2", "order:3", "order:4", "order:5", "order:7"} and set(before_b) == {"order:2"}
    found = point_payouts.close_preview(conn, UPTO, None, TODAY)
    by = {p["point_id"]: p for p in found["points"]}
    # было: Альфа 1 550 ₽ за 10.12 + 300 ₽ за 13.12; Бета 300 ₽ за 10.12 → станет: «Рассчитан» 1 550 + 300, 300 ₽ Альфы за 13.12 остаётся
    assert (by[a]["count"], by[a]["amount"], by[a]["later_count"], by[a]["later_amount"]) == (5, 1550, 1, 300)
    assert (by[b]["count"], by[b]["amount"]) == (1, before_b["order:2"])
    done = point_payouts.close_period(conn, UPTO, None, NOW, "owner", {a: by[a]["amount"], b: by[b]["amount"]}, today=TODAY)
    conn.commit()
    assert (done["count"], done["amount"]) == (6, 1550 + before_b["order:2"])
    assert _owed(conn, a) == {"order:7": 300} and _owed(conn, b) == {}
    assert point_payouts.balance(conn, b, TODAY)["total"] == 0                  # nothing after the date: the balance is 0
    rows = conn.execute("SELECT point_id, item, amount, paid_at FROM point_paid ORDER BY id").fetchall()
    assert len(rows) == 6 and {r[3] for r in rows} == {NOW}                      # one moment: one payment a point in the DDS
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'point_close'").fetchone()[0] == 1


def test_the_waiting_chains_are_never_touched(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    before = [(w["order"], w["expected"]) for w in order_report.waiting(conn, TODAY)]
    assert [o for o, _ in before] == [waits]
    found = point_payouts.close_preview(conn, UPTO, b, TODAY)
    assert (found["waiting_count"], found["waiting_pieces"], found["waiting_sum"]) == (1, 4, before[0][1])
    point_payouts.close_period(conn, UPTO, b, NOW, "owner", {b: found["amount"]}, today=TODAY)
    conn.commit()
    assert [(w["order"], w["expected"]) for w in order_report.waiting(conn, TODAY)] == before
    assert not conn.execute("SELECT COUNT(*) FROM point_paid WHERE item = ?", ("order:%d" % waits,)).fetchone()[0]
    assert point_payouts.paid_items(conn, [a]) == {} and len(_owed(conn, a)) == 6                      # one point chosen: Альфа untouched


def test_the_confirmation_is_required_and_a_changed_sum_is_refused(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    page = owner.get("/points/payouts/close?upto=%s" % UPTO).get_data(as_text=True).replace("\xa0", " ")
    assert "data-close-preview" in page and 'data-close-point="%d"' % a in page and "1 550 ₽" in page
    assert not conn.execute("SELECT COUNT(*) FROM point_paid").fetchone()[0]          # the window writes nothing
    got = post(owner, "/points/payouts/close", tok, upto=UPTO, p="")                   # no «Подтвердить»
    assert got.status_code == 302 and not conn.execute("SELECT COUNT(*) FROM point_paid").fetchone()[0]
    try:
        point_payouts.close_period(conn, UPTO, None, NOW, "owner", None, today=TODAY)
        raise AssertionError("closed without the window")
    except point_payouts.PayoutError:
        pass
    expect = dict(re.findall(r'name="(expect_\d+)" value="([\d.\-]+)"', page))
    sell(conn, 8, a, day="2026-12-11")                                                 # a new sale while the window was open
    conn.commit()
    got = post(owner, "/points/payouts/close", tok, upto=UPTO, p="", confirm="1", **expect)
    assert "/points/payouts/close?" in got.headers["Location"] and not conn.execute("SELECT COUNT(*) FROM point_paid").fetchone()[0]
    page = owner.get("/points/payouts/close?upto=%s" % UPTO).get_data(as_text=True)
    expect = dict(re.findall(r'name="(expect_\d+)" value="([\d.\-]+)"', page))
    got = post(owner, "/points/payouts/close", tok, upto=UPTO, p="", confirm="1", **expect)
    assert got.status_code == 302 and conn.execute("SELECT COUNT(*) FROM point_close").fetchone()[0] == 1
    assert _owed(conn, a) == {"order:7": 300}
    again = post(owner, "/points/payouts/close", tok, upto=UPTO, p="", confirm="1", **{k: "0.00" for k in expect})
    assert again.status_code == 302 and conn.execute("SELECT COUNT(*) FROM point_close").fetchone()[0] == 1   # already closed: refused


def test_cancelling_the_closing_takes_back_only_its_rows(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    point_payouts.settle(conn, [(a, "order:1")], point_payouts.LEDGER_FROM, TODAY, "2026-12-14T10:00:00", "owner")   # paid before, by hand
    conn.commit()
    found = point_payouts.close_preview(conn, UPTO, None, TODAY)
    done = point_payouts.close_period(conn, UPTO, None, NOW, "owner", {p["point_id"]: p["amount"] for p in found["points"]}, today=TODAY)
    conn.commit()
    point_payouts.settle(conn, [(a, "order:7")], point_payouts.LEDGER_FROM, TODAY, "2026-12-15T13:00:00", "owner")   # after it, by hand
    conn.commit()
    page = owner.get("/points/payouts?tab=history").get_data(as_text=True)
    assert 'data-closing="%d"' % done["id"] in page and 'data-close-cancel="%d"' % done["id"] in page
    got = post(owner, "/points/payouts/close/%d/cancel" % done["id"], tok)
    assert got.status_code == 302
    # было: всё рассчитано → станет: снова к выплате только позиции закрытия; order:1 (до него) и order:7 (после) остаются рассчитанными
    assert set(_owed(conn, a)) == {"order:2", "order:3", "order:4", "order:5"} and set(_owed(conn, b)) == {"order:2"}
    assert set(point_payouts.paid_items(conn, [a])) == {(a, "order:1"), (a, "order:7")}
    assert point_payouts.last_close(conn, a) is None
    assert post(owner, "/points/payouts/close/%d/cancel" % done["id"], tok).status_code == 302          # twice: refused, nothing more
    assert conn.execute("SELECT COUNT(*) FROM point_paid WHERE cancelled_at IS NOT NULL").fetchone()[0] == 5
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'point_close_cancel'").fetchone()[0] == 1


def test_a_hold_back_is_closed_too_and_the_balance_is_zero(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    point_payouts.settle(conn, [(a, "order:3")], point_payouts.LEDGER_FROM, TODAY, NOW, "owner")
    point_payouts.fix_items(conn, [(a, "order:3")], "oth", 0, "проверка", NOW, "owner", today=TODAY)      # 250 → 150: 100 ₽ to hold back
    conn.commit()
    found = point_payouts.close_preview(conn, TODAY, a, TODAY)
    assert found["points"][0]["over"] == -100 and found["points"][0]["amount"] == 1600 - 100
    point_payouts.close_period(conn, TODAY, a, NOW, "owner", {a: found["amount"]}, today=TODAY)
    conn.commit()
    assert point_payouts.balance(conn, a, TODAY)["total"] == 0 and _owed(conn, a) == {}


def test_only_the_money_right_closes(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    for role in ("chats", "point"):
        login_ = "u" + role
        users.add_user(conn, login_, "Secret-pass-123", NOW, role=role, point_id=a if role == "point" else None)
        conn.commit()
        other = app.test_client()
        with other.session_transaction() as session:
            session["user"], session["epoch"], session["csrf"] = login_, store.get_session_epoch(conn, login_), "tok"
        assert other.get("/points/payouts/close?upto=%s" % UPTO).status_code == 403
        assert post(other, "/points/payouts/close", "tok", upto=UPTO, confirm="1", **{"expect_%d" % a: "1550.00"}).status_code == 403
    assert not conn.execute("SELECT COUNT(*) FROM point_paid").fetchone()[0]
    page = owner.get("/points/payouts").get_data(as_text=True)
    assert "data-close-form" in page and 'name="upto" value="2026-11-30"' in page                 # the last day of the month before


def test_the_point_sees_settled_up_to_and_the_new_period(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    switch(owner, tok, True)
    found = point_payouts.close_preview(conn, UPTO, a, TODAY)
    point_payouts.close_period(conn, UPTO, a, NOW, "owner", {a: found["amount"]}, today=TODAY)
    conn.commit()
    page = manager(app, conn, a).get("/my-point/income").get_data(as_text=True).replace("\xa0", " ")
    assert "data-income-closed" in page and "Рассчитано по 12.12" in page and "текущий период с 13.12" in page
    assert 'data-debt="total" style="font-size:var(--fs-2xl, 1.75rem)">300 ₽' in page                    # order:7 of 13.12 only
    other = manager(app, conn, b, login_="mgr_b").get("/my-point/income").get_data(as_text=True)
    assert "data-income-closed" not in other                                                         # Бета was not closed


def test_the_page_tabs_and_filters(tmp_path):
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    page = owner.get("/points/payouts").get_data(as_text=True)
    for tab in ("due", "waiting", "history", "adjust", "analytics"):
        assert 'data-ptab="%s"' % tab in page
    assert "data-payout-tiles" in page and "data-pay-filter" in page and "data-payout-items" in page
    assert 'data-point-waiting' in page and "data-adjust-form" not in page and "data-payout-waiting" not in page
    assert 'data-waiting="%d|%d"' % (b, waits) in owner.get("/points/payouts?tab=waiting").get_data(as_text=True)
    over = owner.get("/points/payouts?pay=unpaid&p=%d" % a).get_data(as_text=True)
    assert sorted(re.findall(r'<tr data-item="%d\|order:(\d+)"' % a, over)) == ["1", "2", "3", "4", "5", "7"]


def test_a_non_ascii_digit_in_the_point_is_ignored_not_a_crash(tmp_path):
    """«²» is a digit for str.isdigit but not for int(): the pages ignore it, never answer 500."""
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    for url in ("/points/payouts?p=%C2%B2", "/points/payouts/close?p=%C2%B2&upto=" + UPTO, "/points/payouts/analytics?p=%C2%B2"):
        assert owner.get(url).status_code == 200, url


def test_after_the_closing_the_lists_start_with_the_current_period(tmp_path):
    """The owner 2026-12-05: «отсчёт с 1 декабря везде» — after «Закрыть расчёт по дату» the point's «Доход» and «Пункты выдачи» open on
    the day after the closing, not on LEDGER_FROM; the dates typed by hand still win; a point not closed keeps LEDGER_FROM."""
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    switch(owner, tok, True)
    assert point_payouts.period_from(conn, a) == point_payouts.LEDGER_FROM
    found = point_payouts.close_preview(conn, UPTO, a, TODAY)
    point_payouts.close_period(conn, UPTO, a, NOW, "owner", {a: found["amount"]}, today=TODAY)
    conn.commit()
    assert point_payouts.period_from(conn, a) == LATE and point_payouts.period_from(conn, b) == point_payouts.LEDGER_FROM
    assert point_payouts.period_from(conn, None) == point_payouts.LEDGER_FROM          # all the points: the earliest open day
    client = manager(app, conn, a)
    page = client.get("/my-point/income").get_data(as_text=True)
    assert 'name="from" value="%s"' % LATE in page
    rows = re.findall(r'<tr data-order="(\d+)"', page)
    assert rows == ["7"]                                                               # only the order of 13.12 in the list
    typed = client.get("/my-point/income?from=%s" % point_payouts.LEDGER_FROM).get_data(as_text=True)
    assert 'name="from" value="%s"' % point_payouts.LEDGER_FROM in typed
    office = owner.get("/points/payouts?p=%d" % a).get_data(as_text=True)
    assert 'name="from" value="%s"' % LATE in office
