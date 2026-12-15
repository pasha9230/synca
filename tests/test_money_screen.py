"""«Финансы → Деньги», экран (the owner 2026-12-15, the mockup): six tabs of «Финансы», «Деньги» holds ДДС, «Получено на карту»,
«Получатели денег» (the old addresses send there), «Зачислено за точками» by days / weeks / months with the orders, B2B debts, the
period presets; it reads only. The names and the sums are made up."""
from __future__ import annotations

import re

import pytest

from tires_sync import money_cash as mc, users
from test_finance_dds import order
from test_money_cash import NOW, receipt, world  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def test_by_points_groups_the_days_the_weeks_and_the_months(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=10000, day="2026-12-01", point="Юнона")
    order(conn, 2, sale=6000, day="2026-12-08", point="Юнона")
    order(conn, 3, sale=4000, day="2026-12-08", point="Янино")
    order(conn, 4, sale=9000, day="2026-11-26", point="Юнона")                     # before «Считать с» 27.11: not counted
    receipt(conn, "yunona", 2500, day="2026-12-08", order_id=2)
    weeks = mc.by_points(conn, "2026-11-01", "2026-12-31", "week")
    assert [c["label"] for c in weeks["cols"]] == ["30.11–06.12", "07.12–13.12"]
    yunona = next(r for r in weeks["rows"] if r["point"] == "Юнона")
    assert yunona["total"] == 16000 and yunona["count"] == 2 and yunona["card"] == 2500 and yunona["cash"] == 13500
    assert [o["order_id"] for o in yunona["orders"]] == [1, 2]
    assert weeks["total"]["total"] == 20000 and weeks["total"]["count"] == 3
    days = mc.by_points(conn, "2026-12-08", "2026-12-08", "day")
    assert [c["key"] for c in days["cols"]] == ["2026-12-08"] and days["total"]["total"] == 10000
    assert [c["label"] for c in mc.by_points(conn, "2026-11-01", "2026-12-31", "month")["cols"]] == ["12.2026"]


def test_the_b2b_pick_up_point_is_not_among_our_points(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=5000, day="2026-12-05", point="B2B: Шиномонтаж")
    assert mc.by_points(conn, "2026-12-01", "2026-12-31")["rows"] == []


def test_the_page_the_tabs_and_the_moved_addresses(tmp_path):
    from test_finance import app_of
    app, conn = app_of(tmp_path)
    owner = app.test_client()
    from panel_helpers import login
    login(owner)
    page = owner.get("/finance/money?from=2026-12-01&to=2026-12-31&step=day").get_data(as_text=True)
    for word in ("Деньги", "Операции", "Расходы", "Деление прибыли", "Отчёт за период", "Расчёт по файлу", "Движение денег (ДДС)",
                 "Получено на карту", "Получатели денег", "Зачислено за точками", "Касса за период", "Должны кассе", "Прошлый месяц"):
        assert word in page, word
    for old, new in (("/finance/dds?v=opens", "/finance/money/dds?v=opens"), ("/finance/card", "/finance/money/card")):
        r = owner.get(old)
        assert r.status_code == 302 and r.headers["Location"].endswith(new), old
    assert owner.get("/finance/money/dds").status_code == 200 and owner.get("/finance/money/card").status_code == 200
    assert owner.get("/finance/money/recipients").headers["Location"].endswith("/finance/money/dds?v=opens#recipients")
    assert 'data-recipients' in owner.get("/finance/money/dds?v=opens").get_data(as_text=True)


def test_review_a_prepayment_not_on_a_card_is_not_cash_of_the_point(world):
    """Ревью PR2: предоплата без записи «Получено на карту» — не наличные точки (ДДС кладёт её в кошелёк предоплат)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=10000, day="2026-12-05", point="Юнона", prepay=3000)
    row = mc.by_points(conn, "2026-12-01", "2026-12-31")["rows"][0]
    assert (row["cash"], row["card"], row["other"]) == (7000, 0, 3000) and row["orders"][0]["word"] == "предоплата"


def test_review_the_export_of_dds_opens_from_its_page(tmp_path):
    from test_finance import app_of
    from panel_helpers import login
    app, conn = app_of(tmp_path)
    owner = app.test_client()
    login(owner)
    page = owner.get("/finance/money/dds").get_data(as_text=True)
    link = re.search(r'href="(/finance[^"]*export\.xlsx[^"]*)"', page).group(1).replace("&amp;", "&")
    assert owner.get(link).status_code == 200
