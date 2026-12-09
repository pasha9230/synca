"""«Дашборд → План» (the owner 2026-12-08): the plan of a month by the administrator, the journal, the fact against the plan, % and the
forecast by the pace; the cards of the page do not change. The names and the sums are made up."""
from __future__ import annotations

import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_dash as fd, finance_dash_plan as fp
from test_finance import app_of, as_user
from test_finance_dash import NOW, base, db


def test_no_plan_in_the_code_a_month_saved_empty_has_none(tmp_path):
    conn = db(tmp_path)
    assert fp.plans(conn) == {} and fp.plan_of(conn, "2026-12") == {}      # a public repository: the administrator enters the plan
    fp.save_plan(conn, "2026-12", {"revenue": "1000"}, NOW, "owner")
    fp.save_plan(conn, "2026-12", {"revenue": "", "net": "", "pieces": ""}, NOW, "owner")
    assert fp.plan_of(conn, "2026-12") == {}


def test_the_plan_is_saved_checked_and_journaled(tmp_path):
    conn = db(tmp_path)
    fp.save_plan(conn, "2027-01", {"revenue": "4 000 000", "net": "450000,5", "pieces": "400"}, NOW, "owner")
    assert fp.plan_of(conn, "2027-01") == {"revenue": 4000000.0, "net": 450000.5, "pieces": 400}
    text = fp.journal(conn)[0]["text"]
    assert "январь 2027" in text and "Оборот: — → 4 000 000" in text.replace(" ", " ") and fp.journal(conn)[0]["author"] == "owner"
    for bad in ({"revenue": "abc"}, {"pieces": "2.5"}, {"revenue": "-1"}):
        with pytest.raises(finance.FinanceError):
            fp.save_plan(conn, "2027-01", bad, NOW, "owner")
    with pytest.raises(finance.FinanceError):
        fp.save_plan(conn, "2027-13", {"revenue": "1"}, NOW, "owner")
    assert fp.plan_of(conn, "2027-01")["pieces"] == 400 and len(fp.journal(conn)) == 1
    fp.save_plan(conn, "2027-01", {"revenue": "4000000", "net": "450000.5", "pieces": "400"}, NOW, "owner")   # nothing changed
    assert len(fp.journal(conn)) == 1


def test_the_progress_fact_percent_and_forecast(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)                                         # November: 110 000 of turnover, 16 tyres
    fp.save_plan(conn, "2026-11", {"revenue": "300000", "pieces": "60"}, NOW, "owner")
    d = fd.dashboard(conn, "month", "2026-11-15")                   # 15 of 30 days gone: the sale of the 10th only
    p = d["plan"]
    assert (p["gone"], p["days"], p["over"]) == (15, 30, False)
    rev = {r["key"]: r for r in p["rows"]}
    assert rev["revenue"]["fact"] == d["now"]["revenue"] == 20000            # the same figure as the card «Оборот»
    assert rev["revenue"]["forecast"] == 40000 and rev["revenue"]["pct"] == pytest.approx(6.7) and rev["revenue"]["left"] == 280000
    assert rev["pieces"]["fact"] == 4 and rev["pieces"]["forecast"] == 8 and "net" not in rev
    # a period of the month's second half: the fact is still from the 1st (the days before the period read as well)
    d = fd.dashboard(conn, "custom", "2026-12-05", "2026-11-16", "2026-11-30")
    rev = {r["key"]: r for r in d["plan"]["rows"]}
    assert d["plan"]["over"] and rev["revenue"]["fact"] == 110000 == rev["revenue"]["forecast"]
    assert rev["revenue"]["fact"] == fd.summary(fd.facts(conn, "2026-11-01", "2026-11-30"), "2026-11-01", "2026-11-30")["revenue"]
    # a slice: no plan (the plan is of the whole business)
    assert fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"brand": "Бетатайр"})["plan"] is None


def test_the_cards_do_not_change_with_a_plan(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    before = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", visual=True)
    fp.save_plan(conn, "2026-11", {"revenue": "300000", "net": "50000", "pieces": "60"}, NOW, "owner")
    after = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", visual=True)
    assert before["plan"] is None and after["plan"]
    for key in ("now", "before", "cards", "weeks", "models", "sizes", "points", "accounts", "signals", "charts"):
        assert before[key] == after[key], key


def test_the_administrator_sets_the_partner_sees(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    owner = app.test_client()
    login(owner)
    fp.save_plan(conn, "2026-12", {"revenue": "1234567"}, NOW, "owner")
    html = owner.get("/dashboard/plan?m=2026-12").get_data(as_text=True)
    assert "data-plan-save" in html and 'value="1234567"' in html and "Декабрь 2026" in html
    assert post(owner, "/dashboard/plan", "tok", month="2027-02", revenue="1000000", net="", pieces="").status_code == 302
    assert fp.plan_of(conn, "2027-02") == {"revenue": 1000000.0}
    assert "февраль 2027" in owner.get("/dashboard/plan").get_data(as_text=True)
    partner = as_user(app, conn, "partner1", "partner")
    page = partner.get("/dashboard/plan?m=2027-02").get_data(as_text=True)
    assert "data-plan-save" not in page and "план задаёт администратор" in page
    assert post(partner, "/dashboard/plan", "tok", month="2027-02", revenue="5").status_code == 403
    assert fp.plan_of(conn, "2027-02") == {"revenue": 1000000.0}
    for login_name, role in (("chats1", "chats"), ("viewer1", "viewer")):
        other = as_user(app, conn, login_name, role)
        assert other.get("/dashboard/plan").status_code == 403
        assert post(other, "/dashboard/plan", "tok", month="2027-02", revenue="5").status_code == 403


def test_the_dashboard_shows_the_progress(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    fp.save_plan(conn, "2026-11", {"revenue": "300000"}, NOW, "owner")
    owner = app.test_client()
    login(owner)
    html = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30").get_data(as_text=True)
    assert "data-dash-plan" in html and 'data-plan="revenue"' in html and "План на ноябрь 2026" in html and "итог месяца" in html
    assert 'href="/dashboard/plan"' in html
    page = owner.get("/dashboard/plan?m=2026-11").get_data(as_text=True)             # the month opened: its own progress
    assert "План на ноябрь 2026" in page and "итог месяца" in page
    assert "data-dash-plan" not in owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30&brand=Бетатайр").get_data(as_text=True)
