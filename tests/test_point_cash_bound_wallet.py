"""Точка вручную привязана к кошельку участника (#284), наличная предоплата клиента у неё (2026-12-16) сдана в кассу и, может быть,
возвращена кассой (2026-12-17): долг точки и «на руках» участника считаются верно — рубль не двоится и не теряется, ложного долга после
закрытия «Деления прибыли» нет (ревью #311, владелец 17.12 «Да, исправить»). При обычной привязке — как было. Данные вымышленные."""
from __future__ import annotations

from tires_sync import finance_ledger as fl, finance_recipients as fr, finance_split as fs, money_cash as mc, money_refund as mr
from test_finance_dds import order
from test_money_cash import DEC, NOW, TODAY, cheap_hashes, debt, hand, receipt, wallets, world  # noqa: F401  (фикстуры)
from test_money_refund import hand_of, kassa_after
from test_refund_cash import cash_prepay


def bind(conn, key, member):
    fr.save(conn, [{"key": key, "wallet": "m:%d" % member}], "owner", NOW, "t")
    conn.commit()


def close(conn, start, end):
    pid = fs.close_period(conn, start, end, NOW, "t")
    conn.commit()
    return pid


def kassa_refund(conn, oid, key, amount, day="2026-12-08"):
    rid = mr.add_refund(conn, oid, key, day, str(amount), True, "", NOW, "t", TODAY, way="cash")
    conn.commit()
    return rid


def test_bound_point_hands_over_the_cash_prepay_hands_of_the_participant_stay(world):
    """Юнона привязана к Петру. Клиент оставил 4 000 наличными, заказ отменён, Юнона сдала 4 000 в кассу: долг 0, «на руках» Петра те же
    (было −4 000 — сдача чужих наличных уменьшала его «на руках»). Вернула касса — то же. Закрыли деление 01–07.12 — долг Юноны 0 (было
    4 000 ложного долга), «на руках» Петра в закрытом периоде 0."""
    conn, ids, petr, boss, keys = world
    bind(conn, "yunona", petr)
    order(conn, 1, code="cancel")
    base = hand_of(conn, petr)
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    assert debt(conn, "yunona") == 4000 and hand_of(conn, petr) == base
    hand(conn, "yunona", 4000, day="2026-12-06")
    assert debt(conn, "yunona") == 0 and hand_of(conn, petr) == base
    assert mc.handed_by_login(conn, *DEC, lambda day: False) == {}
    k = kassa_after(conn)
    kassa_refund(conn, 1, "yunona", 4000)
    assert debt(conn, "yunona") == 0 and hand_of(conn, petr) == base and kassa_after(conn) == round(k - 4000, 2)
    pid = close(conn, "2026-12-01", "2026-12-08")
    assert {p["id"]: p for p in fs.get_period(conn, pid)["result"]["people"]}[petr]["hand"] == base
    row = next(d for d in mc.debtors(conn) if d["key"] == "yunona")
    assert row["owed"] == 0 and row["cleared"] == 0 and not any(o["src"] == "split_close" for o in row["ops"])


def test_bound_point_card_and_cash_each_counted_once(world):
    """Юнона привязана к Петру: 2 000 на карту (на руках Петра) + 4 000 наличной предоплаты отменённого заказа. Сдала 5 000: сначала
    наличные клиента (4 000), остальное 1 000 — деньги с карты: «на руках» Петра 1 000, долг Юноны 1 000. Закрыли период — долг 0 (карта
    погашена делением), наличные не гасятся делением."""
    conn, ids, petr, boss, keys = world
    bind(conn, "yunona", petr)
    order(conn, 1, code="cancel")
    receipt(conn, "yunona", 2000, day="2026-12-02")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    assert debt(conn, "yunona") == 6000 and hand_of(conn, petr) == 2000
    hand(conn, "yunona", 5000, day="2026-12-06")
    assert debt(conn, "yunona") == 1000 and hand_of(conn, petr) == 1000
    hid = mc.handovers(conn)[0]["id"]
    assert mc.point_cash_parts(conn) == {hid: 4000}
    close(conn, "2026-12-01", "2026-12-07")
    row = next(d for d in mc.debtors(conn) if d["key"] == "yunona")
    assert row["owed"] == 0 and row["cleared"] == 1000


def test_cash_prepay_still_at_the_bound_point_is_not_paid_off_by_the_split(world):
    """Юнона привязана к Петру, наличные клиента 4 000 ещё у неё (не сдала, не вернула): закрытие деления долг за них не гасит."""
    conn, ids, petr, boss, keys = world
    bind(conn, "yunona", petr)
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    close(conn, "2026-12-01", "2026-12-07")
    assert debt(conn, "yunona") == 4000


def test_usual_binding_is_as_before(world):
    """Обычная привязка («Наличные у точек»): сдача наличной предоплаты и возврат кассой — долг, касса, «на руках», кошельки ДДС те же,
    что по старому счёту; закрытие деления долг точки не трогает."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "yunona", 2000, day="2026-12-02")
    receipt(conn, "petr", 1500, day="2026-12-02")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    hand(conn, "yunona", 5000, day="2026-12-06")
    hand(conn, "petr", 500, day="2026-12-06")
    assert debt(conn, "yunona") == 1000 and debt(conn, "petr") == 1000 and hand_of(conn, petr) == 1000
    assert mc.handed_by_login(conn, *DEC, lambda day: False) == {"yunona": 1000, "petr": 500}   # «yunona» в делении не учитывается
    kassa_refund(conn, 1, "yunona", 4000)
    rows = [r for r in fl.entries(conn, *DEC) if r["src"] == "refund"]
    assert [(r["from"], r["to"], r["amount"]) for r in rows] == [(fl.COMMON, fl.POINTS, 4000)]
    assert debt(conn, "yunona") == 1000 and hand_of(conn, petr) == 1000
    close(conn, "2026-12-01", "2026-12-07")
    assert debt(conn, "yunona") == 1000 and debt(conn, "petr") == 0


def test_kassa_refund_goes_to_the_wallet_of_the_hand_over(world):
    """Возврат кассой — перевод в кошелёк, откуда пришла сдача (по дню сдачи): точка привязана к Петру — в его кошелёк, итог денег тот же."""
    conn, ids, petr, boss, keys = world
    bind(conn, "yunona", petr)
    order(conn, 1, code="cancel")
    cash_prepay(conn, 1, 4000, ids["Юнона"])
    hand(conn, "yunona", 4000, day="2026-12-06")
    before = wallets(conn)
    kassa_refund(conn, 1, "yunona", 4000)
    rows = [r for r in fl.entries(conn, *DEC) if r["src"] == "refund"]
    assert [(r["from"], r["to"]) for r in rows] == [(fl.COMMON, "m:%d" % petr)]
    hand_row = [r for r in fl.entries(conn, *DEC) if r["src"] == "handover"]
    assert hand_row[0]["from"] == rows[0]["to"]
    after = wallets(conn)
    assert sum(v for w, v in after.items() if fl.is_money(w)) == sum(v for w, v in before.items() if fl.is_money(w))
