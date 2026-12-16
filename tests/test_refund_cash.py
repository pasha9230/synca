"""«Вернули клиенту» для предоплаты НАЛИЧНЫМИ, оставленной на точке, и возвраты у объединённых заказов (владелец 2026-12-16,
money_refund, refund_remind, money_cash.debtors). Выдуманные имена и суммы."""
from __future__ import annotations

import json

import pytest

from tires_sync import finance, finance_dds as fd, finance_ledger as fl, money_cash as mc, money_refund as mr, order_prepay, \
    refund_remind as rr, trash
from test_finance_dds import order, stage
from test_money_cash import DEC, NOW, TODAY, cheap_hashes, debt, hand, receipt, wallets, world  # noqa: F401  (fixtures)
from test_money_refund import hand_of, kassa_after, money_total
from test_refund_auto import card_prepay, prepay_of, sell, tasks_of

LATER = "2026-12-14T13:00:00"


def cash_prepay(conn, oid, amount, point_id):
    """«Предоплата» наличными, клиент оставил на точке: галочка, сумма, способ «cash», точка заказа."""
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = ?, point_id = ? WHERE id = ?", (amount, point_id, oid))
    conn.execute("INSERT INTO order_prepay (order_id, way, full, updated_at, updated_by) VALUES (?, 'cash', 1, ?, 't')", (oid, NOW))
    conn.commit()


def cash_refund(conn, oid, key, amount, day="2026-12-08"):
    rid = mr.add_refund(conn, oid, key, day, str(amount), False, "", NOW, "t", TODAY, way="cash")
    conn.commit()
    return rid


def state(conn, petr):
    return (debt(conn, "yunona"), debt(conn, "petr"), kassa_after(conn), money_total(conn), hand_of(conn, petr),
            sorted(fd.wanted(conn)["rows"].items()))


# ---- до = после -----------------------------------------------------------------------------------------------------------------------

def test_without_cash_prepay_and_refunds_nothing_changes(world):
    """Заказы без наличной предоплаты и без возвратов: долги, касса, ДДС, «на руках» — те же; нет ни строк, ни задач. Наличная предоплата
    у заказа в работе — тоже ничего (это его предоплата)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    order(conn, 2, sale=10000)
    order(conn, 3, code="placed")
    receipt(conn, "petr", 3000, order_id=2)
    receipt(conn, "yunona", 2000, order_id=2)
    was = state(conn, petr)
    cash_prepay(conn, 3, 4000, ids["Юнона"])
    assert state(conn, petr) == was and mr.open_sums(conn) == [] and mr.cash_debts(conn) == []
    assert rr.sync(conn, NOW)["made"] == 0 and tasks_of(conn) == []
    assert finance.order_total(conn, 2) == 5000


# ---- 1. наличная предоплата на точке ------------------------------------------------------------------------------------------------------

def test_cash_prepay_of_a_cancelled_order_is_the_points_debt_until_given_back(world):
    """Клиент оставил 4 000 наличными на Юноне, заказ отменили: долг Юноны +4 000 (наличные клиента у неё), задача «Вернуть клиенту»
    с «наличными», строка колокольчика. Точка вернула 4 000 — долг как был, галочка «Предоплата» снята, касса/ДДС/«на руках» те же
    (наличные в ДДС не приходили), задача закрылась сама. «Отменить» — всё назад."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "yunona", 1000)                                          # другой долг Юноны (перевод без заказа), не мешает
    base = (debt(conn, "yunona"), kassa_after(conn), money_total(conn), hand_of(conn, petr))
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    items = [x for x in mr.open_sums(conn) if x["order_id"] == 1]
    assert [(x["receiver"], x["way"], x["available"], x["why"], x["kind"]) for x in items] == [("yunona", "cash", 4000, "заказ отменён", "point")]
    assert debt(conn, "yunona") == base[0] + 4000
    d = next(d for d in mc.debtors(conn) if d["key"] == "yunona")
    assert any(o["src"] == "cash_prepay" and o["order_id"] == 1 and o["amount"] == 4000 for o in d["ops"])
    rr.sync(conn, NOW)
    task = [t for t in tasks_of(conn) if t["order_id"] == 1]
    assert len(task) == 1 and "наличными" in task[0]["note"] and "4 000" in task[0]["title"].replace("\xa0", " ")
    bell = [json.loads(x)["text"] for (x,) in conn.execute("SELECT detail FROM audit WHERE action = 'staff_note'")]
    assert any("заказ №1" in t for t in bell)
    shown = mr.preview(conn, 1, "yunona", "4000", False, way="cash")            # по умолчанию — вернула точка
    assert (shown["from_kassa"], shown["was"], shown["will"]) == (False, base[0] + 4000, base[0])
    rid = cash_refund(conn, 1, "yunona", 4000)
    rr.after(conn, [1], LATER)
    assert (debt(conn, "yunona"), kassa_after(conn), money_total(conn), hand_of(conn, petr)) == base
    assert [r for r in fl.entries(conn, *DEC) if r["src"] == "refund"] == []
    on, amount, way = prepay_of(conn, 1)
    assert (on, amount, way["way"]) == (0, 0, "")
    assert [t for t in tasks_of(conn) if t["order_id"] == 1][0]["done_by"] == "система"
    assert mr.open_sums(conn, order_id=1) == []
    mr.cancel_refund(conn, rid, NOW, "t")
    conn.commit()
    on, amount, way = prepay_of(conn, 1)
    assert (on, amount, way["way"]) == (1, 4000, "cash") and debt(conn, "yunona") == base[0] + 4000


def test_partial_cash_refund_then_back_in_work_and_sold(world):
    """Вернули 1 500 из 4 000; заказ вернулся в работу и продан за 10 000 — в ДДС предоплата наличными 2 500 (не 4 000), наличные за
    выдачу 7 500; долг Юноны 0 (наличные пришли с продажей в кассу)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="oth")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    cash_refund(conn, 1, "yunona", 1500)
    assert prepay_of(conn, 1)[:2] == (1, 2500) and debt(conn, "yunona") == 2500
    sell(conn, 1, 10000)
    rows = fd.wanted(conn)["rows"]
    assert rows["o:1:prepay"]["amount"] == 2500 and rows["o:1:cash"]["amount"] == 7500
    assert debt(conn, "yunona") == 0 and mr.open_sums(conn) == []


def test_closed_period_refuses_a_cash_refund(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-07', '{}', ?, 'owner')", (NOW,))
    conn.commit()
    with pytest.raises(finance.FinanceError, match="закрыт"):
        mr.add_refund(conn, 1, "yunona", "2026-12-06", "100", False, "", NOW, "t", TODAY, way="cash")
    conn.rollback()
    assert prepay_of(conn, 1)[:2] == (1, 4000) and mr.refunds(conn) == []


def test_a_point_without_login_and_more_than_left(world):
    """Янино (точка без своего входа): ключ «point:<id>»; больше оставленного — отказ; перевод и наличные одного заказа — отдельно."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="return")
    cash_prepay(conn, 1, 3000, ids["Янино"])
    receipt(conn, "petr", 2000, order_id=1)
    got = {(x["receiver"], x["way"]): x["available"] for x in mr.open_sums(conn)}
    assert got == {(keys["yanino"], "cash"): 3000, ("petr", ""): 2000}
    with pytest.raises(finance.FinanceError, match="Больше, чем можно вернуть"):
        mr.add_refund(conn, 1, keys["yanino"], "2026-12-08", "3000.50", False, "", NOW, "t", TODAY, way="cash")
    with pytest.raises(finance.FinanceError, match="нечего возвращать"):
        mr.add_refund(conn, 1, keys["yanino"], "2026-12-08", "100", False, "", NOW, "t", TODAY)        # без «cash» — перевода у Янино нет
    cash_refund(conn, 1, keys["yanino"], 3000)
    assert debt(conn, keys["yanino"]) == 0 and debt(conn, "petr") == 2000
    rr.sync(conn, NOW)
    assert "3 000" not in tasks_of(conn)[0]["title"].replace("\xa0", " ") and "2 000" in tasks_of(conn)[0]["title"].replace("\xa0", " ")


def test_a_deleted_order_and_its_restore(world):
    """Заказ с наличной предоплатой удалён: «заказ удалён», точка вернула 1 000 из 4 000; заказ восстановили — предоплата 3 000 (возврат
    учтён), долг Юноны 3 000 (заказ отменён), задача на 3 000."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    trash.delete_order(conn, 1, NOW, "t")
    item = mr.open_sums(conn)[0]
    assert (item["why"], item["way"], item["available"]) == ("заказ удалён", "cash", 4000)
    assert tasks_of(conn)[0]["order_id"] is None
    cash_refund(conn, 1, "yunona", 1000)
    assert debt(conn, "yunona") == 3000
    record = conn.execute("SELECT id FROM deleted_record WHERE kind = 'order' AND record_id = 1").fetchone()[0]
    trash.restore_order(conn, record, LATER, "t")
    assert prepay_of(conn, 1)[:2] == (1, 3000)
    assert debt(conn, "yunona") == 3000 and mr.open_sums(conn)[0]["available"] == 3000
    sell(conn, 1, 10000)
    assert fd.wanted(conn)["rows"]["o:1:prepay"]["amount"] == 3000 and debt(conn, "yunona") == 0


def test_the_page_offers_the_cash_and_writes_it(tmp_path):
    """Страница «Вернули клиенту»: строка «предоплата наличными у точки», без выбора «Касса»; «Дальше» → «Подтвердить» пишет way=cash."""
    from panel_helpers import login, post
    from test_finance import app_of
    from tires_sync import users
    app, conn = app_of(tmp_path)
    conn.execute("INSERT INTO point (name) VALUES ('Юнона')")
    pid = conn.execute("SELECT id FROM point WHERE name = 'Юнона'").fetchone()[0]
    users.add_user(conn, "yunona", "длинный-пароль-1", NOW, role="point", point_id=pid, display_name="Ольга")
    conn.commit()
    order(conn, 5, code="cancel")
    cash_prepay(conn, 5, 2000, pid)
    owner = app.test_client()
    tok = login(owner)
    page = owner.get("/finance/money/refund?order=5").get_data(as_text=True)
    assert "предоплата наличными у точки" in page and 'name="way" value="cash"' in page and "<option value=\"1\">Касса (точка сдала наличные в кассу)" in page
    card = owner.get("/orders/5").get_data(as_text=True)
    assert "data-refund-due" in card
    shown = owner.post("/finance/money/refund", data={"csrf": tok, "order_id": "5", "receiver": "yunona", "amount": "2000",
                                                      "day": "2026-11-29", "from_kassa": "0", "way": "cash", "back_order": "5"}).get_data(as_text=True)
    assert "data-refund-confirm" in shown and "наличными предоплаты" in shown
    kassa = owner.post("/finance/money/refund", data={"csrf": tok, "order_id": "5", "receiver": "yunona", "amount": "2000",
                                                      "day": "2026-11-29", "from_kassa": "1", "way": "cash", "back_order": "5"}).get_data(as_text=True)
    assert "data-refund-confirm" in kassa and "из кассы" in kassa and 'name="from_kassa" value="1"' in kassa
    post(owner, "/finance/money/refund", tok, order_id="5", receiver="yunona", amount="2000", day="2026-11-29", from_kassa="0", way="cash",
         confirm="1", back_order="5")
    got = mr.refunds(conn)
    assert [(r["way"], r["amount"], r["from_kassa"]) for r in got] == [("cash", 2000, 0)]
    assert prepay_of(conn, 5)[:2] == (0, 0)


# ---- 2. объединённые заказы: возвраты по всей группе -------------------------------------------------------------------------------------

def merge(conn, src, into):
    mid = conn.execute("INSERT INTO order_merge (into_order, at, author) VALUES (?, ?, 'owner')", (into, NOW)).lastrowid
    conn.execute("INSERT INTO order_merge_source (merge_id, order_id, stage_id) VALUES (?, ?, ?)", (mid, src, stage(conn, "cancel")))
    conn.commit()


def test_merged_order_transfer_changed_after_a_refund_brings_nothing_back(world):
    """Заказ 1 (предоплата 5 000 переводом Петру) влит в заказ 2; заказ 2 отменён, вернули 5 000 — предоплата заказа 1 снята. Правка
    перевода заказа 1 (комментарий) не возвращает предоплату; заказ 2 снова в работе и продан за 5 000 — в ДДС 5 000 наличными, второго
    прихода нет; долг Петра 0."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    order(conn, 2, code="cancel")
    rid = card_prepay(conn, 1, 5000)
    merge(conn, 1, 2)
    item = mr.open_sums(conn)[0]
    assert (item["order_id"], item["available"]) == (2, 5000)
    mr.add_refund(conn, 2, "petr", "2026-12-08", "5000", False, "", NOW, "t", TODAY)
    conn.commit()
    assert prepay_of(conn, 1)[:2] == (0, 0)
    assert finance.order_total(conn, 1) == 0 and mr.allocated(conn, 1) == {"petr": 5000}
    finance.update_receipt(conn, rid, "2026-12-05", "petr", "5000", "1", "поправили комментарий", NOW, "t", {"petr"}, lambda k: k)
    conn.commit()
    assert prepay_of(conn, 1)[:2] == (0, 0)
    sell(conn, 2, 5000)
    rows = fd.wanted(conn)["rows"]
    assert "o:2:prepay" not in rows and rows["o:2:cash"]["amount"] == 5000
    assert debt(conn, "petr") == 0 and mr.open_sums(conn) == []


def test_one_order_alone_counts_its_refunds_as_before(world):
    """Один заказ без объединения: его возвраты — все его (как раньше), order_total = переводы − возвращённое."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 3000, order_id=1)
    mr.add_refund(conn, 1, "petr", "2026-12-08", "1200", False, "", NOW, "t", TODAY)
    conn.commit()
    assert finance.order_total(conn, 1) == 1800 and mr.allocated(conn, 1) == {"petr": 1200}


def test_cash_prepay_and_card_of_a_merged_group(world):
    """Заказ 1 (наличные 2 000 на Юноне) влит в заказ 2 (перевод 3 000 Петру), заказ 2 на ОТХ: вернуть можно оба, по своим строкам."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    order(conn, 2, code="oth")
    cash_prepay(conn, 1, 2000, ids["Юнона"])
    receipt(conn, "petr", 3000, order_id=2)
    merge(conn, 1, 2)
    got = {(x["order_id"], x["receiver"], x["way"]): x["available"] for x in mr.open_sums(conn)}
    assert got == {(2, "yunona", "cash"): 2000, (2, "petr", ""): 3000}
    cash_refund(conn, 2, "yunona", 2000)
    assert prepay_of(conn, 1)[:2] == (0, 0) and debt(conn, "yunona") == 0
    assert order_prepay.get(conn, 1)["way"] == ""


def test_review_the_cash_of_the_point_that_gives_it_back(world):
    """Ревью: объединены заказы с наличными на Юноне (1) и на Янино (2); вернуло Янино — снимается предоплата заказа 2, не 1."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    order(conn, 2, code="cancel")
    cash_prepay(conn, 1, 2000, ids["Юнона"])
    cash_prepay(conn, 2, 1000, ids["Янино"])
    merge(conn, 1, 2)
    cash_refund(conn, 2, keys["yanino"], 1000)
    assert prepay_of(conn, 1)[:2] == (1, 2000) and prepay_of(conn, 2)[:2] == (0, 0)
    assert debt(conn, "yunona") == 2000 and debt(conn, keys["yanino"]) == 0


# ---- 3. наличную предоплату точка сдала в кассу, вернула касса (владелец 2026-12-17) -------------------------------------------------------

def test_cash_prepay_handed_over_and_given_back_by_kassa(world):
    """Клиент оставил 4 000 наличными на Юноне, заказ отменили, точка сдала 4 000 в кассу. Вернула КАССА: долг Юноны 0 (а не «касса должна
    ей» −4 000), касса −4 000 (с той сдачей — как было до неё), в ДДС — перевод «Общая касса» → наличные точек (итог денег тот же),
    «на руках» те же, предоплата снята. «Отменить» — всё как было."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    hand(conn, "yunona", 4000, day="2026-12-07")
    assert debt(conn, "yunona") == 0
    before = (debt(conn, "yunona"), kassa_after(conn), money_total(conn), hand_of(conn, petr), wallets(conn))
    shown = mr.preview(conn, 1, "yunona", "4000", True, way="cash")
    assert (shown["from_kassa"], shown["who"], round(shown["was"] - shown["will"], 2)) == (True, "Касса", 4000)
    rid = mr.add_refund(conn, 1, "yunona", "2026-12-08", "4000", True, "", NOW, "t", TODAY, way="cash")
    conn.commit()
    assert [(r["way"], r["from_kassa"], r["amount"]) for r in mr.refunds(conn)] == [("cash", 1, 4000)]
    assert debt(conn, "yunona") == 0                                            # не −4 000: «касса должна точке» нет
    assert kassa_after(conn) == round(before[1] - 4000, 2)
    assert money_total(conn) == before[2] and hand_of(conn, petr) == before[3]
    rows = [r for r in fl.entries(conn, *DEC) if r["src"] == "refund"]
    assert [(r["kind"], r["from"], r["amount"]) for r in rows] == [("transfer", fl.COMMON, 4000)]
    w = wallets(conn)
    assert w[fl.COMMON] == round(before[4][fl.COMMON] - 4000, 2) and w[rows[0]["to"]] == round(before[4].get(rows[0]["to"], 0) + 4000, 2)
    assert prepay_of(conn, 1)[:2] == (0, 0) and mr.open_sums(conn) == []
    d = next(d for d in mc.debtors(conn) if d["key"] == "yunona")
    assert any(o["src"] == "cash_prepay" and "клиенту вернула касса" in o["what"] for o in d["ops"])
    assert not any(o["src"] == "refund" for o in d["ops"])
    mr.cancel_refund(conn, rid, NOW, "t")
    conn.commit()
    assert (debt(conn, "yunona"), kassa_after(conn), money_total(conn), hand_of(conn, petr), wallets(conn)) == before
    assert prepay_of(conn, 1)[:2] == (1, 4000) and [r for r in fl.entries(conn, *DEC) if r["src"] == "refund"] == []


def test_kassa_gives_back_cash_the_point_did_not_hand_over(world):
    """Точка НЕ сдала наличные, а вернула касса: касса −4 000, долг точки 4 000 остаётся (наличные клиента у неё) — счёт верный."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    k = kassa_after(conn)
    mr.add_refund(conn, 1, "yunona", "2026-12-08", "4000", True, "", NOW, "t", TODAY, way="cash")
    conn.commit()
    assert debt(conn, "yunona") == 4000 and kassa_after(conn) == round(k - 4000, 2)


def test_point_refund_unchanged_and_kassa_refund_in_a_closed_period_refused(world):
    """«До = после»: возврат точкой как раньше (from_kassa 0, ДДС без строк). Касса — в закрытом периоде отказ, ничего не записано."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    order(conn, 2, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    cash_prepay(conn, 2, 1000, ids["Юнона"])
    hand(conn, "yunona", 4000, day="2026-12-07")
    cash_refund(conn, 1, "yunona", 4000)
    assert debt(conn, "yunona") == -3000                                        # как было: возврат точкой уменьшает её долг
    assert [r for r in fl.entries(conn, *DEC) if r["src"] == "refund"] == []
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-08', '{}', ?, 'owner')", (NOW,))
    conn.commit()
    with pytest.raises(finance.FinanceError, match="закрыт"):
        mr.add_refund(conn, 2, "yunona", "2026-12-08", "1000", True, "", NOW, "t", TODAY, way="cash")
    conn.rollback()
    assert prepay_of(conn, 2)[:2] == (1, 1000) and len(mr.refunds(conn)) == 1
