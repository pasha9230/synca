"""«Финансы → Отчёт за период» (the owner 2026-12-01): the figures of the panel's own counts, the weeks summing to the month, «Требует
решения», closing (only with nothing open; a closed report never changes; a month of closed weeks), «Выплачено» into the journal, the
drafts of the hourly tick and the cards to Telegram (a fake transport: nothing is sent), the act, the cards and the rights. The names, the points and the sums are made up."""
from __future__ import annotations

import io
from datetime import datetime

import openpyxl
import pytest
from panel_helpers import login, post

from cryptography.fernet import Fernet

from tires_sync import connections, finance, finance_ledger, finance_split as fs, order_notify, period_report as pr
from tires_sync.secretbox import SecretBox
from test_finance import app_of, as_user
from test_finance_split import DATA_HEAD, NOW, checked_file, db, do_import, setup


def rows_file(rows, expenses=(("Домен", 1000, "Общий", 0, 0, 0),)):
    """A checked file of these rows: (day, account, brand, size, model, qty, sale, profit, point, code, result, sold, pay)."""
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Данные"
    ws.append(DATA_HEAD)
    for day, acc, brand, size, model, qty, sale, profit, point, code, result, sold, pay in rows:
        ws.append([day, "", acc, brand, size, "R16", model, qty, sale - profit, sale, profit, point, code, result, sold, pay])
    ex = book.create_sheet("Расходы")
    ex.append(["Статья", "Сумма, ₽", "Чей расход", "Платил Партнёр А", "Платил Партнёр Б", "Платил Партнёр В", "Проверка", "Комментарий"])
    for e in expenses:
        ex.append(list(e) + ["ок", ""])
    ex.append(["ИТОГО расходы", sum(e[1] for e in expenses)])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def points(conn, *names):
    for name in names:
        conn.execute("INSERT INTO point (name) VALUES (?)", (name,))
    conn.commit()


# --- the figures -------------------------------------------------------------------------------------------------------------------------

def test_the_report_gives_the_figures_of_the_split_and_the_dashboard(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    points(conn, "Точка-1", "Точка-2")
    do_import(conn)
    rep = pr.build(conn, "custom", "2026-10-23", "2026-11-20")
    now = rep["now"]
    assert (now["pieces"], now["revenue"], now["profit"], now["expenses"], now["net"]) == (10, 140000, 30000, 5900, 24100)
    assert (now["refuse_pieces"], now["cancel_pieces"]) == (2, 4)
    split = fs.compute(conn, "2026-10-23", "2026-11-20")
    assert rep["split"]["people"] == split["people"] and rep["points_expense"] == 900
    assert sum(l["revenue"] for l in rep["lines"]) == now["revenue"] and round(sum(l["net"] for l in rep["lines"]), 2) == now["net"]
    assert {p["name"]: p["pay"] for p in rep["points"]} == {"Точка-1": 6, "Точка-2": 6}
    keys = [c["key"] for c in rep["cards"]]
    assert "net" in keys and all("avg" in c for c in rep["cards"])


def test_no_sales_in_the_report_no_shares_and_no_signal(tmp_path, monkeypatch):
    """2026-12-02: refusals with nothing sold — the pieces as they are, the shares «—» (нет продаж за период), no signal."""
    from test_finance_dash import card
    monkeypatch.setattr(fs, "_order_labels", lambda conn, ids: {o: "" for o in ids})
    app, conn = app_of(tmp_path)
    setup(conn)
    conn.execute("INSERT INTO point (id, name) VALUES (1, 'Точка-1')")
    for i in range(3):
        card(conn, 70 + i, "oth", "2026-11-18", [(4, 5000, "Альфатайр 205/55 R16")], point_id=1)
    rep = pr.build(conn, "week", "2026-11-16", "2026-11-22")
    now = rep["now"]
    assert now["pieces"] == 0 and now["refuse_pieces"] == 12 and now["refuse_pct"] is None and now["cancel_pct"] is None
    assert [p["refuse_pct"] for p in rep["points"] if p["name"] == "Точка-1"] == [None]
    assert not [s for s in rep.get("signals", []) if s["key"].startswith("refuse:")]
    client = app.test_client()
    login(client)
    html = client.get("/finance/report?kind=week&from=2026-11-18").get_data(as_text=True)
    assert 'title="нет продаж за период"' in html and "Точка «Точка-1»: невыкуп" not in html
    cards = client.get("/finance/report/cards?kind=week&from=2026-11-18").get_data(as_text=True)
    assert "нет продаж за период" in cards


def test_the_weeks_of_a_month_sum_to_the_month(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    for day, amount in (("2026-11-02", 100), ("2026-11-15", 250), ("2026-11-30", 400)):
        finance.add_expense(conn, day, "Домен", str(amount), "", NOW, "owner")
    conn.commit()
    rep = pr.build(conn, "month", "2026-11-01", "2026-11-30")
    assert [(l["start"], l["end"]) for l in rep["lines"]][0] == ("2026-11-01", "2026-11-01")          # a Sunday: the week cut at the 1st
    assert rep["lines"][-1] == dict(rep["lines"][-1], start="2026-11-30", end="2026-11-30")
    assert sum(l["expenses"] for l in rep["lines"]) == rep["now"]["expenses"] == 750
    weeks = [pr.build(conn, "custom", l["start"], l["end"])["now"]["net"] for l in rep["lines"]]
    assert round(sum(weeks), 2) == rep["now"]["net"] == -750
    week = pr.build(conn, "week", *pr.span("week", "2026-11-11"))
    assert (week["start"], week["end"], len(week["lines"])) == ("2026-11-09", "2026-11-15", 7)


def test_a_month_cutting_an_import_says_why_the_split_is_not_counted(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    do_import(conn)
    rep = pr.build(conn, "month", "2026-10-01", "2026-10-31")
    assert "частично" in rep["split_error"] and rep["split"] is None
    assert rep["now"]["pieces"] == 4                                                # the rows of the file of those days


# --- «Требует решения» --------------------------------------------------------------------------------------------------------------------

FILE_ROWS = [
    ("2026-11-02", "Первый", "Бренд-К", "275/65/17", "Модель-1", 4, 40000, 4000, "Точка-1", "Р", "Продано", 4, 4),
    ("2026-11-07", "Первый", "Бренд-К", "275/65/17", "Модель-1", 4, 39000, 3900, "Точка-1", "Р", "Продано", 4, 4),      # no «duplicate»
    ("2026-11-03", "Первый", "Бренд-К", "215/70/16", "Модель-2", 2, 16000, 1600, "Точка-Х", "Р", "Продано", 2, 0),      # not a panel point
    ("2026-11-04", "Акк-2", "Бренд-И", "265/60/18", "Модель-3", 4, 60000, 0, "Точка-2", "О", "Отмена", 0, 4),
    ("2026-11-04", "Первый", "Бренд-И", "265/60/18", "Модель-3", 4, 62000, 6000, "Точка-2", "Б", "Продано", 4, 0),      # sold again
    ("2026-11-05", "Акк-2", "Диски-М (диски)", "R16", "Модель-Д", 4, 9000, 800, "Точка-2", "Д", "Продано", 4, 4),
    ("2026-11-06", "Акк-2", "Бренд-И", "185/65/15", "Модель-4", 2, 9000, 0, "Точка-2", "M", "Объединён", 0, 0),
    ("2026-11-06", "Акк-2", "Бренд-И", "225/45/19", "Модель-5", 0, 0, 0, "Точка-2", "О", "Отмена", 0, 0),
]


def test_the_list_finds_what_the_owner_found_by_hand(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    points(conn, "Точка-1", "Точка-2")
    do_import(conn, rows_file(FILE_ROWS))
    found = pr.issues(conn, "2026-11-02", "2026-11-07")
    kinds = {}
    for i in found:
        kinds.setdefault(i["kind"], []).append(i)
    assert set(kinds) == {"outpoint", "resale", "wheels", "merged", "zero"}             # the owner 2026-12-01: no duplicates
    assert "Точка-Х" in kinds["outpoint"][0]["title"]
    assert "одна выплата на цепочку" in kinds["resale"][0]["text"] and kinds["resale"][0]["level"] == "info"   # 4 + 0: paid once
    assert all(i["link"].startswith("/finance/split/import/") for i in found)
    assert all(i["done"] is None for i in found)


def test_the_expenses_not_entered(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    finance.add_expense(conn, "2026-10-28", "Подписка", "300", "", NOW, "owner")
    finance.add_expense(conn, "2026-09-28", "Подписка", "300", "", NOW, "owner")       # it repeats (two months): asked for
    conn.commit()
    noexp = [i for i in pr.issues(conn, "2026-11-02", "2026-11-08") if i["kind"] == "noexp"]
    assert any("Акк-1" in i["text"] for i in noexp) and any("Подписка" in i["text"] for i in noexp)
    assert all(i["link"] == "/finance" for i in noexp)


# --- closing ------------------------------------------------------------------------------------------------------------------------------

def test_closing_needs_every_item_solved_and_the_closed_report_never_changes(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    points(conn, "Точка-1")                                          # «Точка-2» of the file is not a point of the panel: one item to solve
    do_import(conn)
    now = "2026-12-01T09:00:00"
    found = pr.issues(conn, "2026-10-23", "2026-11-20")
    assert [i["kind"] for i in found] == ["outpoint"]
    with pytest.raises(pr.ReportError, match="Требует решения"):
        pr.close(conn, "custom", "2026-10-23", "2026-11-20", now, "owner")
    for i in found:
        pr.set_done(conn, i["key"], i["title"], True, now, "owner")
    conn.commit()
    with pytest.raises(pr.ReportError, match="не закончился"):
        pr.close(conn, "custom", "2026-10-23", "2026-12-05", now, "owner")
    rid = pr.close(conn, "custom", "2026-10-23", "2026-11-20", now, "owner")
    conn.commit()
    kept = pr.get(conn, rid)
    assert kept["status"] == "closed" and kept["period_id"] and kept["data"]["now"]["net"] == 24100
    with pytest.raises(finance.FinanceError, match="закрыт"):
        finance.add_expense(conn, "2026-11-10", "Домен", "1", "", now, "owner")
    fs.add_adjust(conn, "2026-11-25", "Акк-1", "-500", "забыли расход", str(kept["period_id"]), now, "owner")
    conn.commit()
    assert pr.get(conn, rid)["data"] == kept["data"]                               # the snapshot: never counted again
    assert pr.corrections(conn, [kept["period_id"]])[0]["amount"] == -500
    assert pr.build(conn, "custom", "2026-11-21", "2026-11-30")["split"]["total"]["adjust"] == -500   # seen in the next period
    with pytest.raises(pr.ReportError, match="уже закрыт"):
        pr.close(conn, "custom", "2026-10-23", "2026-11-20", now, "owner")


def solve_and_close(conn, kind, day, now):
    start, end = pr.check_span(kind, day, day)
    for i in pr.issues(conn, start, end):
        pr.set_done(conn, i["key"], i["title"], True, now, "owner")
    return pr.close(conn, kind, day, day, now, "owner")


def test_weeks_on_the_edge_of_a_month_close_in_two_and_the_month_is_their_sum(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    for day, amount in (("2026-10-30", 50), ("2026-11-10", 100), ("2026-11-30", 200), ("2026-12-02", 400)):
        finance.add_expense(conn, day, "Домен", str(amount), "", NOW, "owner")
    conn.commit()
    now = "2026-12-08T09:00:00"
    solve_and_close(conn, "week", "2026-11-09", now)
    rid = solve_and_close(conn, "week", "2026-12-01", now)                         # 30.11–06.12: two periods, cut at the 1st
    spans = [(p["start"], p["end"]) for p in fs.periods(conn)]
    assert ("2026-11-30", "2026-11-30") in spans and ("2026-12-01", "2026-12-06") in spans
    week = pr.get(conn, rid)["data"]
    assert week["split"]["total"]["net"] == -600 and len(week["covered"]) == 2
    rid = solve_and_close(conn, "month", "2026-11-01", now)                        # the open days of November closed now
    month = pr.get(conn, rid)["data"]
    assert all(s <= e and s >= "2026-11-01" and e <= "2026-11-30" for s, e in [(fs.get_period(conn, i)["start"], fs.get_period(conn, i)["end"])
                                                                               for i in month["covered"]])
    assert month["split"]["total"]["net"] == month["now"]["net"] == -300 and month["split"]["expenses_total"] == 300
    with pytest.raises(finance.FinanceError, match="закрыт"):
        finance.add_expense(conn, "2026-11-20", "Домен", "1", "", now, "owner")
    rid = solve_and_close(conn, "month", "2026-10-01", now)                        # October: its days, never the 1st of November
    assert pr.get(conn, rid)["data"]["split"]["total"]["net"] == -50


def test_paid_lines_go_to_the_journal_and_can_be_cancelled(tmp_path):
    conn = db(tmp_path)
    a, b, v = setup(conn)
    do_import(conn)
    now = "2026-12-01T09:00:00"
    for i in pr.issues(conn, "2026-10-23", "2026-11-20"):
        pr.set_done(conn, i["key"], i["title"], True, now, "owner")
    rid = pr.close(conn, "custom", "2026-10-23", "2026-11-20", now, "owner")
    conn.commit()
    pid = pr.get(conn, rid)["period_id"]
    lines = {l["member"]: l for l in pr.settlements(conn, [pid])}
    giver = next(l for l in lines.values() if not l["gets"])
    with pytest.raises(pr.ReportError, match="больше остатка"):
        pr.settle(conn, pid, giver["member"], str(giver["amount"] + 10), "2026-12-01", finance_ledger.OWN + str(a), now, "owner")
    sid = pr.settle(conn, pid, giver["member"], "1000", "2026-12-01", finance_ledger.OWN + str(a), now, "owner")
    conn.commit()
    op = conn.execute("SELECT article, amount, wallet_from, wallet_to FROM finance_op WHERE deleted_at = ''").fetchone()
    assert op == (pr.PAY_ARTICLE, 1000, finance_ledger.OWN + str(giver["member"]), finance_ledger.OWN + str(a))
    after = {l["member"]: l for l in pr.settlements(conn, [pid])}
    assert after[giver["member"]]["left"] == round(giver["amount"] - 1000, 2)
    if a in after and after[a]["gets"]:
        assert after[a]["paid"] == 1000                                             # the same transfer pays the line of its receiver
    pr.unsettle(conn, sid, now, "owner")
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM finance_op WHERE deleted_at = ''").fetchone()[0] == 0
    assert {l["member"]: l["left"] for l in pr.settlements(conn, [pid])}[giver["member"]] == giver["amount"]
    sid = pr.settle(conn, pid, giver["member"], "500", "2026-12-01", finance_ledger.POINTS, now, "owner")
    op_id = conn.execute("SELECT op_id FROM period_settle WHERE id = ?", (sid,)).fetchone()[0]
    finance_ledger.delete_op(conn, op_id, now, "owner")                              # deleted in the journal: pays nothing any more
    assert {l["member"]: l["left"] for l in pr.settlements(conn, [pid])}[giver["member"]] == giver["amount"]
    pr.unsettle(conn, sid, now, "owner")                                             # and its mark still goes


# --- the drafts ---------------------------------------------------------------------------------------------------------------------------

class FakeTelegram:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def __call__(self, method, url, headers, body):
        self.calls.append((url, body))
        return (200, {}, b'{"ok": true}') if self.ok else (403, {}, b'{"ok": false}')


def telegram(conn):
    box = SecretBox(Fernet.generate_key())
    connections.set_secret(conn, box, "telegram", 0, "bot_token", "123456:ABCdef-FAKE-token", NOW, "owner")
    conn.commit()
    return box


def test_the_report_comes_on_sunday_evening_and_the_month_on_its_last_day(tmp_path):
    conn = db(tmp_path)
    assert pr.latest("week", datetime(2026, 11, 29, 20, 14), "20:15") == ("2026-11-16", "2026-11-22")
    assert pr.latest("week", datetime(2026, 11, 29, 20, 15), "20:15") == ("2026-11-23", "2026-11-29")
    assert pr.latest("week", datetime(2026, 12, 1, 9, 0), "20:15") == ("2026-11-23", "2026-11-29")
    assert pr.latest("month", datetime(2026, 11, 30, 20, 10), "20:15") == ("2026-10-01", "2026-10-31")
    assert pr.latest("month", datetime(2026, 11, 30, 21, 7), "20:15") == ("2026-11-01", "2026-11-30")
    assert pr.tick(conn, datetime(2026, 11, 29, 21, 7)) is not None
    assert {(h["kind"], h["start"]) for h in pr.history(conn)} == {("week", "2026-11-23"), ("month", "2026-10-01")}
    assert pr.tick(conn, datetime(2026, 11, 30, 9, 7)) is None
    got = pr.tick(conn, datetime(2026, 11, 30, 21, 7))
    assert "черновиков 1" in got and "получатели карточек не заданы" in got
    pr.save_settings(conn, {"draft_time": "18:00"}, NOW, "owner")
    assert pr.settings(conn) == {"draft_time": "18:00", "recipients": []}
    assert "черновиков 1" in pr.tick(conn, datetime(2026, 12, 6, 18, 7))
    with pytest.raises(pr.ReportError):
        pr.save_settings(conn, {"draft_time": "25:00"}, NOW, "owner")


def test_the_cards_go_to_the_telegram_chats_of_the_settings(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    box = telegram(conn)
    from tires_sync import users
    users.add_user(conn, "partner1", "длинный-пароль-1", NOW, role="partner")
    order_notify.set_user_chat(conn, "partner1", "111222333", NOW, "owner")
    with pytest.raises(pr.ReportError, match="нет такого пользователя"):
        pr.save_settings(conn, {"draft_time": "20:15", "recipients": "stranger"}, NOW, "owner")
    pr.save_settings(conn, {"draft_time": "20:15", "recipients": "partner1\n-100200300\n"}, NOW, "owner")
    conn.commit()
    assert pr.chats(conn) == ([("partner1", "111222333"), ("-100200300", "-100200300")], [])
    http = FakeTelegram()
    got = pr.tick(conn, datetime(2026, 11, 29, 21, 7), box=box, http=http)
    assert "отправлено 2" in got
    photos = [u for u, _ in http.calls if u.endswith("/sendPhoto")]
    assert len(photos) == 2 * 2 * 6                                                  # 2 drafts × 2 chats × 6 cards
    assert all(b"\xff\xd8" in body and b"chat_id" in body for _, body in http.calls)
    rid = pr.find(conn, "week", "2026-11-23", "2026-11-29")["id"]
    assert [(x["recipient"], x["sent"], x["error"]) for x in pr.sends(conn, rid)] == [("-100200300", 6, ""), ("partner1", 6, "")]
    bad = pr.send_cards(conn, box, rid, NOW, "owner", http=FakeTelegram(ok=False))
    assert bad["failed"] == 2 and pr.sends(conn, rid)[0]["error"]
    assert pr.send_cards(conn, None, rid, NOW, "owner")["text"].startswith("Telegram-бот не настроен")
    pr.save_settings(conn, {"draft_time": "20:15", "recipients": ""}, NOW, "owner")
    quiet = FakeTelegram()
    assert pr.send_cards(conn, box, rid, NOW, "owner", http=quiet)["sent"] == 0 and not quiet.calls


# --- the act, the cards, the pages, the rights --------------------------------------------------------------------------------------------

def test_the_act_has_the_sheets_of_the_owners_file_with_formulas(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    do_import(conn)
    book = openpyxl.load_workbook(io.BytesIO(pr.act_xlsx(pr.build(conn, "custom", "2026-10-23", "2026-11-20"))))
    assert book.sheetnames == ["Сводка", "Раздел прибыли", "Расходы", "Данные", "Точки", "Аналитика"]
    formulas = [c for row in book["Сводка"].iter_rows(values_only=True) for c in row if isinstance(c, str) and c.startswith("=")]
    assert any("SUMIF(Данные!" in f for f in formulas) and "=B6-B7" in formulas


def test_the_pages_cards_and_act(tmp_path):
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    setup(conn)
    page = client.get("/finance/report?kind=week&from=2026-11-18")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "16.11" in html and "22.11" in html and "data-report-issues" in html
    assert 'href="/finance/report"' in client.get("/finance/split").get_data(as_text=True)
    cards = client.get("/finance/report/cards?kind=week&from=2026-11-18&download=1")
    assert cards.status_code == 200 and "attachment" in cards.headers["Content-Disposition"]
    assert cards.get_data(as_text=True).count('class="sheet"') == 6
    act = client.get("/finance/report/act.xlsx?kind=month&from=2026-11-01")
    assert act.status_code == 200 and openpyxl.load_workbook(io.BytesIO(act.data)).sheetnames[0] == "Сводка"
    assert "data-report-no-recipients" in html
    r = post(client, "/finance/report/settings", "tok", draft_time="19:30", recipients="", kind="week", **{"from": "2026-11-16", "to": "2026-11-22"})
    assert r.status_code == 302 and pr.settings(conn)["draft_time"] == "19:30"
    r = post(client, "/finance/report/send", "tok", kind="week", **{"from": "2026-11-16", "to": "2026-11-22"})
    assert r.status_code == 302 and pr.find(conn, "week", "2026-11-16", "2026-11-22")["status"] == "draft"
    r = post(client, "/finance/report/close", "tok", kind="week", **{"from": "2026-11-16", "to": "2026-11-22"})
    assert r.status_code == 302 and pr.find(conn, "week", "2026-11-16", "2026-11-22")["status"] == "draft"   # «Требует решения» not empty
    found = pr.issues(conn, "2026-11-16", "2026-11-22")
    assert found
    for i in found:
        assert post(client, "/finance/report/issue", "tok", key=i["key"], title=i["title"], done="1", kind="week",
                    **{"from": "2026-11-16", "to": "2026-11-22"}).status_code == 302
    assert all(i["done"] and i["done"]["by"] == "owner" for i in pr.issues(conn, "2026-11-16", "2026-11-22"))
    r = post(client, "/finance/report/close", "tok", kind="week", **{"from": "2026-11-16", "to": "2026-11-22"})
    assert r.status_code == 302
    kept = pr.find(conn, "week", "2026-11-16", "2026-11-22")
    assert kept and kept["status"] == "closed"
    closed = client.get("/finance/report/%d" % kept["id"]).get_data(as_text=True)
    assert 'data-report-status="closed"' in closed and "data-report-settle" in closed
    assert client.get("/finance/report/%d/act.xlsx" % kept["id"]).status_code == 200
    assert client.get("/finance/report/%d/cards" % kept["id"]).status_code == 200
    # the acts are «выгрузка финансов» (the review 2026-12-26): a role without it gets no file and sees no link, the pages stay
    from tires_sync import roles
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/finance/report/%d/act.xlsx" % kept["id"]).status_code == 200
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - {"export_finance"}, NOW, "owner")
    conn.commit()
    assert partner.get("/finance/report/%d/act.xlsx" % kept["id"]).status_code == 403
    assert partner.get("/finance/report/act.xlsx?kind=month&from=2026-11-01").status_code == 403
    for url in ("/finance/report/%d" % kept["id"], "/finance/report?kind=month&from=2026-11-01"):     # a closed one and an open one
        seen = partner.get(url, follow_redirects=True)
        assert seen.status_code == 200 and "act.xlsx" not in seen.get_data(as_text=True), url
    assert "act.xlsx" in client.get("/finance/report/%d" % kept["id"]).get_data(as_text=True)


def test_only_the_owner_and_the_partner_see_and_change_it(tmp_path):
    app, conn = app_of(tmp_path)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/finance/report").status_code == 200
    conn.execute("INSERT INTO point (name) VALUES ('Т1')")
    conn.commit()
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    for login_name, role, point_id in (("chats1", "chats", None), ("viewer1", "viewer", None), ("point1", "point", pid)):
        other = as_user(app, conn, login_name, role, point_id)
        for url in ("/finance/report", "/finance/report/1", "/finance/report/act.xlsx", "/finance/report/1/act.xlsx", "/finance/report/cards",
                    "/finance/report/1/cards"):
            assert other.get(url).status_code == 403, (role, url)
        for url in ("/finance/report/issue", "/finance/report/close", "/finance/report/settle", "/finance/report/settle/1/undo",
                    "/finance/report/settings", "/finance/report/send"):
            assert post(other, url, "tok", key="x").status_code == 403, (role, url)
