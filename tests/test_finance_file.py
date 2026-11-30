"""«Финансы → Расчёт по файлу» (the owner 2026-11-30, ТЗ п.6): an export of the table «Заказы» read by its headers, rows ticked, the count
(turnover, profit, accounts, the points' fees by the rule of order_report), a snapshot; nothing written to the orders. Made-up data only."""
from __future__ import annotations

import io
import re
from datetime import datetime

import openpyxl
import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_file as ff, orders, store
from test_finance import app_of, as_user

NOW = "2026-11-30T12:00:00"
HEAD = ["Дата счета", "№ заказа MIM", "Артикул", "Наименование", "Кол-во", "Цена MIM", "Сумма MIM", "Цена продажи", "Сумма продажи", "Имя",
        "Телефон", "ПВЗ", "Этап", "Реализация", "Аккаунт", "Примечание", "tires_id"]


def book(rows, sheets=("Лист1", "Заказы"), target="Заказы") -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name in sheets:
        ws = wb.create_sheet(name)
        if name == target:
            ws.append(HEAD)
            for r in rows:
                ws.append(r)
        else:
            ws.append(["что-то другое"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def line(day, mim, qty, mim_sum, sale_sum, point, stage, real="", account="Аккаунт 1", mark="", name="Шина 205/55 R16"):
    return [day, mim, "A-%s" % mim, name, qty, None, mim_sum, None, sale_sum, "Иван Тестов", "+7 900 000-00-00", point, stage, real,
            account, "", mark]


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    return conn


# --- the file -------------------------------------------------------------------------------------------------------------------------

def test_the_sheet_orders_is_read_by_its_headers_without_the_phone(tmp_path):
    data = book([line(datetime(2026, 11, 10), "M-1", 4, "32 000,50", 40000, "Точка-1", "Выполнено", "Р", mark="tires:7:1"),
                 line("12.11.2026", 1002, "2", 17000, "20 000", "Точка-2", "Отправлен в ТК", "р"),
                 [None] * len(HEAD),                                              # an empty line
                 [None, None, None, "Итого", None, None, 49000, None, 60000]])    # no position: a line of totals is skipped
    got = ff.read_xlsx(data)
    assert got["sheet"] == "Заказы" and got["missing"] == []
    one, two = got["rows"]
    assert (one["day"], one["mim"], one["qty"], one["sum_mim"], one["sum_sale"], one["mark"]) == ("2026-11-10", "M-1", 4, 32000.5, 40000.0, "tires:7:1")
    assert (two["day"], two["mim"], two["qty"], two["sum_sale"], two["real"]) == ("2026-11-12", "1002", 2, 20000.0, "Р")
    assert "phone" not in one and "+7 900" not in ff.rows_json(got["rows"])
    first = ff.read_xlsx(book([line("2026-11-01", "M-9", 1, 100, 200, "Т", "Выполнено")], sheets=("Мой лист",), target="Мой лист"))
    assert first["sheet"] == "Мой лист" and len(first["rows"]) == 1             # no «Заказы»: the first sheet
    with pytest.raises(ff.FileError):
        ff.read_xlsx(b"not a workbook")
    with pytest.raises(ff.FileError):
        ff.read_xlsx(_no_header())


def _no_header() -> bytes:
    wb = openpyxl.Workbook()
    wb.active.title = "Заказы"
    wb.active.append(["a", "b"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_the_rows_with_problems_are_marked_and_the_choice_keeps_the_period(tmp_path):
    conn = db(tmp_path)
    rows = [ff.clean_row(dict(i=1, day="2026-11-10", qty=4, sum_mim=1, sum_sale=2, stage="Выполнено")),
            ff.clean_row(dict(i=2, day="2026-11-20", qty=4, sum_mim=1, sum_sale=None, stage="Непонятный этап")),
            ff.clean_row(dict(i=3, day="", qty=1, sum_mim=1, sum_sale=2, stage="Выполнено")),
            ff.clean_row(dict(i=4, day="2026-12-05", qty=1, sum_mim=1, sum_sale=2, stage="выполнено"))]
    shown = {r["i"]: r for r in ff.preview(conn, rows)}
    assert shown[1]["problems"] == [] and shown[1]["state"] == ff.SOLD
    assert "неизвестный этап" in shown[2]["problems"] and "нет суммы продажи" in shown[2]["problems"] and shown[2]["state"] == ff.UNKNOWN
    assert "нет даты счёта" in shown[3]["problems"]
    assert shown[4]["state"] == ff.SOLD                                           # the name of a stage in any case
    assert [r["i"] for r in ff.pick(rows, ["1", "2", "3", "4"], "2026-11-01", "2026-11-30")] == [1, 2]   # no day: out of a period
    assert [r["i"] for r in ff.pick(rows, ["1", "3", "x"])] == [1, 3]             # no period: every ticked row
    assert ff.period("2026-11-30", "2026-11-01") == ("2026-11-01", "2026-11-30")
    with pytest.raises(ff.FileError):
        ff.period("30.11.2026", "")
    with pytest.raises(ff.FileError):
        ff.rows_from_form("{bad")


# --- the count ------------------------------------------------------------------------------------------------------------------------

def points(conn, *names):
    for n in names:
        conn.execute("INSERT INTO point (name) VALUES (?)", (n,))
    return {n: conn.execute("SELECT id FROM point WHERE name = ?", (n,)).fetchone()[0] for n in names}


def rows_of(conn, data):
    return ff.read_xlsx(book(data))["rows"]


def test_the_count_before_and_after_with_the_points_fees_by_the_rule(tmp_path):
    conn = db(tmp_path)
    ids = points(conn, "Точка-1", "Точка-2")
    conn.execute("INSERT INTO point_rate (point_id, name, valid_from, value, created, author) VALUES (?,?,?,?,?,?)",
                 (ids["Точка-2"], "point_fee", "2026-11-01", 100.0, NOW, "owner"))            # its own rate in the office's settings
    finance.add_expense(conn, "2026-11-15", "Сервер VPS", "500", "", NOW, "owner")
    finance.add_expense(conn, "2026-11-16", "Выплата точкам", "999", "", NOW, "owner")         # counted by the rule here: never twice
    finance.add_expense(conn, "2026-10-01", "Домен", "300", "", NOW, "owner")                  # out of the period
    conn.commit()
    rows = rows_of(conn, [
        line("2026-11-10", "M-A", 4, 32000, 40000, "Точка-1", "Выполнено", "Р", "Аккаунт 1"),          # sold: 4 × 75 = 300
        line("2026-11-12", "M-B", 2, 17000, 20000, "Точка-2", "Отправлен в ТК", "Р", "Аккаунт 2"),     # another city: 2 × 100 (own) = 200
        line("2026-11-13", "M-C", 4, 24000, 30000, "Точка-1", "Отмена", "О"),                          # cancelled before: 0
        line("2026-11-14", "M-D", 4, 24000, 30000, "Точка-2", "На ОТХ", "Н"),                          # lying on «На ОТХ»: «к начислению»
        line("2026-11-15", "M-E", 2, 12000, 15000, "Точка-1", "Вернули поставщику"),                   # given back: 2 × 75 = 150
        line("2026-11-16", "M-F", 4, 24000, 30000, "Точка-1", "Отмена", "Н"),                          # «Н» on «Отмена»: not certain
        line("2026-11-17", "M-G", 2, 8000, 10000, "Точка-1", "Выполнено", "Р", "Аккаунт 1")])          # sold: 2 × 75 = 150
    result = ff.calculate(conn, rows, "2026-11-01", "2026-11-30", [{"article": "Упаковка", "amount": 1000.0}], True)
    assert (result["revenue"], result["purchase"], result["gross"], result["margin"]) == (70000.0, 57000.0, 13000.0, 18.6)
    assert (result["pieces"], result["sold_orders"], result["avg_check"]) == (8, 3, 23333.33)
    assert (result["orders"], result["cancelled"], result["cancel_share"], result["refused"], result["refuse_share"]) == (7, 1, 14.3, 2, 28.6)
    assert result["in_work"] == 30000.0
    paid = {p["name"]: p for p in result["payouts"]["points"]}
    assert (paid["Точка-1"]["issue"], paid["Точка-1"]["issue_pieces"], paid["Точка-1"]["unknown"]) == (600.0, 8, 1)
    assert (paid["Точка-2"]["issue"], paid["Точка-2"]["waiting_pieces"]) == (200.0, 4)
    assert result["payouts"]["total"] == 800.0 and result["payouts"]["unknown_rows"] == 1
    assert result["costs_total"] == 1500.0 and result["skipped_payout_expenses"] == 999.0
    assert result["result"] == 13000.0 - 800.0 - 1500.0
    accounts = {a["name"]: (a["revenue"], a["profit"], a["pieces"]) for a in result["accounts"]}
    assert accounts == {"Аккаунт 1": (50000.0, 10000.0, 6), "Аккаунт 2": (20000.0, 3000.0, 2)}
    assert {a["name"]: a["revenue"] for a in result["by_point"]} == {"Точка-1": 50000.0, "Точка-2": 20000.0}
    assert result["terms"] is None                                                 # no term of «Условия расчёта» for these rows: no value
    without = ff.calculate(conn, rows, "2026-11-01", "2026-11-30", [], False)
    assert without["costs_total"] == 0 and without["result"] == 12200.0


def test_the_rate_changed_in_the_settings_changes_the_fee_never_a_number_in_the_code(tmp_path):
    conn = db(tmp_path)
    points(conn, "Точка-1")
    rows = rows_of(conn, [line("2026-11-10", "M-A", 4, 100, 200, "Точка-1", "Выполнено", "Р")])
    assert ff.calculate(conn, rows, "", "", [], False)["payouts"]["total"] == 300.0
    conn.execute("INSERT INTO order_rate (name, valid_from, value, created, author) VALUES ('point_fee', '2026-11-01', 80, ?, 'owner')", (NOW,))
    assert ff.calculate(conn, rows, "", "", [], False)["payouts"]["total"] == 320.0
    before = rows_of(conn, [line("2026-10-20", "M-Z", 4, 100, 200, "Точка-1", "Выполнено", "Р"),
                            line("2026-10-20", "M-Z", 2, 100, 200, "Точка-1", "Выполнено", "Р")])
    assert ff.calculate(conn, before, "", "", [], False)["payouts"]["total"] == 75.0   # before 23.10: once an order (order_report)


def test_the_bonuses_and_the_kpi_from_december_only_by_an_order_of_the_panel(tmp_path):
    conn = db(tmp_path)
    ids = points(conn, "Точка-1", "Точка-2")
    card = orders.create_card(conn, dict(client_name="Пётр"), NOW, "owner")
    other = orders.create_card(conn, dict(client_name="Семён"), NOW, "owner")
    conn.execute("INSERT INTO order_handoff (order_id, message_id, point_id, created_at) VALUES (?, 'm-1', ?, ?)", (card, ids["Точка-2"], NOW))
    conn.commit()
    rows = rows_of(conn, [
        line("2026-12-03", "M-H", 40, 100000, 120000, "Точка-1", "Выполнено", "Р", mark="tires:%d:1" % card),   # handed by Точка-2
        line("2026-12-04", "M-I", 4, 10000, 12000, "Точка-1", "Выполнено", "Р"),                              # no order: bonuses unknown
        line("2026-11-28", "M-J", 4, 10000, 12000, "Точка-1", "Выполнено", "Р", mark="tires:%d:1" % other)])  # before 01.12: no bonus
    paid = ff.calculate(conn, rows, "", "", [], False)["payouts"]
    got = {p["name"]: p for p in paid["points"]}
    assert got["Точка-1"]["issue"] == 75.0 * 48 and got["Точка-1"]["bonus_unknown"] == 1
    assert got["Точка-2"]["handoff"] == 50.0 * 40                                  # 50 ₽ a tyre to the point that handed the client over
    assert got["Точка-2"]["kpi"] == 1500.0                                         # 40 tyres ≥ 36 in December: one premium
    assert paid["total"] == 75.0 * 48 + 2000.0 + 1500.0 and paid["bonus_unknown"] == 1


def test_a_saved_count_is_a_snapshot_without_the_phone_and_is_deleted_softly(tmp_path):
    conn = db(tmp_path)
    rows = rows_of(conn, [line("2026-11-10", "M-A", 4, 100, 200, "Точка-1", "Выполнено", "Р")])
    result = ff.calculate(conn, rows, "", "", [], False)
    with pytest.raises(ff.FileError):
        ff.save(conn, " ", rows, result, [], False, NOW, "owner")
    calc_id = ff.save(conn, "Ноябрь", rows, result, [], False, NOW, "owner")
    saved = ff.get_saved(conn, calc_id)
    assert (saved["title"], saved["start_day"], saved["end_day"], saved["author"]) == ("Ноябрь", "2026-11-10", "2026-11-10", "owner")
    assert saved["result"]["revenue"] == 200.0 and "+7" not in conn.execute("SELECT rows_json FROM finance_file_calc").fetchone()[0]
    ff.delete_saved(conn, calc_id, NOW, "owner")
    assert ff.list_saved(conn) == [] and conn.execute("SELECT deleted_by FROM finance_file_calc").fetchone()[0] == "owner"
    with pytest.raises(ff.FileError):
        ff.get_saved(conn, calc_id)


# --- the pages and the rights ---------------------------------------------------------------------------------------------------------

def upload(client, data):
    return client.post("/finance/file/upload", data={"csrf": "tok", "file": (io.BytesIO(data), "Заказы.xlsx")},
                       content_type="multipart/form-data")


def test_the_pages_upload_count_save_and_write_nothing_else(tmp_path):
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    assert 'href="/finance/file"' in client.get("/finance").get_data(as_text=True)
    data = book([line("2026-11-10", "M-A", 4, 32000, 40000, "Точка-1", "Выполнено", "Р"),
                 line("2026-11-20", "M-B", 2, 17000, 20000, "Точка-1", "Выполнено", "Р"),
                 line("2026-11-21", "M-C", 2, 1, None, "Точка-1", "Странный этап")])
    before = {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("order_card", "order_event", "sheet_order", "sale")}
    html = upload(client, data).get_data(as_text=True)
    assert "M-A" in html and "+7 900" not in html and "неизвестный этап" in html and 'name="pick" value="3" checked' in html
    rows = re.search(r'name="rows" value="([^"]*)"', html).group(1).replace("&#34;", '"').replace("&quot;", '"')
    page = post(client, "/finance/file/calc", "tok", rows=rows, pick=["1", "3"], **{"from": "2026-11-01", "to": "2026-11-30",
                "extra_article": ["Упаковка", ""], "extra_amount": ["100", ""]}).get_data(as_text=True)
    revenue = re.search(r'data-total="revenue">([^<]*)<', page).group(1)
    assert re.sub(r"\D", "", revenue) == "40000"                                   # only the ticked row in the period
    assert 'name="pick" value="2">' in page and 'name="pick" value="1" checked' in page   # the choice stays as it was
    r = post(client, "/finance/file/save", "tok", rows=rows, pick=["1"], title="Ноябрь", **{"from": "", "to": ""})
    assert r.status_code == 302
    saved = ff.list_saved(conn)
    assert [s["title"] for s in saved] == ["Ноябрь"] and saved[0]["author"] == "owner"
    opened = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Ноябрь" in opened and "M-A" in opened
    assert post(client, "/finance/file/%d/delete" % saved[0]["id"], "tok").status_code == 302
    assert ff.list_saved(conn) == [] and client.get(r.headers["Location"]).status_code == 404
    after = {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in before}
    assert after == before                                                         # nothing written to the orders, the sales, the table
    assert upload(client, b"broken").status_code == 302


def test_only_the_owner_and_the_partner_count(tmp_path):
    app, conn = app_of(tmp_path)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/finance/file").status_code == 200
    assert upload(partner, book([line("2026-11-10", "M-A", 4, 1, 2, "Т", "Выполнено", "Р")])).status_code == 200
    conn.execute("INSERT INTO point (name) VALUES ('Т1')")
    conn.commit()
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    for login_name, role, point_id in (("chats1", "chats", None), ("viewer1", "viewer", None), ("point1", "point", pid)):
        other = as_user(app, conn, login_name, role, point_id)
        assert other.get("/finance/file").status_code == 403
        assert upload(other, book([])).status_code == 403
        assert post(other, "/finance/file/calc", "tok", rows="[]").status_code == 403
        assert post(other, "/finance/file/save", "tok", rows="[]", title="x").status_code == 403
        assert post(other, "/finance/file/1/delete", "tok").status_code == 403


def test_a_big_export_is_taken_over_the_panels_limit_of_a_form(tmp_path):
    """Thousands of rows ride back with the page: the form is bigger than the panel's 2 MB / 500 KB (routes_finance_file.BODY_MAX)."""
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    rows = [ff.clean_row(dict(i=n, line=n + 1, day="2026-11-10", mim="M-%d" % n, code="A-%d" % n, name="Шина 205/55 R16 " + "x" * 120,
                              qty=4, sum_mim=1000, sum_sale=1200, point="Точка-1", stage="Выполнено", real="Р", account="Аккаунт 1"))
            for n in range(1, 6001)]
    body = ff.rows_json(rows)
    assert len(body.encode("utf-8")) > 2 * 1024 * 1024
    page = post(client, "/finance/file/calc", "tok", rows=body, pick=[str(n) for n in range(1, 6001)])
    assert page.status_code == 200
    assert re.sub(r"\D", "", re.search(r'data-total="revenue">([^<]*)<', page.get_data(as_text=True)).group(1)) == "7200000"


def test_before_23_10_a_return_is_settled_and_an_order_is_paid_once_and_a_point_is_one_line(tmp_path):
    """The review of #121: before 23.10 «Вернули поставщику» is settled (order_report.build skips it) — 0; an order sold and given back in
    part pays once; «ПВЗ» written in another case is the point of the panel (its own rate, one line)."""
    conn = db(tmp_path)
    ids = points(conn, "Точка-1")
    conn.execute("INSERT INTO point_rate (point_id, name, valid_from, value, created, author) VALUES (?,?,?,?,?,?)",
                 (ids["Точка-1"], "point_fee", "2026-10-01", 90.0, NOW, "owner"))
    rows = rows_of(conn, [line("2026-10-20", "M-R", 4, 100, 200, "Точка-1", "Вернули поставщику"),                    # was 75 → 0
                          line("2026-10-20", "M-S", 2, 100, 200, "Точка-1", "Выполнено", "Р"),
                          line("2026-10-20", "M-S", 2, 100, 200, "Точка-1", "На возврат"),                            # was 90+90 → 90
                          line("2026-11-10", "M-T", 4, 100, 200, "точка-1", "Выполнено", "Р")])                       # 4 × 90, same line
    paid = ff.calculate(conn, rows, "", "", [], False)["payouts"]
    assert [(p["name"], p["issue"]) for p in paid["points"]] == [("Точка-1", 90.0 + 360.0)]
    assert ff.clean_row({"i": "inf", "qty": 1e400, "sum_sale": "1e400"})["qty"] is None


def test_the_yield_by_the_terms_of_the_rows_sold(tmp_path):
    """«Доходность по «Условиям расчёта»» (#121, the owner 2026-11-30): the purchase MIM × (supplier % + ЁЖ %) of the term in force on the
    row's «Дата счета»; the position by «tires_id», else by «Артикул»; a row without a term is counted apart."""
    from tires_sync import calc_terms
    conn = db(tmp_path)
    points(conn, "Точка-1")
    conn.execute("INSERT INTO order_card (id, stage_id, created_at, created_by, entered_at, updated_at) VALUES (7, 1, ?, 'o', ?, ?)", (NOW,) * 3)
    conn.execute("INSERT INTO order_item (id, order_id, goods_id, code, name, brand_key, season, diameter, qty, supplier_price, sale_unit) "
                 "VALUES (70, 7, 'g', 'A-M-A', 'Шина', 'S1:Альфа', 'winter', 16, 4, 8000, 10000)")
    conn.execute("INSERT INTO order_item (id, order_id, goods_id, code, name, brand_key, season, diameter, qty, supplier_price, sale_unit) "
                 "VALUES (71, 7, 'h', 'A-M-B', 'Шина', 'S1:Бета', 'summer', 18, 2, 8000, 10000)")
    calc_terms.add_term(conn, {"brand_key": "S1:Альфа", "season": "", "radius": "", "supplier_pct": "5", "our_pct": "2",
                               "valid_from": "2026-11-01"}, NOW, "o")
    calc_terms.add_term(conn, {"brand_key": "S1:Альфа", "season": "", "radius": "", "supplier_pct": "9", "our_pct": "1",
                               "valid_from": "2026-11-20"}, NOW, "o")
    rows = rows_of(conn, [
        line("2026-11-10", "M-A", 4, 32000, 40000, "Точка-1", "Выполнено", "Р", mark="tires:7:70"),   # 32 000 × 7 % = 2 240
        line("2026-11-21", "M-A", 2, 10000, 12000, "Точка-1", "Выполнено", "Р"),                      # by «Артикул»: 10 000 × 10 % = 1 000
        line("2026-11-12", "M-B", 2, 16000, 20000, "Точка-1", "Выполнено", "Р"),                      # Бета: no term
        line("2026-11-13", "M-A", 4, 24000, 30000, "Точка-1", "Отмена", "О")])                        # not sold: not counted
    got = ff.calculate(conn, rows, "", "", [], False)["terms"]
    assert got == {"margin": 3240.0, "pct": round(100 * 3240 / 42000, 1), "counted": 2, "missing": 1}
    assert ff.terms_yield(conn, rows[2:]) is None
