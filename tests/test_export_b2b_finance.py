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
