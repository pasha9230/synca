"""«Финансы → Журнал операций» и «ДДС» (the owner 2026-11-30): the wallets and their balances, a transfer keeps the total, «из выданных»
in the split's paying back, the split of the rows of before unchanged, the lock of a closed period, a payment to a point in the ДДС once,
the rights. The names and the sums are made up."""
from __future__ import annotations

import io

import openpyxl
import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_ledger as fl, finance_split as fs
from test_finance import app_of, as_user
from test_finance_split import NOW, db, setup

NO_PANEL = {"accounts": {}, "points": {}}


def wallets_of(r):
    return {w["key"]: w for w in r["wallets"]}


def add(conn, **row):
    base = {"day": "2026-11-05", "amount": "1000", "kind": "expense", "article": "Домен", "from": "", "to": "", "account": "", "order": "",
            "comment": ""}
    base.update(row)
    got = fl.add(conn, base, NOW, "owner")
    conn.commit()
    return got


# --- the wallets and the balances ---------------------------------------------------------------------------------------------------------

def test_the_balances_start_from_a_typed_one_and_follow_the_operations(tmp_path, monkeypatch):
    """Было: у А свои 0. Ввели остаток 10 000 на 01.11; 03.11 расход 1 500 из своих А, 04.11 приход наличных на точке 7 000,
    20.11 сдача наличных с точки А 5 000. Стало за 05.11–30.11: А на начало 8 500, на конец 13 500; точки 7 000 → 2 000."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    fl.add_open(conn, "m:%d" % a, "2026-11-01", "10 000", "из кассы", NOW, "owner")
    add(conn, day="2026-11-03", amount="1500", **{"from": "m:%d" % a})
    add(conn, day="2026-11-04", amount="7000", kind="income", article="Наличные на точке", to="points")
    add(conn, day="2026-11-20", amount="5000", kind="transfer", article="Сдача наличных с точки", to="m:%d" % a, **{"from": "points"})
    r = fl.dds(conn, "2026-11-05", "2026-11-30", "week")
    w = wallets_of(r)
    assert (w["m:%d" % a]["start"], w["m:%d" % a]["in"], w["m:%d" % a]["end"]) == (8500, 5000, 13500)
    assert (w["points"]["start"], w["points"]["out"], w["points"]["end"]) == (7000, 5000, 2000)
    assert r["by_bucket"] == [{"key": "2026-11-16", "name": "неделя с 16.11.2026", "income": 0, "expense": 0, "transfer": 5000, "net": 0}]
    whole = fl.dds(conn, "2026-11-01", "2026-11-30", "month")
    assert whole["by_bucket"][0]["name"] == "ноябрь 2026" and whole["by_bucket"][0]["income"] == 7000
    assert {(x["kind"], x["article"]): x["amount"] for x in whole["by_article"]}[("expense", "Домен")] == 1500
    # a balance typed inside the period: shown as «введён остаток», the end follows it
    fl.add_open(conn, "supplier", "2026-11-10", "-3000", "долг", NOW, "owner")
    conn.commit()
    w = wallets_of(fl.dds(conn, "2026-11-01", "2026-11-30"))
    assert (w["supplier"]["start"], w["supplier"]["typed"], w["supplier"]["end"]) == (0, -3000, -3000)


def test_a_transfer_moves_money_between_wallets_and_keeps_the_total(tmp_path, monkeypatch):
    """Было: итого на конец 20 000 (приход клиента на точку). Перевод «выдано на расходы» 3 000 от А к Б: кошельки меняются, итог тот
    же. «Оплата поставщику» 12 000 с точек: поставщик — не наши деньги (план ДДС 01.12, одобрен администратором) → деньги 8 000, ушло
    12 000, у поставщика депозит 12 000."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    add(conn, day="2026-11-02", amount="20000", kind="income", article="Наличные на точке", to="points")
    before = fl.dds(conn, "2026-11-01", "2026-11-30")["total"]["end"]
    add(conn, day="2026-11-03", amount="12000", kind="transfer", article="Оплата поставщику", to="supplier", **{"from": "points"})
    assert add(conn, day="2026-11-04", amount="3000", kind="transfer", article="", to="a:%d" % b, **{"from": "m:%d" % a})[0] == "advance"
    r = fl.dds(conn, "2026-11-01", "2026-11-30")
    w = wallets_of(r)
    assert before == 20000 and r["total"]["end"] == 8000
    assert (w["points"]["end"], w["supplier"]["end"], w["m:%d" % a]["end"], w["a:%d" % b]["end"]) == (8000, 12000, -3000, 3000)
    assert r["transfers"] == 3000 and r["flow"] == 8000 and r["supplier"]["paid"] == 12000 and r["supplier"]["end"] == 12000
    # «Итого»: пришло — деньги клиентов (20 000), ушло — оплата поставщику (12 000); «выдано на расходы» 3 000 не приходит и не уходит
    assert (r["total"]["in"], r["total"]["out"]) == (20000, 12000)
    assert sum(x["in"] for x in r["wallets"]) == 35000                     # по кошелькам перевод виден, как и был
    assert fs.list_advances(conn, "2026-11-01", "2026-11-30")[0]["amount"] == 3000           # one source: «Выдано на расходы»
    with pytest.raises(fl.LedgerError, match="только на расходы"):
        add(conn, kind="transfer", article="Возврат", to="m:%d" % a, **{"from": "a:%d" % b})
    with pytest.raises(fl.LedgerError, match="разные"):
        add(conn, kind="transfer", article="Перевод", to="points", **{"from": "points"})
    with pytest.raises(fl.LedgerError, match="«Откуда» оставьте пустым"):
        add(conn, kind="income", article="Прочий приход", to="points", **{"from": "supplier"})


# --- «из выданных или своими» in the split -------------------------------------------------------------------------------------------------

def test_an_expense_from_the_given_money_goes_back_to_its_giver(tmp_path, monkeypatch):
    """А дал Б 5 000 на расходы. Б оплатил 2 000 из выданных и 1 000 своих, А оплатил 500 своих напрямую.
    Было (одно поле «Кто платил»): 500 своих А зачитывались в трату выданных — остаток у Б 2 500 вместо 3 000.
    Стало: А вернуть 500 + 5 000 = 5 500; Б: 1 000 своих − остаток 3 000 = −2 000; В 0."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    fs.add_advance(conn, "2026-11-01", str(a), str(b), "5000", "", NOW, "owner")
    add(conn, amount="2000", **{"from": "a:%d" % b})
    add(conn, amount="1000", **{"from": "m:%d" % b})
    add(conn, amount="500", **{"from": "m:%d" % a})
    add(conn, amount="700", **{"from": "points"})                                    # the points' cash: nobody to pay back
    r = fs.compute(conn, "2026-11-01", "2026-11-30")
    people = {p["id"]: p for p in r["people"]}
    assert (people[a]["back"], people[b]["back"], people[v]["back"]) == (5500, -2000, 0)
    assert (people[a]["paid"], people[b]["paid"]) == (500, 1000)
    assert r["leftovers"][0]["left"] == 3000 and r["leftovers"][0]["spent"] == 2000
    # spent from the given money more than was given: the rest is his own, told
    add(conn, amount="4000", **{"from": "a:%d" % b})
    r = fs.compute(conn, "2026-11-01", "2026-11-30")
    people = {p["id"]: p for p in r["people"]}
    assert (people[a]["back"], people[b]["back"]) == (5500, 2000) and any("разница 1 000 ₽" in n for n in r["notes"])


def test_the_rows_of_before_count_as_they_always_did(tmp_path, monkeypatch):
    """#123: расходы с «Кто платил» без кошелька и «Выдано на расходы» дают те же итоги (А 5 000, Б 0, В −2 000), что и раньше;
    правка такой строки без смены «Откуда» оставляет «Кто платил»."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {"Первый": {"sold": 4, "pay": 6, "revenue": 50000.0,
                                                                                                   "profit": 10000.0}}, "points": {}})
    conn = db(tmp_path)
    a, b, v = setup(conn)
    e1 = finance.add_expense(conn, "2026-11-02", "Домен", "2000", "", NOW, "owner", payer=str(a))
    finance.add_expense(conn, "2026-11-02", "Домен", "1000", "", NOW, "owner", payer=str(v))
    fs.add_advance(conn, "2026-11-01", str(a), str(v), "5000", "", NOW, "owner")
    conn.commit()
    before = fs.compute(conn, "2026-11-01", "2026-11-30")
    people = {p["id"]: p for p in before["people"]}
    assert (people[a]["back"], people[v]["back"], people[b]["back"]) == (5000, -2000, 0)
    assert before["total"]["net"] == 7000 and before["check"] == 0
    assert fl.update(conn, "expense", e1, {"day": "2026-11-02", "amount": "2000", "kind": "expense", "article": "Домен", "from": "",
                                            "to": "", "account": "", "order": "", "comment": "чек"}, NOW, "owner")
    conn.commit()
    assert finance.get_expense(conn, e1)["payer"] == a and finance.get_expense(conn, e1)["wallet"] == ""
    after = fs.compute(conn, "2026-11-01", "2026-11-30")
    assert [(p["id"], p["result"]) for p in after["people"]] == [(p["id"], p["result"]) for p in before["people"]]
    assert after["total"] == before["total"]
    rows = {r["id"]: r for r in fl.entries(conn, "2026-11-01", "2026-11-30") if r["src"] == "expense"}
    assert rows[e1]["from"] == "m:%d" % a and rows[e1]["legacy"]


def test_a_rule_of_an_article_shares_it_as_common_or_as_the_points(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {
        "Первый": {"sold": 1, "pay": 3, "revenue": 1.0, "profit": 10000.0}, "Акк-2": {"sold": 3, "pay": 1, "revenue": 1.0, "profit": 10000.0}},
        "points": {}})
    conn = db(tmp_path)
    setup(conn)
    fs.save_rules(conn, [("Доставка", fs.RULE_POINTS), ("Курьер", fs.RULE_COMMON), ("Подписка", "Акк-2")], NOW, "owner")
    with pytest.raises(fs.SplitError, match="правило"):
        fs.save_rules(conn, [("Доставка", "@чужое")], NOW, "owner")
    finance.add_expense(conn, "2026-11-02", "Доставка", "400", "", NOW, "owner")
    finance.add_expense(conn, "2026-11-02", "Курьер", "400", "", NOW, "owner")
    conn.commit()
    accs = {x["label"]: x for x in fs.compute(conn, "2026-11-01", "2026-11-30")["accounts"]}
    assert (accs["Акк-1"]["points"], accs["Акк-2"]["points"]) == (300, 100)
    assert (accs["Акк-1"]["common"], accs["Акк-2"]["common"]) == (100, 300)


# --- the lock of a closed period ----------------------------------------------------------------------------------------------------------

def test_a_closed_period_refuses_every_change(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    _, op = add(conn, kind="income", article="Наличные на точке", to="points")
    _, ex = add(conn, **{"from": "m:%d" % a})
    opened = fl.add_open(conn, "points", "2026-11-01", "100", "", NOW, "owner")
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?, 'order:1', 300, '2026-11-04', "
                 "'2026-11-06T10:00:00', 'owner')", (pid,))
    conn.commit()
    fs.close_period(conn, "2026-11-01", "2026-11-30", NOW, "owner")
    conn.commit()
    row = {"day": "2026-11-05", "amount": "2000", "kind": "income", "article": "Наличные на точке", "from": "", "to": "points",
           "account": "", "order": "", "comment": ""}
    for action in (lambda: fl.add(conn, row, NOW, "owner"), lambda: fl.update(conn, "op", op, row, NOW, "owner"),
                   lambda: fl.update(conn, "expense", ex, dict(row, kind="expense", to="", article="Домен"), NOW, "owner"),
                   lambda: fl.delete(conn, "op", op, NOW, "owner"), lambda: fl.delete(conn, "expense", ex, NOW, "owner"),
                   lambda: fl.add_open(conn, "points", "2026-11-02", "1", "", NOW, "owner"), lambda: fl.delete_open(conn, opened, NOW, "owner"),
                   lambda: fl.set_point_wallet(conn, "%d|2026-11-06T10:00:00" % pid, "m:%d" % a, NOW, "owner"),
                   lambda: fl.add_bulk(conn, fl.parse_bulk(conn, "05.11.2026;100;приход;Прочий приход;;точки"), NOW, "owner")):
        with pytest.raises(finance.FinanceError, match="закрыт"):
            action()
        conn.rollback()
    assert fl.get_op(conn, op)["amount"] == 1000 and finance.get_expense(conn, ex)["amount"] == 1000


# --- a payment to a point: in the ДДС once ------------------------------------------------------------------------------------------------

def test_a_payment_to_a_point_is_in_the_dds_once(tmp_path, monkeypatch):
    """«Рассчитан» по двум позициям в один момент = одна выплата 600 из наличных у точек; расход «Выплата точкам» 600 (начисление для
    раздела) в ДДС не попадает. Отменённый расчёт исчезает. Кошелёк выплаты можно сменить."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    for item in ("order:1", "order:2"):
        conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?, ?, 300, '2026-11-04', "
                     "'2026-11-06T10:00:00', 'owner')", (pid, item))
    conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author, cancelled_at, cancelled_by) VALUES "
                 "(?, 'order:3', 300, '2026-11-04', '2026-11-07T10:00:00', 'owner', '2026-11-08T10:00:00', 'owner')", (pid,))
    finance.add_expense(conn, "2026-11-06", "Выплата точкам", "600", "", NOW, "owner")
    monkeypatch.setattr(fs, "points_accrued", lambda report: {"2026-11-06": 600.0})     # «Пункты выдачи» accrued 600 (by itself)
    conn.commit()
    rows = fl.entries(conn, "2026-11-01", "2026-11-30")
    points = [r for r in rows if r["src"] == "point"]
    assert len(points) == 1 and points[0]["amount"] == 600 and points[0]["from"] == "points" and points[0]["in_dds"]
    accrual = [r for r in rows if r["src"] == "expense"][0]
    assert not accrual["in_dds"] and "«Выплаты точкам»" in accrual["note"]
    r = fl.dds(conn, "2026-11-01", "2026-11-30")
    assert r["points_paid"] == 600 and r["spent"] == 0 and wallets_of(r)["points"]["out"] == 600 and r["total"]["out"] == 600
    m = r["match"]
    assert m["diff"] == round(m["net"] - m["flow"], 2) and m["rest"] == 0
    lines = {l["name"]: l["amount"] for l in m["lines"]}
    assert "Точкам по разделу − выплачено точкам" not in lines                       # accrued 600, paid 600: no difference
    fl.set_point_wallet(conn, points[0]["id"], "m:%d" % a, NOW, "owner")
    conn.commit()
    w = wallets_of(fl.dds(conn, "2026-11-01", "2026-11-30"))
    assert w["m:%d" % a]["out"] == 600 and w["points"]["out"] == 0
    with pytest.raises(fl.LedgerError, match="нет"):
        fl.set_point_wallet(conn, "%d|2026-11-07T10:00:00" % pid, "points", NOW, "owner")


# --- the journal: many rows, the history, the file, the filters ---------------------------------------------------------------------------

def test_many_rows_are_written_all_or_none(tmp_path, monkeypatch):
    conn = db(tmp_path)
    a, b, v = setup(conn)
    text = ("Дата\tСумма\tТип\tСтатья\tОткуда\tКуда\tАккаунт\tЗаказ\tКомментарий\n"
            "01.11.2026\t1 500\tрасход\tДомен\tПартнёр А\t\tобщий\t\tза год\n"
            "02.11.2026\t300\tприход\tНаличные на точке\t\tточки\n"
            "03.11.2026\t200\tрасход\tАвито — просмотры\tПартнёр Б выданные\t\tПервый\n")
    with pytest.raises(fl.LedgerError, match="Строка 2: кошелёк «Нигде» не найден"):
        fl.parse_bulk(conn, "Дата;Сумма\n05.11.2026;10;расход;Домен;Нигде")
    rows = fl.parse_bulk(conn, text + "04.11.2026\t50\tперевод\tОплата поставщику\tПартнёр А\tПоставщик\n")
    assert [r["from"] for r in rows] == ["m:%d" % a, "", "a:%d" % b, "m:%d" % a] and rows[2]["account"] == "acc:Акк-1"
    bad = rows + [dict(rows[1], to="a:%d" % b)]
    with pytest.raises(fl.LedgerError, match="Строка 5"):
        fl.add_bulk(conn, bad, NOW, "owner")
    conn.rollback()
    assert fl.entries(conn, "2026-11-01", "2026-11-30") == []                         # nothing written
    assert fl.add_bulk(conn, rows, NOW, "owner") == 4
    conn.commit()
    all_rows = fl.entries(conn, "2026-11-01", "2026-11-30")
    assert len(all_rows) == 4
    assert [r["article"] for r in fl.filtered(all_rows, wallet="m:%d" % a)] == ["Оплата поставщику", "Домен"]
    assert [r["amount"] for r in fl.filtered(all_rows, kind="expense", account="acc:Акк-1")] == [200]


def test_an_operation_keeps_its_history_order_and_receipt(tmp_path):
    conn = db(tmp_path)
    a, b, v = setup(conn)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    with pytest.raises(fl.LedgerError, match="картинка"):
        fl.save_file(conn, "x.exe", b"MZ" + b"0" * 10, NOW, "owner")
    with pytest.raises(fl.LedgerError, match="5 МБ"):
        fl.save_file(conn, "big.png", png + b"0" * fl.FILE_MAX, NOW, "owner")
    fid = fl.save_file(conn, "../../чек.png", png, NOW, "owner")
    assert fl.get_file(conn, fid)["name"] == "чек.png" and fl.get_file(conn, fid)["mime"] == "image/png"
    _, op = add(conn, kind="transfer", article="Оплата поставщику", to="supplier", file_id=fid, **{"from": "m:%d" % a})
    row = {"day": "2026-11-06", "amount": "1200", "kind": "transfer", "article": "Оплата поставщику", "from": "m:%d" % a, "to": "supplier",
           "account": "", "order": "", "comment": "доплата"}
    assert fl.update(conn, "op", op, row, NOW, "owner")
    conn.commit()
    assert fl.get_op(conn, op)["file_id"] == fid                                      # the receipt stays
    texts = [h["text"] for h in fl.history(conn, "op", op)]
    assert len(texts) == 2 and "было" in texts[1] and "1 000 ₽" in texts[1] and "1 200 ₽" in texts[1]
    with pytest.raises(finance.FinanceError, match="Заказа №999"):
        fl.update(conn, "op", op, dict(row, order="999"), NOW, "owner")
    with pytest.raises(fl.LedgerError, match="меняется там"):
        fl.update(conn, "receipt", 1, row, NOW, "owner")


# --- the pages, the exports, the rights ---------------------------------------------------------------------------------------------------

def test_the_pages_write_show_and_export(tmp_path):
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    a, b, v = setup(conn)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    # the whole form as a browser sends it: the period («from», «to») rides with the wallets («w_from», «w_to»)
    r = client.post("/finance/ledger", data={"csrf": "tok", "from": "2026-11-01", "to": "2026-11-30", "k": "", "a": "", "w": "", "acc": "",
                                             "o": "", "day": "2026-11-05", "amount": "1 500", "kind": "expense", "article": "Домен",
                                             "w_from": "m:%d" % a, "w_to": "", "account": "common", "order": "", "comment": "за год",
                                             "file": (io.BytesIO(png), "чек.png")}, content_type="multipart/form-data")
    assert r.status_code == 302
    e = finance.list_expenses(conn, "2026-11-01", "2026-11-30")[0]
    assert (e["wallet"], e["payer"], e["split_to"], e["amount"]) == ("m:%d" % a, a, "common", 1500) and e["file_id"]
    assert client.get("/finance/ledger/file/%d" % e["file_id"]).data == png
    r = post(client, "/finance/ledger", "tok", **{"from": "2026-11-01", "to": "2026-11-30", "day": "2026-11-05", "amount": "900",
                                                  "kind": "transfer", "article": "Оплата поставщику", "w_from": "points", "w_to": "supplier"})
    assert r.status_code == 302 and fl.get_op(conn, 1)["wallet_to"] == "supplier"
    assert post(client, "/finance/ledger/bulk", "tok", rows="06.11.2026;700;приход;Наличные на точке;;точки").status_code == 302
    page = client.get("/finance/ledger?from=2026-11-01&to=2026-11-30").get_data(as_text=True)
    assert "data-ledger-rows" in page and "Наличные у точек" in page and "владел" not in page.lower()
    assert "Партнёр А — свои" in client.get("/finance/ledger?from=2026-11-01&to=2026-11-30&edit=expense:%d" % e["id"]).get_data(as_text=True)
    dds = client.get("/finance/money/dds?from=2026-11-01&to=2026-11-30&g=month").get_data(as_text=True)
    assert "data-dds-wallets" in dds and "data-dds-match" in dds and "владел" not in dds.lower()
    assert post(client, "/finance/dds/open", "tok", wallet="supplier", day="2026-11-01", amount="-500", comment="").status_code == 302
    assert fl.list_open(conn)[0]["amount"] == -500
    for url, sheet in (("/finance/ledger/export.xlsx?from=2026-11-01&to=2026-11-30", "Журнал операций"),
                       ("/finance/dds/export.xlsx?from=2026-11-01&to=2026-11-30", "Кошельки"),
                       ("/finance/split/export.xlsx?from=2026-11-01&to=2026-11-30", "Раздел прибыли")):
        got = client.get(url)
        assert got.status_code == 200, url
        book = openpyxl.load_workbook(io.BytesIO(got.data))
        assert book.sheetnames[0] == sheet
    journal = openpyxl.load_workbook(io.BytesIO(client.get("/finance/ledger/export.xlsx?from=2026-11-01&to=2026-11-30").data)).active
    assert [c.value for c in journal[3]][:4] == ["05.11.2026", "расход", "Домен", 1500]
    assert post(client, "/finance/ledger/delete", "tok", src="expense", id=str(e["id"])).status_code == 302
    assert finance.list_expenses(conn, "2026-11-01", "2026-11-30") == []
    assert "Журнал операций" in client.get("/finance").get_data(as_text=True)


def test_only_the_owner_and_the_partner_see_and_change_it(tmp_path):
    app, conn = app_of(tmp_path)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/finance/ledger").status_code == 200 and partner.get("/finance/money/dds").status_code == 200
    assert post(partner, "/finance/ledger/bulk", "tok", rows="").status_code == 302
    conn.execute("INSERT INTO point (name) VALUES ('Т1')")
    conn.commit()
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    for login_name, role, point_id in (("chats1", "chats", None), ("viewer1", "viewer", None), ("point1", "point", pid)):
        other = as_user(app, conn, login_name, role, point_id)
        for url in ("/finance/ledger", "/finance/dds", "/finance/ledger/export.xlsx", "/finance/dds/export.xlsx", "/finance/split/export.xlsx",
                    "/finance/ledger/file/1"):
            assert other.get(url).status_code == 403, (role, url)
        for url in ("/finance/ledger", "/finance/ledger/bulk", "/finance/ledger/delete", "/finance/dds/open", "/finance/dds/open/1/delete",
                    "/finance/dds/settings"):
            assert post(other, url, "tok", id="1", rows="01.11.2026;1;приход;Прочий;;точки").status_code == 403, (role, url)
    assert conn.execute("SELECT COUNT(*) FROM finance_op").fetchone()[0] == 0


def test_the_given_money_is_counted_by_the_pair_giver_and_holder(tmp_path, monkeypatch):
    """Ревью: (1) А дал Б 500 и В 500, Б потратил 500 из выданных, В ничего. Было: А +1 000, Б −250, В −250. Стало: А +1 000, Б 0, В −500.
    (2) А дал Б 1 000; старая строка «платил А» 800 и новая «из выданных Б» 600. Было: А +1 400, Б 0. Стало: А +1 000, Б +400 и пометка."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    fs.add_advance(conn, "2026-11-01", str(a), str(b), "500", "", NOW, "owner")
    fs.add_advance(conn, "2026-11-01", str(a), str(v), "500", "", NOW, "owner")
    add(conn, amount="500", **{"from": "a:%d" % b})
    people = {p["id"]: p for p in fs.compute(conn, "2026-11-01", "2026-11-30")["people"]}
    assert (people[a]["back"], people[b]["back"], people[v]["back"]) == (1000, 0, -500)

    (tmp_path / "second").mkdir()
    conn2 = db(tmp_path / "second")
    a, b, v = setup(conn2)
    fs.add_advance(conn2, "2026-11-01", str(a), str(b), "1000", "", NOW, "owner")
    finance.add_expense(conn2, "2026-11-02", "Домен", "800", "", NOW, "owner", payer=str(a))
    add(conn2, amount="600", **{"from": "a:%d" % b})
    r = fs.compute(conn2, "2026-11-01", "2026-11-30")
    people = {p["id"]: p for p in r["people"]}
    assert (people[a]["back"], people[b]["back"]) == (1000, 400) and any("разница 400 ₽" in n for n in r["notes"])


def test_an_expense_shared_as_the_points_paid_from_a_wallet_is_in_the_dds(tmp_path, monkeypatch):
    """Ревью: «Доставка» 400 (правило «как выплаты точкам») и «Домен» 300 («Чей: точки») из своих А. Было: в ДДС не входили.
    Стало: кошелёк А −700, в сверке это выплата точкам, разницы по точкам нет."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    fs.save_rules(conn, [("Доставка", fs.RULE_POINTS)], NOW, "owner")
    add(conn, amount="400", article="Доставка", **{"from": "m:%d" % a})
    add(conn, amount="300", account="points", **{"from": "m:%d" % a})
    r = fl.dds(conn, "2026-11-01", "2026-11-30")
    assert wallets_of(r)["m:%d" % a]["out"] == 700 and r["spent"] == 700
    lines = {l["name"]: l["amount"] for l in r["match"]["lines"]}
    assert "Точкам по разделу − выплачено точкам" not in lines and r["match"]["rest"] == 0


def test_a_new_default_wallet_keeps_the_closed_payments(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: NO_PANEL)
    conn = db(tmp_path)
    a, b, v = setup(conn)
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    for paid_at in ("2026-11-06T10:00:00", "2026-12-03T10:00:00"):
        conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?, 'order:1', 300, '2026-11-04', ?, 'o')",
                     (pid, paid_at))
    conn.commit()
    fs.close_period(conn, "2026-11-01", "2026-11-30", NOW, "owner")
    fl.save_settings(conn, "m:%d" % a, NOW, "owner")
    conn.commit()
    wallets = {p["day"]: p["wallet"] for p in fl.point_payments(conn, "2026-12-31")}
    assert wallets == {"2026-11-06": "points", "2026-12-03": "m:%d" % a}
