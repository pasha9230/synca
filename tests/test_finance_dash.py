"""«Аналитика → Дашборд» (the owner 2026-11-30): the figures of a period against the one before, the expenses as «Раздел прибыли» shares
them, «невыкуп» and «отмена», the slices, every signal on and off, the rights, the speed. The names and the sums are made up."""
from __future__ import annotations

import time

import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_dash as fd, finance_split as fs, orders, sales, store
from test_finance import app_of, as_user

GENERAL_EZH = False         # figures of the positions without a term before «ЕЖ для всех» (conftest.general_ezh_of_the_module)

NOW = "2026-11-30T12:00:00"
N = [0]


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    return conn


def labels(monkeypatch, mapping):
    """order → «Аккаунт» of the table (the label of the responsible / of the Avito account is tested in order_sheet)."""
    monkeypatch.setattr(fs, "_order_labels", lambda conn, ids: {o: mapping.get(o, "") for o in ids})


def sale(conn, day, order, sale_total, supplier, pieces=4, brand="S1:Альфатайр", name="Альфатайр Зима 205/55 R16", point="Точка-1",
         season="winter", diameter=16):
    N[0] += 1
    return sales.add_sale(conn, day=day, goods_id="g%d" % N[0], brand_key=brand, season=season, diameter=diameter, name=name, ad_kind="single",
                          pieces=pieces, sale_total=sale_total, supplier_price=supplier, terms=None, fee_pct=0, promo_pct=0, account_id=None,
                          point=point, note="Заказ №%d" % order, now=NOW, author="o", today="2026-11-30", source="order")


def card(conn, oid, code, day, items, reason="", point_id=None, responsible=""):
    stage = conn.execute("SELECT id FROM order_stage WHERE code = ?", (code,)).fetchone()[0]
    conn.execute("INSERT INTO order_card (id, stage_id, created_at, created_by, entered_at, updated_at, cancel_reason, point_id, responsible) "
                 "VALUES (?,?,?,?,?,?,?,?,?)", (oid, stage, day + "T10:00:00", "o", day + "T11:00:00", day + "T11:00:00", reason, point_id,
                                                responsible))
    for qty, unit, name in items:
        conn.execute("INSERT INTO order_item (order_id, goods_id, name, brand_key, season, diameter, qty, supplier_price, sale_unit) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (oid, "x%d" % oid, name, "S1:Альфатайр", "winter", 16, qty, unit * 0.8, unit))
    conn.commit()


def two_accounts(conn):
    fs.save_members(conn, [{"id": None, "name": "Партнёр А", "role": "holder", "logins": []},
                           {"id": None, "name": "Партнёр Б", "role": "partner", "logins": []}], NOW, "owner")
    a, b = (m["id"] for m in fs.settings(conn)["members"])
    fs.save_accounts(conn, [{"label": "Акк-1", "aliases": "", "shares": {a: "50", b: "50"}},
                            {"label": "Акк-2", "aliases": "", "shares": {a: "100"}}], NOW, "owner")
    conn.commit()


def base(conn, monkeypatch):
    """Ноябрь 16–30 (the period) and 1–15 (the one before). Акк-1: orders 1, 2 (Альфатайр, Бетатайр); Акк-2: order 3."""
    two_accounts(conn)
    labels(monkeypatch, {1: "Акк-1", 2: "Акк-1", 3: "Акк-2", 11: "Акк-1"})
    sale(conn, "2026-11-20", 1, 40000, 8000)                                                      # margin 40000 − 32000 = 8000
    sale(conn, "2026-11-25", 2, 30000, 6000, brand="S1:Бетатайр", name="Бетатайр Лето 195/65 R15", season="summer", diameter=15)
    sale(conn, "2026-11-28", 3, 20000, 4000, pieces=4, point="Точка-2")                           # margin 4000
    sale(conn, "2026-11-10", 11, 20000, 4000)                                                     # the period before: margin 4000
    for day, article, amount, split_to in (("2026-11-21", "Авито — просмотры", 2000, "acc:Акк-1"), ("2026-11-22", "Домен", 1000, "common"),
                                           ("2026-11-05", "Домен", 500, "common")):
        finance.add_expense(conn, day, article, amount, "", NOW, "owner", split_to=split_to)
    conn.commit()


def test_the_figures_of_the_period_and_the_change(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")
    now = d["now"]
    assert (d["prev_start"], d["prev_end"]) == ("2026-11-01", "2026-11-15")
    # the expenses: Avito 2 000 + Домен 1 000 + the points' accrual of «Пункты выдачи» 900 (12 tyres issued × 75, by itself since 2026-12-07)
    assert now["revenue"] == 90000 and now["profit"] == 18000 and now["expenses"] == 3900 and now["net"] == 14100
    assert now["margin"] == 20.0 and now["net_margin"] == pytest.approx(15.7) and now["expense_share"] == pytest.approx(21.7)
    assert now["pieces"] == 12 and now["per_day"] == 0.8 and now["avg_price"] == 7500 and now["profit_per_tyre"] == 1500
    assert now["net_per_tyre"] == 1175 and now["avg_order"] == 30000 and now["orders"] == 3
    cards = {c["key"]: c for c in d["cards"]}
    assert cards["revenue"]["before"] == 20000 and cards["revenue"]["delta"] == 70000 and cards["revenue"]["rel"] == 350.0
    assert cards["revenue"]["good"] is True and cards["expenses"]["good"] is False            # more expenses: worse
    assert cards["margin"]["delta"] == 0.0 and cards["margin"]["rel"] is None                  # a share changes in п.п.
    # the same net as «Раздел прибыли» for the same days
    assert fs.compute(conn, "2026-11-16", "2026-11-30")["total"]["net"] == now["net"]
    acc = {a["name"]: a for a in d["accounts"]}
    # Акк-1: its Avito 2 000 + the common 1 000 × 8/12 + the points 900 × 8/12; Акк-2: 1 000 × 4/12 + 900 × 4/12
    assert acc["Акк-1"]["expenses"] == pytest.approx(3266.67) and acc["Акк-2"]["expenses"] == pytest.approx(633.33)
    assert acc["Акк-1"]["net_per_tyre"] == pytest.approx((14000 - 3266.67) / 8, abs=0.01)
    assert [m["name"] for m in d["models"]][:1] and {s["name"] for s in d["sizes"]} == {"205/55 R16", "195/65 R15"}
    assert sum(w["revenue"] for w in d["weeks"]) == 110000 and len(d["weeks"]) >= fd.WEEKS_MIN


def test_the_periods_week_month_custom(tmp_path):
    assert fd.period("week", "2026-11-30") == ("week", "2026-11-24", "2026-11-30")
    assert fd.period("month", "2026-11-30") == ("month", "2026-11-01", "2026-11-30")
    assert fd.period("custom", "2026-11-30", "2026-11-20", "2026-11-10") == ("custom", "2026-11-10", "2026-11-20")
    assert fd.period("custom", "2026-11-30", "плохо", "") == ("month", "2026-11-01", "2026-11-30")
    assert fd.period("", "2026-12-01", "2026-11-23", "2026-11-29") == ("custom", "2026-11-23", "2026-11-29")   # ?from=…&to=… with no p
    assert fd.period("", "2026-12-01", "2026-11-23", "") == ("month", "2026-12-01", "2026-12-01")
    assert fd.previous("2026-11-01", "2026-11-30") == ("2026-10-02", "2026-10-31")


def test_slices_share_the_expenses_of_the_account(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    one = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"account": "Акк-1"})["now"]
    assert one["revenue"] == 70000 and one["expenses"] == pytest.approx(3266.67)
    brand = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"brand": "Бетатайр"})["now"]
    assert brand["revenue"] == 30000 and brand["pieces"] == 4
    assert brand["expenses"] == pytest.approx(3266.67 / 2, abs=0.01)                          # half of Акк-1's tyres
    assert brand["avito_per_tyre"] is None                                                     # Avito is by account, not by brand
    size = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"size": "205/55 R16", "point": "Точка-2"})["now"]
    assert size["revenue"] == 20000
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"season": "Лето", "nonsense": "x"})
    assert d["chosen"] == {"season": "Лето"} and d["now"]["revenue"] == 30000
    assert "Бетатайр" in d["options"]["brand"] and "15" in d["options"]["diameter"]


def test_refusals_and_cancels(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1')")
    card(conn, 21, "cancel", "2026-11-20", [(4, 5000, "Альфатайр 205/55 R16")])                              # cancelled before: «О»
    card(conn, 22, "cancel", "2026-11-21", [(2, 6000, "Альфатайр 205/55 R16")], reason="Отказ клиента", point_id=1)   # «Н»
    card(conn, 23, "oth", "2026-11-22", [(4, 4000, "Альфатайр 205/55 R16")], point_id=1)                     # on «На ОТХ»: «Н»
    card(conn, 24, "cancel", "2026-10-01", [(4, 4000, "Альфатайр 205/55 R16")])                              # another period
    now = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")["now"]
    assert now["cancel_pieces"] == 4 and now["cancel_sum"] == 20000
    assert now["refuse_pieces"] == 6 and now["refuse_sum"] == 28000
    assert now["refuse_pct"] == pytest.approx(100 * 6 / 22, abs=0.1) and now["cancel_pct"] == pytest.approx(100 * 4 / 22, abs=0.1)
    points = {p["name"]: p for p in fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")["points"]}
    assert points["Точка-1"]["refused"] == 6 and points["Точка-1"]["refuse_pct"] == pytest.approx(100 * 6 / 14, abs=0.1)


def test_no_sales_no_shares_and_no_signal(tmp_path, monkeypatch):
    """2026-12-02: a period with refusals and cancels but nothing sold showed «Невыкуп 62,7 %» and false signals → «—», no signal."""
    app, conn = app_of(tmp_path)
    labels(monkeypatch, {})
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1'), (2, 'Точка-2')")
    for i in range(3):
        card(conn, 40 + i, "oth", "2026-11-21", [(4, 5000, "Альфатайр 205/55 R16")], point_id=1)   # Точка-1: 12 refused, 0 sold
    card(conn, 50, "cancel", "2026-11-20", [(4, 5000, "Альфатайр 205/55 R16")], point_id=2)        # Точка-2: 4 cancelled
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")
    now = d["now"]
    assert now["pieces"] == 0 and now["refuse_pieces"] == 12 and now["cancel_pieces"] == 4                    # the pieces as they are
    assert now["refuse_pct"] is None and now["cancel_pct"] is None and now["loss_pct"] is None
    pts = {p["name"]: p for p in d["points"]}
    assert pts["Точка-1"]["refused"] == 12 and pts["Точка-1"]["refuse_pct"] is None
    assert "refuse" not in _sig(conn, min_point_tyres=1, refuse_pp=1)
    owner = app.test_client()
    login(owner)
    html = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30").get_data(as_text=True)
    assert html.count('title="нет продаж за период"') == 4 and "62,7" not in html                          # 2 cards + 2 points
    assert "Точка «" not in html


def test_a_point_with_no_sales_has_no_share_beside_the_others(tmp_path, monkeypatch):
    conn = db(tmp_path)
    labels(monkeypatch, {})
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1'), (2, 'Точка-2')")
    for i in range(5):
        sale(conn, "2026-11-20", 300 + i, 20000, 4000, point="Точка-1")                                 # Точка-1 sells 20
    for i in range(3):
        card(conn, 60 + i, "oth", "2026-11-21", [(4, 5000, "Альфатайр 205/55 R16")], point_id=2)       # Точка-2: 12 refused, 0 sold
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")
    assert d["now"]["refuse_pct"] == pytest.approx(100 * 12 / 32, abs=0.1)                                # the whole still has a share
    pts = {p["name"]: p for p in d["points"]}
    assert pts["Точка-2"]["refuse_pct"] is None and pts["Точка-1"]["refuse_pct"] == 0
    assert "refuse" not in _sig(conn, min_point_tyres=1, refuse_pp=1)


def _sig(conn, start="2026-11-16", end="2026-11-30", **settings):
    f = fd.facts(conn, "2026-10-01", end)
    s = dict(fd.DEFAULTS, **settings)
    p = fd.previous(start, end)
    return {x["key"].split(":")[0]: x for x in fd.signals(conn, f, start, end, fd.avito_spend(conn, start, end),
                                                          fd.avito_spend(conn, *p), s, fd.feed_sizes(conn))}


def test_signal_the_week_fell_and_not(tmp_path, monkeypatch):
    conn = db(tmp_path)
    labels(monkeypatch, {1: "Акк-1", 2: "Акк-2"})
    sale(conn, "2026-11-18", 1, 50000, 10000)                  # the week before: 50 000
    sale(conn, "2026-11-26", 2, 39000, 8000)                   # this week: 39 000 (−22 %)
    got = _sig(conn)
    assert "drop" in got and "Акк-1" in got["drop"]["text"] and "Альфатайр" not in got["drop"]["text"].split("Просели")[0]
    assert "drop" not in _sig(conn, drop_pct=25)


def test_signal_the_refusals_of_a_point_and_not(tmp_path, monkeypatch):
    conn = db(tmp_path)
    labels(monkeypatch, {})
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1'), (2, 'Точка-2')")
    for i in range(5):
        sale(conn, "2026-11-20", 100 + i, 20000, 4000, point="Точка-1")          # 20 tyres, no refusal
        sale(conn, "2026-11-20", 200 + i, 20000, 4000, point="Точка-2")          # 20 tyres
    card(conn, 31, "oth", "2026-11-21", [(4, 5000, "Альфатайр 205/55 R16")], point_id=2)   # Точка-2: 4 of 24 = 16,7 %; average 4/44 = 9,1 %
    got = _sig(conn)
    assert "refuse" in got and "Точка-2" in got["refuse"]["title"]
    assert "refuse" not in _sig(conn, refuse_pp=8)
    assert "refuse" not in _sig(conn, min_point_tyres=30)


def test_signal_avito_per_tyre_grew_and_not(tmp_path, monkeypatch):
    conn = db(tmp_path)
    labels(monkeypatch, {1: "Акк-1", 2: "Акк-1"})
    acc = conn.execute("INSERT INTO account (name, feed_token, created) VALUES ('Аккаунт Альфа', 't1', ?)", (NOW,)).lastrowid
    monkeypatch.setattr("tires_sync.connections.get_sheet_label", lambda conn, account_id: "Акк-1")
    sale(conn, "2026-11-10", 1, 20000, 4000)
    sale(conn, "2026-11-20", 2, 20000, 4000)
    for day, spend in (("2026-11-10", 400), ("2026-11-20", 600)):              # 100 → 150 ₽ a tyre: +50 %
        conn.execute("INSERT INTO ad_spend_day (account_id, avito_id, day, spend) VALUES (?, 5, ?, ?)", (acc, day, spend))
    conn.commit()
    got = _sig(conn)
    assert "avito" in got and "+50" in got["avito"]["title"]
    assert "avito" not in _sig(conn, avito_growth_pct=60)
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")
    assert d["now"]["avito"] == 600 and d["now"]["avito_per_tyre"] == 150
    assert {a["name"]: a for a in d["accounts"]}["Акк-1"]["avito_per_tyre"] == 150


def test_signals_of_the_sizes_and_the_brand(tmp_path, monkeypatch):
    conn = db(tmp_path)
    labels(monkeypatch, {})
    for i in range(3):
        sale(conn, "2026-11-20", 300 + i, 40000, 8000)                                     # 205/55 R16: 2 000 a tyre
    sale(conn, "2026-11-20", 310, 13000, 3000, brand="S1:Бетатайр", name="Бетатайр 195/65 R15")   # 195/65 R15: 250 a tyre
    got = _sig(conn)
    assert "low_margin" in got and "195/65 R15" in got["low_margin"]["text"] and "205/55 R16" not in got["low_margin"]["text"]
    assert "low_margin" not in _sig(conn, low_margin_pct=100)
    assert "brand" in got and "Альфатайр" in got["brand"]["title"]                       # 12 of 16 = 75 %
    assert "brand" not in _sig(conn, brand_share_pct=80)
    assert "no_stock" not in got                                                         # no feed known: not counted
    conn.execute("INSERT INTO catalog_item (goods_id, data, first_seen, last_seen) VALUES ('f1', ?, ?, ?)",
                 ('{"width": 205, "height": 55, "diameter": 16, "brand_raw": "Альфатайр", "model_raw": "Зима"}', NOW, NOW))
    conn.execute("INSERT INTO published_state (account_id, goods_id, price, base_price, point, snapshot) VALUES (1, 'f1', 1, 1, 'p', '<Ad/>')")
    conn.commit()
    got = _sig(conn)
    assert "no_stock" in got and "195/65 R15" in got["no_stock"]["text"] and "205/55 R16" not in got["no_stock"]["text"]


def test_the_thresholds_are_saved_and_checked(tmp_path):
    conn = db(tmp_path)
    assert fd.signal_settings(conn) == fd.DEFAULTS
    form = {k: str(v) for k, v in fd.DEFAULTS.items()}
    form["drop_pct"] = "15,5"
    fd.save_signal_settings(conn, form, NOW, "owner")
    assert fd.signal_settings(conn)["drop_pct"] == 15.5
    assert "Падение продаж" in finance.list_events(conn)[0]["text"]
    for key, bad in (("drop_pct", "0"), ("hot_sizes", "2.5"), ("brand_share_pct", "abc")):
        with pytest.raises(finance.FinanceError):
            fd.save_signal_settings(conn, dict(form, **{key: bad}), NOW, "owner")
    assert fd.signal_settings(conn)["drop_pct"] == 15.5


def test_only_the_owner_and_the_partner(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    owner = app.test_client()
    login(owner)
    page = owner.get("/dashboard?p=week")
    assert page.status_code == 200 and "Главные цифры" in page.get_data(as_text=True)
    assert 'href="/dashboard"' in owner.get("/orders").get_data(as_text=True)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/dashboard").status_code == 200
    form = {k: str(v) for k, v in fd.DEFAULTS.items()}
    assert post(partner, "/dashboard/settings", "tok", **dict(form, drop_pct="30")).status_code == 302
    assert fd.signal_settings(conn)["drop_pct"] == 30
    conn.execute("INSERT INTO point (name) VALUES ('Т1')")
    conn.commit()
    point_id = conn.execute("SELECT id FROM point").fetchone()[0]
    for login_name, role, pid in (("chats1", "chats", None), ("viewer1", "viewer", None), ("point1", "point", point_id)):
        other = as_user(app, conn, login_name, role, pid)
        assert other.get("/dashboard").status_code == 403
        assert post(other, "/dashboard/settings", "tok", **dict(form, drop_pct="40")).status_code == 403
        assert 'href="/dashboard"' not in other.get("/whats-new").get_data(as_text=True)
    assert fd.signal_settings(conn)["drop_pct"] == 30


def test_the_page_with_data_and_slices(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    owner = app.test_client()
    login(owner)
    html = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30&brand=Бетатайр").get_data(as_text=True)
    assert 'data-card="revenue"' in html and "30 000 ₽" in html and "data-dash-weeks" in html and "Сбросить срезы" in html


def test_five_thousand_orders_load_fast(tmp_path, monkeypatch):
    conn = db(tmp_path)
    two_accounts(conn)
    rows = []
    stage = conn.execute("SELECT id FROM order_stage WHERE code = 'done'").fetchone()[0]
    conn.executemany("INSERT INTO order_card (id, stage_id, created_at, created_by, entered_at, updated_at, responsible) VALUES (?,?,?,?,?,?,?)",
                     [(i + 1, stage, NOW, "o", NOW, NOW, "manager%d" % (i % 4)) for i in range(5000)])
    for i in range(5000):
        day = "2026-%02d-%02d" % (10 + (i % 2), 1 + i % 28)
        rows.append((day, "g%d" % (i % 300), "S1:Бренд%d" % (i % 12), "winter", 16, "Бренд%d Модель%d 205/%d R16" % (i % 12, i % 40, 40 + i % 30),
                     "single", 4, 20000.0, 30000.0 + i, 24000.0, 0.0, 0.0, 0.0, 0.0, 6000.0, None, "Точка-%d" % (i % 3), "Заказ №%d" % (i + 1),
                     "order", NOW, "o"))
    conn.executemany("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                     "bonus_total, monthly_total, fee_total, promo_total, margin_total, account_id, point, note, source, created, author) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    started = time.monotonic()
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-01", "2026-11-30")
    took = time.monotonic() - started
    print("dashboard of 5000 orders: %.2f s" % took)
    assert d["now"]["orders"] == 2500 and took < 5, took


def test_the_finance_lines_of_the_other_pages_for_the_owner_and_the_partner_only(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    pages = ("/analytics?from=2026-11-16&to=2026-11-30", "/orders/report?from=2026-11-16&to=2026-11-30",
             "/points/payouts?from=2026-11-16&to=2026-11-30", "/economics", "/economics/ads?start=2026-11-16&end=2026-11-29")
    owner = app.test_client()
    login(owner)
    for page in pages:
        html = owner.get(page).get_data(as_text=True)
        assert "data-finance-brief" in html, page
    html = owner.get(pages[0]).get_data(as_text=True)
    assert "14\u00a0100\u00a0₽" in html                                                  # the net after the expenses (the points' 900 too)
    assert "Бонус + ЕЖ по" in owner.get(pages[1]).get_data(as_text=True)
    viewer = as_user(app, conn, "viewer1", "viewer")
    for page in pages:
        assert "data-finance-brief" not in viewer.get(page).get_data(as_text=True), page


def test_the_yield_by_the_terms_of_the_orders_sold(tmp_path, monkeypatch):
    from tires_sync import calc_terms
    conn = db(tmp_path)
    base(conn, monkeypatch)
    for oid, brand in ((1, "S1:Альфатайр"), (2, "S1:Бетатайр")):
        conn.execute("INSERT INTO order_card (id, stage_id, created_at, created_by, entered_at, updated_at) VALUES (?, 1, ?, 'o', ?, ?)",
                     (oid, "2026-11-19T10:00:00", NOW, NOW))
        conn.execute("INSERT INTO order_item (order_id, goods_id, name, brand_key, season, diameter, qty, supplier_price, sale_unit) "
                     "VALUES (?, 'g', 'Шина', ?, 'winter', 16, 4, 8000, 10000)", (oid, brand))
    calc_terms.add_term(conn, {"brand_key": "S1:Альфатайр", "season": "", "radius": "", "supplier_pct": "5", "our_pct": "1",
                               "valid_from": "2026-11-01"}, NOW, "o")
    assert fd.orders_terms(conn, "2026-11-16", "2026-11-30") == {"margin": 1920.0, "orders": 1, "missing": 0}
    assert fd.orders_terms(conn, "2026-10-01", "2026-10-31") is None


def test_the_accounts_match_the_split_on_an_imported_period(tmp_path, monkeypatch):
    """The file's «продано, шт» of every row shares the expenses, as «Раздел прибыли» (the review 2026-11-30): a row not «Продано» with
    sold tyres, an account with refusals only."""
    conn = db(tmp_path)
    two_accounts(conn)
    labels(monkeypatch, {})
    conn.execute("INSERT INTO finance_import (id, title, start_day, end_day, verified, hand_json, report_json, author, created_at) "
                 "VALUES (1, 'проверено', '2026-11-01', '2026-11-15', 'да', '{}', '{}', 'owner', ?)", (NOW,))
    rows = [(1, "2026-11-03", "Акк-1", 4, 40000, 8000, "Р", "Продано", 4, 4), (2, "2026-11-04", "Акк-1", 2, 20000, 0, "Р", "Возврат", 2, 2),
            (3, "2026-11-05", "Акк-2", 4, 30000, 0, "Н", "Невыкуп", 0, 4), (4, "2026-11-06", "Акк-2", 2, 10000, 0, "Р", "Возврат", 2, 0)]
    for line, day, acc, qty, sale_sum, profit, code, result, sold, pay in rows:
        conn.execute("INSERT INTO finance_verified_row (batch_id, line, day, account, brand, size, model, qty, sum_mim, sum_sale, profit, point, "
                     "code, result, sold_qty, pay_qty) VALUES (1,?,?,?,'Альфатайр','205/55/16','Зима',?,0,?,?,'Точка-1',?,?,?,?)",
                     (line, day, acc, qty, sale_sum, profit, code, result, sold, pay))
    finance.add_expense(conn, "2026-11-06", "Домен", 600, "", NOW, "owner", split_to="common", batch_id=1)
    finance.add_expense(conn, "2026-11-07", "Выплата точкам", 1000, "", NOW, "owner", batch_id=1)
    conn.commit()
    split = {a["label"]: a for a in fs.compute(conn, "2026-11-01", "2026-11-15")["accounts"]}
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-01", "2026-11-15")
    exp = fd.account_expenses(fd.facts(conn, "2026-11-01", "2026-11-15"), "2026-11-01", "2026-11-15")
    for label in ("Акк-1", "Акк-2"):
        a = split[label]
        assert exp[label] == pytest.approx(a["own"] + a["points"] + a["common"] - a["adjust"], abs=0.01), label
    assert split["Акк-2"]["common"] == pytest.approx(150)                                   # 600 × 2/8: «продано» of a row not «Продано»
    assert d["now"]["net"] == pytest.approx(fs.compute(conn, "2026-11-01", "2026-11-15")["total"]["net"], abs=0.01)
    assert d["now"]["refuse_pieces"] == 4
    lines = {a["name"]: a for a in d["accounts"]}
    assert lines["Акк-1"]["expenses"] == pytest.approx(exp["Акк-1"], abs=0.01)                # the table «Аккаунты» = «Раздел прибыли»


def test_a_strange_custom_period_falls_back_to_the_month(tmp_path):
    assert fd.period("custom", "2026-11-30", "0001-01-01", "2026-11-30") == ("month", "2026-11-01", "2026-11-30")
    assert fd.period("custom", "2026-11-30", "2024-01-01", "2026-11-30") == ("month", "2026-11-01", "2026-11-30")
    assert fd.period("custom", "2026-11-30", "2025-12-01", "2026-11-30")[0] == "custom"


def test_working_as_a_point_sees_no_money(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    conn.execute("INSERT INTO point (id, name) VALUES (5, 'Т5')")
    conn.commit()
    owner = app.test_client()
    login(owner)
    with owner.session_transaction() as session:
        session["as_point"] = 5
    assert owner.get("/dashboard").status_code == 403
    assert "data-finance-brief" not in owner.get("/orders/report?from=2026-11-16&to=2026-11-30").get_data(as_text=True)


def _terms_orders(conn):
    """Orders 1, 2 (Акк-1), 3 (Акк-2) of the period and 11 of the one before, with positions; a term for Альфатайр from 01.11 (5 % + ЁЖ 1 %),
    a newer one from 25.11 (7 % + 1 %) that an order of 19.11 must not take; order 3 has one position of a brand without a term."""
    from tires_sync import calc_terms
    for oid, day in ((1, "2026-11-19"), (2, "2026-11-26"), (3, "2026-11-27"), (11, "2026-11-09")):
        card(conn, oid, "done", day, [(4, 10000, "Шина")])
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, brand_key, season, diameter, qty, supplier_price, sale_unit) "
                 "VALUES (3, 'y', 'Другая', 'S1:Гаммашина', 'summer', 15, 2, 5000, 6000)")
    calc_terms.add_term(conn, {"brand_key": "S1:Альфатайр", "season": "", "radius": "", "supplier_pct": "5", "our_pct": "1",
                               "valid_from": "2026-11-01"}, NOW, "o")
    calc_terms.add_term(conn, {"brand_key": "S1:Альфатайр", "season": "", "radius": "", "supplier_pct": "7", "our_pct": "1",
                               "valid_from": "2026-11-25"}, NOW, "o")
    conn.commit()


def _card_line(conn, oid):
    """The line of the order's card (calc_terms.for_card), the one the dashboard and the report must give."""
    from tires_sync import calc_terms
    row = conn.execute("SELECT id, webmim_id, webmim_number, created_at FROM order_card WHERE id = ?", (oid,)).fetchone()
    items = [dict(zip(("brand_key", "season", "diameter", "qty", "supplier_price"), r)) for r in conn.execute(
        "SELECT brand_key, season, diameter, qty, supplier_price FROM order_item WHERE order_id = ?", (oid,))]
    return calc_terms.for_card(conn, dict(zip(("id", "webmim_id", "webmim_number", "created_at"), row), items=items))


def test_the_dashboard_shows_the_yield_by_the_terms_as_the_order_card(tmp_path, monkeypatch):
    conn = db(tmp_path)
    base(conn, monkeypatch)
    plain = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")
    _terms_orders(conn)
    d = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30")
    lines = {oid: _card_line(conn, oid) for oid in (1, 2, 3, 11)}
    assert [lines[o]["margin"] for o in (1, 2, 3, 11)] == [1920.0, 2560.0, 2560.0, 1920.0]      # 19.11: 6 %; 26.11 and after: 8 %
    cards = {c["key"]: c for c in d["cards"]}
    assert cards["terms"]["value"] == lines[1]["margin"] + lines[2]["margin"] + lines[3]["margin"]
    assert cards["terms"]["before"] == lines[11]["margin"] and cards["terms"]["delta"] == 7040 - 1920
    assert d["terms"] == {"margin": 7040.0, "orders": 3, "missing": 1}
    assert d["terms_accounts"]["Акк-1"]["margin"] == 4480 and d["terms_accounts"]["Акк-2"]["margin"] == 2560
    # a figure of its own: «наценка», the expenses, the net and «Раздел прибыли» are what they were
    for key in ("revenue", "profit", "expenses", "net", "margin", "net_margin"):
        assert d["now"][key] == plain["now"][key], key
    assert fs.compute(conn, "2026-11-16", "2026-11-30")["total"]["net"] == d["now"]["net"] == 14100
    # by the account; not by a brand (the terms are the line of a whole order)
    one = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"account": "Акк-2"})
    assert {c["key"]: c for c in one["cards"]}["terms"]["value"] == 2560
    brand = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {"brand": "Альфатайр"})
    assert "terms" not in {c["key"] for c in brand["cards"]} and brand["terms_accounts"] == {}


def test_the_dashboard_page_and_the_analytics_line_show_the_yield(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    _terms_orders(conn)
    owner = app.test_client()
    login(owner)
    html = owner.get("/dashboard?p=custom&from=2026-11-16&to=2026-11-30").get_data(as_text=True)
    assert 'data-card="terms"' in html and "7\u00a0040\u00a0₽" in html and "data-account-terms" in html and "data-dash-terms-note" in html
    html = owner.get("/analytics?from=2026-11-16&to=2026-11-30").get_data(as_text=True)
    assert "data-finance-terms" in html and "7\u00a0040\u00a0₽" in html
    viewer = as_user(app, conn, "viewer1", "viewer")
    assert "data-finance-terms" not in viewer.get("/analytics?from=2026-11-16&to=2026-11-30").get_data(as_text=True)


def test_the_period_report_shows_the_yield_and_a_closed_one_is_not_counted_again(tmp_path, monkeypatch):
    import io
    import openpyxl
    from tires_sync import period_cards, period_report as pr
    conn = db(tmp_path)
    base(conn, monkeypatch)
    plain = pr.build(conn, "custom", "2026-11-16", "2026-11-30")
    _terms_orders(conn)
    r = pr.build(conn, "custom", "2026-11-16", "2026-11-30")
    assert r["now"]["terms"] == sum(_card_line(conn, o)["margin"] for o in (1, 2, 3)) == 7040
    assert {c["key"]: c for c in r["cards"]}["terms"]["before"] == 1920
    for key in ("revenue", "profit", "expenses", "net"):
        assert r["now"][key] == plain["now"][key], key
    assert r["split"]["total"] == plain["split"]["total"]                                     # «Раздел прибыли» to the rouble
    book = openpyxl.load_workbook(io.BytesIO(pr.act_xlsx(r)))
    summary = {row[0]: row[1] for row in book["Сводка"].iter_rows(values_only=True) if row and row[0]}
    assert summary["Бонус + ЕЖ (входит в прибыль), ₽"] == 7040
    assert summary["   заказов с позициями без условий"] == 1
    c = pr.cards(r)
    rows = [row[0] for row in period_cards.specs(c)[0]["rows"]]
    assert c["has_terms"] and c["terms"] == 7040 and "Бонус + ЕЖ (входит в прибыль)" in rows
    # a report kept before 2026-12-01 has no such figure: it shows none, nothing is counted again
    old = dict(plain, now={k: v for k, v in plain["now"].items() if k != "terms"})
    assert not any("Условиям расчёта" in str(row[0]) for row in openpyxl.load_workbook(io.BytesIO(pr.act_xlsx(old)))["Сводка"].iter_rows(values_only=True))
    assert not pr.cards(old)["has_terms"]
    assert "Бонус + ЕЖ (входит в прибыль)" not in [row[0] for row in period_cards.specs(pr.cards(old))[0]["rows"]]


def test_an_order_sold_on_two_weeks_counts_once_and_the_weeks_sum_to_the_month(tmp_path, monkeypatch):
    """No double count (ТЗ: the month = the sum of its weeks): the order counts on the week of its first sale only."""
    from tires_sync import calc_terms
    conn = db(tmp_path)
    two_accounts(conn)
    labels(monkeypatch, {7: "Акк-1", 8: "Акк-2"})
    card(conn, 7, "done", "2026-11-05", [(4, 10000, "Шина")])
    card(conn, 8, "done", "2026-11-12", [(4, 10000, "Шина")])
    calc_terms.add_term(conn, {"brand_key": "S1:Альфатайр", "season": "", "radius": "", "supplier_pct": "5", "our_pct": "1",
                               "valid_from": "2026-11-01"}, NOW, "o")
    sale(conn, "2026-11-08", 7, 20000, 4000, pieces=2)                 # Sunday of the 1st week
    sale(conn, "2026-11-10", 7, 20000, 4000, pieces=2)                 # the rest on the 2nd week
    first = sale(conn, "2026-11-09", 8, 40000, 8000)                   # order 8: its first sale reversed, sold again on the 3rd week
    conn.execute("UPDATE sale SET reversed_at = ? WHERE id = ?", (NOW, first))
    sale(conn, "2026-11-17", 8, 40000, 8000)
    conn.commit()
    weeks = [("2026-11-02", "2026-11-08"), ("2026-11-09", "2026-11-15"), ("2026-11-16", "2026-11-22"), ("2026-11-23", "2026-11-30")]
    got = [fd.orders_terms(conn, a, b) for a, b in weeks]
    assert [g["margin"] if g else None for g in got] == [1920.0, None, 1920.0, None]
    month = fd.orders_terms(conn, "2026-11-01", "2026-11-30")
    assert month["margin"] == sum(g["margin"] for g in got if g) == _card_line(conn, 7)["margin"] + _card_line(conn, 8)["margin"]
    assert month["orders"] == 2
