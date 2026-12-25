"""The money a role of the office may not see (the audit before the launch, 2026-12-26): «Видеть закупку / прибыль / бонус» or the right
«деньги» switched off closes the sums in the check with the supplier, the journal of actions, the old address of the sales' file and
«Работать как точка» too; with the right everything is as before. Invented data only."""
from __future__ import annotations

import pytest

from panel_helpers import login, make_app, post
from test_point_income import panel as income_panel, switch
from test_roles import person as role_person
from test_webmim_create import card, panel   # noqa: F401 (panel: the fixture)
from tires_sync import orders, purchase_alert, roles, sales, store, tasks, users, webmim_cabinet
from tires_sync.panel import texts

NOW = "2026-10-07T12:00:00"
SEES = {"see_purchase", "see_profit", "see_bonus"}


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def switch_off(conn, off):
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - set(off), NOW, "owner")
    conn.commit()


def html(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)


# --- the order's card ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("off", [{"see_purchase"}, SEES | {"money"}])
def test_the_check_with_the_supplier_names_the_prices_only_to_who_sees_the_purchase(panel, off):   # noqa: F811
    app, conn, _fake = panel
    mine = card(conn, goods=(("100", 4),), delivery_date="2026-10-08")          # the unload: 5 000, the order: 4 000
    partner, _ = role_person(app, "partner")
    assert "в выгрузке 5000 ₽, в заказе 4000 ₽" in html(partner, "/orders/%d" % mine)
    switch_off(conn, off)
    page = html(partner, "/orders/%d" % mine)
    assert "цена у поставщика изменилась" in page and "в выгрузке 5000" not in page and "4000" not in page and "4\xa0000" not in page


def test_a_task_names_mims_sum_only_to_who_sees_the_purchase(panel):   # noqa: F811
    app, conn, _fake = panel
    mine = card(conn, delivery_date="2026-10-08")
    partner, _ = role_person(app, "partner")
    orders.add_event(conn, mine, NOW, "MIM", "webmim", webmim_cabinet.SUM_DIFFERS % ("24111", "24222", "ПР-1"), "yellow")    # it sets the task
    conn.commit()
    pages = ["/orders/%d" % mine, "/tasks?tab=all", "/calendar?day=%s" % NOW[:10]]
    for url in pages:
        assert "24111 ₽" in html(partner, url), url
    switch_off(conn, {"see_purchase"})
    for url in pages:
        page = html(partner, url)
        assert "WebMIM: нужно сверить" in page and "24111" not in page and "24222" not in page, url


BY_HAND = "Клиент закупает 4 шины за 20 000 ₽, доплата 5 000 ₽"
NOTE = "Закупка у поставщика изменилась, говорит клиент\nзакупка у него 19 000 ₽\nжду до пятницы"


@pytest.mark.parametrize("who", ["office", "point"])
def test_what_people_wrote_is_never_changed(panel, who):   # noqa: F811
    app, conn, _fake = panel
    mine = card(conn, delivery_date="2026-10-08", deal_kind="stock")      # «Из наличия точки»: the card a point may open
    if who == "office":
        client, login_name = role_person(app, "partner")[0], "owner"
        switch_off(conn, SEES | {"money"})
    else:
        users.add_user(conn, "hand1", "длинный-пароль-1", NOW, role="point", point_id=orders.get_card(conn, mine)["point_id"])
        client, login_name = app.test_client(), "hand1"
        login(client)
        with client.session_transaction() as session:
            session.update(user="hand1", epoch=store.get_session_epoch(conn, "hand1"), csrf="tok")
    tasks.add(conn, kind="other", title="Позвонить", due_at=NOW[:16], note=BY_HAND, now=NOW, author="owner", order_id=mine,
              assignee=login_name, allowed={login_name})
    orders.add_event(conn, mine, NOW, "owner", "note", BY_HAND)
    orders.add_event(conn, mine, NOW, "owner", "note", NOTE)
    conn.commit()
    page = html(client, "/orders/%d" % mine)
    assert page.count(BY_HAND) >= (2 if who == "office" else 1) and all(line in page for line in NOTE.split("\n"))
    for url in ("/tasks?tab=all", "/calendar?view=day&day=%s" % NOW[:10]):
        assert BY_HAND in html(client, url), url


def test_the_journal_of_the_order_names_mims_sum_only_to_who_sees_the_purchase(panel):   # noqa: F811
    app, conn, _fake = panel
    mine = card(conn, delivery_date="2026-10-08")
    orders.add_event(conn, mine, NOW, "MIM", "webmim", webmim_cabinet.SUM_DIFFERS % ("24111", "24222", "ПР-1"), "yellow")
    conn.commit()
    partner, _ = role_person(app, "partner")
    assert "24111 ₽" in html(partner, "/orders/%d" % mine)
    switch_off(conn, {"see_purchase"})
    page = html(partner, "/orders/%d" % mine)
    assert "не сходится с закупкой заказа" in page and "ПР-1" in page and "24111" not in page and "24222" not in page


# --- «Журнал» --------------------------------------------------------------------------------------------------------------------------

RECORDS = [   # action, detail, the money of it, a sum of it, what is left of the record
    ("order_item_purchase", {"order": 5, "item": 1, "from": 4111, "to": 3717, "source": "manual"}, "purchase", "3717 ₽", "изменена закупочная цена позиции"),
    ("order_item_purchase", {"order": 5, "item": 1, "from": 4111, "to": 3717, "source": "merge"}, "purchase", "3717 ₽", "с закупкой вручную"),
    ("order_item_sale_mark", {"order": 5, "on": True, "было": 911.5, "станет": 833}, "profit", "911.5 ₽", "отмечено «Распродажа»"),
    ("sales_terms_recount", {"rows": [1, 2], "было": 91111, "станет": 92222}, "profit", "92222 ₽", "Пересчёт продаж с 01.12"),
    ("sales_terms_recount_undo", {"audit_id": 7, "rows": [1], "было": 92222, "станет": 91111}, "profit", "91111 ₽", "Отменён пересчёт продаж"),
    ("oth_return_amount", {"order": 5, "amount": 16444}, "purchase", "16444 ₽", "записана сумма возврата"),
    ("supplier_sale_applied", {"positions": 1, "prices": 0, "from": "2026-10-07", "lines": ["TS1: 4055.0 ₽, x"]}, "purchase", "4055.0 ₽",
     "Распродажа поставщика с 2026-10-07: позиций 1"),
    ("calc_terms_general_ezh", {"было": 7.25, "станет": 8.25, "с": "2026-10-07"}, "bonus", "8.25 %", "ЕЖ для всех товаров: изменён"),
    ("calc_terms_general_ezh_undo", {"pct": 8.25, "с": "2026-10-07"}, "bonus", "8.25 %", "Отменено: ЕЖ для всех товаров"),
    ("calc_term_added", {"brand_key": "KAMA", "supplier_pct": 6.25, "our_pct": 8.25, "valid_from": "2026-10-07"}, "bonus", "6.25 %",
     "Условия расчёта: KAMA"),
    ("notice", {"text": "Tires Sync: своя цена ниже закупки (1).\nСевер · IKON (TS1): своя цена 4 333 ₽, закупка 4 444 ₽"}, "purchase",
     "закупка 4 444 ₽", "своя цена ниже закупки (1)"),
    ("alert", {"text": purchase_alert.text([{"name": "IKON", "was": 4666, "price": 4777, "pct": 2.4, "ours": None}], "")}, "purchase",
     "4 666 → 4 777", "Закупка у поставщика изменилась: 1 позиция"),
]


@pytest.mark.parametrize("action, detail, kind, amount, left", RECORDS)
def test_a_money_record_of_the_journal_stays_without_its_sums(tmp_path, action, detail, kind, amount, left):
    app = make_app(tmp_path)
    partner, conn = role_person(app, "partner")
    store.write_audit(conn, NOW, "owner", action, detail)
    conn.commit()
    assert amount in html(partner, "/history")                                      # with the right: as before
    switch_off(conn, SEES - {"see_" + kind})
    assert amount in html(partner, "/history")                                      # only its own function hides it
    switch_off(conn, {"see_" + kind})
    page = html(partner, "/history")
    assert left in page and amount not in page


def test_an_ordinary_sum_and_an_ordinary_alert_are_as_they_were():
    every = frozenset({"purchase", "profit", "bonus"})
    for entry in ({"action": "site_order", "detail": {"order": 1, "site_order_id": 2, "total": 20000}},
                  {"action": "alert", "detail": {"text": "Клиент доплатит 5 000 ₽ при выдаче"}}):
        assert texts.audit_text(entry, every) == texts.audit_text(entry) and "000 ₽" in texts.audit_text(entry, every)
    assert texts.without_sums("закупка 12 345,60 ₽", ("purchase",)) == "закупка … ₽"
    assert texts.without_sums("вчера прибыль 12345.6 ₽\nзаказов 5", ("profit",)) == "вчера прибыль … ₽\nзаказов 5"
    typed = {"action": "client_field", "detail": {"text": "закупка у клиента 5 000 ₽"}}
    assert texts.audit_text(typed, every) == texts.audit_text(typed)                 # a person's words, not the panel's
    arrived = {"action": "alert", "detail": {"text": "Шины прибыли, доплата 5 000 ₽"}}
    assert "5 000 ₽" in texts.audit_text(arrived, every)


@pytest.mark.parametrize("text, left", [
    ("закупка R16 500 ₽", "закупка R16 … ₽"), ("закупка №123 500 ₽", "закупка №123 … ₽"), ("закупка № 123 500 ₽", "закупка № 123 … ₽"),
    ("закупка 205/55 500 ₽", "закупка 205/55 … ₽"), ("закупка (24 111 ₽), 4 273,50 ₽ и 4273₽", "закупка (… ₽), … ₽ и … ₽"),
    ("закупка -5 000 ₽", "закупка -… ₽"), ("Цена закупки из базы позиций: 4273 ₽", "Цена закупки из базы позиций: … ₽"),
    ("Север · IKON R16 (TS1): своя цена 4 333 ₽, закупка 4 444 ₽", "Север · IKON R16 (TS1): своя цена 4 333 ₽, закупка … ₽"),
])
def test_only_the_sum_is_taken_out_of_a_line(text, left):
    assert texts.without_sums(text, ("purchase",)) == left


# --- the old address of «Список продаж» ------------------------------------------------------------------------------------------------

def test_the_old_address_of_the_sales_gives_only_the_columns_the_person_sees(tmp_path):
    app = make_app(tmp_path)
    partner, conn = role_person(app, "partner")
    sales.add_sale(conn, day="2026-10-06", goods_id="100", brand_key="IKON TYRES", season="winter", diameter=16, name="IKON", ad_kind="single",
                   pieces=1, sale_total=5000.0, supplier_price=4273, terms=None, fee_pct=0, promo_pct=0, account_id=None, point="", point_id=None,
                   note="", now=NOW, author="owner", today="2026-10-07", source="manual")
    conn.commit()
    url = "/economics/sales/export.csv?from=2026-10-01&to=2026-10-31"

    def table():
        return [line.split(";") for line in partner.get(url).get_data().decode("utf-8-sig").splitlines()]
    whole = table()
    assert len(whole[0]) == 19 and "4273,00" in whole[1] and "727,00" in whole[1]
    switch_off(conn, SEES)
    head, line = table()
    assert head == [c for c in whole[0] if c not in ("Цена поставщика", "Закупка", "Бонус", "ЕЖ", "Прибыль")] and len(line) == len(head)
    assert "4273,00" not in line and "727,00" not in line and "5000,00" in line
    switch_off(conn, SEES | {"money"})
    assert partner.get(url).status_code == 403


# --- «Работать как точка» --------------------------------------------------------------------------------------------------------------

def test_working_as_a_point_shows_its_income_only_with_the_right_on_money(tmp_path):
    app, owner, tok, conn, a, _b = income_panel(tmp_path)
    switch(owner, tok, True)
    users.add_user(conn, "gamma1", "длинный-пароль-1", NOW, role="point", point_id=a)
    partner, _ = role_person(app, "partner")
    assert post(partner, "/as-point", "tok", point_id=str(a)).status_code == 302
    assert "1\xa0550" in html(partner, "/my-point/income") and 'href="/my-point/income"' in html(partner, "/my-point")
    assert "data-summary-money" in html(partner, "/my-point/notices")
    switch_off(conn, {"money"})
    assert partner.get("/my-point/income").status_code == 404
    assert 'href="/my-point/income"' not in html(partner, "/my-point") and "data-summary-money" not in html(partner, "/my-point/notices")
    for url in ("/my-point/income/cash", "/my-point/income/request"):
        assert post(partner, url, "tok", day="2026-12-15", amount="100").status_code == 404
    assert conn.execute("SELECT COUNT(*) FROM point_cash").fetchone()[0] == 0
    mine = app.test_client()                                                          # the point itself: as before
    login(mine)
    with mine.session_transaction() as session:
        session.update(user="gamma1", epoch=store.get_session_epoch(conn, "gamma1"), csrf="tok")
    assert "1\xa0550" in html(mine, "/my-point/income") and "data-summary-money" in html(mine, "/my-point/notices")
    assert post(mine, "/my-point/income/cash", "tok", day="2026-12-15", amount="100").status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM point_cash").fetchone()[0] == 1
