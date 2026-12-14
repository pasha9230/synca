"""«Изменения цен → Массовая правка цен» и «Выгрузка» (владелец 2026-12-10). Позиции тестовой выгрузки: 100–103, закупка 5 000."""
from __future__ import annotations

import io
import re

from panel_helpers import login, post
from test_own_price import NOW, _app
from tires_sync import own_price_end, price_tools, staging
from tires_sync.settings_store import active_settings, get_active


def _owner(app):
    client = app.test_client()
    return client, login(client)


def test_a_file_of_prices_is_read():
    rows, bad = price_tools.parse_prices("Код\tЦена\n100\t5 990\nTS1;6100\n102 6200\nбез цены\n103\t12,5\n")
    assert [(r["code"], r["price"]) for r in rows] == [("100", 5990), ("TS1", 6100), ("102", 6200)]
    assert bad[0] == "без цены" and "целое число" in bad[1]


def test_prices_by_file_go_through_was_and_will_be_and_end_back_to_the_previous(tmp_path):
    app, conn, (first, second) = _app(tmp_path)
    own_price_end.change_prices(conn, {"%d:101" % first: {"price": 7000}}, NOW, "owner", "руками")
    conn.commit()
    client, tok = _owner(app)
    before = get_active(conn)[0]
    form = dict(text="100\t5990\n101\t6500\nнет-такого\t100\n", until_stock="1")
    page = post(client, "/prices/bulk/preview", tok, **form).get_data(as_text=True)
    assert get_active(conn)[0] == before and "код не найден в выгрузке" in page and "Применить (2)" in page
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/prices/bulk/apply", tok, plan="0" * 16, **form)
    assert get_active(conn)[0] == before
    post(client, "/prices/bulk/apply", tok, plan=plan, **form)
    po = active_settings(conn).price_overrides
    assert po["%d:100" % first] == ("price", 5990) and po["%d:101" % second] == ("price", 6500)
    assert conn.execute("SELECT 1 FROM audit WHERE action = 'own_price_auto'").fetchone()

    class O:
        stock, name, name_orig, code = 0, "x", "x", "x"
    own_price_end.run(conn, {"100": O(), "101": O()}, (), NOW, "2026-12-10")
    po = active_settings(conn).price_overrides
    assert po.get("%d:101" % first) == ("price", 7000) and "%d:100" % first not in po                # прежняя вернулась


def test_below_the_purchase_needs_a_tick(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    client, tok = _owner(app)
    form = dict(text="100\t4000\n")
    page = post(client, "/prices/bulk/preview", tok, **form).get_data(as_text=True)
    assert "ниже закупки на" in page and 'name="below_ok"' in page
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/prices/bulk/apply", tok, plan=plan, **form)
    assert "%d:100" % first not in active_settings(conn).price_overrides
    post(client, "/prices/bulk/apply", tok, plan=plan, below_ok="1", **form)
    assert active_settings(conn).price_overrides["%d:100" % first] == ("price", 4000)


def test_the_filter_hands_its_positions_to_the_bulk_press(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    client, tok = _owner(app)
    page = client.get("/prices/bulk?brand=Лауфенн").get_data(as_text=True)
    assert "Найдено позиций: 1" in page and '<input type="hidden" name="g" value="102">' in page and "Массовая правка цен" in page
    r = post(client, "/catalog/own-price/bulk", tok, g=["102"], a=[str(first)], side="up", value="5", base="purchase", unit="pct",
             action="set", next="/prices/bulk?brand=Лауфенн")
    assert r.status_code == 200 and "было → стало" in r.get_data(as_text=True)
    assert staging.summary(conn)["draft_id"] is None                                                 # только «было → стало»


def test_the_export_with_the_fields_chosen(tmp_path):
    import openpyxl
    app, conn, (first, _) = _app(tmp_path)
    client, _tok = _owner(app)
    page = client.get("/prices/export").get_data(as_text=True)
    assert 'name="xc" value="price_%d"' % first in page and "Наша цена: Сайт" in page
    r = client.get("/prices/export?fmt=xlsx&c=code&c=purchase&c=price_%d&brand=Ikon" % first)
    ws = openpyxl.load_workbook(io.BytesIO(r.data)).active
    rows = list(ws.values)
    assert rows[0] == ("Код", "Закупка, ₽", "Наша цена: Основной") and len(rows) == 3 and rows[1][1] == 5000
    r = client.get("/prices/export?fmt=csv&c=code&c=stock")
    text = r.data.decode("utf-8-sig")
    assert text.splitlines()[0] == "Код;Остаток поставщика" and len(text.splitlines()) == 5


def test_a_price_with_spaces_or_a_dash_is_read_whole_and_a_fraction_is_refused():
    rows, bad = price_tools.parse_prices("TS72253 — 11 990\nTS2 11 990\nTS1 11990,50\n")
    assert [(r["code"], r["price"]) for r in rows] == [("TS72253", 11990), ("TS2", 11990)] and len(bad) == 1


def test_a_code_two_positions_share_is_not_applied():
    class O:
        def __init__(self, code):
            self.code = code
    rows = price_tools.match_codes([{"line": 1, "code": "TS1", "price": 5000}, {"line": 2, "code": "101", "price": 5000}],
                                   {"100": O("TS1"), "101": O("TS1")})
    assert rows[0]["goods"] is None and rows[0]["ambiguous"] == 2 and rows[1]["goods"] == "101"


def test_the_filter_hands_all_its_positions_not_only_the_shown(tmp_path, monkeypatch):
    from tires_sync.panel import routes_prices_tools
    monkeypatch.setattr(routes_prices_tools, "SHOWN", 1)
    app, conn, _ = _app(tmp_path)
    client, _tok = _owner(app)
    page = client.get("/prices/bulk?brand=Ikon").get_data(as_text=True)
    assert "показаны первые 1" in page and page.count('type="hidden" name="g"') == 2
