"""«Вернули клиенту» на ОТХ / согласовании возврата, снятие галочки «Предоплата» и задача «Вернуть клиенту» сама (владелец 2026-12-16,
money_refund, refund_remind). Выдуманные имена и суммы."""
from __future__ import annotations

import json

import pytest

from tires_sync import finance, finance_dds as fd, money_refund as mr, order_prepay, orders, refund_remind as rr, trash
from test_finance_dds import order, stage
from test_money_cash import DEC, NOW, TODAY, cheap_hashes, debt, receipt, world  # noqa: F401  (fixtures)
from test_money_refund import kassa_after, money_total, refund

LATER = "2026-12-14T13:00:00"


def tasks_of(conn):
    return [dict(zip(("id", "order_id", "title", "note", "assignee", "done_at", "done_by"), r)) for r in conn.execute(
        "SELECT id, order_id, title, note, assignee, done_at, done_by FROM callback_task WHERE title LIKE 'Вернуть клиенту%' ORDER BY id")]


def sell(conn, oid, total, day="2026-12-10"):
    """The order sold (from ОТХ to a new client, or back in work and issued): its sale of `total`."""
    conn.execute("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                 "bonus_total, monthly_total, fee_total, promo_total, margin_total, account_id, point, note, source, created, author) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (day, "g1", "S1:Бренд", "winter", 16, "Бренд Модель 205/55 R16", "single", 4, total * 0.7, total, total * 0.7, 0, 0, 0, 0,
                  total * 0.3, None, "Точка-1", "Заказ №%d" % oid, "order", NOW, "o"))
    conn.execute("UPDATE order_card SET stage_id = ?, sale_ids = '[9]' WHERE id = ?", (stage(conn, "done"), oid))
    conn.commit()


def card_prepay(conn, oid, amount, key="petr"):
    """«Предоплата» переводом на карту из карточки: галочка, сумма, способ «card» и своя запись «Получено на карту»."""
    receipt(conn, key, amount, order_id=oid)
    rid = conn.execute("SELECT MAX(id) FROM finance_card_receipt").fetchone()[0]
    conn.execute("UPDATE finance_card_receipt SET comment = ? WHERE id = ?", (order_prepay.RECEIPT_COMMENT, rid))
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = ? WHERE id = ?", (amount, oid))
    conn.execute("INSERT INTO order_prepay (order_id, way, receiver, receipt_id, full, updated_at, updated_by) VALUES (?,?,?,?,1,?,?)",
                 (oid, "card", key, rid, NOW, "t"))
    conn.commit()
    return rid


def prepay_of(conn, oid):
    row = conn.execute("SELECT prepay, prepay_amount FROM order_card WHERE id = ?", (oid,)).fetchone()
    return (row[0], row[1], order_prepay.get(conn, oid))


# ---- 1. «На ОТХ» и «Согласование возврата» -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("code, why", [("oth", "заказ на ОТХ"), ("return_agree", "заказ на согласовании возврата"),
                                       ("return_given", "заказ на возврате")])
def test_oth_and_return_agree_may_give_back(world, code, why):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code=code)
    receipt(conn, "petr", 3000, order_id=1)
    item = mr.open_sums(conn)[0]
    assert (item["order_id"], item["available"], item["why"]) == (1, 3000, why)
    refund(conn, 1, "petr", 3000)
    assert debt(conn, "petr") == 0 and mr.open_sums(conn) == []


def test_in_work_still_nothing(world):
    """Заказ в работе («Товар на точке») — по-прежнему вернуть нечего (деньги — его предоплата)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="at_point")
    receipt(conn, "petr", 3000, order_id=1)
    assert mr.open_sums(conn) == []
    with pytest.raises(finance.FinanceError, match="нечего возвращать"):
        mr.add_refund(conn, 1, "petr", "2026-12-08", "100", False, "", NOW, "t", TODAY)


def test_oth_given_back_then_sold_to_a_new_client(world):
    """Пётр принял 3 000 по заказу, клиент отказался — «На ОТХ»; вернули 3 000; шины продали с ОТХ новому клиенту за 10 000:
    в ДДС за продажу 10 000 наличными (деньги прежнего клиента не засчитаны), долг Петра 0, вернуть нечего."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="oth")
    receipt(conn, "petr", 3000, order_id=1)
    refund(conn, 1, "petr", 3000)
    sell(conn, 1, 10000)
    rows = fd.wanted(conn)["rows"]
    assert rows["o:1:cash"]["amount"] == 10000 and "o:1:prepay" not in rows
    assert debt(conn, "petr") == 0 and mr.open_sums(conn) == []


def test_oth_not_given_back_then_sold_counts_the_transfer_as_before(world):
    """Не вернули, а продали с ОТХ: перевод засчитан в продажу (как раньше) — наличными 7 000, вернуть нечего."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="oth")
    receipt(conn, "petr", 3000, order_id=1)
    sell(conn, 1, 10000)
    assert fd.wanted(conn)["rows"]["o:1:cash"]["amount"] == 7000 and mr.open_sums(conn) == []


def test_closed_period_refuses_on_oth(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="oth")
    receipt(conn, "petr", 3000, order_id=1)
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-07', '{}', ?, 'owner')", (NOW,))
    conn.commit()
    with pytest.raises(finance.FinanceError, match="закрыт"):
        mr.add_refund(conn, 1, "petr", "2026-12-06", "100", False, "", NOW, "t", TODAY)
    conn.rollback()
    assert prepay_of(conn, 1)[:2] == (1, 3000) and mr.refunds(conn) == []            # перевод сам ставит «Предоплату» (finance.sync_order)


# ---- 2. галочка «Предоплата» -------------------------------------------------------------------------------------------------------------

def test_prepay_taken_off_and_back_in_work_no_double(world):
    """Предоплата 5 000 переводом Петру, заказ отменён; вернули 5 000 — галочка и сумма сняты, запись перевода осталась, журнал;
    заказ вернулся в работу и продан за 5 000 — в ДДС 5 000 наличными за выдачу, предоплаты второй раз нет."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    rid = card_prepay(conn, 1, 5000)
    refund(conn, 1, "petr", 5000)
    on, amount, way = prepay_of(conn, 1)
    assert (on, amount, way["way"], way["receipt_id"]) == (0, 0, "", None)
    assert conn.execute("SELECT deleted_at FROM finance_card_receipt WHERE id = ?", (rid,)).fetchone()[0] == ""
    assert any("Предоплата снята" in t for (t,) in conn.execute("SELECT text FROM order_event WHERE order_id = 1"))
    sell(conn, 1, 5000)
    rows = fd.wanted(conn)["rows"]
    assert "o:1:prepay" not in rows and rows["o:1:cash"]["amount"] == 5000
    assert debt(conn, "petr") == 0


def test_without_untick_the_prepay_would_count_again(world):
    """Для сравнения: та же предоплата, вернули, но галочку вернули руками — ДДС взял бы предоплату снова (поэтому её и снимаем)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    card_prepay(conn, 1, 5000)
    refund(conn, 1, "petr", 5000)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 5000 WHERE id = 1")
    sell(conn, 1, 5000)
    assert fd.wanted(conn)["rows"]["o:1:prepay"]["amount"] == 5000


def test_cancel_refund_brings_the_prepay_back(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    rid = card_prepay(conn, 1, 5000)
    row = refund(conn, 1, "petr", 5000)
    assert json.loads(mr.refunds(conn)[0]["prepay_was"])["1"]["amount"] == 5000
    mr.cancel_refund(conn, row, NOW, "t")
    conn.commit()
    on, amount, way = prepay_of(conn, 1)
    assert (on, amount, way["way"], way["receiver"], way["receipt_id"], way["full"]) == (1, 5000, "card", "petr", rid, True)
    assert debt(conn, "petr") == 5000


def test_partial_refund_lowers_the_prepay_and_the_card_keeps_the_transfer(world):
    """Вернули 2 000 из 5 000: сумма предоплаты 3 000 (частичная), галочка стоит; сохранение карточки не трогает перевод 5 000."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    rid = card_prepay(conn, 1, 5000)
    refund(conn, 1, "petr", 2000)
    on, amount, way = prepay_of(conn, 1)
    assert (on, amount, way["way"], way["full"]) == (1, 3000, "card", False)
    order_prepay.apply(conn, 1, {"prepay_way": "card", "prepay_receiver": "petr", "prepay_partial": "1"}, NOW, "t", TODAY, {"petr"},
                       lambda k: k)
    assert conn.execute("SELECT amount FROM finance_card_receipt WHERE id = ?", (rid,)).fetchone()[0] == 5000
    assert finance.card_info(conn, 1)["mismatch"] is False
    assert debt(conn, "petr") == 3000


def test_cancel_refund_leaves_a_prepay_changed_by_hand(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    card_prepay(conn, 1, 5000)
    row = refund(conn, 1, "petr", 5000)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 1000 WHERE id = 1")
    conn.commit()
    mr.cancel_refund(conn, row, NOW, "t")
    conn.commit()
    assert prepay_of(conn, 1)[:2] == (1, 1000)
    assert any("не вернули как была" in t for (t,) in conn.execute("SELECT text FROM order_event WHERE order_id = 1"))


def test_a_payment_typed_in_finance_unticks_its_prepay_too(world):
    """Перевод внесён в «Финансах» (он сам ставит «Предоплату» = сумме переводов); заказ отменили, вернули 4 000 — галочка снята,
    а новый перевод того же заказа потом считается заново от остатка (не от 4 000 + новый)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 4000, order_id=1)
    assert prepay_of(conn, 1)[:2] == (1, 4000)
    refund(conn, 1, "petr", 4000)
    assert prepay_of(conn, 1)[:2] == (0, 0)
    receipt(conn, "petr", 1500, order_id=1)
    assert prepay_of(conn, 1)[:2] == (1, 1500) and finance.card_info(conn, 1)["mismatch"] is False


# ---- 3. задача «Вернуть клиенту» -----------------------------------------------------------------------------------------------------

def test_no_money_no_task_and_nothing_changes(world):
    """Без возвратов и без денег клиента: задач нет, суммы те же."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    order(conn, 2, sale=8000)
    receipt(conn, "petr", 8000, order_id=2)
    was = (debt(conn, "petr"), kassa_after(conn), money_total(conn))
    assert rr.sync(conn, NOW) == {"made": 0, "closed": 0, "changed": 0}
    assert tasks_of(conn) == [] and (debt(conn, "petr"), kassa_after(conn), money_total(conn)) == was


def test_the_task_is_set_once_follows_and_closes(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 3000, order_id=1)
    assert rr.sync(conn, NOW)["made"] == 1
    assert rr.sync(conn, NOW)["made"] == 0                                 # без повторов
    rr.after(conn, [1], NOW)
    got = tasks_of(conn)
    assert len(got) == 1 and got[0]["order_id"] == 1 and "3 000" in got[0]["title"].replace("\xa0", " ")
    assert "/finance/money/refund?order=1" in got[0]["note"] and "перевод на карту" in got[0]["note"]
    bell = [json.loads(d) for (d,) in conn.execute("SELECT detail FROM audit WHERE action = 'staff_note'")]
    assert len(bell) == 1 and "Вернуть клиенту" in bell[0]["text"]
    refund(conn, 1, "petr", 1000)
    rr.after(conn, [1], LATER)
    assert "2 000" in tasks_of(conn)[0]["title"].replace("\xa0", " ") and tasks_of(conn)[0]["done_at"] is None
    refund(conn, 1, "petr", 2000)
    rr.after(conn, [1], LATER)
    got = tasks_of(conn)
    assert len(got) == 1 and (got[0]["done_at"], got[0]["done_by"]) == (LATER, "система")


def test_the_task_closes_when_the_order_is_sold_again(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="oth")
    receipt(conn, "petr", 3000, order_id=1)
    rr.sync(conn, NOW)
    sell(conn, 1, 10000)
    assert rr.sync(conn, LATER)["closed"] == 1 and tasks_of(conn)[0]["done_by"] == "система"


def test_a_prepay_is_named_in_the_task(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    card_prepay(conn, 1, 5000)
    rr.sync(conn, NOW)
    assert "предоплата переводом на карту" in tasks_of(conn)[0]["note"]


def test_the_move_sets_the_task_by_itself_and_back_in_work_closes_it(world):
    """Перевод заказа в «Отмену» сам ставит задачу; возврат в работу — закрывает (деньги снова предоплата заказа)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="talk")
    receipt(conn, "petr", 3000, order_id=1)
    assert orders.move_card(conn, 1, stage(conn, "cancel"), NOW, "t", changes={"cancel_reason": "отказ клиента"}, fire_rules=False)
    assert len(tasks_of(conn)) == 1 and tasks_of(conn)[0]["done_at"] is None
    assert orders.move_card(conn, 1, stage(conn, "talk"), LATER, "t", fire_rules=False)
    assert tasks_of(conn)[0]["done_at"] == LATER


def test_a_deleted_order_gets_a_task_without_the_order(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 3000, order_id=1)
    trash.delete_order(conn, 1, NOW, "t")
    got = tasks_of(conn)
    assert len(got) == 1 and got[0]["order_id"] is None and "(удалён)" in got[0]["title"]
    rr.sync(conn, NOW)
    assert len(tasks_of(conn)) == 1


def test_a_task_closed_by_hand_is_not_set_again_for_the_same_sum(world):
    """Ревью #307: закрыли задачу вручную, не вернув деньги, — orders-tick не ставит её снова, пока сумма та же; вернули часть — новая."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 3000, order_id=1)
    rr.sync(conn, NOW)
    conn.execute("UPDATE callback_task SET done_at = ?, done_by = 'anna'", (NOW,))
    conn.commit()
    assert rr.sync(conn, LATER)["made"] == 0 and len(tasks_of(conn)) == 1
    refund(conn, 1, "petr", 1000)
    assert rr.sync(conn, LATER)["made"] == 1 and "2 000" in tasks_of(conn)[-1]["title"].replace("\xa0", " ")
