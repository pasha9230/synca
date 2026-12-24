"""«Аналитика → Дашборд», the charts (the owner 2026-12-02, the mock-up agreed): the data of the charts in the page are the figures of
finance_dash (no formula of their own), the filters change them, an empty period says so, the rights, the dashboard writes nothing.
The names and the sums are made up."""
from __future__ import annotations

import json
import re
from html import unescape
import time

import pytest
from panel_helpers import login

from tires_sync import finance_dash as fd, finance_dash_charts as fc, finance_ledger as fl, finance_split as fs, point_payouts, sales
from test_finance import app_of, as_user
from test_finance_dash import NOW, base, card, db, labels, two_accounts

GENERAL_EZH = False         # figures of the positions without a term before «ЕЖ для всех» (conftest.general_ezh_of_the_module)

PERIOD = "/dashboard?p=custom&from=2026-11-16&to=2026-11-30"


def page_data(client, url):
    html = client.get(url).get_data(as_text=True)
    found = re.search(r"<div hidden id=\"dash-data\" data-json='(.*?)'>", html, re.S)
    assert found, "no data of the charts in the page"
    return html, json.loads(unescape(found.group(1)))


def kpi(data, key):
    return next(k for k in data["kpis"] if k["key"] == key)


def test_the_page_carries_the_figures_of_the_dashboard(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    owner = app.test_client()
    login(owner)
    html, data = page_data(owner, PERIOD)
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")
    now = d["now"]
    assert len(data["kpis"]) == 8 and [k["key"] for k in data["kpis"]][:5] == ["revenue", "profit", "net", "pieces", "avg_order"]
    for key in ("revenue", "profit", "net", "pieces", "avg_order"):
        card_ = next(c for c in d["cards"] if c["key"] == key)
        assert kpi(data, key)["value"] == now[key] and kpi(data, key)["delta"] == card_["delta"], key
    assert kpi(data, "revenue")["spark"] == [w["revenue"] for w in fc.spark_weeks(d)] == [w["revenue"] for w in d["weeks"][:-1]]   # 30.11: 1 day
    # the line by day and by week sums to the cards; the period before day to day
    assert sum(x["revenue"] for x in data["trend"]["days"]) == now["revenue"] == 90000
    assert sum(x["profit"] for x in data["trend"]["weeks"]) == now["profit"] == 18000
    assert sum(x["prev_revenue"] for x in data["trend"]["days"]) == 20000 and len(data["trend"]["days"]) == 15
    # the accounts, the sizes, the brands, the seasons, the heat map: the same sales
    assert {a["name"]: a["revenue"] for a in data["accounts"]} == {a["name"]: a["revenue"] for a in d["accounts"]}
    assert sum(a["revenue"] for a in data["accounts"]) == now["revenue"]
    assert [(s["name"], s["pieces"]) for s in data["sizes"]] == [(s["name"], s["pieces"]) for s in d["sizes"]]
    assert {b["name"]: (b["pieces"], b["profit_per_tyre"]) for b in data["brands"]} == {"Альфатайр": (8, 1500), "Бетатайр": (4, 1500)}
    assert sum(w["Зима"] + w["Лето"] + w["Всесезон"] + w["не указан"] for w in data["seasons"]) == now["pieces"]
    assert sum(w["Лето"] for w in data["seasons"]) == 4
    assert sum(c["pieces"] for r in data["heat"]["rows"] for c in r["cells"] if c) == now["pieces"]
    # the waterfall: наценка − the articles = the net of the card
    fall = data["waterfall"]
    assert fall[0] == {"name": "Наценка", "amount": now["profit"], "total": True}
    assert fall[-1]["amount"] == now["net"] == 14100 and round(sum(s["amount"] for s in fall[:-1]), 2) == now["net"]
    assert {s["name"]: s["amount"] for s in fall[1:-1]} == {"Авито — просмотры": -2000, "Домен": -1000, fs.AUTO_POINTS_ARTICLE: -900}
    # the page: the canvases, a table and a hint each, the library of our own
    for chart in ("trend", "accounts", "sizes", "brands", "seasons", "waterfall", "cash"):
        assert 'data-chart-card="%s"' % chart in html, chart
    assert html.count("data-dash-table") >= 8 and "vendor/chart-4.4.1.umd.min.js" in html and "cdnjs" not in html
    assert 'data-kpi="revenue"' in html and "90 000 ₽" in html and "Главные цифры" in html


def test_the_filters_change_the_charts(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    owner = app.test_client()
    login(owner)
    _, brand = page_data(owner, PERIOD + "&brand=Бетатайр")
    assert kpi(brand, "revenue")["value"] == 30000 and sum(x["revenue"] for x in brand["trend"]["days"]) == 30000
    assert [b["name"] for b in brand["brands"]] == ["Бетатайр"] and brand["sliced"]
    assert [s["name"] for s in brand["waterfall"]] == ["Наценка", "Расходы", "Чистая прибыль"]       # a share of the accounts: one step
    assert kpi(brand, "accrued")["value"] is None and kpi(brand, "avito_per_tyre")["value"] is None       # not cut by a brand: said
    _, account = page_data(owner, PERIOD + "&account=Акк-2")
    assert kpi(account, "revenue")["value"] == 20000 and [a["name"] for a in account["accounts"]] == ["Акк-2"]
    _, point = page_data(owner, PERIOD + "&point=Точка-2")
    assert kpi(point, "pieces")["value"] == 4 and [r["name"] for r in point["points"]["rows"]] == ["Точка-2"]
    _, week = page_data(owner, "/dashboard?p=week")
    assert week["start"] != "2026-11-16"


def test_an_empty_period_says_so(tmp_path, monkeypatch):
    """#152: no sale — no false share, no chart of nothing: a plain «нет продаж»."""
    app, conn = app_of(tmp_path)
    labels(monkeypatch, {})
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1')")
    card(conn, 40, "oth", "2026-11-21", [(4, 5000, "Альфатайр 205/55 R16")], point_id=1)            # 4 refused, 0 sold
    owner = app.test_client()
    login(owner)
    html, data = page_data(owner, PERIOD)
    assert not data["has_sales"] and kpi(data, "loss_pct")["value"] is None and kpi(data, "loss_pct")["extra"] == "нет продаж за период"
    assert html.count("data-dash-empty") >= 5 and 'id="dash-trend"' not in html and 'id="dash-sizes"' not in html
    assert "100,0 %" not in html and html.count('title="нет продаж за период"') == 3                  # the 2 old cards and the old point
    assert data["points"]["rows"][0]["refuse_pct"] is None and data["points"]["avg_refuse_pct"] is None
    assert data["funnel"]["orders"] == 1 and data["funnel"]["refused"] == 1


def stage_name(conn, role):
    return conn.execute("SELECT name FROM order_stage WHERE role = ? AND pipeline_id = 1", (role,)).fetchone()[0]


def journal(conn, oid, roles, day):
    names = [stage_name(conn, r) for r in roles]
    conn.execute("INSERT INTO order_event (order_id, at, author, kind, text) VALUES (?,?,?,?,?)",
                 (oid, day + "T10:00:00", "o", "created", "Заказ создан на этапе «%s»" % names[0]))
    for a, b in zip(names, names[1:]):
        conn.execute("INSERT INTO order_event (order_id, at, author, kind, text) VALUES (?,?,?,?,?)",
                     (oid, day + "T12:00:00", "o", "stage", "Этап: «%s» → «%s»" % (a, b)))
    conn.commit()


def test_the_way_of_the_orders_by_the_roles_of_the_stages(tmp_path, monkeypatch):
    conn = db(tmp_path)
    labels(monkeypatch, {})
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1'), (2, 'Точка-2')")
    item = [(4, 5000, "Альфатайр 205/55 R16")]
    card(conn, 101, "done", "2026-11-20", item, point_id=1)
    journal(conn, 101, ["new", "placed", "moving", "at_point", "done"], "2026-11-20")
    card(conn, 102, "cancel", "2026-11-21", item, point_id=2)                    # cancelled before the tyres came: «О»
    journal(conn, 102, ["new", "placed", "cancel"], "2026-11-21")
    card(conn, 103, "oth", "2026-11-22", item, point_id=2)                       # no journal: its stage now; on «На ОТХ»: «Н»
    card(conn, 104, "done", "2026-11-01", item, point_id=1)                      # created before the period: not counted
    card(conn, 105, "new", "2026-11-23", item, point_id=1)
    got = fc.funnel(conn, {"start": "2026-11-16", "end": "2026-11-30", "chosen": {}})
    assert [s["orders"] for s in got["steps"]] == [4, 3, 2, 2, 1] and got["orders"] == 4
    assert got["cancelled"] == 1 and got["refused"] == 1
    # a stage renamed since (the rename the panel wrote down): its old name in the journal still counts
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                 (NOW, "system", "stage_renamed", json.dumps({"stage": "moving", "from": "Старое имя", "to": "Едет"})))
    card(conn, 106, "cancel", "2026-11-24", item, point_id=2)
    conn.execute("INSERT INTO order_event (order_id, at, author, kind, text) VALUES (106, ?, 'o', 'stage', ?)",
                 ("2026-11-24T12:00:00", "Этап: «%s» → «Старое имя»" % stage_name(conn, "placed")))
    conn.commit()
    got = fc.funnel(conn, {"start": "2026-11-16", "end": "2026-11-30", "chosen": {}})
    assert [s["orders"] for s in got["steps"]] == [5, 4, 3, 2, 1]
    one = fc.funnel(conn, {"start": "2026-11-16", "end": "2026-11-30", "chosen": {"point": "Точка-1"}})
    assert [s["orders"] for s in one["steps"]] == [2, 1, 1, 1, 1]
    other = fc.funnel(conn, {"start": "2026-11-16", "end": "2026-11-30", "chosen": {"brand": "Бетатайр"}})
    assert other["orders"] == 0


def test_the_points_take_issued_and_accrued_from_the_payouts(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1'), (2, 'Точка-2')")
    conn.commit()
    fake = [{"point": "Точка-1", "day": "2026-11-20", "issue_pieces": 4, "total": 300.0},
            {"point": "Точка-1", "day": "2026-11-28", "issue_pieces": 0, "total": 1000.0},                 # a bonus
            {"point": "Точка-2", "day": "2026-11-10", "issue_pieces": 4, "total": 300.0}]                  # the period before
    seen = {}

    def items(conn_, start, end, point_id=None, report=None):
        seen["point"] = point_id
        return [e for e in fake if start <= e["day"] <= end and (point_id is None or e["point"] == ("Точка-1", "Точка-2")[point_id - 1])]
    monkeypatch.setattr(point_payouts, "items", items)
    monkeypatch.setattr(point_payouts, "ledger_report", lambda *a: {})
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", visual=True)
    pts = {r["name"]: r for r in d["charts"]["points"]["rows"]}
    assert (pts["Точка-1"]["issued"], pts["Точка-1"]["accrued"], pts["Точка-1"]["sold"]) == (4, 1300.0, 8)
    assert (pts["Точка-2"]["issued"], pts["Точка-2"]["accrued"]) == (0, 0.0)
    acc = kpi(d["charts"], "accrued")
    assert acc["value"] == 1300.0 and acc["before"] == 300.0 and acc["good"] is None
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"point": "Точка-2"}, visual=True)
    assert seen["point"] == 2 and kpi(d["charts"], "accrued")["value"] == 0
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"point": "Точка из файла"}, visual=True)
    assert kpi(d["charts"], "accrued")["value"] is None and not d["charts"]["points"]["fees"]           # not in the panel: not «0 ₽»


def test_the_money_by_week_is_the_dds_and_the_dashboard_writes_nothing(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    two_accounts(conn)
    labels(monkeypatch, {1: "Акк-1"})
    card(conn, 1, "done", "2026-12-02", [(4, 5000, "Альфатайр 205/55 R16")])
    sales.add_sale(conn, day="2026-12-02", goods_id="g1", brand_key="S1:Альфатайр", season="winter", diameter=16, name="Альфатайр 205/55 R16",
                   ad_kind="single", pieces=4, sale_total=20000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, account_id=None,
                   point="Точка-1", note="Заказ №1", now=NOW, author="o", today="2026-12-02", source="order")
    conn.commit()
    before = conn.execute("SELECT COUNT(*) FROM finance_auto").fetchone()[0]
    owner = app.test_client()
    login(owner)
    _, data = page_data(owner, "/dashboard?p=custom&from=2026-12-01&to=2026-12-02")
    assert conn.execute("SELECT COUNT(*) FROM finance_auto").fetchone()[0] == before            # read only
    # on the same connection, with a write of its own not committed yet: the rows ДДС counts are undone, the other write stays
    conn.execute("INSERT INTO app_state (key, value) VALUES ('test-own-write', '1')")
    got = fd.dashboard(conn, "custom", "2026-12-03", "2026-12-01", "2026-12-02", visual=True)["charts"]["cash"]
    assert conn.execute("SELECT COUNT(*) FROM finance_auto").fetchone()[0] == before
    assert conn.in_transaction and conn.execute("SELECT value FROM app_state WHERE key = 'test-own-write'").fetchone() == ("1",)
    conn.rollback()
    dds = fl.dds(conn, "2026-12-01", "2026-12-02", "week", NOW)
    assert conn.execute("SELECT COUNT(*) FROM finance_auto").fetchone()[0] > before                  # ДДС itself writes them
    conn.rollback()
    assert data["cash"]["in"] == got["in"] == dds["total"]["in"] > 0 and data["cash"]["end"] == dds["total"]["end"]
    assert sum(w["in"] for w in data["cash"]["weeks"]) == dds["total"]["in"]
    assert data["cash"]["weeks"][-1]["balance"] == dds["total"]["end"]


def test_only_the_owner_and_the_partner_see_the_charts(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    partner = as_user(app, conn, "partner1", "partner")
    assert "dash-data" in partner.get(PERIOD).get_data(as_text=True)
    for login_name, role in (("chats1", "chats"), ("viewer1", "viewer")):
        other = as_user(app, conn, login_name, role)
        page = other.get(PERIOD)
        assert page.status_code == 403 and "dash-data" not in page.get_data(as_text=True)


def test_five_thousand_orders_with_the_charts(tmp_path, monkeypatch):
    conn = db(tmp_path)
    two_accounts(conn)
    stage = conn.execute("SELECT id FROM order_stage WHERE code = 'done'").fetchone()[0]
    conn.executemany("INSERT INTO order_card (id, stage_id, created_at, created_by, entered_at, updated_at, responsible) VALUES (?,?,?,?,?,?,?)",
                     [(i + 1, stage, "2026-11-%02dT10:00:00" % (1 + i % 28), "o", NOW, NOW, "m%d" % (i % 4)) for i in range(5000)])
    rows = [("2026-%02d-%02d" % (10 + (i % 2), 1 + i % 28), "g%d" % (i % 300), "S1:Бренд%d" % (i % 12), "winter", 16,
             "Бренд%d Модель%d 205/%d R16" % (i % 12, i % 40, 40 + i % 30), "single", 4, 20000.0, 30000.0 + i, 24000.0, 0.0, 0.0, 0.0, 0.0,
             6000.0, None, "Точка-%d" % (i % 3), "Заказ №%d" % (i + 1), "order", NOW, "o") for i in range(5000)]
    conn.executemany("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                     "bonus_total, monthly_total, fee_total, promo_total, margin_total, account_id, point, note, source, created, author) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    started = time.monotonic()
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-01", "2026-11-30", visual=True)
    took = time.monotonic() - started
    print("dashboard with the charts of 5000 orders: %.2f s" % took)
    assert d["charts"]["funnel"]["orders"] == 5000 and sum(x["revenue"] for x in d["charts"]["trend"]["days"]) == d["now"]["revenue"]
    assert took < 15, took
