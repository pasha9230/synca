"""«После закрытия периода точкам начислено ещё N ₽» (the owner 2026-12-26; finance_split.points_late / count_points_late, _points_late.html):
the points' accrual of the days of a closed period that changed after its closing is shown, and only by a press written as ONE correction
of today; the closed count never changes; undone — shown again; «Дашборд» shows the closed days as they were closed. The names and the
sums are made up."""
from __future__ import annotations

import json
import re

import openpyxl
import pytest
from panel_helpers import login, post

from tires_sync import close_wizard, finance, finance_dash as fd, finance_split as fs, period_report as pr, point_payouts, sales
from tires_sync.panel.texts import audit_text
from test_finance import app_of, as_user
from test_finance_dash import db, labels, two_accounts

GENERAL_EZH = False         # figures of the positions without a term before «ЕЖ для всех» (conftest.general_ezh_of_the_module)

NOW = "2026-11-30T09:00:00"
WEEK, NEXT = ("2026-11-02", "2026-11-08"), ("2026-11-09", "2026-11-30")
N = [0]


def sale(conn, day, order, point="Точка-1"):
    N[0] += 1
    sales.add_sale(conn, day=day, goods_id="late%d" % N[0], brand_key="S1:Альфатайр", season="winter", diameter=16,
                   name="Альфатайр Зима 205/55 R16", ad_kind="single", pieces=4, sale_total=40000, supplier_price=8000, terms=None, fee_pct=0,
                   promo_pct=0, account_id=None, point=point, note="Заказ №%d" % order, now=NOW, author="o", today="2026-11-30", source="order")


def accrue(conn, amount, day="2026-11-05", point="Точка-1"):
    """A sum of the ledger dated in the closed period, past the guards (as a way they do not know)."""
    pid = conn.execute("SELECT id FROM point WHERE name = ?", (point,)).fetchone()[0]
    conn.execute("INSERT INTO point_adjust (point_id, amount, reason, day, at, author) VALUES (?,?,?,?,?,?)",
                 (pid, amount, "бонус", day, NOW, "owner"))
    conn.commit()


def closed_week(conn, monkeypatch):
    """Акк-1: 4 tyres on 03.11 (300 ₽ to Точка-1), closed 02–08.11; Акк-2: 4 tyres on 12.11 (300 ₽ to Точка-2), open."""
    two_accounts(conn)
    labels(monkeypatch, {1: "Акк-1", 2: "Акк-2"})
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1'), ('Точка-2')")
    sale(conn, "2026-11-03", 1)
    sale(conn, "2026-11-12", 2, "Точка-2")
    conn.commit()
    pid = fs.close_period(conn, *WEEK, NOW, "owner")
    conn.commit()
    return pid


@pytest.fixture
def world(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    pid = closed_week(conn, monkeypatch)
    client = app.test_client()
    login(client)
    return conn, client, pid


def text(client, url):
    r = client.get(url)
    assert r.status_code == 200, url
    return r.get_data(as_text=True).replace("\xa0", " ").replace("\u202f", " ")


def press(client, pid, amount, back="period", **more):
    return post(client, "/finance/split/period/%d/points-late" % pid, "tok", amount=amount, back=back, **more)


def rows(conn):
    return conn.execute("SELECT COUNT(*) FROM finance_split_adjust").fetchone()[0]


def act(client, pid):
    from io import BytesIO
    book = openpyxl.load_workbook(BytesIO(client.get("/finance/split/period/%d/act.xlsx" % pid).data))
    return {ws.title: list(ws.iter_rows(values_only=True)) for ws in book}


def test_the_difference_is_shown_on_the_three_pages_and_nothing_is_written(world):
    conn, client, pid = world
    pages = ("/finance/split/period/%d" % pid, "/finance/split?from=%s&to=%s" % NEXT, "/finance/close?from=%s&to=%s" % NEXT)
    for url in pages:
        assert "data-points-late" not in text(client, url)                       # N = 0
    accrue(conn, 700)
    assert [(l["id"], l["amount"]) for l in fs.points_late(conn)] == [(pid, 700)]
    for url in pages:
        html = text(client, url)
        assert "точкам начислено ещё 700 ₽" in html and "Учесть в следующем периоде" in html, url
    assert rows(conn) == 0


def test_a_press_writes_one_correction_of_today_and_the_closed_count_stays(world):
    conn, client, pid = world
    raw = lambda: conn.execute("SELECT result_json FROM finance_period WHERE id = ?", (pid,)).fetchone()[0]     # noqa: E731
    saved, sheet, before, week = raw(), act(client, pid), fs.compute(conn, *NEXT), fs.compute(conn, *WEEK)
    accrue(conn, 700)
    assert fs.compute(conn, *NEXT) == before                                       # not in any period until the press
    r = press(client, pid, "700.00")
    assert r.status_code == 302 and r.headers["Location"].endswith("/finance/split/period/%d" % pid)
    html = text(client, r.headers["Location"])
    assert "data-points-late=" not in html and "data-points-late-done" in html and "Отменить корректировку" in html
    found = fs.list_points_late(conn, period_id=pid)
    assert [(a["day"], a["amount"], a["reason"]) for a in found] == [
        ("2026-11-30", -700, "Доначислено точкам за закрытый период 02.11.2026–08.11.2026")]
    after = fs.compute(conn, *NEXT)
    assert after["total"]["net"] == before["total"]["net"] - 700 and after["total"]["points"] == before["total"]["points"] + 700
    line = next(e for e in after["expenses"] if e["day"] == "2026-11-30")
    assert (line["article"], line["amount"], line["kind"], line["auto"]) == (fs.AUTO_POINTS_ARTICLE, 700, "points", False)
    assert after["check"] == 0 and not after["problems"] and [a["label"] for a in after["accounts"]] == [a["label"] for a in before["accounts"]]
    assert fd.dashboard(conn, "custom", "2026-11-30", *NEXT)["now"]["net"] == after["total"]["net"]
    assert pr.build(conn, "custom", *NEXT)["now"]["net"] == after["total"]["net"]
    # the closed count: the saved result, the act and a count of its days — as before
    assert raw() == saved and act(client, pid) == sheet and fs.compute(conn, *WEEK)["total"] == week["total"]
    assert "Доначислено точкам за закрытый период" in text(client, "/finance/split?from=%s&to=%s" % NEXT)


def test_a_second_press_writes_nothing_and_a_new_accrual_shows_only_its_own(world):
    conn, client, pid = world
    accrue(conn, 700)
    press(client, pid, "700.00")
    for back in ("period", "split", "close"):                                          # a double click, a refresh, another tab
        r = press(client, pid, "700.00", back, **{"from": NEXT[0], "to": NEXT[1]})
        assert r.status_code == 302 and rows(conn) == 1
        assert "вторая корректировка не создана" in text(client, r.headers["Location"])
    accrue(conn, 50, "2026-11-06")
    assert fs.points_late(conn, pid)[0]["amount"] == 50
    r = press(client, pid, "700.00")                                                    # an old page: another sum
    assert rows(conn) == 1 and "Сумма изменилась" in text(client, r.headers["Location"])
    press(client, pid, "50.00")
    assert rows(conn) == 2 and fs.points_late(conn) == []


def test_two_connections_at_once_write_one_correction(world, tmp_path):
    from threading import Barrier, Thread

    from tires_sync import store
    conn, client, pid = world
    accrue(conn, 700)
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    gate, said = Barrier(2), []

    def one():
        mine = store.connect(path)
        gate.wait()
        try:
            fs.count_points_late(mine, pid, "700.00", NOW, "owner")
            said.append("written")
        except finance.FinanceError as err:
            said.append(str(err)[:11])
        mine.close()
    both = [Thread(target=one), Thread(target=one)]
    for t in both:
        t.start()
    for t in both:
        t.join()
    assert sorted(said) == sorted(["written", "Уже учтено:"]) and rows(conn) == 1


def test_the_count_keeps_the_write_lock(world):
    """The difference is counted under the lock: nothing it reads commits the transaction."""
    conn, _, pid = world
    accrue(conn, 700)
    conn.execute("BEGIN IMMEDIATE")
    fs.points_late(conn, pid)
    assert conn.in_transaction
    conn.rollback()


def test_the_undo_brings_the_warning_back_and_both_are_in_the_journal(world):
    conn, client, pid = world
    accrue(conn, 700)
    press(client, pid, "700.00")
    row = fs.list_points_late(conn, period_id=pid)[0]["id"]
    r = post(client, "/finance/split/adjust/%d/delete" % row, "tok", **{"from": WEEK[0], "to": WEEK[1]})
    page = client.get(r.headers["Location"])
    assert page.headers["Location"].endswith("/finance/split/period/%d" % pid)            # back on the closed count
    html = text(client, page.headers["Location"])
    assert "точкам начислено ещё 700 ₽" in html and "data-points-late-done" not in html
    entries = [{"action": a, "author": who, "detail": json.loads(d)} for a, who, d in conn.execute(
        "SELECT action, author, detail FROM audit WHERE action LIKE 'points_late%' ORDER BY id")]
    said = [audit_text(e) for e in entries]
    assert said == ["Деление прибыли: Доначислено точкам за закрытый период 02.11.2026–08.11.2026 — 700 ₽, корректировка от 30.11.2026",
                    "Деление прибыли, корректировка отменена: Доначислено точкам за закрытый период 02.11.2026–08.11.2026 — 700 ₽, "
                    "корректировка от 30.11.2026"]
    assert all("700" not in audit_text(e, frozenset({"profit"})) for e in entries)
    press(client, pid, "700.00")                                                         # and may be written again
    assert len(fs.list_points_late(conn, period_id=pid)) == 1 and fs.points_late(conn) == []


def test_an_accrual_taken_off_is_said_in_its_own_words(world):
    conn, client, pid = world
    before = fs.compute(conn, *NEXT)["total"]["net"]
    accrue(conn, -120)
    html = text(client, "/finance/split/period/%d" % pid)
    assert "точкам снято 120 ₽ начислений" in html and "начислено ещё" not in html
    press(client, pid, "-120.00")
    assert fs.points_late(conn) == [] and fs.compute(conn, *NEXT)["total"]["net"] == before + 120
    assert fs.list_points_late(conn, period_id=pid)[0]["reason"].startswith("Снято начисление точкам")


def test_today_in_a_closed_period_refuses(world):
    conn, client, pid = world
    fs.close_period(conn, *NEXT, NOW, "owner")
    conn.commit()
    accrue(conn, 700)
    html = text(client, "/finance/split/period/%d" % pid)
    assert "начислено ещё 700 ₽" in html and "data-points-late-shut" in html and "/points-late" not in html
    r = press(client, pid, "700.00")
    assert rows(conn) == 0 and "корректировку поставить некуда" in text(client, r.headers["Location"])


def test_the_next_closing_keeps_the_correction_and_owes_nothing_for_it(world):
    """The period the correction lies in is closed too: its own difference is 0 (the correction is not its accrual), the correction stays."""
    conn, client, pid = world
    accrue(conn, 700)
    press(client, pid, "700.00")
    was = fs.compute(conn, *NEXT)
    second = fs.close_period(conn, *NEXT, NOW, "owner")
    conn.commit()
    assert fs.points_late(conn) == [] and fs.compute(conn, *NEXT)["total"] == was["total"]
    html = text(client, "/finance/split/period/%d" % pid)
    assert "data-points-late-done" in html and "Отменить корректировку" not in html
    row = fs.list_points_late(conn, period_id=pid)[0]["id"]
    with pytest.raises(finance.FinanceError, match="закрыт"):
        fs.delete_adjust(conn, row, NOW, "owner")
    accrue(conn, 40, "2026-11-20")
    assert [(l["id"], l["amount"]) for l in fs.points_late(conn)] == [(second, 40)]


def test_a_period_closed_before_the_accrual_has_no_warning(world):
    conn, client, pid = world
    old = fs.get_period(conn, pid)["result"]
    del old["points_auto"]
    conn.execute("UPDATE finance_period SET result_json = ? WHERE id = ?", (json.dumps(old, ensure_ascii=False), pid))
    conn.commit()
    accrue(conn, 700)
    assert fs.closed_points(conn, pid) is None and fs.points_late(conn) == []
    for url in ("/finance/split/period/%d" % pid, "/finance/split?from=%s&to=%s" % NEXT, "/finance/close?from=%s&to=%s" % NEXT):
        assert "data-points-late" not in text(client, url)
    press(client, pid, "700.00")
    assert rows(conn) == 0
    d = fd.dashboard(conn, "custom", "2026-11-30", *WEEK, visual=True)                      # as before: the ledger of today
    assert next(c["value"] for c in d["charts"]["kpis"] if c["key"] == "accrued") == 1000


def test_only_the_money_right_presses(world, tmp_path):
    conn, client, pid = world
    accrue(conn, 700)
    app = client.application
    for name, role in (("chats1", "chats"), ("viewer1", "viewer")):
        assert press(as_user(app, conn, name, role), pid, "700.00").status_code == 403
    point = conn.execute("SELECT id FROM point").fetchone()[0]
    assert press(as_user(app, conn, "point1", "point", point), pid, "700.00").status_code == 403
    assert rows(conn) == 0
    assert press(as_user(app, conn, "partner1", "partner"), pid, "700.00").status_code == 302 and rows(conn) == 1


def test_a_correction_typed_by_hand_is_named_in_the_warning(world):
    conn, client, pid = world
    accrue(conn, 700)

    def asked(html):                                                                        # the words of the window of the button
        return re.search(r'data-confirm-title="Учесть в следующем периоде\?" data-confirm="([^"]*)"', html).group(1)
    html = text(client, "/finance/split/period/%d" % pid)
    assert "data-points-late-manual" not in html and "ручные корректировки" not in asked(html) and "700 ₽" in asked(html)
    fs.add_adjust(conn, "2026-11-30", "Акк-1", "-700", "бонус точке", str(pid), NOW, "owner")
    conn.commit()
    html = text(client, "/finance/split/period/%d" % pid)
    assert "data-points-late-manual" in html and "бонус точке" in html and "начислено ещё 700 ₽" in html
    assert "уже есть ручные корректировки (1 шт.)" in asked(html) and "второй раз" in asked(html) and "700 ₽" in asked(html)


def test_the_dashboard_shows_the_closed_days_as_closed_and_the_late_sum_on_its_correction(world):
    conn, client, pid = world

    def accrued(start, end, chosen=None):
        d = fd.dashboard(conn, "custom", "2026-11-30", start, end, chosen, visual=True)
        return next(c["value"] for c in d["charts"]["kpis"] if c["key"] == "accrued"), d["charts"]["points"].get("closed_diff")
    assert accrued(*WEEK) == (300, 0) and accrued(*NEXT) == (300, 0)
    accrue(conn, 700)
    assert accrued(*WEEK) == (300, -700) and accrued(*NEXT) == (300, 0)
    press(client, pid, "700.00")
    assert accrued(*WEEK) == (300, -700) and accrued(*NEXT) == (1000, 700) and accrued("2026-11-01", "2026-11-30") == (1300, 0)
    assert accrued(*WEEK, {"point": "Точка-1"}) == (1000, None)                             # the saved result knows no points
    assert "data-points-closed-diff" in text(client, "/dashboard?p=custom&from=%s&to=%s" % WEEK)
    assert "data-points-closed-diff" not in text(client, "/dashboard?p=custom&from=2026-11-01&to=2026-11-30")


def test_the_dashboard_opens_on_a_part_of_an_import(tmp_path, monkeypatch):
    """The days of «Дашборд» may cut an import in two (finance_split refuses such days, the dashboard never does)."""
    from test_finance_split import do_import, setup
    conn = db(tmp_path)
    setup(conn)
    do_import(conn)                                                                         # 23.10–20.11
    for days in (("2026-11-01", "2026-11-30"), ("2026-11-18", "2026-11-19")):
        assert fd.dashboard(conn, "custom", "2026-11-30", *days, visual=True)["charts"]["kpis"]


def path_of(conn):
    return conn.execute("PRAGMA database_list").fetchone()[2]


def test_an_undo_during_the_closing_waits_and_is_refused(world, monkeypatch):
    """The race of the review: the correction is counted in the result being saved and undone before it is saved — then the difference
    came back and could be counted twice. The undo waits for the closing and is refused."""
    from threading import Event, Thread

    from tires_sync import store
    conn, client, pid = world
    accrue(conn, 700)
    press(client, pid, "700.00")
    row, path = fs.list_points_late(conn, period_id=pid)[0]["id"], path_of(conn)
    counted, ready, said, real = Event(), Event(), [], fs.compute

    def slow(*args, **kwargs):
        out = real(*args, **kwargs)
        counted.set()
        undo.join(1.0)                                                                       # time enough for an undo that does not wait
        return out

    def take_off():
        mine = store.connect(path)
        ready.set()                                                                            # connected: opening a base may write
        try:
            counted.wait(10)
            fs.delete_adjust(mine, row, NOW, "owner")
            mine.commit()
            said.append("undone")
        except finance.FinanceError as err:
            said.append(str(err))
        finally:
            mine.close()
    undo = Thread(target=take_off)
    monkeypatch.setattr(fs, "compute", slow)
    undo.start()
    assert ready.wait(10)
    second = fs.close_period(conn, *NEXT, NOW, "owner")
    conn.commit()
    undo.join()
    assert len(said) == 1 and "закрыт" in said[0]
    assert len(fs.list_points_late(conn, period_id=pid)) == 1 and fs.points_late(conn) == []
    saved = fs.get_period(conn, second)["result"]
    assert [e["amount"] for e in saved["expenses"] if e["day"] == "2026-11-30"] == [700]


def test_a_closing_waits_for_an_undo_begun_before_it(world):
    from threading import Thread

    from tires_sync import store
    conn, client, pid = world
    accrue(conn, 700)
    press(client, pid, "700.00")
    fs.delete_adjust(conn, fs.list_points_late(conn, period_id=pid)[0]["id"], NOW, "owner")   # not committed yet
    path = path_of(conn)

    def close():
        mine = store.connect(path)
        fs.close_period(mine, *NEXT, NOW, "owner")
        mine.commit()
        mine.close()
    closing = Thread(target=close)
    closing.start()
    closing.join(0.5)
    conn.commit()
    closing.join()
    saved = fs.get_period(conn, fs.periods(conn)[0]["id"] if fs.periods(conn)[0]["id"] != pid else fs.periods(conn)[1]["id"])["result"]
    assert not [e for e in saved["expenses"] if e["day"] == "2026-11-30"] and fs.points_late(conn, pid)[0]["amount"] == 700


def test_the_locks_are_kept_by_a_write_and_let_go_without_one(world):
    conn, _, pid = world
    conn.execute("BEGIN IMMEDIATE")
    fs.compute(conn, *NEXT)                                                                   # nothing they read commits the lock away
    assert conn.in_transaction
    pr.build(conn, "custom", *NEXT)
    assert conn.in_transaction
    close_wizard.check(conn, *NEXT, "1", "2026-11-30")
    assert conn.in_transaction
    conn.rollback()
    with pytest.raises(finance.FinanceError):
        fs.close_period(conn, *WEEK, NOW, "owner")
    assert not conn.in_transaction
    with pytest.raises(finance.FinanceError, match="закрыт"):
        fs.add_adjust(conn, WEEK[0], "Акк-1", "-100", "проверка", "", NOW, "owner")
    assert not conn.in_transaction
    fs.add_adjust(conn, NEXT[0], "Акк-1", "-100", "проверка", "", NOW, "owner")
    assert conn.in_transaction
    conn.rollback()
    with finance.write_lock(conn):                                                            # the wizard's refusal
        assert conn.in_transaction and not close_wizard.check(conn, *NEXT, "1", "2026-11-30")["ready"]
    assert not conn.in_transaction                                                            # nothing written: let go


def test_the_points_per_tyre_and_the_table_agree_with_the_card(world):
    conn, client, pid = world

    def seen(days):
        d = fd.dashboard(conn, "custom", "2026-11-30", *days, visual=True)
        card = next(c["value"] for c in d["charts"]["kpis"] if c["key"] == "accrued")
        rep = pr.build(conn, "custom", *days)
        assert d["now"]["point_fees"] == card == rep["now"]["point_fees"] == fd.brief(conn, *days)["point_fees"]
        assert d["points_apart"] == rep["points_apart"]
        return d["now"]["point_per_tyre"], sum(p["fee"] for p in rep["points"]), rep["points_apart"]
    assert seen(WEEK) == (75, 300, None) and seen(NEXT) == (75, 300, None)
    accrue(conn, 700)
    left = {"start": WEEK[0], "end": WEEK[1], "counted": [], "left": 700}
    assert seen(WEEK) == (75, 1000, {"since": 700, "late": 0, "periods": [left]}) and seen(NEXT) == (75, 300, None)
    url = "/finance/report?kind=custom&from=%s&to=%s"
    html = text(client, url % WEEK)
    assert "data-points-apart-total" in html and "700 ₽ не учтено" in html
    press(client, pid, "700.00")
    done = dict(left, counted=[{"day": "2026-11-30", "amount": 700}], left=0.0)
    assert seen(WEEK) == (75, 1000, {"since": 700, "late": 0, "periods": [done]})
    per_tyre, table, apart = seen(NEXT)
    assert (per_tyre, table, apart["since"], apart["late"]) == (250, 300, 0, 700)
    html = text(client, url % WEEK)
    assert "700 ₽ учтено корректировкой" in html and "не учтено" not in html
    assert "data-points-apart-said" in text(client, "/dashboard?p=custom&from=%s&to=%s" % WEEK)
    book = openpyxl.load_workbook(__import__("io").BytesIO(pr.act_xlsx(pr.build(conn, "custom", *WEEK), None)))
    assert [r[6] for r in book["Точки"].iter_rows(values_only=True) if str(r[0]).startswith("Итого точкам с учётом закрытия")] == [300]


def test_a_refusal_of_the_wizard_leaves_the_base_free(world):
    import sqlite3
    conn, client, pid = world
    r = post(client, "/finance/close", "tok", **{"from": NEXT[0], "to": NEXT[1], "mine": "1"})
    assert r.status_code == 302 and len(fs.periods(conn)) == 1
    other = sqlite3.connect(path_of(conn), timeout=0)
    other.execute("BEGIN IMMEDIATE")
    other.rollback()
    other.close()


def test_a_point_accrued_without_a_sale_has_its_row(world):
    conn, client, pid = world
    accrue(conn, 700, point="Точка-2")
    rep = pr.build(conn, "custom", *WEEK)
    apart = rep["points_apart"]
    assert {p["name"]: p["fee"] for p in rep["points"]} == {"Точка-1": 300, "Точка-2": 700}
    assert sum(p["fee"] for p in rep["points"]) - apart["since"] + apart["late"] == rep["now"]["point_fees"] == 300
    assert [p["name"] for p in pr.cards(rep)["points_rows"]] == ["Точка-1"]                    # the cards for a phone: as before
    book = openpyxl.load_workbook(__import__("io").BytesIO(pr.act_xlsx(rep, None)))
    lines = {r[0]: r[6] for r in book["Точки"].iter_rows(values_only=True)}
    assert lines["Точка-2"] == 700 and not [n for n in lines if str(n).startswith("Учтено корректировками")]
    press(client, pid, "700.00")
    assert "data-points-apart>" not in text(client, "/finance/report?kind=custom&from=%s&to=%s" % NEXT)       # 0 ₽ is not a line


def test_an_expense_deleted_while_its_period_closes_stays(world, monkeypatch):
    """The delete saw the period open and waited for the closing: its own check again refuses, the expense counted stays in the base."""
    from threading import Event, Thread

    from tires_sync import store
    conn, client, pid = world
    eid = finance.add_expense(conn, NEXT[0], "Домен", "100", "", NOW, "owner")
    conn.commit()
    counted, ready, seen_open, said, path, real, real_check = Event(), Event(), Event(), [], path_of(conn), fs.compute, finance.check_open

    def slow(*args, **kwargs):
        out = real(*args, **kwargs)
        counted.set()
        assert seen_open.wait(10)                                                            # the delete has read «open» before the closing ends
        return out

    def check(c, *days):
        real_check(c, *days)
        seen_open.set()

    def delete():
        mine = store.connect(path)
        ready.set()                                                                            # connected: opening a base may write
        try:
            counted.wait(10)
            finance.delete_expense(mine, eid, NOW, "owner")
            mine.commit()
            said.append("deleted")
        except finance.FinanceError as err:
            mine.rollback()
            said.append(str(err))
        finally:
            mine.close()
    monkeypatch.setattr(fs, "compute", slow)
    monkeypatch.setattr(finance, "check_open", check)
    going = Thread(target=delete)
    going.start()
    assert ready.wait(10)
    fs.close_period(conn, *NEXT, NOW, "owner")
    conn.commit()
    going.join()
    assert len(said) == 1 and "закрыт" in said[0]
    assert finance.get_expense(conn, eid)["amount"] == 100


def test_an_order_sold_in_parts_a_closed_period_shows_its_closed_count(tmp_path, monkeypatch):
    """2 tyres in each of two weeks: the ledger has the 300 ₽ in the first; the closed weeks per tyre — as they were closed, the open ones
    — shared as before."""
    conn = db(tmp_path)
    two_accounts(conn)
    labels(monkeypatch, {1: "Акк-1"})
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    for day in ("2026-11-05", "2026-11-12"):
        sales.add_sale(conn, day=day, goods_id="part" + day, brand_key="S1:Альфатайр", season="winter", diameter=16,
                       name="Альфатайр Зима 205/55 R16", ad_kind="single", pieces=2, sale_total=20000, supplier_price=8000, terms=None, fee_pct=0,
                       promo_pct=0, account_id=None, point="Точка-1", note="Заказ №1", now=NOW, author="o", today="2026-11-30", source="order")
    conn.commit()
    weeks = (WEEK, ("2026-11-09", "2026-11-15"))
    fees = lambda: [pr.build(conn, "custom", *w)["now"]["point_fees"] for w in weeks]                          # noqa: E731
    assert fees() == [150, 150]
    for w in weeks:
        fs.close_period(conn, *w, NOW, "owner")
    conn.commit()
    assert [p["amount"] for p in fs.points_late(conn)] == [] and fees() == [300, 0]
    for w in weeks:
        rep = pr.build(conn, "custom", *w)
        assert rep["points_apart"] is None and sum(p["fee"] for p in rep["points"]) + rep["points_rest"] == rep["now"]["point_fees"]
        assert rep["now"]["point_fees"] == fs.compute(conn, *w)["points_auto"]


def test_a_closing_of_the_report_saves_the_count_of_its_days(world, monkeypatch):
    """The count the report made under the lock is the one saved (not counted twice): the same as counted on its own."""
    conn, _, _ = world
    days = ("2026-11-09", "2026-11-15")
    count = json.loads(json.dumps(fs.compute(conn, *days), ensure_ascii=False))
    monkeypatch.setattr(pr, "issues", lambda *a, **k: [])
    pr.close(conn, "custom", *days, NOW, "owner")
    conn.commit()
    saved = fs.get_period(conn, max(p["id"] for p in fs.periods(conn)))["result"]
    assert {k: v for k, v in saved.items() if k != "settings"} == count
