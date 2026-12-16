"""«Выгрузить» (export_any, the owner 2026-12-10), the third part: the tables under the charts of «Дашборд», «Аналитика рекламы»,
«Пункты выдачи» (выплаты, корректировки, снятия) and «Изменения цен → Выгрузка» on the common window — the fields chosen are the
columns of the file, the money pages stay the money right's only, the file of «Выгрузка» by default is the one of before."""
from __future__ import annotations

import io

import openpyxl
import pytest

from panel_helpers import login, post
from tires_sync import users


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def rows_of(data: bytes) -> list:
    return [list(r) for r in openpyxl.load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True)]


def test_dashboard_every_table_under_a_chart_is_its_numbers(tmp_path, monkeypatch):
    from test_finance import app_of, as_user
    from test_finance_dash import base
    from tires_sync import dash_export, finance_dash as fd
    app, conn = app_of(tmp_path)
    base(conn, monkeypatch)
    owner = app.test_client()
    login(owner)
    period = "p=custom&from=2026-11-16&to=2026-11-30"
    charts = fd.dashboard(conn, "custom", "2026-11-30", "2026-11-16", "2026-11-30", {}, visual=True)["charts"]
    got = rows_of(owner.get("/dashboard/export?%s&tb=trend_day&xc=pieces&xc=revenue&xc=label" % period).get_data())
    assert got[0] == ["Шин", "Оборот, ₽", "День"] and [r[1] for r in got[1:]] == [x["revenue"] for x in charts["trend"]["days"]]
    for key in dash_export.KEYS:
        spec = dash_export.spec_of(key, charts)
        head = rows_of(owner.get("/dashboard/export?%s&tb=%s" % (period, key)).get_data())[0]
        assert head == [f.label for f in spec.fields], key
    page = owner.get("/dashboard?" + period).get_data(as_text=True)
    assert 'action="/dashboard/export"' in page and 'name="tb" value="brands"' in page
    assert owner.get("/dashboard/export?tb=nothing").status_code == 404
    assert as_user(app, conn, "masha", "chats").get("/dashboard/export?tb=brands").status_code == 403      # the money pages: never without the right


def test_ads_the_table_and_the_tables_under_the_charts(tmp_path):
    from test_ads_spend_page import app_with_data
    from tires_sync import ads_export
    app, conn = app_with_data(tmp_path)
    owner = app.test_client()
    login(owner)
    got = rows_of(owner.get("/economics/ads/export?p=7&tb=table&xc=label&xc=spend&xc=margin").get_data())
    assert got[0] == ["Группа / объявление", "Расход", "Маржа"] and got[1][:2] == ["Итого", 1234.5]
    assert rows_of(owner.get("/economics/ads/export?p=7&tb=days").get_data())[0] == [f.label for f in ads_export.DAYS.fields]
    assert rows_of(owner.get("/economics/ads/export?p=7&tb=brands").get_data())[0] == [f.label for f in ads_export.BRANDS.fields]
    page = owner.get("/economics/ads?p=7").get_data(as_text=True)
    assert 'action="/economics/ads/export"' in page and 'name="tb" value="table"' in page


def test_payouts_the_withdrawals_adjustments_and_payments(tmp_path):
    from test_mypoint import manager
    from test_point_cash import TODAY, panel, switch
    from tires_sync import point_cash
    app, owner, tok, conn, a, b = panel(tmp_path)
    switch(owner, tok, True)
    post(manager(app, conn, a), "/my-point/income/cash", "tok", day=TODAY, amount="2 000", comment="аванс")
    got = rows_of(owner.get("/points/payouts/export?tab=cash&xc=amount&xc=comment&xc=state").get_data())
    assert got[0] == ["Сумма, ₽", "Комментарий", "Статус"] and got[1:] == [[2000, "аванс", "Ждёт подтверждения"]]
    for tab, first in (("due", "Точка"), ("adjust", "Точка"), ("history", "Когда")):
        assert rows_of(owner.get("/points/payouts/export?tab=%s" % tab).get_data())[0][0] == first, tab
    assert owner.get("/points/payouts/export?tab=nothing").status_code == 200        # an unknown tab is «К выплате», as the page
    assert 'action="/points/payouts/export"' in owner.get("/points/payouts?tab=cash").get_data(as_text=True)
    assert manager(app, conn, a, "gamma9").get("/points/payouts/export?tab=cash").status_code in (302, 403)
    assert point_cash.listing(conn, "2000-01-01", "2100-01-01", None, "all")                       # read only: the row is there as it was


def test_prices_the_file_by_default_and_an_old_address_are_the_files_of_before(tmp_path):
    from test_own_price import _app
    from tires_sync import price_tools
    app, conn, (first, _second) = _app(tmp_path)
    client = app.test_client()
    login(client)
    page = client.get("/prices/export").get_data(as_text=True)
    assert 'action="/prices/export"' in page and 'name="xc" value="price_%d" checked' % first in page and 'name="xc" value="goods_id">' in page
    default = rows_of(client.get("/prices/export?xf=xlsx").get_data())[0]
    assert default[:6] == ["Бренд", "Модель", "Размер", "Код", "Остаток поставщика", "Закупка, ₽"]
    assert "Наша цена: Основной" in default and default[-2:] == ["Своя цена", "Распродажа, цена"] and "Номер позиции" not in default
    old = rows_of(client.get("/prices/export?fmt=xlsx&c=price_%d&c=code&brand=Ikon" % first).get_data())
    assert old[0] == ["Код", "Наша цена: Основной"]                                            # an old address: the fields' order, as before
    assert rows_of(client.get("/prices/export?fmt=xlsx").get_data())[0] == ["Бренд", "Модель", "Размер", "Код", "Остаток поставщика", "Закупка, ₽",
                                                                       "Своя цена", "Распродажа, цена"]     # an old address without fields
    resp = client.get("/prices/export?xf=csv&xc=stock&xc=code")
    assert 'filename="prices.csv"' in resp.headers["Content-Disposition"] and resp.get_data().decode("utf-8-sig").splitlines()[0] == "Остаток поставщика;Код"
