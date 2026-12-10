"""«Выгрузить» anywhere (export_any, the owner 2026-12-10): the fields ticked are the columns of the file in the order chosen; the default
fields are the file of before; a field of money (the purchase, the markup) only with the right on money, never a point's nor a client's;
.csv in UTF-8 with «;»; the choice remembered for «Как в прошлый раз»; the window works without a script (a plain GET form)."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime

import openpyxl
import pytest
from werkzeug.datastructures import MultiDict

from helpers import catalog_xml, commodity_xml
from panel_helpers import login, make_app
from test_orders_core import NOW, item
from tires_sync import clients, export_any, orders_export, order_points as points, orders, store, user_prefs, users
from tires_sync.export_any import ALL, MONEY, OFFICE, Field

ORDERS_HEAD = ["№ заказа", "Создан", "Этап", "Клиент", "Телефон", "Точка", "Ответственный", "Источник", "Теги", "Позиции", "Штук", "Сумма, ₽",
               "Дата доставки", "Номер заказа WebMIM", "Статус WebMIM", "Комментарий", "Чат Авито", "Канал"]    # the file of before
CLOCK = dict(NOW=lambda: datetime(2026, 12, 10, 9, 0, 0))


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def head_xlsx(data: bytes) -> list:
    return [list(r) for r in openpyxl.load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True)]


def read_csv(data: bytes) -> list:
    assert data.startswith(b"\xef\xbb\xbf")                                          # the BOM: Excel reads the Cyrillic right
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))


def as_role(app, conn, role, **kw):
    users.add_user(conn, role + "1", "pass-word-1", NOW, role=role, **kw)
    conn.commit()
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = role + "1", store.get_session_epoch(conn, role + "1"), "tok"
    return c


# ---- the core ---------------------------------------------------------------------------------------------------------------------

SPEC = export_any.Spec("t", "Тест", [Field("a", "А"), Field("b", "Б", OFFICE), Field("m", "Закупка", MONEY)], default=("a", "b"))


def test_the_fields_come_in_the_order_asked_and_a_field_one_may_not_see_is_never_given():
    pick = lambda money, office, **kw: [f.key for f in export_any.pick(SPEC, MultiDict(kw.pop("pairs")), money, office)]
    assert pick(True, True, pairs=[]) == ["a", "b"]                                                   # nothing asked: the defaults
    assert pick(True, True, pairs=[("xc", "m"), ("xc", "a")]) == ["m", "a"]                              # as sent
    assert pick(True, True, pairs=[("xc", "a"), ("xc", "m"), ("xo_a", "3"), ("xo_m", "1")]) == ["m", "a"]   # the numbers of the window
    assert pick(False, True, pairs=[("xc", "m"), ("xc", "a")]) == ["a"]                                  # no right on money: no purchase
    assert pick(True, False, pairs=[("xc", "m"), ("xc", "b"), ("xc", "a")]) == ["a"]                      # a point: neither
    assert pick(True, True, pairs=[("xc", "zzz")]) == ["a", "b"]


def test_the_window_offers_only_the_fields_one_may_see_and_ticks_the_last_choice():
    w = export_any.dialog(SPEC, False, True, "/t", [("q", "x"), ("xc", "a"), ("xo_a", "1")], None)
    assert [f["key"] for f in w["fields"]] == ["a", "b"] and all(f["on"] for f in w["fields"]) and w["carry"] == [("q", "x")]
    w = export_any.dialog(SPEC, True, True, "/t", [], {"c": ["m", "a"], "f": "csv"})
    assert [(f["key"], f["on"]) for f in w["fields"]] == [("m", True), ("a", True), ("b", False)] and w["fmt"] == "csv" and w["last"] == ["m", "a"]


def test_csv_is_utf8_with_semicolons_and_nothing_in_it_runs_as_a_formula():
    rows = [{"a": '=HYPERLINK("http://evil.example")', "b": "+7 (900) 000-00-17"}, {"a": "+SUM(1,1)", "b": 1234.5}, {"a": "@x", "b": -3}]
    out = read_csv(export_any.write(SPEC, SPEC.fields[:2], rows, "csv"))
    assert out[0] == ["А", "Б"]
    assert out[1] == ["'=HYPERLINK(\"http://evil.example\")", "+7 (900) 000-00-17"] and out[2] == ["'+SUM(1,1)", "1234,5"] and out[3] == ["'@x", "-3"]


# ---- «Заказы» -----------------------------------------------------------------------------------------------------------------------

def orders_app(tmp_path):
    app = make_app(tmp_path, **CLOCK)
    owner = app.test_client()
    login(owner)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    pid = points.save_point(conn, {"name": "Гамма"})
    cid = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+79000000017", "point_id": pid}, NOW, "o")
    item(conn, cid, name="Pirelli 225/55 R17", code="TS1", qty=4, sale_unit=9617.0, supplier_price=7311.0)
    conn.commit()
    return app, owner, conn, pid, cid


def test_orders_by_default_the_same_columns_as_before_for_the_office_and_a_point(tmp_path):
    from test_mypoint import manager
    app, owner, conn, pid, cid = orders_app(tmp_path)
    assert head_xlsx(owner.get("/orders/export").get_data())[0] == ORDERS_HEAD
    assert head_xlsx(owner.get("/orders/export.xlsx").get_data())[0] == ORDERS_HEAD                    # the old link: the same
    point = manager(app, conn, pid)
    assert head_xlsx(point.get("/orders/export").get_data())[0] == [h for h in ORDERS_HEAD if h not in ("Сумма, ₽", "Номер заказа WebMIM", "Статус WebMIM", "Канал")]


def test_orders_the_fields_chosen_are_the_columns_of_the_file_in_both_formats(tmp_path):
    app, owner, conn, pid, cid = orders_app(tmp_path)
    url = "/orders/export?x=1&xc=sizes&xc=client&xc=codes&xc=cost&xc=brands&xc=profit"
    rows = head_xlsx(owner.get(url).get_data())
    assert rows[0] == ["Размеры", "Клиент", "Коды позиций", "Закупка MIM, ₽", "Бренды", "Ожидаемая прибыль, ₽"]
    assert rows[1][:5] == ["225/55 R17", "Иван", "TS1", 4 * 7311.0, "PIRELLI"]
    from tires_sync import calc_terms
    assert rows[1][5] == (calc_terms.for_card(conn, orders.get_card(conn, cid)) or {}).get("profit")     # as the card shows it (none without a term)
    assert user_prefs.get(conn, "owner", "export.orders") is None                 # a link from elsewhere (no sign of the window): not remembered
    k = re.search(r'name="xk" value="([0-9a-f]+)"', owner.get("/orders").get_data(as_text=True)).group(1)
    resp = owner.get(url + "&xf=csv&xk=" + k)
    assert resp.mimetype == "text/csv" and 'orders-2026-12-10.csv' in resp.headers["Content-Disposition"]
    assert read_csv(resp.get_data())[0] == rows[0]
    assert user_prefs.get(conn, "owner", "export.orders") == {"c": ["sizes", "client", "codes", "cost", "brands", "profit"], "f": "csv"}
    page = owner.get("/orders").get_data(as_text=True)                                      # «Как в прошлый раз»: ticked, csv chosen
    assert 'data-last="sizes,client,codes,cost,brands,profit"' in page and 'name="xf" value="csv" checked' in page


def test_orders_money_only_with_the_right_and_never_for_a_point(tmp_path):
    from test_mypoint import manager
    app, owner, conn, pid, cid = orders_app(tmp_path)
    url = "/orders/export?x=1&xc=client&xc=cost&xc=profit&xc=bonus&xc=sum"
    assert "Закупка MIM, ₽" in owner.get("/orders").get_data(as_text=True)
    chats = as_role(app, conn, "chats")
    assert head_xlsx(chats.get(url).get_data())[0] == ["Клиент", "Сумма, ₽"]                   # no right on money: no purchase, no markup
    assert "Закупка MIM, ₽" not in chats.get("/orders").get_data(as_text=True)
    point = manager(app, conn, pid)
    rows = head_xlsx(point.get(url).get_data())
    assert rows[0] == ["Клиент"] and not any(v in (9617.0, 7311.0, 4 * 7311.0, 4 * 9617.0) for r in rows for v in r)


def test_orders_the_tab_b2b_and_the_stage_of_the_page_cut_the_file(tmp_path):
    app, owner, conn, pid, cid = orders_app(tmp_path)
    other = orders.create_pipeline(conn, "Вторая", NOW)
    stage = orders.list_stages(conn, other)[0]
    second = orders.create_card(conn, {"client_name": "Пётр"}, NOW, "o", stage=stage)
    conn.commit()
    ids = lambda q: [r[0] for r in head_xlsx(owner.get("/orders/export?xc=id" + q).get_data())[1:]]
    assert ids("") == [cid] and ids("&f=%d" % other) == [second] and ids("&s=%d" % stage["id"]) == [second]
    first_stage = orders.list_stages(conn, orders.DEFAULT_PIPELINE)[1]
    assert ids("&s=%d" % first_stage["id"]) == []                                            # another stage of «Воронка 1»: none there


# ---- «Каталог» ----------------------------------------------------------------------------------------------------------------------

def tire(code, w, h, d):
    return commodity_xml(NNOMMODIF=code[1:], SMNFCODE=code, SWIDTH=str(w), SHEIGHT=str(h), SDIAMETR=str(d), NREST="12",
                         SMODIFNAME="IKON %d/%d/%d T 94 Test Model" % (w, h, d), SMODIFNAME_ORIG="IKON %d/%d/%d T 94 Test Model" % (w, h, d))


def catalog_app(tmp_path):
    app = make_app(tmp_path, **CLOCK)
    owner = app.test_client()
    login(owner)
    open(app.config["UNLOAD_PATH"], "wb").write(catalog_xml(*(tire("C%d" % i, 205, 55, 16) for i in range(1, 4)), tire("C9", 225, 45, 18)))
    return app, owner, store.connect(app.config["DB_PATH"])


def test_catalog_the_fields_chosen_are_the_columns_and_every_page_of_the_filter_goes(tmp_path):
    app, owner, conn = catalog_app(tmp_path)
    rows = head_xlsx(owner.get("/catalog/export?x=1&w=205&n=1&xc=size&xc=code&xc=radius&xc=stock").get_data())
    assert rows[0] == ["Размер", "Код (артикул)", "Радиус", "Остаток"]
    assert sorted(r[1] for r in rows[1:]) == ["C1", "C2", "C3"] and {r[0] for r in rows[1:]} == {"205/55 R16"} and {r[3] for r in rows[1:]} == {12}
    default = head_xlsx(owner.get("/catalog/export").get_data())[0]
    assert default == ["Id позиции", "Код (артикул)", "Бренд", "Модель", "Размер", "Радиус", "Сезон", "Остаток", "Цена на Авито, ₽", "Фид"]
    assert 'action="/catalog/export"' in owner.get("/catalog?w=205").get_data(as_text=True)


def test_catalog_the_purchase_only_with_the_right_on_money(tmp_path):
    app, owner, conn = catalog_app(tmp_path)
    url = "/catalog/export?x=1&xc=code&xc=purchase&xc=markup"
    assert head_xlsx(owner.get(url).get_data())[0] == ["Код (артикул)", "Закупка, ₽", "Наценка, ₽"]
    chats = as_role(app, conn, "chats")
    assert head_xlsx(chats.get(url).get_data())[0] == ["Код (артикул)"]
    assert "Закупка, ₽" not in chats.get("/catalog").get_data(as_text=True)


# ---- «CRM → Клиенты» --------------------------------------------------------------------------------------------------------------

def test_clients_the_fields_chosen_every_page_and_never_a_point(tmp_path, monkeypatch):
    from test_mypoint import manager
    monkeypatch.setattr(clients, "LIST_PAGE", 2)
    app = make_app(tmp_path, **CLOCK)
    owner = app.test_client()
    login(owner)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    for i, name in enumerate(("Анна", "Борис", "Вера")):
        orders.create_card(conn, {"client_name": name, "client_phone": "+7900000001%d" % i}, NOW, "o")
    conn.commit()
    rows = head_xlsx(owner.get("/clients/export?x=1&xc=phone&xc=name").get_data())
    assert rows[0] == ["Телефон", "Имя"] and sorted(r[1] for r in rows[1:]) == ["Анна", "Борис", "Вера"]
    assert [r[0] for r in head_xlsx(owner.get("/clients/export?xc=name&q=Вера").get_data())[1:]] == ["Вера"]
    assert head_xlsx(owner.get("/clients/export").get_data())[0] == ["№ клиента", "Имя", "Телефон", "Заказов", "Чатов", "Звонков", "Машина", "Теги", "Последнее касание"]
    assert 'action="/clients/export"' in owner.get("/clients").get_data(as_text=True)
    pid = points.save_point(conn, {"name": "Гамма"})
    assert manager(app, conn, pid).get("/clients/export").status_code in (302, 403)


def test_orders_bonus_and_profit_as_the_card_and_no_made_up_purchase(tmp_path):
    app, owner, conn, pid, cid = orders_app(tmp_path)
    partner = as_role(app, conn, "partner")
    assert "Ожидаемая прибыль, ₽" in partner.get("/orders").get_data(as_text=True)
    card = orders.get_card(conn, cid)                                         # a point's tyre before its purchase is typed (price 0)
    no_price = dict(card, items=[dict(i, supplier_price=0.0) for i in card["items"]])
    assert orders_export._row(card)["cost"] == 4 * 7311.0 and orders_export._row(no_price)["cost"] is None     # never a made-up 0


def test_a_header_starting_as_a_formula_stays_a_text():
    spec = export_any.Spec("t", "Т", [Field("a", "=1+1")])
    ws = openpyxl.load_workbook(io.BytesIO(export_any.write(spec, spec.fields, [{"a": "x"}], "xlsx"))).active
    assert ws["A1"].data_type == "s" and ws["A1"].value == "=1+1"
