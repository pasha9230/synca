"""«Распродажа поставщика» и «Своя цена с окончанием» (владелец 2026-12-10). Все позиции и цены вымышленные.

Правило денег владельца: закупка распродажной позиции = цена распродажи; бонуса и скидки бренда нет, наш ЕЖ остаётся.
Эталон: продажа 11 960, цена распродажи 9 668,97, ЕЖ 10 % → (11 960 − 9 668,97) + 966,90 = 3 257,93 ₽/шт."""
from __future__ import annotations

import json
import re

import pytest

from panel_helpers import login, post
from test_own_price import NOW, _app
from test_terms_kind import set_pricing
from test_webmim_create import point
from tires_sync import (calc_terms, economics, km_queue, order_sheet, orders, own_price_end, staging, store, supplier_sale,
                        terms as terms_store, users)
from tires_sync.settings_store import active_settings, get_active


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


LIST = ("Наименование\tСкидка, %\tЦена\tЦена распр\n"
        "Ikon Tyres  205/55/16  T 94 Test Model  XL Ш.\t19\t5000\t4 050,00\n"
        "Нетакого  999/99/99  T 1 Nothing\t19\t1000\t810\n"
        "строка без чисел\n")


# --- список MIM --------------------------------------------------------------------------------------------------------------------

def test_the_list_of_mim_is_read_as_it_is_sent():
    rows, bad = supplier_sale.parse(LIST)
    assert [(r["name"], r["discount"], r["base"], r["sale"]) for r in rows] == [
        ("Ikon Tyres  205/55/16  T 94 Test Model  XL Ш.", 19.0, 5000.0, 4050.0), ("Нетакого  999/99/99  T 1 Nothing", 19.0, 1000.0, 810.0)]
    assert bad == ["строка без чисел"]
    rows, _ = supplier_sale.parse("Бренд 255/60/19 T 113 Модель\t11937\t9 668,97")
    assert rows[0]["discount"] is None and rows[0]["sale"] == 9668.97


# --- одна функция закупки и прибыли ---------------------------------------------------------------------------------------------------

def test_profit_parts_of_a_sale_has_no_bonus_nor_discount_only_ezh():
    parts = calc_terms.profit_parts(9668.97, 11960, 5.0, 10.0, discount_pct=2.0, clearance=True)
    assert round(parts["profit"], 2) == 3257.93 and parts["bonus"] == 0 and round(parts["ezh"], 2) == 966.90 and parts["cost"] == 9668.97
    assert round(calc_terms.profit_parts(9668.97, 11960, 5.0, 10.0)["profit"], 2) == 3741.38           # без флага — как раньше


def test_the_sale_price_is_the_purchase_only_while_the_sale_holds():
    class P(dict):
        pass
    p = P()
    p.sales = {"500": [("2026-12-01", "2026-12-20", 9668.97)]}
    assert supplier_sale.purchase_of(p, "500", "2026-12-10", 13762.98) == (9668.97, True)
    assert supplier_sale.purchase_of(p, "500", "2026-11-30", 13762.98) == (13762.98, False)
    assert supplier_sale.purchase_of(p, "500", "2026-12-21", 13762.98) == (13762.98, False)
    assert supplier_sale.purchase_of(p, "501", "2026-12-10", 13762.98) == (13762.98, False)
    assert supplier_sale.purchase_of({}, "500", "2026-12-10", 13762.98) == (13762.98, False)


def _sale_order(conn):
    set_pricing(conn, {"IKON|winter": {"pct_small": -3.0, "pct_large": -4.0}})                    # уценка бренда: бонусный бренд
    calc_terms.add_term(conn, {"brand_key": "IKON", "season": "winter", "radius": "", "supplier_pct": "5", "our_pct": "10",
                               "valid_from": "2026-11-01"}, NOW, "owner")
    conn.execute("INSERT INTO supplier_sale (goods_id, code, name, sale_price, mode, valid_from, created, author) VALUES "
                 "('500', 'TS90001', 'Ikon 255/60/19', 9668.97, 'keep', '2026-12-01', '2026-12-01T09:00:00', 'owner')")
    conn.commit()
    orders.ensure_pipeline(conn, "2026-11-01T10:00:00")
    card = orders.create_card(conn, {"client_name": "Пётр", "client_phone": "+7 900 000-00-02", "delivery_date": "2026-12-12",
                                     "point_id": point(conn), "tags": "тест"}, "2026-12-10T12:00:00", "o")
    kept = economics.pick_terms(terms_store.list_terms(conn), "IKON", "winter", 19, "2026-12-10")
    orders.add_item(conn, card, goods_id="500", name="Ikon 255/60 R19 тест", brand_key="IKON", season="winter", diameter=19, territory="",
                    qty=1, sale_unit=11960.0, supplier_price=13762.98, terms=kept, fee_pct=0.0, promo_pct=0.0, now="2026-12-10T12:00:00",
                    author="o")
    return card


def test_the_reference_profit_of_a_sale_position_everywhere(tmp_path):
    app, conn, _ = _app(tmp_path)
    card = orders.get_card(conn, _sale_order(conn))
    line = calc_terms.for_card(conn, card)                                                          # карточка заказа
    assert (line["purchase"], line["bonus"], line["ezh"], line["profit"]) == (9668.97, 0.0, 966.9, 3257.93)
    assert list(order_sheet._profits(conn, card, True).values()) == [(3257.93, 27.2, 0.0, 966.9)]   # Google-таблица
    rows = order_sheet.card_rows(conn, card, "2026-12-10T12:00:00")
    assert [r["Цена MIM"] for r in rows.values()] == [9668.97]
    assert round(card["items"][0]["money"]["margin"], 2) == 3257.93 and card["items"][0]["money"]["bonus"] == 0      # деньги позиции
    km = km_queue.bonus(conn, card)                                                                 # «Списание КМ»: бонуса нет
    assert km["sum"] is None and km["why"] == {"распродажа поставщика: без бонуса": 1}


def test_an_order_before_the_sale_keeps_its_purchase(tmp_path):
    app, conn, _ = _app(tmp_path)
    card_id = _sale_order(conn)
    conn.execute("UPDATE supplier_sale SET valid_from = '2026-12-11'")
    conn.commit()
    line = calc_terms.for_card(conn, orders.get_card(conn, card_id))
    assert line["purchase"] == 13762.98 and line["bonus"] == 688.15


# --- своя цена с окончанием ---------------------------------------------------------------------------------------------------------

class O:
    def __init__(self, stock):
        self.stock, self.name, self.name_orig, self.code = stock, "Ikon test", "Ikon test", "TS1"


def test_an_own_price_ends_when_the_suppliers_stock_ends(tmp_path):
    app, conn, (first, second) = _app(tmp_path)
    key = "%d:100" % first
    own_price_end.set_prices(conn, {key: {"price": 4000}}, NOW, "owner", "тест", until_stock=True, source="тест")
    assert active_settings(conn).price_overrides[key] == ("price", 4000)
    staging.set_own_price(conn, "101", [second], {"price": 7000}, NOW)                              # чужой черновик остаётся
    told = []
    assert own_price_end.run(conn, {"100": O(3)}, (), NOW, "2026-12-10", told.append) == []          # остаток есть — ничего
    lines = own_price_end.run(conn, {"100": O(0)}, (), NOW, "2026-12-10", told.append)
    assert len(lines) == 1 and "остаток поставщика 0" in lines[0] and told and "закончилась" in told[0]
    assert key not in active_settings(conn).price_overrides
    assert staging.summary(conn)["changes"]["price_overrides"] == {"%d:101" % second: {"price": 7000}} and not staging.summary(conn)["stale"]
    assert own_price_end.open_ends(conn) == {}
    assert conn.execute("SELECT 1 FROM audit WHERE action = 'own_price_ended'").fetchone()


def test_an_end_does_not_touch_a_price_changed_by_hand_nor_a_supplier_not_read(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    key = "%d:100" % first
    own_price_end.set_prices(conn, {key: {"price": 4000}}, NOW, "owner", "тест", until_stock=True)
    assert own_price_end.due(conn, {}, (1,), "2026-12-10") == {}                                     # выгрузка не прочитана — не «ушла»
    own_price_end.change_prices(conn, {key: {"price": 4500}}, NOW, "owner", "руками")
    conn.commit()
    assert own_price_end.run(conn, {}, (), NOW, "2026-12-10") == []
    assert active_settings(conn).price_overrides[key] == ("price", 4500)
    assert conn.execute("SELECT ended_why FROM own_price_end").fetchone()[0] == "цена изменена вручную — условие не применено"


def test_an_end_by_date(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    key = "%d:100" % first
    own_price_end.set_prices(conn, {key: {"pct": 5}}, NOW, "owner", "тест", until_day="2026-12-10")
    assert own_price_end.run(conn, {"100": O(5)}, (), NOW, "2026-12-10") == []
    assert len(own_price_end.run(conn, {"100": O(5)}, (), NOW, "2026-12-11")) == 1
    assert key not in active_settings(conn).price_overrides


def test_the_card_sets_an_end_that_waits_for_apply(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    client = app.test_client()
    tok = login(client)
    page = client.get("/catalog/item/100").get_data(as_text=True)
    assert 'name="until_day"' in page and 'name="until_stock"' in page
    post(client, "/catalog/item/100/own-price", tok, kind="price", value="5200", a=[str(first)], action="save", until_stock="1")
    assert own_price_end.open_ends(conn)["%d:100" % first]["value"] == {"price": 5200}
    assert own_price_end.run(conn, {"100": O(0)}, (), NOW, "2026-12-10") == []                       # ещё в черновике — ждёт
    assert own_price_end.open_ends(conn)
    assert "пока не закончится остаток поставщика" in client.get("/catalog/item/100").get_data(as_text=True)


# --- страница «Распродажа поставщика» ----------------------------------------------------------------------------------------------

def test_the_page_previews_was_and_will_be_and_applies_only_after_confirm(tmp_path):
    app, conn, (first, second) = _app(tmp_path)
    client = app.test_client()
    tok = login(client)
    before = get_active(conn)[0]
    page = post(client, "/prices/sale/preview", tok, until_stock="1", text=LIST, valid_from="2026-10-07").get_data(as_text=True)
    assert get_active(conn)[0] == before                                                             # предпросмотр ничего не меняет
    assert "найдено несколько: выберите позицию" in page and "не найдена" in page and "Применить" not in page
    page = post(client, "/prices/sale/preview", tok, until_stock="1", text=LIST, valid_from="2026-10-07", goods_2="100").get_data(as_text=True)
    assert "Применить (1)" in page and "→" in page
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    r = post(client, "/prices/sale/apply", tok, until_stock="1", text=LIST, valid_from="2026-10-07", goods_2="100", plan="0" * 16)
    assert get_active(conn)[0] == before                                                             # чужой план — ничего
    post(client, "/prices/sale/apply", tok, until_stock="1", text=LIST, valid_from="2026-10-07", goods_2="100", plan=plan)
    po = active_settings(conn).price_overrides
    assert set(po) == {"%d:100" % first, "%d:100" % second}
    assert set(own_price_end.open_ends(conn)) == set(po) and all(e["until_stock"] for e in own_price_end.open_ends(conn).values())
    sale = supplier_sale.list_sales(conn)[0]
    assert (sale["goods_id"], sale["sale_price"], sale["valid_from"], sale["mode"]) == ("100", 4050.0, "2026-10-07", "markup")
    assert supplier_sale.purchase_of(calc_terms.pricing_of(conn), "100", "2026-12-10", 5000) == (4050.0, True)
    catalog = client.get("/catalog?sale=1").get_data(as_text=True)
    assert "data-sale-badge" in catalog and 'name="g" value="100"' in catalog and 'name="g" value="101"' not in catalog


def test_keep_leaves_an_own_price_as_it_is(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    own_price_end.change_prices(conn, {"%d:100" % first: {"price": 11955}}, NOW, "owner", "руками")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    page = post(client, "/prices/sale/preview", tok, until_stock="1", text=LIST, valid_from="2026-10-07", goods_2="100").get_data(as_text=True)
    assert 'value="keep" selected' in page
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/prices/sale/apply", tok, until_stock="1", text=LIST, valid_from="2026-10-07", goods_2="100", plan=plan)
    assert active_settings(conn).price_overrides == {"%d:100" % first: ("price", 11955)}             # своя цена не тронута
    assert own_price_end.open_ends(conn) == {} and supplier_sale.list_sales(conn)[0]["mode"] == "keep"


# --- ревью: распродажа заканчивается сама, прошлая дата показывается -------------------------------------------------------------------

def test_a_kept_sale_ends_with_the_suppliers_stock_too(tmp_path):
    app, conn, _ = _app(tmp_path)
    conn.execute("INSERT INTO supplier_sale (goods_id, sale_price, mode, valid_from, created, author) VALUES ('100', 4050, 'keep', '2026-12-01',"
                 " '2026-12-01T09:00:00', 'owner')")
    conn.commit()
    assert own_price_end.run(conn, {"100": O(2)}, (), NOW, "2026-12-10") == []
    assert own_price_end.run(conn, {}, (1,), NOW, "2026-12-10") == []                                 # выгрузка не прочитана
    lines = own_price_end.run(conn, {"100": O(0)}, (), NOW, "2026-12-10")
    assert "распродажа поставщика закончилась" in lines[0] and supplier_sale.active_ids(conn) == set()
    assert supplier_sale.purchase_of(calc_terms.pricing_of(conn), "100", "2026-12-11", 5000) == (5000.0, False)
    assert supplier_sale.purchase_of(calc_terms.pricing_of(conn), "100", "2026-12-10", 5000) == (4050.0, True)


def test_until_stock_is_refused_for_a_position_out_of_the_unload(tmp_path):
    from test_manual_prices import GONE, _gone_app
    app, conn, (first, _) = _gone_app(tmp_path)
    client = app.test_client()
    tok = login(client)
    post(client, "/catalog/item/%s/own-price" % GONE, tok, kind="price", value="9000", a=[str(first)], action="save", until_stock="1")
    assert own_price_end.open_ends(conn) == {} and staging.summary(conn)["draft_id"] is None


def test_a_past_start_shows_the_orders_it_changes_and_asks(tmp_path):
    """Сегодня в тестовой панели — 07.10.2026: «Распродажа с 01.10» задевает заказ от 05.10."""
    app, conn, (first, _) = _app(tmp_path)
    orders.ensure_pipeline(conn, "2026-11-01T10:00:00")
    card = orders.create_card(conn, {"client_name": "Пётр", "client_phone": "+7 900 000-00-02", "delivery_date": "2026-12-12",
                                     "point_id": point(conn), "tags": "тест"}, "2026-10-05T12:00:00", "o")
    orders.add_item(conn, card, goods_id="100", name="Ikon test", brand_key="IKON TYRES", season="winter", diameter=16, territory="", qty=4,
                    sale_unit=5500.0, supplier_price=5000.0, terms={}, fee_pct=0.0, promo_pct=0.0, now="2026-10-05T12:00:00", author="o")
    client = app.test_client()
    tok = login(client)
    form = dict(text=LIST, valid_from="2026-10-01", goods_2="100", mode_2="manual", price_2="5990")
    page = post(client, "/prices/sale/preview", tok, until_stock="1", **form).get_data(as_text=True)
    assert "data-sale-past" in page and "Да, пересчитать закупку этих заказов" in page
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/prices/sale/apply", tok, until_stock="1", plan=plan, **form)
    assert supplier_sale.list_sales(conn) == []                                                      # без отметки — ничего
    post(client, "/prices/sale/apply", tok, until_stock="1", plan=plan, past_ok="1", **form)
    assert supplier_sale.list_sales(conn)[0]["valid_from"] == "2026-10-01"
    assert active_settings(conn).price_overrides["%d:100" % first] == ("price", 5990)


# --- «Изменения цен → Распродажа»: файл, окончание, прежняя цена, справочник брендов ----------------------------------------------------

def test_a_file_of_the_sale_reads_as_the_text():
    import io
    import openpyxl
    book = openpyxl.Workbook()
    book.active.append(["Наименование", "Скидка, %", "Цена", "Цена распр"])
    book.active.append(["Ikon Tyres  205/55/16  T 94 Test Model", 19, 5000, 4050.5])
    data = io.BytesIO()
    book.save(data)
    rows, bad = supplier_sale.parse(supplier_sale.file_text(data.getvalue(), "sale.xlsx"))
    assert [(r["name"], r["sale"]) for r in rows] == [("Ikon Tyres  205/55/16  T 94 Test Model", 4050.5)] and bad == []
    csv_text = "Наименование;Скидка;Цена;Цена распр\nIkon Tyres 205/55/16 T 94 Test Model;19;5000;4050,5\n".encode("cp1251")
    rows, _ = supplier_sale.parse(supplier_sale.file_text(csv_text, "sale.csv"))
    assert rows[0]["sale"] == 4050.5
    with pytest.raises(ValueError):
        supplier_sale.file_text(b"x", "sale.pdf")


def test_the_previous_own_price_comes_back_when_the_sale_ends(tmp_path):
    app, conn, (first, second) = _app(tmp_path)
    own_price_end.change_prices(conn, {"%d:100" % first: {"price": 7000}}, NOW, "owner", "руками")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    form = dict(text=LIST, valid_from="2026-10-07", goods_2="100", mode_2="manual", price_2="4990")
    page = post(client, "/prices/sale/preview", tok, until_stock="1", **form).get_data(as_text=True)
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/prices/sale/apply", tok, until_stock="1", plan=plan, **form)
    assert active_settings(conn).price_overrides["%d:100" % first] == ("price", 4990)
    lines = own_price_end.run(conn, {"100": O(0)}, (), NOW, "2026-12-11")
    assert any("вернулась прежняя 7 000 ₽" in x for x in lines)
    po = active_settings(conn).price_overrides
    assert po["%d:100" % first] == ("price", 7000) and "%d:100" % second not in po
    assert supplier_sale.active_ids(conn) == set()


def test_a_sale_until_a_day_only_and_a_price_corrected_by_hand(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    client = app.test_client()
    tok = login(client)
    form = dict(text=LIST, valid_from="2026-10-07", goods_2="100", price_2="4500", until_day="2026-10-20")
    page = post(client, "/prices/sale/preview", tok, **form).get_data(as_text=True)
    assert 'value="manual" selected' in page                                                         # цену поправили — «вручную»
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/prices/sale/apply", tok, plan=plan, **form)
    assert active_settings(conn).price_overrides["%d:100" % first] == ("price", 4500)
    pricing = calc_terms.pricing_of(conn)
    assert supplier_sale.purchase_of(pricing, "100", "2026-10-20", 5000) == (4050.0, True)
    assert supplier_sale.purchase_of(pricing, "100", "2026-10-21", 5000) == (5000.0, False)
    assert own_price_end.run(conn, {"100": O(0)}, (), NOW, "2026-10-15") == []                        # остаток 0, но окончание по дате
    assert len(own_price_end.run(conn, {"100": O(0)}, (), NOW, "2026-10-21")) == 2                    # оба аккаунта


def test_no_end_is_refused_and_the_brands_are_one_list_with_km(tmp_path):
    from tires_sync import km_auto
    app, conn, _ = _app(tmp_path)
    client = app.test_client()
    tok = login(client)
    form = dict(text=LIST, valid_from="2026-10-07", goods_2="100")
    page = post(client, "/prices/sale/preview", tok, **form).get_data(as_text=True)
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/prices/sale/apply", tok, plan=plan, **form)
    assert supplier_sale.list_sales(conn) == []                                                      # без окончания — нельзя
    post(client, "/prices/sale/brands", tok, brands="Айкон = ikon")
    assert km_auto.settings(conn)["brands"] == {"айкон": "ikon"}
    page = client.get("/prices/sale").get_data(as_text=True)
    assert "data-prices-tabs" in page and "Резкое изменение" in page and "айкон = ikon" in page


def test_a_start_in_the_future_or_an_end_before_the_start_is_refused(tmp_path):
    app, conn, _ = _app(tmp_path)
    client = app.test_client()
    tok = login(client)
    for form in (dict(valid_from="2026-10-08"), dict(valid_from="2026-10-05", until_day="2026-10-04")):
        r = post(client, "/prices/sale/preview", tok, text=LIST, goods_2="100", until_stock="1", **form)
        assert r.status_code == 302
    assert supplier_sale.list_sales(conn) == [] and own_price_end.open_ends(conn) == {}
