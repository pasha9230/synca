"""The points' accrual of «Пункты выдачи» is an expense «Точкам» by itself (the owner 2026-12-07, the audit of 01–07.12): «Раздел прибыли»,
«Дашборд», «Отчёт за период» and the ДДС check take it from one function (finance_split.period_expenses); a manual «Выплата точкам» of
the same days is not counted twice; the days of an import and of a closed period stay as they were. «Расходы не внесены?» asks only for
the articles that repeat. The names and the sums are made up."""
from __future__ import annotations

import pytest

from tires_sync import (finance, finance_dash as fd, finance_ledger, finance_split as fs, order_report, period_report as pr, point_payouts,
                        sales)
from test_finance_dash import db, labels, two_accounts
from test_finance_split import NOW, do_import, setup

GENERAL_EZH = False         # figures of the positions without a term before «ЕЖ для всех» (conftest.general_ezh_of_the_module)

DEC = ("2026-12-01", "2026-12-07")
N = [0]


def sale(conn, day, order, sale_total, supplier, pieces=4, point="Точка-1"):
    N[0] += 1
    return sales.add_sale(conn, day=day, goods_id="p%d" % N[0], brand_key="S1:Альфатайр", season="winter", diameter=16,
                          name="Альфатайр Зима 205/55 R16", ad_kind="single", pieces=pieces, sale_total=sale_total, supplier_price=supplier,
                          terms=None, fee_pct=0, promo_pct=0, account_id=None, point=point, note="Заказ №%d" % order, now=NOW, author="o",
                          today="2026-12-31", source="order")


def december(conn, monkeypatch):
    """Акк-1: order 1 (4 tyres, Точка-1, margin 8 000); Акк-2: order 3 (4 tyres, Точка-2, margin 4 000); a correction of Точка-1 +150 ₽
    (2 tyres by hand); Домен 1 000 common on the same day."""
    two_accounts(conn)
    labels(monkeypatch, {1: "Акк-1", 3: "Акк-2"})
    sale(conn, "2026-12-02", 1, 40000, 8000)
    sale(conn, "2026-12-03", 3, 20000, 4000, point="Точка-2")
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    pid = conn.execute("SELECT id FROM point WHERE name = 'Точка-1'").fetchone()[0]
    point_payouts.adjust(conn, pid, None, "пересчёт", "2026-12-04", NOW, "owner", pieces=2)
    finance.add_expense(conn, "2026-12-04", "Домен", 1000, "", NOW, "owner", split_to="common")   # the day of an accrual too
    conn.commit()


def test_the_accrual_of_the_points_is_the_expense_everywhere(tmp_path, monkeypatch):
    conn = db(tmp_path)
    december(conn, monkeypatch)
    fee = order_report.build(conn, *DEC)["total"]["fee"]                     # = «Пункты выдачи» of the days
    assert fee == 75 * 8 + 150                                               # 8 tyres issued × 75 + the correction
    split = fs.compute(conn, *DEC)
    assert split["by_kind"]["points"] == fee and split["points_auto"] == fee
    auto = [e for e in split["expenses"] if e["auto"]]
    assert {e["day"]: e["amount"] for e in auto} == {"2026-12-02": 300, "2026-12-03": 300, "2026-12-04": 150}
    assert all(e["kind"] == fs.SPLIT_POINTS and e["article"] == fs.AUTO_POINTS_ARTICLE for e in auto)
    acc = {a["label"]: a for a in split["accounts"]}
    assert (acc["Акк-1"]["pay"], acc["Акк-2"]["pay"]) == (4, 4)               # shared by the tyres the points are paid for
    assert acc["Акк-1"]["points"] == acc["Акк-2"]["points"] == fee / 2
    assert split["total"]["net"] == 12000 - 1000 - fee                        # was 11 000 (the points 0)
    assert split["expenses_total"] == 1000 + fee
    d = fd.dashboard(conn, "custom", "2026-12-07", *DEC)
    assert d["now"]["expenses"] == split["expenses_total"] and d["now"]["net"] == split["total"]["net"]
    dacc = {a["name"]: a for a in d["accounts"]}
    assert dacc["Акк-1"]["expenses"] == pytest.approx(acc["Акк-1"]["own"] + acc["Акк-1"]["points"] + acc["Акк-1"]["common"])
    rep = pr.build(conn, "custom", *DEC)
    assert rep["now"]["net"] == split["total"]["net"] and rep["points_expense"] == fee
    m = finance_ledger.match(conn, *DEC, 0.0, 0.0, 0.0, 0.0)
    line = next(l for l in m["lines"] if l["name"].startswith("Точкам по разделу"))
    assert line["amount"] == -fee and "начислено точкам в разделе 750" in line["why"].replace("\xa0", " ")


def test_a_manual_payout_of_the_same_days_is_not_counted_twice(tmp_path, monkeypatch):
    conn = db(tmp_path)
    december(conn, monkeypatch)
    before = fs.compute(conn, *DEC)
    finance.add_expense(conn, "2026-12-06", fs.POINTS_ARTICLE, 5000, "", NOW, "owner")
    finance.add_expense(conn, "2026-12-06", "Аренда у точки", 400, "", NOW, "owner", split_to="points")   # another article: counted
    conn.commit()
    after = fs.compute(conn, *DEC)
    assert after["by_kind"]["points"] == before["by_kind"]["points"] + 400
    assert after["replaced"] == [{"day": "2026-12-06", "article": fs.POINTS_ARTICLE, "amount": 5000}]
    assert any("не учтены, чтобы не считать дважды" in n for n in after["notes"])
    assert fd.dashboard(conn, "custom", "2026-12-07", *DEC)["now"]["net"] == after["total"]["net"]


def test_an_imported_period_is_not_counted_again(tmp_path, monkeypatch):
    conn = db(tmp_path)
    setup(conn)
    do_import(conn)
    before = fs.compute(conn, "2026-10-23", "2026-11-20")
    labels(monkeypatch, {7: "Акк-1"})
    sale(conn, "2026-11-05", 7, 40000, 8000)                              # a panel sale with a point on a day of the import
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    point_payouts.adjust(conn, conn.execute("SELECT id FROM point").fetchone()[0], 300, "бонус", "2026-11-06", NOW, "owner")
    conn.commit()
    assert order_report.build(conn, "2026-10-23", "2026-11-20")["total"]["fee"] > 0
    after = fs.compute(conn, "2026-10-23", "2026-11-20")
    assert after["by_kind"]["points"] == before["by_kind"]["points"] == 900   # the file's own
    assert not any(e["auto"] for e in after["expenses"])


def test_a_closed_period_is_not_counted_again(tmp_path, monkeypatch):
    conn = db(tmp_path)
    december(conn, monkeypatch)
    monkeypatch.setattr(fs, "points_accrued", lambda report: {})            # closed as before the fix: the points 0
    fs.close_period(conn, *DEC, NOW, "owner")
    closed = fs.periods(conn)[0]
    monkeypatch.undo()
    labels(monkeypatch, {1: "Акк-1", 3: "Акк-2"})
    got = fs.compute(conn, *DEC)
    assert got["by_kind"]["points"] == 0 and got["total"]["net"] == 11000
    stored = fs.get_period(conn, closed["id"])["result"]
    assert stored["total"]["net"] == got["total"]["net"]
    # the days after the closed period are counted
    labels(monkeypatch, {1: "Акк-1", 3: "Акк-2", 5: "Акк-1"})
    sale(conn, "2026-12-08", 5, 40000, 8000)
    conn.commit()
    assert fs.compute(conn, "2026-12-08", "2026-12-08")["by_kind"]["points"] == 300


def test_the_missing_expenses_ask_only_for_the_repeating_articles(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    for day, article in (("2026-09-15", "Подписка"), ("2026-10-28", "Подписка"), ("2026-10-29", "Разовый ремонт")):
        finance.add_expense(conn, day, article, "300", "", NOW, "owner")
    conn.commit()
    texts = " ".join(i["text"] for i in pr.issues(conn, "2026-11-02", "2026-11-08") if i["kind"] == "noexp")
    assert "«Подписка»" in texts and "Разовый ремонт" not in texts


def test_the_missing_expenses_skip_an_imported_period(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    do_import(conn)                                                         # its «Расходы» lie on its days (23.10–20.11)
    for day in ("2026-08-10", "2026-09-10"):                              # typed in two months, but not in the period before
        finance.add_expense(conn, day, "Домен", "300", "", NOW, "owner")
    conn.commit()
    texts = " ".join(i["text"] for i in pr.issues(conn, "2026-11-21", "2026-12-19") if i["kind"] == "noexp")
    assert "Домен" not in texts


def test_an_order_sold_in_two_weeks_is_accrued_as_in_the_ledger(tmp_path, monkeypatch):
    """An order sold in parts in two weeks: its whole accrual lies on the day of its first sale, as «Пункты выдачи» keeps it (ledger_report)
    — the weeks add up to the fortnight, a sum the office set is counted once, the ДДС check matches the ledger (the review 2026-12-07)."""
    conn = db(tmp_path)
    two_accounts(conn)
    labels(monkeypatch, {1: "Акк-1"})
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    pid = conn.execute("SELECT id FROM point WHERE name = 'Точка-1'").fetchone()[0]
    sale(conn, "2026-12-02", 1, 20000, 4000, pieces=2)
    sale(conn, "2026-12-09", 1, 20000, 4000, pieces=2)
    conn.commit()
    week1, week2, both = fs.compute(conn, *DEC), fs.compute(conn, "2026-12-08", "2026-12-14"), fs.compute(conn, "2026-12-01", "2026-12-14")
    ledger = point_payouts.items(conn, *DEC, None, point_payouts.ledger_report(conn, *DEC, "2026-12-31"))
    assert week1["points_auto"] == sum(e["total"] for e in ledger if DEC[0] <= e["day"] <= DEC[1]) == 300
    assert week2["points_auto"] == 0 and both["points_auto"] == 300
    point_payouts.fix_items(conn, [(pid, "order:1")], "issue", 200, "договорились", NOW, "owner", today="2026-12-31")
    conn.commit()
    week1, week2, both = fs.compute(conn, *DEC), fs.compute(conn, "2026-12-08", "2026-12-14"), fs.compute(conn, "2026-12-01", "2026-12-14")
    assert (week1["points_auto"], week2["points_auto"], both["points_auto"]) == (200, 0, 200)     # once, not in each week
    assert fd.dashboard(conn, "custom", "2026-12-14", "2026-12-08", "2026-12-14")["now"]["net"] == week2["total"]["net"]
