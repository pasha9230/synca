"""«Выгрузить» (export_any), the fourth part (2026-12-16): «Продажи и воронка», «Юнит-экономика» (brands, the positions of a brand,
«Воронка»), «Список продаж» and «Отчёт по заказам» (their own CSV of before is the common window now; an old link still gives the file of
before), «Пункты выдачи → К начислению» and «Аналитика точек». The numbers are the pages', the file by default has the columns of before,
the money goes only with its «Видеть …», the filters of the page are the file's."""
from __future__ import annotations

import io
from datetime import datetime

import openpyxl
import pytest

from panel_helpers import login, make_app, post
from tires_sync import analytics_export, roles, store, users

NOW = "2026-12-16T10:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def rows_of(data: bytes) -> list:
    return [list(r) for r in openpyxl.load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True)]


def labels(spec) -> list:
    return [f.label for f in spec.fields if not spec.default or f.key in spec.default]


def test_analytics_the_four_tables_of_the_page(tmp_path):
    from test_dashboard import UTC_NOW, fill
    app = make_app(tmp_path, NOW=lambda: UTC_NOW)
    conn = store.connect(app.config["DB_PATH"])
    fill(conn)
    owner = app.test_client()
    login(owner)
    period = "from=2026-10-01&to=2026-10-21"
    page = owner.get("/analytics?" + period).get_data(as_text=True)
    for key in ("points", "funnel", "handed", "times"):
        assert 'name="tb" value="%s"' % key in page, key
        assert rows_of(owner.get("/analytics/export?%s&tb=%s" % (period, key)).get_data())[0] == labels(analytics_export.ANALYTICS[key]), key
    points = rows_of(owner.get("/analytics/export?%s&tb=points" % period).get_data())
    assert points[-1][0] == "Итого" and points[-1][-1] == pytest.approx(sum(r[-1] for r in points[1:-1]))
    funnel = rows_of(owner.get("/analytics/export?%s&tb=funnel&by=point&xc=label&xc=orders" % period).get_data())
    assert funnel[0] == ["Срез", "Заказов"] and funnel[-1][0] == "Итого"
    empty = rows_of(owner.get("/analytics/export?from=2020-01-01&to=2020-01-02&tb=funnel&xc=orders").get_data())
    assert empty[-1] == [0]                                                  # the period of the address is the file's
    assert owner.get("/analytics/export?tb=nothing").status_code == 404
    users.add_user(conn, "viewer1", "длинный-пароль-1", "2026-10-21T10:00:00", role="viewer")
    viewer = app.test_client()
    with viewer.session_transaction() as s:
        s["user"], s["epoch"] = "viewer1", store.get_session_epoch(conn, "viewer1")
    assert viewer.get("/analytics/export?tb=points").status_code == 403       # the money table: never without the right
    assert viewer.get("/analytics/export?tb=funnel").status_code == 200
    assert 'name="tb" value="points"' not in viewer.get("/analytics?" + period).get_data(as_text=True)


def test_economics_brands_and_items_and_the_money_by_its_own_right(tmp_path):
    from test_economics_pages import setup
    from test_roles import person
    app, client, tok, conn = setup(tmp_path)
    page = client.get("/economics").get_data(as_text=True)
    assert 'action="/economics/export"' in page and 'name="tb" value="brands"' in page
    brands = rows_of(client.get("/economics/export?tb=brands").get_data())
    assert brands[0] == labels(analytics_export.BRANDS) and "IKON TYRES" in [r[0] for r in brands[1:]]
    items = rows_of(client.get("/economics/export?tb=items&brand=IKON%20TYRES").get_data())
    assert items[0] == labels(analytics_export.ITEMS) and len(items) > 1
    assert 'name="brand" value="IKON TYRES"' in client.get("/economics/brand?brand=IKON%20TYRES").get_data(as_text=True)
    assert client.get("/economics/export?tb=items&brand=NOBODY").status_code == 404
    partner, _ = person(app, "partner")
    head = rows_of(partner.get("/economics/export?tb=items&brand=IKON%20TYRES").get_data())[0]
    assert "Закупка, ₽" in head and "Прибыль за шину, ₽" in head and "Бонус + ЕЖ, ₽" in head
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - {"see_purchase", "see_profit", "see_bonus"}, NOW, "owner")
    head = rows_of(partner.get("/economics/export?tb=items&brand=IKON%20TYRES&xc=name&xc=cost&xc=margin&xc=bonus&xc=sale").get_data())[0]
    assert head == ["Позиция", "Цена продажи, ₽"]                             # asked, but not seen: not in the file
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - {"export_analytics"}, NOW, "owner")
    assert partner.get("/economics/export?tb=brands").status_code == 403
    assert 'action="/economics/export"' not in partner.get("/economics").get_data(as_text=True)


def test_sales_the_window_and_the_old_link(tmp_path):
    from test_economics_review_fixes import OK_FORM, setup
    app, client, tok, conn = setup(tmp_path)
    post(client, "/economics/sales/add", tok, **dict(OK_FORM, sale_total="19240,5"))
    old = client.get("/economics/sales/export.csv?from=2026-01-01&to=2026-12-31")
    assert old.headers["Content-Disposition"] == "attachment; filename=sales.csv" and "19240,50" in old.get_data().decode("utf-8-sig")
    new = rows_of(client.get("/economics/sales/export.csv?from=2026-01-01&to=2026-12-31&xf=xlsx").get_data())
    assert new[0] == old.get_data().decode("utf-8-sig").splitlines()[0].split(";")        # the same columns by default
    assert new[1][8] == 19240.5
    assert len(rows_of(client.get("/economics/sales/export.csv?from=2020-01-01&to=2020-01-31&xf=xlsx").get_data())) == 1   # the filters
    page = client.get("/economics/sales?from=2026-01-01&to=2026-12-31").get_data(as_text=True)
    assert 'action="/economics/sales/export.csv"' in page and "Выгрузить CSV" not in page


def test_orders_report_the_window_and_the_old_link(tmp_path):
    from test_order_report import sell
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 10, 20, 9, 0, 0))
    client = app.test_client()
    login(client)
    conn = store.connect(app.config["DB_PATH"])
    sell(conn, 1, "Бета", 20000, 4000)
    period = "from=2026-10-01&to=2026-10-31"
    old = client.get("/orders/report/export.csv?" + period).get_data(as_text=True)
    assert "Бета;1;4;20000,00;16000,00;4000,00;75,00;3925,00;1962,50;1962,50" in old
    new = rows_of(client.get("/orders/report/export.csv?%s&xf=xlsx" % period).get_data())
    assert new[0] == old.lstrip("﻿").splitlines()[0].split(";") and new[1] == ["Бета", 1, 4, 20000, 16000, 4000, 75, 3925, 1962.5, 1962.5]
    assert new[2][0] == "Итого"
    page = client.get("/orders/report?" + period).get_data(as_text=True)
    assert 'action="/orders/report/export.csv"' in page and "Скачать CSV" not in page
    assert len(rows_of(client.get("/orders/report/export.csv?from=2020-01-01&to=2020-01-02&xf=xlsx").get_data())) <= 2


def test_payouts_waiting_and_the_points_analytics(tmp_path):
    from test_payouts_close import _setup
    app, owner, tok, conn, a, b, waits = _setup(tmp_path)
    page = owner.get("/points/payouts?tab=waiting").get_data(as_text=True)
    assert 'action="/points/payouts/export"' in page and 'name="tab" value="waiting"' in page
    got = rows_of(owner.get("/points/payouts/export?tab=waiting").get_data())
    assert got[0] == labels(analytics_export.WAITING) and len(got) == 2 and got[1][-1] == "к начислению"
    assert len(rows_of(owner.get("/points/payouts/export?tab=waiting&p=%d" % a).get_data())) == 1     # the point chosen: only its own
    page = owner.get("/points/payouts/analytics").get_data(as_text=True)
    assert 'action="/points/payouts/analytics/export"' in page
    stats = rows_of(owner.get("/points/payouts/analytics/export").get_data())
    assert stats[0] == labels(analytics_export.POINT_STATS) and stats[-1][0] == "Все точки"
    one = rows_of(owner.get("/points/payouts/analytics/export?p=%d" % b).get_data())
    assert len(one) == 2 and one[1][0] != "Все точки"
