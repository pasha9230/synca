"""«Финансы → ДДС» (plan 2026-12-01, approved by the administrator): the money of the clients counted by itself from the sales of the orders,
the supplier as a debt / deposit (not money), the cash of the points and its handing over, the balances typed by hand, a closed period never
recounted, «наценка ↔ деньги», the period by default, the pages. The names and the sums are made up."""
from __future__ import annotations

import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_dds as fd, finance_ledger as fl, finance_split as fs
from test_finance import app_of
from test_finance_split import NOW, db, setup

DEC = ("2026-12-01", "2026-12-31")


def stage(conn, code):
    return conn.execute("SELECT id FROM order_stage WHERE code = ?", (code,)).fetchone()[0]


def order(conn, oid, code="done", prepay=0.0, sale=None, day="2026-12-03", cost=None, point="Точка-1"):
    """An order of the stage `code`; `sale`: its sale (sum) written on `day` with the purchase `cost`."""
    conn.execute("INSERT INTO order_card (id, stage_id, created_at, created_by, entered_at, updated_at, prepay, prepay_amount, sale_ids) "
                 "VALUES (?,?,?,?,?,?,?,?,?)", (oid, stage(conn, code), day + "T10:00:00", "o", day + "T12:00:00", NOW, 1 if prepay else 0, prepay,
                                               "[1]" if sale else "[]"))
    if sale:
        conn.execute("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                     "bonus_total, monthly_total, fee_total, promo_total, margin_total, account_id, point, note, source, created, author) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (day, "g1", "S1:Бренд", "winter", 16, "Бренд Модель 205/55 R16", "single", 4, cost or sale * 0.7, sale,
                      cost if cost is not None else sale * 0.7, 0, 0, 0, 0, sale - (cost if cost is not None else sale * 0.7), None, point,
                      "Заказ №%d" % oid, "order", NOW, "o"))
    conn.commit()


def receipt(conn, oid, amount, day="2026-12-02", login_name="anna"):
    conn.execute("INSERT INTO finance_card_receipt (day, receiver, amount, order_id, author, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                 (day, login_name, amount, oid, "owner", NOW, NOW))
    conn.commit()


def base(tmp_path, monkeypatch, panel=None):
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: panel or {"accounts": {}, "points": {}})
    conn = db(tmp_path)
    a, b, v = setup(conn, {"Партнёр А": ["anna"]})
    return conn, a, b, v


def wallets_of(r):
    return {w["key"]: w for w in r["wallets"]}


def transfer(conn, day, amount, article, src, dst):
    fl.add(conn, {"day": day, "amount": str(amount), "kind": "transfer", "article": article, "from": src, "to": dst, "account": "",
                  "order": "", "comment": ""}, NOW, "owner")
    conn.commit()


# --- the money of the clients --------------------------------------------------------------------------------------------------------------

def test_a_sold_order_brings_its_sum_cash_at_the_point_minus_the_card(tmp_path, monkeypatch):
    """Заказ 10 000 продан 03.12, закупка 7 000, перевод на карту А 4 000 (02.12, по заказу). Стало: наличные у точек 6 000 (авто), у А
    4 000, пришло 10 000; поставщику должны 7 000 — это не наши деньги, «Итого деньги» 10 000."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    receipt(conn, 1, 4000)
    r = fl.dds(conn, *DEC, group="week")
    w = wallets_of(r)
    assert (w["points"]["end"], w["m:%d" % a]["end"]) == (6000, 4000)
    assert (r["total"]["in"], r["total"]["out"], r["total"]["end"]) == (10000, 0, 10000)
    assert (r["supplier"]["bought"], r["supplier"]["end"]) == (7000, -7000) and not w["supplier"]["money"]
    autos = [e for e in fl.entries(conn, *DEC) if e["src"] == "auto"]
    assert {(e["article"], e["amount"], e["to"], e["from"]) for e in autos} == {("Наличные на точке", 6000, "points", ""),
                                                                               ("Закупка у поставщика", 7000, "", "supplier")}
    clients = next(s for s in r["report"]["sections"] if s["code"] == "clients")
    assert {l["name"]: l["total"] for l in clients["lines"]} == {"Наличные на точке": 6000, "Переводы клиентов на карту": 4000}
    # the card paid later: the cash goes down by itself (an open period)
    receipt(conn, 1, 1000, day="2026-12-05")
    assert wallets_of(fl.dds(conn, *DEC))["points"]["end"] == 5000


def test_the_prepayment_and_a_carrier_go_to_the_wallets_of_the_settings(tmp_path, monkeypatch):
    """Предоплата 3 000 по карточке без перевода → «Не указан» (в «Проверить»); отправка ТК 8 000 без перевода → «Не указан» с
    пометкой «Отправка ТК». Настройка: предоплата — в свои А → строка переезжает."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, prepay=3000, sale=10000)
    order(conn, 2, code="shipped", sale=8000)
    r = fl.dds(conn, *DEC)
    rows = {e["id"]: e for e in fl.entries(conn, *DEC) if e["src"] == "auto"}
    assert (rows["o:1:prepay"]["amount"], rows["o:1:prepay"]["to"]) == (3000, "none")
    assert (rows["o:1:cash"]["amount"], rows["o:1:cash"]["to"]) == (7000, "points")
    assert (rows["o:2:cash"]["article"], rows["o:2:cash"]["to"]) == ("Отправка ТК", "none")
    texts = " ".join(c["text"] for c in fd.checks(conn, r, "2026-12-31"))
    assert "Не известно, у кого деньги" in texts and "Предоплата" in texts
    assert fd.save_settings(conn, {"auto_from": "2026-12-01", "cash_wallet": "points", "tk_wallet": "none", "prepay_wallet": "m:%d" % a,
                                   "supplier_auto": "1", "cash_days": "7"}, NOW, "owner")
    w = wallets_of(fl.dds(conn, *DEC))
    assert w["m:%d" % a]["end"] == 3000 and w["none"]["end"] == 8000
    with pytest.raises(fd.DdsError, match="Поставщик"):
        fd.save_settings(conn, {"cash_wallet": "supplier"}, NOW, "owner")


def test_old_sales_and_reversed_ones_bring_nothing(tmp_path, monkeypatch):
    """Продажа 26.11 (до 27.11 — «Считать с» по умолчанию с 15.12, было 01.12) не попадает: с 27.11 всё считается заново. Сторно продажи
    в открытом периоде убирает её строки."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=5000, day="2026-11-26")
    order(conn, 2, sale=6000)
    fl.dds(conn, *DEC)
    assert {r["key"] for r in fd.stored(conn)} == {"o:2:cash", "o:2:buy"}
    conn.execute("UPDATE sale SET reversed_at = ? WHERE note = 'Заказ №2'", (NOW,))
    fl.dds(conn, *DEC)
    assert fd.stored(conn) == []


# --- the supplier, the cash of the points, the balances ------------------------------------------------------------------------------------

def test_the_supplier_is_a_debt_paid_by_hand(tmp_path, monkeypatch):
    """Долг на 01.12 −1 000 (введён), закупили 7 000, А оплатил 5 000 → должны 3 000; у А деньги ушли (−5 000), «Ушло» 5 000."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    fl.add_open(conn, "supplier", "2026-12-01", "-1000", "", NOW, "owner")
    fl.add_open(conn, "m:%d" % a, "2026-12-01", "20000", "", NOW, "owner")
    order(conn, 1, sale=10000, cost=7000)
    transfer(conn, "2026-12-04", 5000, "Оплата поставщику", "m:%d" % a, "supplier")
    r = fl.dds(conn, *DEC)
    s = r["supplier"]
    assert (s["start"], s["bought"], s["paid"], s["end"]) == (-1000, 7000, 5000, -3000)
    assert (r["total"]["start"], r["total"]["in"], r["total"]["out"], r["total"]["end"]) == (20000, 10000, 5000, 25000)
    work = next(x for x in r["report"]["sections"] if x["code"] == "work")
    assert {l["name"]: l["total"] for l in work["lines"]} == {fl.SUPPLIER_LINE: -5000}


def test_the_cash_handed_over_by_a_point_keeps_the_total_and_old_cash_is_flagged(tmp_path, monkeypatch):
    """Наличные у точек 10 000 с 03.12; сдали А 4 000 05.12 → итог тот же, у точек 6 000; на 20.12 — 15 дней без сдачи → «Проверить»."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000)
    transfer(conn, "2026-12-05", 4000, "Сдача наличных с точки", "points", "m:%d" % a)
    r = fl.dds(conn, *DEC)
    w = wallets_of(r)
    assert (w["points"]["end"], w["m:%d" % a]["end"], r["total"]["end"], r["transfers"]) == (6000, 4000, 10000, 4000)
    assert r["moves"][0]["amount"] == 4000
    texts = [c["text"] for c in fd.checks(conn, r, "2026-12-20")]
    assert any("Наличные у точек" in t and "15 дн." in t for t in texts)
    assert not any("Наличные у точек" in t for t in fd.checks(conn, r, "2026-12-08"))


def close(conn, start, end):
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?, ?, '{}', ?, 'owner')",
                 (start, end, NOW))
    conn.commit()


def sell_more(conn, oid, sale, day, cost):
    conn.execute("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                 "bonus_total, monthly_total, fee_total, promo_total, margin_total, account_id, point, note, source, created, author) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,0,0,0,0,?,NULL,'Точка-1',?,'order',?,'o')",
                 (day, "g2", "S1:Бренд", "winter", 16, "Бренд Модель 2", "single", 4, cost, sale, cost, sale - cost, "Заказ №%d" % oid, NOW))
    conn.commit()


def test_a_closed_period_is_never_recounted_a_change_goes_to_the_first_open_day(tmp_path, monkeypatch):
    """Период 01.12–10.12 закрыт. Продажу заказа в нём сторнировали → строки периода остаются; в 11.12 — поправка −10 000 наличных и
    −7 000 закупки, в «Проверить» — «Поправки после закрытия». Деньги на конец декабря 0."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    fl.dds(conn, *DEC)
    close(conn, "2026-12-01", "2026-12-10")
    conn.execute("UPDATE sale SET reversed_at = ? WHERE note = 'Заказ №1'", (NOW,))
    conn.commit()
    r = fl.dds(conn, *DEC)
    rows = {x["key"]: x for x in fd.stored(conn)}
    assert (rows["o:1:cash"]["amount"], rows["o:1:cash"]["day"]) == (10000, "2026-12-03")
    assert (rows["o:1:cash:2026-12-11"]["amount"], rows["o:1:buy:2026-12-11"]["amount"]) == (-10000, -7000)
    assert wallets_of(r)["points"]["end"] == 0 and r["supplier"]["end"] == 0
    assert wallets_of(fl.dds(conn, "2026-12-01", "2026-12-10"))["points"]["end"] == 10000          # the closed period as it was
    texts = [c["text"] for c in fd.checks(conn, r, "2026-12-31")]
    assert any("Поправки после закрытия" in t and "№1" in t for t in texts)
    with pytest.raises(finance.FinanceError, match="закрыт"):
        fl.add_open(conn, "points", "2026-12-05", "1", "", NOW, "owner")


def test_a_second_sale_after_the_close_and_a_new_setting_keep_the_closed_rows(tmp_path, monkeypatch):
    """Первая продажа 03.12 (закрыт период 01.12–10.12), вторая 15.12 на 5 000 → поправка 5 000 на 11.12, итого наличных 15 000.
    Смена кошелька наличных и переименование точки не трогают закрытые строки и не дают поправок."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, sale=10000, cost=7000)
    fl.dds(conn, *DEC)
    close(conn, "2026-12-01", "2026-12-10")
    sell_more(conn, 1, 5000, "2026-12-15", 3000)
    r = fl.dds(conn, *DEC)
    assert wallets_of(r)["points"]["end"] == 15000 and r["supplier"]["bought"] == 10000
    assert {x["key"]: x["amount"] for x in fd.stored(conn)}["o:1:cash:2026-12-11"] == 5000
    order(conn, 2, sale=2000, day="2026-12-20")
    fd.save_settings(conn, {"auto_from": "2026-12-01", "cash_wallet": "m:%d" % a, "tk_wallet": "none", "prepay_wallet": "none",
                            "supplier_auto": "1", "cash_days": "7"}, NOW, "owner")
    r = fl.dds(conn, *DEC)
    w = wallets_of(r)
    assert (w["points"]["end"], w["m:%d" % a]["end"]) == (10000, 7000)          # closed 10 000 stays; the open 5 000 + 2 000 move
    assert len(r["auto"]["fixes"]) == 2 and {f["day"] for f in r["auto"]["fixes"]} == {"2026-12-11"}


def test_the_transfers_and_the_prepayment_of_a_merged_order_count_with_it(tmp_path, monkeypatch):
    """Заказ 1 (перевод 2 000) влит в заказ 2, продан за 10 000 → наличные 8 000, не 10 000."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, code="cancel")
    order(conn, 2, sale=10000)
    receipt(conn, 1, 2000)
    mid = conn.execute("INSERT INTO order_merge (into_order, at, author) VALUES (2, ?, 'owner')", (NOW,)).lastrowid
    conn.execute("INSERT INTO order_merge_source (merge_id, order_id, stage_id) VALUES (?, 1, ?)", (mid, stage(conn, "cancel")))
    conn.commit()
    r = fl.dds(conn, *DEC)
    assert wallets_of(r)["points"]["end"] == 8000 and r["total"]["in"] == 10000


def test_a_prepayment_of_an_order_made_before_the_counting_is_not_counted_twice(tmp_path, monkeypatch):
    """Заказ оформлен 25.11 с предоплатой 3 000 (она в остатке на 01.12), продан 03.12 за 10 000 → наличные 7 000, строки «Предоплата»
    нет, «Проверить» говорит об этом; деньги 3 000 + 7 000 = 10 000."""
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 1, prepay=3000, sale=10000)
    conn.execute("UPDATE order_card SET created_at = '2026-11-25T10:00:00' WHERE id = 1")
    conn.commit()
    fl.add_open(conn, "m:%d" % a, "2026-12-01", "3000", "в нём предоплата", NOW, "owner")
    r = fl.dds(conn, *DEC)
    assert {x["key"] for x in fd.stored(conn)} == {"o:1:cash", "o:1:buy"} and r["total"]["end"] == 10000
    assert any("Предоплата заказов, оформленных до" in c["text"] for c in fd.checks(conn, r, "2026-12-31"))


def test_no_income_goes_into_the_supplier(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    with pytest.raises(fl.LedgerError, match="Поставщик"):
        fl.add(conn, {"day": "2026-12-02", "amount": "1000", "kind": "income", "article": "Прочий приход", "from": "", "to": "supplier",
                      "account": "", "order": "", "comment": ""}, NOW, "owner")


def test_the_profit_and_the_money_are_explained_to_the_ruble(tmp_path, monkeypatch):
    """Прибыль раздела против денег: выручка 10 000, наценка 3 000, закупка 7 000, оплачено поставщику 5 000, клиент отдал всё → «не
    объяснено» 0, строка «Закупили − оплатили» −2 000."""
    panel = {"accounts": {"Акк-1": {"sold": 4, "pay": 4, "revenue": 10000.0, "profit": 3000.0}}, "points": {}}
    conn, a, b, v = base(tmp_path, monkeypatch, panel)
    order(conn, 1, sale=10000, cost=7000)
    transfer(conn, "2026-12-04", 5000, "Оплата поставщику", "points", "supplier")
    m = fl.dds(conn, *DEC)["match"]
    lines = {l["name"]: l["amount"] for l in m["lines"]}
    assert m["diff"] == round(m["net"] - m["flow"], 2) and m["rest"] == 0
    assert lines["Закупили у поставщика − оплатили ему"] == -2000 and "Выручка продаж − деньги клиентов в ДДС" not in lines


def test_the_period_by_default_is_never_empty_on_the_first():
    assert fd.default_period("2026-12-01") == ("2026-11-01", "2026-11-30")
    assert fd.default_period("2026-12-15") == ("2026-12-01", "2026-12-15")
    assert fd.default_period("2027-01-01") == ("2026-12-01", "2026-12-31")


def test_a_done_order_without_a_sale_is_flagged(tmp_path, monkeypatch):
    conn, a, b, v = base(tmp_path, monkeypatch)
    order(conn, 7, code="done")
    r = fl.dds(conn, *DEC)
    assert any("без записанной продажи" in c["text"] and "№7" in c["text"] for c in fd.checks(conn, r, "2026-12-31"))


# --- the pages -----------------------------------------------------------------------------------------------------------------------------

def test_the_pages_show_the_views_and_save_the_settings(tmp_path):
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    a, b, v = setup(conn)
    order(conn, 1, sale=10000, cost=7000, day="2026-11-20")
    fd.save_settings(conn, {"auto_from": "2026-11-01", "cash_wallet": "points", "tk_wallet": "none", "prepay_wallet": "none",
                            "supplier_auto": "1", "cash_days": "7"}, NOW, "owner")
    conn.commit()
    page = client.get("/finance/money/dds").get_data(as_text=True)                 # today 30.11: this month
    for mark in ("data-dds-tiles", "data-dds-wallets", "data-dds-supplier", "data-dds-expected", "data-dds-match"):
        assert mark in page, mark
    assert "владел" not in page.lower()
    report = client.get("/finance/money/dds?from=2026-11-01&to=2026-11-30&g=week&v=report").get_data(as_text=True)
    assert "data-dds-report" in report and "Наличные на точке" in report and "Деньги на конец" in report
    opens = client.get("/finance/money/dds?v=opens").get_data(as_text=True)
    assert "data-dds-settings" in opens and "data-dds-open" in opens
    r = post(client, "/finance/dds/settings", "tok", auto="1", auto_from="2026-11-01", cash_wallet="m:%d" % a, tk_wallet="none",
             prepay_wallet="none", supplier_auto="1", cash_days="5", v="opens")
    assert r.status_code == 302 and fd.settings(conn)["cash_wallet"] == "m:%d" % a and fd.settings(conn)["cash_days"] == 5
    journal = client.get("/finance/ledger?from=2026-11-01&to=2026-11-30").get_data(as_text=True)
    assert "считает панель по продаже заказа" in journal and 'data-entry="auto:o:1:cash"' in journal
    assert "её считает панель" in client.get("/finance/ledger?from=2026-11-01&to=2026-11-30&edit=auto:o:1:cash").get_data(as_text=True)


def test_the_point_payments_table_shows_the_count_of_positions(tmp_path, monkeypatch):
    """A point payment is a dict with the key «items»: the template once read p.items (the dict method) → 500 on the page (24.12)."""
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    payment = {"key": "pay:1", "point_id": 1, "day": "2026-11-20", "point": "Юнона", "items": ["order:1", "order:2", "order:3"],
               "amount": 1500.0, "wallet": "points", "author": "owner", "cash": None}
    monkeypatch.setattr(fl, "point_payments", lambda conn, end: [payment])
    r = client.get("/finance/money/dds?from=2026-11-01&to=2026-11-30&v=opens")
    page = r.get_data(as_text=True)
    assert r.status_code == 200
    assert 'data-point-payment="pay:1"' in page and "<td>3</td>" in page
