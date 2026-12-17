"""Точка сдала наличную предоплату отменённого заказа в кассу («Сдал в кассу»), а заказ потом вернули в работу или продали (ревью #313,
владелец 17.12: «Когда деньги у точки — предоплата или оплата — это уже касса»): сданные наличные остаются в кассе — «Касса должна точке»
не возникает, при продаже касса не считает их второй раз, «на руках» участника (точка привязана к его кошельку) не меняется, закрытое
деление не пересчитывается. Прибыль и деление те же. Без такого случая — как было. Данные вымышленные."""
from __future__ import annotations

from tires_sync import finance_split as fs, money_cash as mc, money_refund as mr
from test_finance_dds import order, stage
from test_money_cash import DEC, NOW, cheap_hashes, debt, hand, receipt, world  # noqa: F401  (фикстуры)
from test_money_refund import hand_of, kassa_after, money_total
from test_point_cash_bound_wallet import bind, close
from test_refund_cash import cash_prepay, cash_refund


def to_stage(conn, oid, code):
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, code), oid))
    conn.commit()


def sell(conn, oid, amount, day="2026-12-07"):
    """Заказ продан («Выполнено») на `amount` датой `day`."""
    conn.execute("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                 "bonus_total, monthly_total, fee_total, promo_total, margin_total, account_id, point, note, source, created, author) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (day, "g1", "S1:Бренд", "winter", 16, "Бренд Модель 205/55 R16", "single", 4, amount * 0.7, amount, amount * 0.7, 0, 0, 0, 0,
                  amount * 0.3, None, "Точка-1", "Заказ №%d" % oid, "order", NOW, "o"))
    sid = conn.execute("SELECT MAX(id) FROM sale").fetchone()[0]
    conn.execute("UPDATE order_card SET stage_id = ?, sale_ids = ? WHERE id = ?", (stage(conn, "done"), "[%d]" % sid, oid))
    conn.commit()


def test_handed_cash_prepay_back_in_work_then_sold_counted_once(world):
    """Клиент оставил на Юноне 4 000 наличными, заказ отменён, Юнона сдала 4 000 в кассу: долг 0, касса +4 000. Заказ снова в работе —
    долг 0 (было: «Касса должна точке» 4 000), касса та же. Продан на 4 000 — касса та же (было: +4 000 второй раз), долг 0; деньги ДДС
    +4 000 (выручка один раз)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    k0 = kassa_after(conn)
    hand(conn, "yunona", 4000)
    assert debt(conn, "yunona") == 0 and kassa_after(conn) == k0 + 4000
    to_stage(conn, 1, "moving")
    assert debt(conn, "yunona") == 0 and kassa_after(conn) == k0 + 4000
    row = next(d for d in mc.debtors(conn) if d["key"] == "yunona")
    assert any("сдано в кассу" in o["what"] for o in row["ops"])
    m0 = money_total(conn)
    sell(conn, 1, 4000)
    assert debt(conn, "yunona") == 0 and kassa_after(conn) == k0 + 4000
    assert money_total(conn) == m0 + 4000
    assert mr.open_sums(conn) == []                              # нечего возвращать клиенту


def test_partly_handed_the_rest_comes_with_the_sale(world):
    """Сдала 1 000 из 4 000, заказ снова в работе и продан на 4 000: касса +1 000 при сдаче и +3 000 при продаже, долг 0."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    k0 = kassa_after(conn)
    hand(conn, "yunona", 1000)
    assert debt(conn, "yunona") == 3000
    to_stage(conn, 1, "moving")
    assert debt(conn, "yunona") == 0 and kassa_after(conn) == k0 + 1000
    sell(conn, 1, 4000)
    assert debt(conn, "yunona") == 0 and kassa_after(conn) == k0 + 4000


def test_bound_point_hands_of_the_participant_and_closed_split_stay(world):
    """Юнона привязана к Петру: сдала наличные клиента, заказ снова в работе и продан — «на руках» Петра те же на каждом шаге, долг 0;
    закрытое деление (до продажи) не пересчитывается и долг не возвращает."""
    conn, ids, petr, boss, keys = world
    bind(conn, "yunona", petr)
    order(conn, 1, code="cancel")
    base = hand_of(conn, petr)
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    hand(conn, "yunona", 4000)
    pid = close(conn, "2026-12-01", "2026-12-06")
    closed = {p["id"]: p for p in fs.get_period(conn, pid)["result"]["people"]}[petr]["hand"]
    to_stage(conn, 1, "moving")
    assert debt(conn, "yunona") == 0 and hand_of(conn, petr) == base
    assert mc.point_cash_parts(conn) == {mc.handovers(conn)[0]["id"]: 4000}
    sell(conn, 1, 4000)
    assert debt(conn, "yunona") == 0 and hand_of(conn, petr) == base
    assert {p["id"]: p for p in fs.get_period(conn, pid)["result"]["people"]}[petr]["hand"] == closed
    row = next(d for d in mc.debtors(conn) if d["key"] == "yunona")
    assert row["cleared"] == 0 and not any(o["src"] == "split_close" for o in row["ops"])


def test_cancelled_hand_over_brings_the_old_counting_back(world):
    """«Отменить» сдачу — запись о сданных наличных больше не действует: заказ в работе, долга и кассы от неё нет."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    k0 = kassa_after(conn)
    hand(conn, "yunona", 4000)
    mc.cancel_handover(conn, mc.handovers(conn)[0]["id"], NOW, "t")
    conn.commit()
    to_stage(conn, 1, "moving")
    assert debt(conn, "yunona") == 0 and kassa_after(conn) == k0
    assert mr.handed_cash(conn) == {}


def test_card_money_hand_over_writes_nothing_and_counts_as_before(world):
    """Сдача денег с карты (наличной предоплаты нет или заказ в работе) ничего не записывает; продажа с наличной предоплатой без сдачи —
    касса +сумма при продаже, как было."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="moving")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    receipt(conn, "yunona", 2000, day="2026-12-02")
    hand(conn, "yunona", 2000)
    assert conn.execute("SELECT COUNT(*) FROM money_handover_cash").fetchone()[0] == 0
    k0 = kassa_after(conn)
    sell(conn, 1, 4000)
    assert kassa_after(conn) == k0 + 4000 and debt(conn, "yunona") == 0


def test_point_gave_part_back_then_handed_the_rest(world):
    """Юнона сама вернула клиенту 1 000 из 4 000, сдала 3 000, заказ снова в работе и продан на 3 000: долг 0 (не «Касса должна точке»
    1 000), сдача — наличные клиента целиком (3 000), касса +3 000 один раз."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    k0 = kassa_after(conn)
    cash_refund(conn, 1, "yunona", 1000, day="2026-12-05")
    hand(conn, "yunona", 3000)
    assert debt(conn, "yunona") == 0
    to_stage(conn, 1, "moving")
    assert debt(conn, "yunona") == 0 and mc.point_cash_parts(conn) == {mc.handovers(conn)[0]["id"]: 3000}
    sell(conn, 1, 3000)
    assert debt(conn, "yunona") == 0 and kassa_after(conn) == k0 + 3000
