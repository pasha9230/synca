"""«Дашборд 2.0» (the owner 2026-12-08): the one-line summary, «Что сделать» with the links and the orders «На точке» too long, «Куда ушли
деньги» (the same sums as the cards, the shares of «Раздел прибыли»), «Объём × наценка». The names and the sums are made up."""
from __future__ import annotations

from panel_helpers import login

from tires_sync import finance_dash as fd, finance_dash_more as fm, finance_split as fs
from test_finance import app_of
from test_finance_dash import base, card, db


def _d(conn, **kw):
    return fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", visual=True, **kw)


def test_the_headline_is_of_the_cards(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    h = fm.headline(_d(conn))
    assert h["text"].startswith("Период: оборот 90 тыс ₽ (+350 %), чистая 14 тыс ₽") and "шин 12." in h["text"]


def test_the_actions_have_links_and_the_orders_stuck_at_a_point(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    conn.execute("INSERT INTO point (name) VALUES ('Точка-А')")
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    card(conn, 501, "at_point", "2026-11-20", [(4, 5000, "Альфатайр 205/55 R16")], point_id=pid)     # 10 days: stuck
    card(conn, 502, "at_point", "2026-11-28", [(4, 5000, "Альфатайр 205/55 R16")], point_id=pid)     # 2 days: not yet
    d = _d(conn)
    acts = {a["key"]: a for a in fm.actions(conn, d, "2026-11-30")}
    assert acts["stuck"]["title"] == "На точке дольше 5 дн.: 1 заказ" and "Точка-А — 1" in acts["stuck"]["text"]
    assert acts["stuck"]["href"].startswith("/orders?v=list&s=")
    assert all(a["href"] for a in acts.values())                                  # every action leads somewhere
    assert fm.LINKS["low_margin"][0] == fm.LINKS["brand"][0] == "/settings/channels/general"    # «Бренды и наценки» since 2026-12-08
    d["settings"]["stuck_days"] = 1
    assert "2 заказа" in {a["key"]: a for a in fm.actions(conn, d, "2026-11-30")}["stuck"]["title"]
    levels = [a["level"] for a in fm.actions(conn, d, "2026-11-30")]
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
    for mark in ("data-dash-headline", "data-dash-todo", 'data-chart-card="flow"', 'data-chart-card="matrix"', 'name="stuck_days"',
                 'data-card="revenue"', "data-dash-people"):
        assert mark in html, mark
    sliced = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30&brand=Бетатайр").get_data(as_text=True)
    assert "data-dash-people" not in sliced and "Доли участников — только без среза" in sliced
