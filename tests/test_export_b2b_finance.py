"""«Выгрузить» (export_any, the owner 2026-12-10), the second part: «B2B → Клиенты», «Ждут оплаты» and «Финансы → Журнал операций» — the
fields chosen are the columns of the file; the journal's default file is the file of before (a line of the period, then its columns);
the pages of the office only."""
from __future__ import annotations

import io

import openpyxl
import pytest

from panel_helpers import login, post
from test_b2b_clients import as_user, owner_of
from test_shop import make_shop
from tires_sync import b2b_clients as b2b, users

NOW = "2026-12-10T09:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def rows_of(data: bytes) -> list:
    return [list(r) for r in openpyxl.load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True)]


def test_b2b_clients_the_fields_chosen_and_the_filters_of_the_list(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner, tok = owner_of(app)
    post(owner, "/b2b/c/buyer", tok, name="Шиномонтаж Альфа", kind="tire_service", inn="7700000000")
    post(owner, "/b2b/new", tok, name="Мастер Бета", login="beta", password="другой-пароль-2", kind="master")
    got = rows_of(owner.get("/b2b/export?x=1&xc=inn&xc=name&xc=debt").get_data())
    assert got[0] == ["ИНН", "Клиент", "Долг, ₽"] and sorted(r[1] for r in got[1:]) == ["Мастер Бета", "Шиномонтаж Альфа"]
    assert [r[0] for r in rows_of(owner.get("/b2b/export?xc=name&kind=master").get_data())[1:]] == ["Мастер Бета"]
    assert rows_of(owner.get("/b2b/export").get_data())[0] == ["Клиент", "Логин", "Тип", "Уровень", "Телефон", "Ответственный", "Адресов", "Заказов",
                                                               "Долг, ₽", "Лимит, ₽", "Баланс, ₽", "Статус"]
    page = owner.get("/b2b").get_data(as_text=True)
    assert 'action="/b2b/export"' in page
    assert as_user(app, conn, "buyer").get("/b2b/export").status_code in (302, 403)          # a client: never


def test_b2b_waiting_the_fields_chosen(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner, tok = owner_of(app)
    got = rows_of(owner.get("/b2b/waiting/export?xc=due&xc=id").get_data())
    assert got[0] == ["Осталось оплатить, ₽", "Заказ"]


def test_the_journal_by_default_as_before_and_the_fields_chosen(tmp_path):
    from test_finance import app_of
    from test_finance_split import setup
    from tires_sync import finance
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    a, b, v = setup(conn)
    assert post(client, "/finance/ledger", "tok", **{"from": "2026-11-01", "to": "2026-11-30", "day": "2026-11-05", "amount": "1 500", "kind": "expense",
                                                    "article": "Домен", "w_from": "m:%d" % a, "account": "common", "comment": "за год"}).status_code == 302
    got = rows_of(client.get("/finance/ledger/export.xlsx?from=2026-11-01&to=2026-11-30").get_data())
    assert got[0][0] == "Журнал операций 01.11.2026–30.11.2026"
    assert got[1] == ["Дата", "Тип", "Статья", "Сумма, ₽", "Откуда", "Куда", "Аккаунт", "Заказ", "Комментарий", "В ДДС", "Пометка", "Кто внёс"]
    assert got[2][:4] == ["05.11.2026", "расход", "Домен", 1500]
    got = rows_of(client.get("/finance/ledger/export.xlsx?from=2026-11-01&to=2026-11-30&xc=amount&xc=comment&k=x").get_data())
    assert got[1] == ["Сумма, ₽", "Комментарий"] and got[2] == [1500, "за год"]
    resp = client.get("/finance/ledger/export.xlsx?from=2026-11-01&to=2026-11-30&xc=article&xf=csv")
    assert resp.mimetype == "text/csv" and resp.get_data().decode("utf-8-sig").splitlines()[:2] == ["Статья", "Домен"]
    assert 'action="/finance/ledger/export.xlsx"' in client.get("/finance/ledger?from=2026-11-01&to=2026-11-30").get_data(as_text=True)
    assert finance.list_expenses(conn, "2026-11-01", "2026-11-30")                       # read only


def test_km_the_fields_chosen_and_the_operator_gets_the_bonus_as_on_the_page(tmp_path):
    from test_km_section import app_with_orders, done, person
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    owner = app.test_client()
    login(owner)
    got = rows_of(owner.get("/orders/km/export.xlsx?xc=pieces&xc=number&xc=bonus").get_data())
    assert got[0] == ["Шт", "№ MIM", "Ожидаемый бонус ₽"] and got[-1][:2] == [sum(r[0] for r in got[1:-1]), "Итого"]
    chats, _ = person(app, "chats")
    head = rows_of(chats.get("/orders/km/export.xlsx").get_data())[0]
    assert head == ["№ MIM", "Заказ", "Дата", "Точка", "Позиции", "Шт", "Этап", "Ждёт, дн", "Строка таблицы", "Ожидаемый бонус ₽", "Пометка"]
    assert rows_of(chats.get("/orders/km/export.xlsx").get_data()) == rows_of(owner.get("/orders/km/export.xlsx").get_data())  # as before #265
    assert rows_of(chats.get("/orders/km/export.xlsx?xc=bonus&xc=note&xc=id").get_data())[0] == ["Ожидаемый бонус ₽", "Пометка", "Заказ"]
    assert rows_of(owner.get("/orders/km/done.xlsx?xc=who&xc=number").get_data())[0] == ["Кто", "№ MIM"]


def test_stock_every_row_of_the_filter_the_fields_chosen_never_a_point(tmp_path):
    from test_mypoint import manager
    from test_stock_places import setup, world
    from tires_sync import stock_places as sp
    app, client, tok, conn, alpha, test_point = setup(tmp_path)
    world(conn, alpha, test_point)
    got = rows_of(client.get("/stock/export?kind=transit&xc=qty&xc=kind&xc=name").get_data())
    want = sp.narrow(sp.rows(conn, kinds=["transit"]), sp.Filters(kind="transit"))
    assert got[0] == ["Шт.", "Место", "Позиция"] and len(got) - 1 == len(want) and {r[1] for r in got[1:]} == {"В пути"}
    assert 'action="/stock/export"' in client.get("/stock").get_data(as_text=True)
    assert manager(app, conn, alpha).get("/stock/export").status_code == 403


def test_the_line_itogo_in_both_formats():
    from tires_sync import export_any
    from tires_sync.export_any import Field
    spec = export_any.Spec("t", "Т", [Field("n", "Шт"), Field("a", "Номер"), Field("s", "Сумма")])
    data = export_any.write(spec, spec.fields, [{"n": 2, "a": "x", "s": 1.5}], "csv", total={"n": 2, "s": 1.5})
    assert data.decode("utf-8-sig").splitlines() == ["Шт;Номер;Сумма", "2;x;1,5", "2;Итого;1,5"]
    rows = rows_of(export_any.write(spec, spec.fields, [{"n": 2, "a": "x", "s": 1.5}], "xlsx", total={"n": 2, "s": 1.5}))
    assert rows[-1] == [2, "Итого", 1.5]


def test_reviews_the_source_and_the_filters_of_the_tab(tmp_path, monkeypatch):
    from test_avito_reviews import setup
    from test_reviews_page import NOW as R_NOW, _point
    from tires_sync import orders, yandex_reviews as yandex
    from tires_sync.panel import routes_reviews
    monkeypatch.setattr(routes_reviews, "local_iso", lambda: R_NOW)
    app, conn, http, account = setup(tmp_path)
    orders.ensure_pipeline(conn, R_NOW)
    north = _point(conn)
    owner = app.test_client()
    login(owner)
    for author, text in (("Ольга", "Хорошая точка"), ("Пётр", "Долго ждал")):
        owner.post("/reviews/yandex", data={"csrf": "tok", "point_id": str(north), "author": author, "score": "4", "day": "2026-11-30", "text": text})
    got = rows_of(owner.get("/reviews/export?src=yandex&xc=author&xc=text&xc=source").get_data())
    assert got[0] == ["Автор", "Отзыв", "Откуда"] and sorted(r[0] for r in got[1:]) == ["Ольга", "Пётр"] and got[1][2] == "Яндекс · Точка Север"
    assert [r[0] for r in rows_of(owner.get("/reviews/export?src=yandex&q=долго&xc=author").get_data())[1:]] == ["Пётр"]
    assert 'action="/reviews/export"' in owner.get("/reviews?src=yandex").get_data(as_text=True)


def test_the_client_exports_only_its_own_catalog_and_orders_and_never_our_money(tmp_path):
    from test_shop import page
    from test_shop_cart import add, checkout, keys, second_client, shop
    app, client, conn, tg, pid = shop(tmp_path)
    add(client, keys(page(client))[0], qty="3")
    mine = int(checkout(client).headers["Location"].rsplit("/", 1)[1])
    got = rows_of(client.get("/shop/export?xc=k_size&xc=k_price&xc=k_brand").get_data())
    assert got[0] == ["Размер", "Цена, ₽", "Бренд"] and len(got) - 1 == len(keys(page(client))) and {"205/55 R16", "245/45 R18"} <= {r[0] for r in got[1:]}
    assert [r[0] for r in rows_of(client.get("/shop/export?xc=k_size&w=245").get_data())[1:]] == ["245/45 R18"]          # the filters of the page
    got = rows_of(client.get("/shop/export?xc=k_size&xc=purchase&xc=cost&xc=goods_id&xc=code&xc=k_purchase").get_data())
    assert got[0] == ["Размер"]                                                  # nothing but the client's own fields, whatever is asked
    orders_file = rows_of(client.get("/shop/orders/export?xc=id&xc=pieces").get_data())
    assert orders_file[0] == ["№ заказа", "Шт"] and orders_file[1:] == [[mine, 3]]
    other = second_client(app, conn)
    assert rows_of(other.get("/shop/orders/export?xc=id").get_data())[1:] == []         # another client: its own (none)
    assert 'action="/shop/orders/export"' in page(client, "/shop/orders") and 'action="/shop/export"' in page(client)
    owner = app.test_client()
    login(owner)
    assert owner.get("/shop/export").status_code in (302, 403) and owner.get("/shop/orders/export").status_code in (302, 403)
