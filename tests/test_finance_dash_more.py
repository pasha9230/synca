"""«Дашборд 2.0» (the owner 2026-12-08): the one-line summary, «Что сделать» with the links and the orders «На точке» too long, «Куда ушли
деньги» (the same sums as the cards, the shares of «Раздел прибыли»), «Объём × наценка». The names and the sums are made up."""
from __future__ import annotations

from panel_helpers import login

from tires_sync import finance_dash as fd, finance_dash_more as fm, finance_split as fs
from test_finance import app_of
from test_finance_dash import base, card, db

GENERAL_EZH = False         # figures of the positions without a term before «ЕЖ для всех» (conftest.general_ezh_of_the_module)


def _d(conn, **kw):
    return fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", visual=True, **kw)


def test_the_headline_is_of_the_cards(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    h = fm.headline(_d(conn))
    assert h["text"].startswith("Период: оборот 90 тыс ₽ (+350 %), чистая 14 тыс ₽") and "шин 12." in h["text"]


def test_the_actions_have_links_and_no_stuck_line(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    conn.execute("INSERT INTO point (name) VALUES ('Точка-А')")
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    card(conn, 501, "at_point", "2026-11-01", [(4, 5000, "Альфатайр 205/55 R16")], point_id=pid)     # long «На точке»: no line (2026-11-26)
    d = _d(conn)
    acts = fm.actions(conn, d, "2026-11-30")
    assert acts and "stuck" not in {a["key"] for a in acts} and "stuck_days" not in d["settings"]
    assert all(a["href"] for a in acts)                                          # every action leads somewhere
    assert fm.LINKS["low_margin"][0] == fm.LINKS["brand"][0] == "/settings/channels/general"    # «Бренды и наценки» since 2026-12-08
    levels = [a["level"] for a in acts]
    assert levels == sorted(levels, key=lambda x: 0 if x == "warn" else 1)


def test_the_money_flow_is_the_cards_and_the_shares_of_the_split(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    d = _d(conn)
    flow = fm.money_flow(conn, d)
    steps = flow["steps"]
    assert steps[0]["amount"] == d["now"]["revenue"] and round(steps[0]["amount"] + steps[1]["amount"], 2) == d["now"]["profit"]
    assert steps[-1]["amount"] == d["now"]["net"]
    split = fs.compute(conn, d["start"], d["end"])
    assert {p["name"]: p["share"] for p in flow["people"]} == {p["name"]: p["share"] for p in split["people"]
                                                               if abs(p["share"]) >= 0.01 or abs(p["result"]) >= 0.01}
    assert fm.money_flow(conn, _d(conn, chosen={"brand": "Бетатайр"}))["people"] == []      # a slice: no shares


def test_the_matrix_splits_the_sizes(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    m = fm.matrix(_d(conn))
    got = {g["key"]: [r["name"] for r in g["rows"]] for g in m["groups"]}
    assert sorted(sum(got.values(), [])) == sorted(s["name"] for s in _d(conn)["sizes"])
    assert m["avg"] == 1500                                       # the average «наценка» on a tyre of the period


def test_the_page_shows_the_new_blocks_and_the_cards_stay(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    owner = app.test_client()
    login(owner)
    html = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30").get_data(as_text=True)
    for mark in ("data-dash-headline", "data-dash-todo", 'data-chart-card="flow"', 'data-chart-card="matrix"',
                 'data-card="revenue"', "data-dash-people"):
        assert mark in html, mark
    sliced = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30&brand=Бетатайр").get_data(as_text=True)
    assert "data-dash-people" not in sliced and "Доли участников — только без среза" in sliced


def test_month_back_keeps_the_days_and_clamps_the_last_day():
    assert fd.month_back("2026-12-01", "2026-12-25") == ("2026-11-01", "2026-11-25")
    assert fd.month_back("2027-03-01", "2027-03-31") == ("2027-02-01", "2027-02-28")
    assert fd.month_back("2027-01-05", "2027-01-11") == ("2026-12-05", "2026-12-11")
    assert fd.compare_mode("bogus") == "prev" and fd.compare_mode("none") == "none"


def test_compare_with_a_month_back_or_nothing(tmp_path, monkeypatch):
    """«Сравнить с» (Дашборд 2.0): the cards against the same days a month back (16–30.11 → 16–30.10: no sales, so the change is from 0),
    or with no change at all; the figures of the period themselves do not change."""
    conn = db(tmp_path)
    base(conn, monkeypatch)
    prev, month, none = _d(conn), _d(conn, compare_to="month"), _d(conn, compare_to="none")
    assert (month["prev_start"], month["prev_end"]) == ("2026-10-16", "2026-10-30") and month["compare"] == "month"
    assert prev["now"] == month["now"] == none["now"]
    rev = {d["compare"]: next(c for c in d["cards"] if c["key"] == "revenue") for d in (prev, month, none)}
    assert rev["prev"]["before"] == 20000 and rev["month"]["before"] == 0 and rev["none"]["delta"] is None
    assert none["charts"]["trend"]["prev"] is False and all(x["prev_revenue"] == 0 for x in none["charts"]["trend"]["days"])
    assert len(month["charts"]["trend"]["days"]) == 15


def test_the_page_compare_select_funnel_line_and_more_button(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    card(conn, 601, "new", "2026-11-20", [(4, 5000, "Альфатайр 205/55 R16")])
    owner = app.test_client()
    login(owner)
    html = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30&cmp=month").get_data(as_text=True)
    assert 'name="cmp"' in html and '<option value="month" selected>' in html and "сравнение с 16.10" in html
    assert "data-kpis-more" in html and "data-funnel-worst" in html
    none = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30&cmp=none").get_data(as_text=True)
    assert "без сравнения" in none and "Оборот, прошлый" not in none


def test_no_compare_leaves_no_change_on_any_card_nor_in_the_export(tmp_path, monkeypatch):
    from tires_sync import dash_export
    conn = db(tmp_path)
    base(conn, monkeypatch)
    none = _d(conn, compare_to="none")
    assert all(k["delta"] is None for k in none["charts"]["kpis"])
    assert "prev_revenue" not in [f.key for f in dash_export.spec_of("trend_day", none["charts"]).fields]
    assert "prev_revenue" in [f.key for f in dash_export.spec_of("trend_day", _d(conn)["charts"]).fields]
    assert [s["key"] for s in _d(conn, compare_to="month")["signals"]] == [s["key"] for s in _d(conn)["signals"]]
