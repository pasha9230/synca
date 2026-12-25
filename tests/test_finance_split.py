"""«Финансы → Раздел прибыли» (the owner 2026-11-30): the shares, the expenses before the split, the formula of the result, closing a
period, the lock of a closed one, the import of a checked period (nothing erased), the rights. The names and the sums are made up."""
from __future__ import annotations

import html as html_lib
import io
import json
import re

import openpyxl
import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_split as fs, orders, store
from test_finance import app_of, as_user

NOW = "2026-11-30T12:00:00"


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    return conn


def setup(conn, logins=None):
    """Партнёр А — держатель активов, Партнёр Б и В — партнёры; «Акк-1»: А 50 / Б 30 / В 20, «Акк-2»: А 50 / В 50."""
    logins = logins or {}
    fs.save_members(conn, [{"id": None, "name": n, "role": r, "logins": logins.get(n, [])}
                           for n, r in (("Партнёр А", "holder"), ("Партнёр Б", "partner"), ("Партнёр В", "partner"))], NOW, "owner")
    ids = {m["name"]: m["id"] for m in fs.settings(conn)["members"]}
    a, b, v = ids["Партнёр А"], ids["Партнёр Б"], ids["Партнёр В"]
    fs.save_accounts(conn, [{"label": "Акк-1", "aliases": "Первый", "shares": {a: "50", b: "30", v: "20"}},
                            {"label": "Акк-2", "aliases": "", "shares": {a: "50", v: "50"}}], NOW, "owner")
    conn.commit()
    return a, b, v


# --- a small checked file (the owner's layout) -----------------------------------------------------------------------------------------

DATA_HEAD = ["Дата", "Неделя", "Аккаунт", "Бренд", "Размер", "Диаметр", "Модель", "Шин, шт", "Сумма МИМ, ₽", "Сумма продажи, ₽", "Прибыль, ₽",
             "Точка", "Код", "Итог", "Продано, шт", "Платим точке, шт"]


def data_row(day, account, qty, sale, profit, point, code, result, sold, pay):
    return [day, "", account, "Бренд", "205/55/16", "R16", "Модель", qty, sale - profit, sale, profit, point, code, result, sold, pay]


def checked_file(hand=True):
    """Акк-1 («Первый» in the file): sold 4 (profit 10 000), refused 2 (paid to the point); Акк-2: sold 6 (profit 20 000), cancelled 4.
    Expenses: Avito of Акк-1 3 000 (А 2 000, Б 1 000), subscription of Акк-2 1 000 (В), common 1 000 (Б), points 900 (from the turnover).
    А gave В 5 000 for the expenses. On hands: Б 2 000, В 30 000."""
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Данные"
    ws.append(DATA_HEAD)
    ws.append(data_row("2026-10-23", "Первый", 4, 50000, 10000, "Точка-1", "Р", "Продано", 4, 4))
    ws.append(data_row("2026-10-25", "Первый", 2, 20000, 0, "Точка-1", "Н", "Невыкуп", 0, 2))
    ws.append(data_row("2026-11-10", "Акк-2", 6, 90000, 20000, "Точка-2", "Р", "Продано", 6, 6))
    ws.append(data_row("2026-11-20", "Акк-2", 4, 40000, 0, "Точка-2", "О", "Отмена", 0, 0))
    ws.append([None] * 16)
    ws.append(["Источник: таблица заказов"])
    ex = book.create_sheet("Расходы")
    ex.append(["Расходы"])
    ex.append([])
    ex.append(["Статья", "Сумма, ₽", "Чей расход", "Платил Партнёр А", "Платил Партнёр Б", "Платил Партнёр В", "Проверка", "Комментарий"])
    ex.append(["Авито — Акк-1", 3000, "Первый", 2000, 1000, 0, "ок", "Авито"])
    ex.append(["Подписка", 1000, "Акк-2", 0, 0, 1000, "ок", ""])
    ex.append(["Домен", 1000, "Общий", 0, 1000, 0, "ок", ""])
    ex.append(["Выплата точкам", 900, "Точки", 0, 0, 0, "—", "из оборота"])
    ex.append(["ИТОГО расходы", 5900])
    ex.append([])
    ex.append(["Деньги Партнёр А на расходы"])
    ex.append(["Партнёр А дал (5 000)", 5000])
    ex.append(["Из них потрачено", 2000])
    ex.append(["Осталось у Партнёр В", 3000])
    if hand:
        sp = book.create_sheet("Раздел прибыли")
        sp.append(["Раздел прибыли"])
        sp.append(["Кто", "С аккаунта 1", "С аккаунта 2", "Доля прибыли", "Вернуть расходы", "На руках (переводы клиентов)", "Итог"])
        sp.append(["Партнёр А", 0, 0, 0, 0, 0, 0])
        sp.append(["Партнёр Б", 0, 0, 0, 0, 2000, 0])
        sp.append(["Партнёр В", 0, 0, 0, 0, 30000, 0])
        sp.append(["ИТОГО"])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def do_import(conn, data=None, start="", end=""):
    parsed = fs.read_checked(data or checked_file())
    plan = fs.import_plan(conn, parsed)
    mapping = {"accounts": plan["accounts"], "whose": plan["whose"], "payers": plan["payers"],
               "hand": {v["member"]: v["amount"] for v in plan["hand"].values() if v["amount"]},
               "advance": dict(plan["advance"], amount=plan["advance"]["amount"]) if plan["advance"] else None}
    batch = fs.apply_import(conn, parsed, mapping, start or parsed["start"], end or parsed["end"], NOW, "owner")
    conn.commit()
    return batch, plan


# --- the settings ------------------------------------------------------------------------------------------------------------------------

def test_the_shares_add_up_to_100_and_a_used_participant_stays(tmp_path):
    conn = db(tmp_path)
    a, b, v = setup(conn)
    with pytest.raises(fs.SplitError, match="100"):
        fs.save_accounts(conn, [{"label": "Акк-1", "aliases": "", "shares": {a: "50", b: "30"}}], NOW, "owner")
    with pytest.raises(fs.SplitError, match="двух"):
        fs.save_accounts(conn, [{"label": "Акк-1", "aliases": "", "shares": {a: "100"}},
                                {"label": "Акк-3", "aliases": "акк-1", "shares": {a: "100"}}], NOW, "owner")
    finance.add_expense(conn, "2026-11-01", "Домен", "100", "", NOW, "owner", payer=str(b))
    members = fs.settings(conn)["members"]
    with pytest.raises(fs.SplitError, match="Нельзя убрать"):
        fs.save_members(conn, [dict(m) for m in members if m["id"] != b], NOW, "owner")
    fs.save_members(conn, [dict(m, name="Партнёр В2") if m["id"] == v else dict(m) for m in members], NOW, "owner")
    assert fs.member_names(conn)[v] == "Партнёр В2"
    assert fs.settings(conn)["accounts"][0]["shares"] == {a: 50.0, b: 30.0, v: 20.0}
    with pytest.raises(finance.FinanceError, match="Кто платил"):
        finance.add_expense(conn, "2026-11-01", "Домен", "100", "", NOW, "owner", payer="999")
    with pytest.raises(finance.FinanceError, match="Чей расход"):
        finance.add_expense(conn, "2026-11-01", "Домен", "100", "", NOW, "owner", split_to="acc:Чужой")


# --- the count: the panel's own data, the expenses, the formula ---------------------------------------------------------------------------

def test_the_expenses_are_shared_before_the_split_and_the_result_formula(tmp_path, monkeypatch):
    """Было: прибыль Акк-1 10 000 (4 проданы, 6 к оплате точкам), Акк-2 20 000 (6 / 6). Расходы: Авито Акк-1 3 000 (платил А), статья
    «Подписка» → Акк-2 по правилу 1 000 (платил В), общий 1 000 (Б) — по проданным 4:6, точкам 1 200 — по шинам к оплате 6:6.
    Стало: Акк-1 10 000 − 3 000 − 600 − 400 = 6 000; Акк-2 20 000 − 1 000 − 600 − 600 = 17 800.
    А: 3 000 + 8 900 = 11 900 доля, + 3 000 вернуть = 14 900; Б: 1 800 + 1 000 − 2 000 на руках = 800; В: 1 200 + 8 900 + 1 000 = 11 100."""
    conn = db(tmp_path)
    a, b, v = setup(conn, logins={"Партнёр Б": ["anna"]})
    fs.save_rules(conn, [("Подписка", "Акк-2")], NOW, "owner")
    panel = {"accounts": {"Первый": {"sold": 4, "pay": 6, "revenue": 50000.0, "profit": 10000.0},
                          "Акк-2": {"sold": 6, "pay": 6, "revenue": 90000.0, "profit": 20000.0}}, "points": {}}
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: panel)
    # «Пункты выдачи» accrued 1 200 on 05.11 (by itself since 2026-12-07); the same sum typed as «Выплата точкам» is not counted twice
    monkeypatch.setattr(fs, "points_accrued", lambda report: {"2026-11-05": 1200.0})
    try:
        finance.add_expense(conn, "2026-11-02", "Авито — просмотры", "3000", "", NOW, "owner", split_to="acc:Акк-1", payer=str(a))
        finance.add_expense(conn, "2026-11-03", "Подписка", "1000", "", NOW, "owner", payer=str(v))
        finance.add_expense(conn, "2026-11-04", "Домен", "1000", "", NOW, "owner", payer=str(b))
        finance.add_expense(conn, "2026-11-05", "Выплата точкам", "1200", "", NOW, "owner")
        finance.add_receipt(conn, "2026-11-06", "anna", "2000", "", "", NOW, "owner", {"anna"}, str)
        finance.add_receipt(conn, "2026-11-06", "boris", "7000", "", "", NOW, "owner", {"boris"}, str)   # nobody's: told, not counted
        conn.commit()
        r = fs.compute(conn, "2026-11-01", "2026-11-30")
    finally:
        pass
    accs = {x["label"]: x for x in r["accounts"]}
    assert (accs["Акк-1"]["own"], accs["Акк-1"]["points"], accs["Акк-1"]["common"], accs["Акк-1"]["net"]) == (3000, 600, 400, 6000)
    assert (accs["Акк-2"]["own"], accs["Акк-2"]["points"], accs["Акк-2"]["common"], accs["Акк-2"]["net"]) == (1000, 600, 600, 17800)
    people = {p["name"]: p for p in r["people"]}
    assert (people["Партнёр А"]["share"], people["Партнёр А"]["back"], people["Партнёр А"]["result"]) == (11900, 3000, 14900)
    assert (people["Партнёр Б"]["share"], people["Партнёр Б"]["hand"], people["Партнёр Б"]["result"]) == (1800, 2000, 800)
    assert people["Партнёр В"]["result"] == 11100 and people["Партнёр В"]["todo"] == "получает из оборота 11 100 ₽"
    assert r["check"] == 0 and r["total"]["net"] == 23800 and r["problems"] == []
    assert any("7 000 ₽" in n for n in r["notes"])
    assert fs.todo(-72960.54) == "отдаёт в оборот 72 961 ₽"
    assert r["replaced"] == [{"day": "2026-11-05", "article": "Выплата точкам", "amount": 1200}] and r["by_kind"]["points"] == 1200


def test_the_money_given_for_the_expenses_goes_back_to_its_giver(tmp_path, monkeypatch):
    """А дал В 5 000 на расходы, из них оплачено 2 000 (отмечено «платил А»), В платил 1 000 своих. Было бы: А 2 000, В 1 000.
    Стало: остаток 3 000 у В → А возвращается 5 000, В — 1 000 − 3 000 = −2 000."""
    conn = db(tmp_path)
    a, b, v = setup(conn)
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {}, "points": {}})
    try:
        finance.add_expense(conn, "2026-11-02", "Домен", "2000", "", NOW, "owner", payer=str(a))
        finance.add_expense(conn, "2026-11-02", "Домен", "1000", "", NOW, "owner", payer=str(v))
        fs.add_advance(conn, "2026-11-01", str(a), str(v), "5000", "", NOW, "owner")
        with pytest.raises(finance.FinanceError, match="разные"):
            fs.add_advance(conn, "2026-11-01", str(a), str(a), "5000", "", NOW, "owner")
        r = fs.compute(conn, "2026-11-01", "2026-11-30")
    finally:
        pass
    people = {p["name"]: p for p in r["people"]}
    assert (people["Партнёр А"]["back"], people["Партнёр В"]["back"], people["Партнёр Б"]["back"]) == (5000, -2000, 0)
    assert r["leftovers"][0]["left"] == 3000
    assert any("Нет проданных шин" in n for n in r["notes"])


def test_an_account_without_shares_blocks_the_closing(tmp_path, monkeypatch):
    conn = db(tmp_path)
    setup(conn)
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {"Чужой": {"sold": 1, "pay": 1, "revenue": 10.0, "profit": 5.0}}, "points": {}})
    try:
        r = fs.compute(conn, "2026-11-01", "2026-11-30")
        assert r["problems"] and "Чужой" in r["problems"][0] and r["check"] is None
        with pytest.raises(fs.SplitError, match="Нельзя закрыть"):
            fs.close_period(conn, "2026-11-01", "2026-11-30", NOW, "owner")
    finally:
        pass


def test_the_panels_sales_and_point_payouts_feed_the_split(tmp_path, monkeypatch):
    """No import: the sales of the panel (their margin) and the tyres order_report pays the points for are counted by account."""
    conn = db(tmp_path)
    setup(conn)
    from tires_sync import order_report, sales
    called = {}

    def counted(conn, rows):
        return rows
    fake_sales = [{"id": 1, "day": "2026-11-05", "source": "manual", "account_id": None, "pieces": 4, "sale_total": 1000.0, "margin_total": 300.0,
                   "note": ""}]
    monkeypatch.setattr(order_report, "_counted", counted)
    monkeypatch.setattr(sales, "list_sales", lambda conn, start, end: fake_sales)
    monkeypatch.setattr(order_report, "build", lambda conn, start, end: called.setdefault("build", {"payouts": {("id", 99): [
        {"day": "2026-11-06", "order": None, "issue_pieces": 4}]}}))
    got = fs.panel_data(conn, "2026-11-01", "2026-11-30", lambda day: False)
    assert got["accounts"]["без аккаунта"] == {"sold": 4, "pay": 4, "revenue": 1000.0, "profit": 300.0, "by_day": {"2026-11-05": 300.0}}
    assert sum(got["points"].values()) == 4


# --- closing, the lock, the act, the corrections ----------------------------------------------------------------------------------------

def test_closing_keeps_the_count_locks_the_rows_and_gives_the_act(tmp_path, monkeypatch):
    conn = db(tmp_path)
    a, b, v = setup(conn, logins={"Партнёр Б": ["anna"]})
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {"Акк-1": {"sold": 2, "pay": 2, "revenue": 1.0, "profit": 1000.0}}, "points": {}})
    try:
        e = finance.add_expense(conn, "2026-11-10", "Домен", "100", "", NOW, "owner", payer=str(b))
        rec = finance.add_receipt(conn, "2026-11-10", "anna", "50", "", "", NOW, "owner", {"anna"}, str)["id"]
        adv = fs.add_advance(conn, "2026-11-10", str(a), str(v), "10", "", NOW, "owner")
        conn.commit()
        pid = fs.close_period(conn, "2026-11-01", "2026-11-30", NOW, "owner")
        conn.commit()
        with pytest.raises(fs.SplitError, match="пересекается"):
            fs.close_period(conn, "2026-11-15", "2026-12-15", NOW, "owner")
        for call in (lambda: finance.update_expense(conn, e, "2026-11-10", "Домен", "200", "", NOW, "owner"),
                     lambda: finance.update_expense(conn, e, "2026-12-02", "Домен", "100", "", NOW, "owner"),
                     lambda: finance.delete_expense(conn, e, NOW, "owner"),
                     lambda: finance.add_expense(conn, "2026-11-30", "Домен", "1", "", NOW, "owner"),
                     lambda: finance.update_receipt(conn, rec, "2026-11-10", "anna", "60", "", "", NOW, "owner", {"anna"}, str),
                     lambda: finance.delete_receipt(conn, rec, NOW, "owner", str),
                     lambda: fs.delete_advance(conn, adv, NOW, "owner"),
                     lambda: fs.add_adjust(conn, "2026-11-30", "Акк-1", "100", "ошибка", "", NOW, "owner")):
            with pytest.raises(finance.FinanceError, match="закрыт"):
                call()
        assert finance.get_expense(conn, e)["amount"] == 100
        period = fs.get_period(conn, pid)
        assert period["result"]["total"]["net"] == 900 and period["result"]["settings"]["members"]
        with pytest.raises(fs.SplitError, match="после его конца"):
            fs.add_adjust(conn, "2026-11-30", "Акк-1", "100", "ошибка", str(pid), NOW, "owner")
        fs.add_adjust(conn, "2026-12-01", "Акк-1", "−150", "забыли расход ноября", str(pid), NOW, "owner")
        conn.commit()
        later = fs.compute(conn, "2026-12-01", "2026-12-31")
    finally:
        pass
    assert {x["label"]: x["adjust"] for x in later["accounts"]}["Акк-1"] == -150
    assert any("исправляет период 01.11.2026–30.11.2026" in ev["text"] for ev in finance.list_events(conn))
    book = openpyxl.load_workbook(io.BytesIO(fs.act_xlsx(period["result"])))
    assert book.sheetnames == ["Раздел прибыли", "Расходы"]
    cells = [c for row in book["Раздел прибыли"].iter_rows(values_only=True) for c in row if c is not None]
    assert "Итого чистая прибыль, ₽" in cells and "Партнёр А" in cells and any(str(c).startswith("получает из оборота") for c in cells)
    assert "ок" in cells


# --- the import of a checked period -------------------------------------------------------------------------------------------------------

def test_the_import_reads_maps_and_counts_the_checked_period(tmp_path):
    """Файл: см. checked_file. Ожидаем: продано 10, наценка 30 000, расходы 5 900; Акк-1 10 000 − 3 000 − 450 − 400 = 6 150,
    Акк-2 20 000 − 1 000 − 450 − 600 = 17 950 (точкам 900 по 6:6, общий 1 000 по 4:6).
    А: 3 075 + 8 975 = 12 050 + вернуть 2 000 + остаток 3 000 = 17 050; Б: 1 845 + 2 000 − 2 000 = 1 845; В: 1 230 + 8 975 + 1 000 − 3 000 − 30 000 = −21 795."""
    conn = db(tmp_path)
    a, b, v = setup(conn)
    batch, plan = do_import(conn)
    assert plan["accounts"] == {"Акк-2": "Акк-2", "Первый": "Акк-1"}
    assert plan["whose"] == {"Акк-2": "acc:Акк-2", "Общий": "common", "Первый": "acc:Акк-1", "Точки": "points"}
    assert plan["payers"] == {"Партнёр А": a, "Партнёр Б": b, "Партнёр В": v}
    assert (plan["advance"]["giver"], plan["advance"]["holder"], plan["advance"]["amount"]) == (a, v, 5000)
    r = fs.compute(conn, "2026-10-23", "2026-11-20")
    assert (r["total"]["sold"], r["total"]["pay"], r["total"]["profit"], r["expenses_total"]) == (10, 12, 30000, 5900)
    assert {x["label"]: x["net"] for x in r["accounts"]} == {"Акк-1": 6150, "Акк-2": 17950}
    people = {p["name"]: p["result"] for p in r["people"]}
    assert people == {"Партнёр А": 17050, "Партнёр Б": 1845, "Партнёр В": -21795}
    assert r["batches"][0]["verified"] == "проверено администратором 30.11"
    assert len(fs.verified_rows(conn, batch)) == 4
    # the expenses are in «Расходы», one row a payer, the day = the end of the period
    rows = finance.list_expenses(conn, "2026-11-20", "2026-11-20")
    assert sorted((e["article"], e["amount"], e["payer"]) for e in rows) == sorted([
        ("Авито — Акк-1", 2000, a), ("Авито — Акк-1", 1000, b), ("Подписка", 1000, v), ("Домен", 1000, b), ("Выплата точкам", 900, None)])
    assert all(e["batch_id"] == batch for e in rows)


def test_the_import_erases_nothing_and_writes_nothing_to_the_orders(tmp_path):
    """Было: в панели за эти дни расход «Сервер» 500 и «на карту» 700 у Б. Стало: они на месте, в разделе не считаются (файл — истина),
    в отчёте «было → станет»."""
    conn = db(tmp_path)
    a, b, v = setup(conn, logins={"Партнёр Б": ["anna"]})
    finance.add_expense(conn, "2026-11-01", "Сервер VPS", "500", "", NOW, "owner")
    cid = orders.create_card(conn, dict(client_name="Иван"), NOW, "o")
    finance.add_receipt(conn, "2026-11-01", "anna", "700", str(cid), "", NOW, "owner", {"anna"}, str)
    conn.commit()
    before = {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("order_card", "order_event", "sale", "sheet_order")}
    card_before = orders.get_card(conn, cid)
    batch, _ = do_import(conn)
    assert {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in before} == before
    card_after = orders.get_card(conn, cid)
    assert (card_after["comment"], card_after["prepay_amount"]) == (card_before["comment"], card_before["prepay_amount"])
    assert [e["article"] for e in finance.list_expenses(conn, "2026-11-01", "2026-11-01")] == ["Сервер VPS"]
    r = fs.compute(conn, "2026-10-23", "2026-11-20")
    assert {"day": "2026-11-01", "article": "Сервер VPS", "amount": 500.0} in r["ignored"]
    assert {p["name"]: p["hand"] for p in r["people"]}["Партнёр Б"] == 2000          # the file's, not 2 000 + 700
    report = fs.get_import(conn, batch)["report"]
    assert {"day": "2026-11-01", "article": "Сервер VPS", "amount": 500.0} in report["kept_expenses"]
    assert {"name": "Партнёр Б", "hand": [700.0, 2000.0]} in report["hand"]
    assert {"point": "Точка-1", "pay": [0, 6]} in report["points"]
    with pytest.raises(fs.SplitError, match="Уже есть импорт"):
        do_import(conn)
    with pytest.raises(fs.SplitError, match="частично"):
        fs.compute(conn, "2026-11-01", "2026-11-30")
    fs.cancel_import(conn, batch, NOW, "owner")
    conn.commit()
    assert finance.list_expenses(conn, "2026-11-20", "2026-11-20") == []
    assert conn.execute("SELECT COUNT(*) FROM finance_expense WHERE batch_id = ?", (batch,)).fetchone()[0] == 5   # kept, marked deleted
    assert conn.execute("SELECT COUNT(*) FROM finance_verified_row WHERE batch_id = ?", (batch,)).fetchone()[0] == 4


def test_a_file_without_values_or_sheets_is_refused(tmp_path):
    book = openpyxl.Workbook()
    book.active.title = "Лист1"
    out = io.BytesIO()
    book.save(out)
    with pytest.raises(fs.SplitError, match="Данные"):
        fs.read_checked(out.getvalue())
    with pytest.raises(fs.SplitError):
        fs.read_checked(b"broken")
    book = openpyxl.load_workbook(io.BytesIO(checked_file()))
    book["Данные"]["K2"] = None                                                    # a sold row without its profit
    out = io.BytesIO()
    book.save(out)
    with pytest.raises(fs.SplitError, match="строка 2"):
        fs.read_checked(out.getvalue())
    with pytest.raises(fs.SplitError):
        fs.clean_parsed({"rows": [{"day": "x"}], "expenses": []})


# --- the pages and the rights -----------------------------------------------------------------------------------------------------------

def test_the_pages_import_close_and_download_the_act(tmp_path):
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    setup(conn)
    assert 'href="/finance/split"' in client.get("/finance").get_data(as_text=True)
    assert client.get("/finance/split/settings").status_code == 200
    html = client.post("/finance/split/import", data={"csrf": "tok", "file": (io.BytesIO(checked_file()), "check.xlsx")},
                       content_type="multipart/form-data").get_data(as_text=True)
    assert "Загрузить как" in html and "Первый" in html
    payload = html_lib.unescape(re.search(r'name="payload" value="([^"]*)"', html).group(1))
    form = {"payload": payload, "from": "2026-10-23", "to": "2026-11-20", "acc_0": "Акк-2", "acc_1": "Акк-1"}
    plan = fs.import_plan(conn, fs.clean_parsed(json.loads(payload)))
    for i, w in enumerate(sorted(plan["whose"])):
        form["whose_%d" % i] = plan["whose"][w]
    for i, p in enumerate(fs.clean_parsed(json.loads(payload))["payers"]):
        form["payer_%d" % i] = str(plan["payers"][p])
    for i, name in enumerate(sorted(plan["hand"])):
        form["hand_amount_%d" % i] = str(plan["hand"][name]["amount"])
        form["hand_member_%d" % i] = str(plan["hand"][name]["member"])
    form.update(adv_amount="5000", adv_giver=str(plan["advance"]["giver"]), adv_holder=str(plan["advance"]["holder"]))
    r = post(client, "/finance/split/import/apply", "tok", **form)
    assert r.status_code == 302 and "/finance/split/import/" in r.headers["Location"]
    opened = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "было → станет" in opened and "проверено администратором" in opened
    page = client.get("/finance/split?from=2026-10-23&to=2026-11-20").get_data(as_text=True)
    assert re.sub(r"\D", "", re.search(r'data-total="net">([^<]*)<', page).group(1)) == "24100"
    r = post(client, "/finance/split/close", "tok", **{"from": "2026-10-23", "to": "2026-11-20"})
    assert r.status_code == 302 and r.headers["Location"].startswith("/finance/close?") and fs.periods(conn) == []   # the old button: the wizard
    assert "data-split-close-link" in page and 'action="/finance/split/close"' not in page
    fs.close_period(conn, "2026-10-23", "2026-11-20", "2026-11-21T10:00:00", "owner")      # closed (the wizard's own tests: test_close_wizard)
    conn.commit()
    pid = fs.periods(conn)[0]["id"]
    act = client.get("/finance/split/period/%d/act.xlsx" % pid)
    assert act.status_code == 200 and openpyxl.load_workbook(io.BytesIO(act.data)).sheetnames[0] == "Раздел прибыли"
    r = post(client, "/finance/expense", "tok", day="2026-11-01", article="Домен", amount="1", comment="")
    assert r.status_code == 302 and conn.execute("SELECT COUNT(*) FROM finance_expense WHERE day = '2026-11-01'").fetchone()[0] == 0
    assert post(client, "/finance/split/import/%d/cancel" % fs.imports(conn)[0]["id"], "tok").status_code == 302
    assert len(fs.imports(conn)) == 1                                              # in a closed period: refused


def test_only_the_owner_and_the_partner_see_and_change_it(tmp_path):
    app, conn = app_of(tmp_path)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/finance/split").status_code == 200 and partner.get("/finance/split/settings").status_code == 200
    assert post(partner, "/finance/split/settings", "tok", part="members", m_id=[""], m_name=["Партнёр А"], m_role=["holder"]).status_code == 302
    assert fs.member_names(conn)
    conn.execute("INSERT INTO point (name) VALUES ('Т1')")
    conn.commit()
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    for login_name, role, point_id in (("chats1", "chats", None), ("viewer1", "viewer", None), ("point1", "point", pid)):
        other = as_user(app, conn, login_name, role, point_id)
        for url in ("/finance/split", "/finance/split/settings", "/finance/split/period/1", "/finance/split/period/1/act.xlsx",
                    "/finance/split/import/1"):
            assert other.get(url).status_code == 403, (role, url)
        for url in ("/finance/split/settings", "/finance/split/close", "/finance/split/adjust", "/finance/split/adjust/1/delete",
                    "/finance/split/import", "/finance/split/import/apply", "/finance/split/import/1/cancel", "/finance/advance",
                    "/finance/advance/1/delete"):
            assert post(other, url, "tok", part="members").status_code == 403, (role, url)


# --- the review: the edges -----------------------------------------------------------------------------------------------------------------

def test_the_import_period_holds_the_whole_file_and_overpaid_lines_are_refused(tmp_path):
    """Было бы: файл 23.10–20.11 загружен на 23.10–31.10 — расходы и «на руках» всего файла легли бы в кусок. Стало: отказ."""
    conn = db(tmp_path)
    setup(conn)
    with pytest.raises(fs.SplitError, match="все строки файла"):
        do_import(conn, start="2026-10-23", end="2026-10-31")
    book = openpyxl.load_workbook(io.BytesIO(checked_file()))
    book["Расходы"]["E4"] = 2000                                                   # А 2 000 + Б 2 000 > 3 000
    book["Расходы"]["B6"] = -500                                                   # a refund line
    out = io.BytesIO()
    book.save(out)
    with pytest.raises(fs.SplitError, match="больше суммы"):
        fs.read_checked(out.getvalue())
    book["Расходы"]["E4"] = 1000
    out = io.BytesIO()
    book.save(out)
    assert any("меньше 0" in w for w in fs.read_checked(out.getvalue())["warnings"])
    assert fs.imports(conn) == []


def test_a_renamed_login_keeps_its_money_and_a_login_belongs_to_one_participant(tmp_path):
    from tires_sync import users
    conn = db(tmp_path)
    a, b, v = setup(conn, logins={"Партнёр Б": ["anna"]})
    members = fs.settings(conn)["members"]
    with pytest.raises(fs.SplitError, match="у двух участников"):
        fs.save_members(conn, [dict(m, logins=["anna"]) for m in members], NOW, "owner")
    assert users.login_taken(conn, "anna")
    users.rename_login(conn, "anna", "anna2")
    assert {m["name"]: m["logins"] for m in fs.settings(conn)["members"]}["Партнёр Б"] == ["anna2"]
    with pytest.raises(fs.SplitError, match="выключить"):              # in the shares (their history, 2026-12-03): «выключить», not remove
        fs.save_members(conn, [m for m in fs.settings(conn)["members"] if m["id"] != v], NOW, "owner")
    g = fs.add_member(conn, "Партнёр Г", "partner", NOW, "owner")
    fs.save_members(conn, [m for m in fs.settings(conn)["members"] if m["id"] != g], NOW, "owner")
    fs.add_member(conn, "Партнёр Д", "partner", NOW, "owner")
    assert fs.member_names(conn) == {a: "Партнёр А", b: "Партнёр Б", v: "Партнёр В", g + 1: "Партнёр Д"}   # the removed one's number is not given again


def test_a_text_like_a_formula_stays_a_text_in_the_act(tmp_path, monkeypatch):
    conn = db(tmp_path)
    setup(conn)
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {"Акк-1": {"sold": 1, "pay": 1, "revenue": 1.0, "profit": 10.0}}, "points": {}})
    finance.add_expense(conn, "2026-11-02", "=HYPERLINK(1)", "1", "=cmd", NOW, "owner")
    book = openpyxl.load_workbook(io.BytesIO(fs.act_xlsx(fs.compute(conn, "2026-11-01", "2026-11-30"))))
    cells = [c for row in book["Расходы"].iter_rows(values_only=True) for c in row if isinstance(c, str)]
    assert "'=HYPERLINK(1)" in cells and "'=cmd" in cells
