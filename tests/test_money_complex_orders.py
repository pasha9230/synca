"""«Финансы → Деньги» and «Деление прибыли» on the hard paths of an order (the audit 2026-12-16): merged orders with a prepayment / a transfer
on a card, a sale from «На ОТХ» (by the point and by the office), a partial issue with a prepayment (the rest moved to the order of the rest),
a sale reversed, a return to the supplier, a B2B «Пункт выдачи» paid on its card, the days 27–30.11 and the points from 01.12.

The rule checked everywhere: each ruble of a client lies in one place — Касса, the debt of one person, of one point or of one B2B partner —
never twice, never lost; ДДС «Итого деньги» and «на руках» of the split agree with it. The names and the sums are made up."""
from __future__ import annotations

import json

import pytest

from test_order_partial import card, item, stage

from tires_sync import (finance, finance_dds as fd, finance_ledger as fl, finance_recipients as fr, finance_split as fs, money_cash as mc,
                        order_merge, order_oth, order_partial, order_prepay as op, orders, sales, store, users)
from tires_sync import order_points as points

NOW = "2026-12-10T15:00:00"
TODAY = "2026-12-10"
SPAN = ("2026-11-27", "2026-12-31")
DEC = ("2026-12-01", "2026-12-31")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Хозяин — держатель активов (boss), Пётр — партнёр (petr), Анна — оператор (anna), точка Альфа со входом alfa."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {}, "points": {}})
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    users.add_user(conn, "boss", "длинный-пароль-1", NOW, role="owner", display_name="Хозяин")
    users.add_user(conn, "petr", "длинный-пароль-1", NOW, role="owner", display_name="Пётр")
    users.add_user(conn, "anna", "длинный-пароль-1", NOW, role="chats", display_name="Анна")
    users.add_user(conn, "alfa", "длинный-пароль-1", NOW, role="point", point_id=pid, display_name="Ольга")
    ids = {}
    for name, role, login in (("Хозяин", "holder", "boss"), ("Пётр", "partner", "petr")):
        ids[login] = fs.add_member(conn, name, role, NOW, "t")
        conn.execute("UPDATE split_member SET logins = ? WHERE id = ?", (json.dumps([login]), ids[login]))
    conn.commit()
    return conn, pid, ids


def names(key):
    return key


def prepay_card(conn, cid, receiver, day=TODAY, amount="1", partial=False):
    """«Предоплата» of the card paid on `receiver`'s card (a record «Получено на карту» made by the card)."""
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": amount}, NOW, "owner")
    way = {"prepay_way": "card", "prepay_receiver": receiver}
    if partial:
        way["prepay_partial"] = "1"
    op.apply(conn, cid, way, day + "T10:00:00", "owner", day, {receiver}, names)
    conn.commit()


def prepay_cash(conn, cid, amount="1", partial=False):
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": amount}, NOW, "owner")
    way = {"prepay_way": "cash"}
    if partial:
        way["prepay_partial"] = "1"
    op.apply(conn, cid, way, NOW, "owner", TODAY, set(), names)
    conn.commit()


def receipt(conn, key, amount, day=TODAY, order_id=""):
    finance.add_receipt(conn, day, key, str(amount), str(order_id), "", NOW, "t", {key}, fr.label_fn(conn, "owner"))
    conn.commit()


def done(conn, cid, when=NOW, **kw):
    assert orders.move_card(conn, cid, stage(conn, "done"), when, "o", **kw), "not moved to «Выполнено»"
    conn.commit()


def lines(k):
    return {l["key"]: l["amount"] for l in k["lines"]}


def debts(conn):
    return {d["key"]: d["owed"] for d in mc.debtors(conn)}


def hands(conn, start, end):
    return {p["id"]: p["hand"] for p in fs.compute(conn, start, end)["people"]}


def revenue(conn):
    """What the clients paid for the orders sold from the start of the counting (the live sales of the orders)."""
    rows = [r for r in sales.list_sales(conn, mc.settings(conn)["start"], "") if r["source"] == "order"]
    return round(sum(float(r["sale_total"]) for r in rows), 2)


def places(conn, end="2100-01-01"):
    """Where the clients' money lies now (ДДС made anew first; Касса's expenses and payouts are not the clients' money: left out): {"kassa": what came into Касса from the clients, "people": what each one took on his card
    (owed + handed), "partners": the B2B partners' cash + card, "nowhere": the rows of ДДС in «Не указан»}."""
    k = mc.kassa(conn, SPAN[0], SPAN[1], NOW)
    conn.commit()
    got = lines(k)
    from tires_sync import b2b_cash
    fd.refresh(conn)
    nowhere = round(sum(r["amount"] for r in fd.stored(conn) if r["wallet_to"] == fl.NONE and r["kind"] == "income"), 2)
    return {"kassa": round(got[mc.IN_CASH] + got[mc.IN_CARD] + got[mc.IN_OTHER] + got[mc.IN_HANDED], 2),
            "people": {d["key"]: d["received"] for d in mc.debtors(conn, end)},
            "partners": round(sum(p["cash"] + p["card"] for p in b2b_cash.due(conn)), 2), "nowhere": nowhere}


def once(conn):
    """Each ruble in one place: Касса (without the hand-overs: they are the people's money moved) + the people's cards + the partners +
    «Не указан» = what the clients paid for the sold orders."""
    p = places(conn)
    handed = lines(mc.kassa(conn, SPAN[0], SPAN[1], NOW))[mc.IN_HANDED]
    return round(p["kassa"] - handed + sum(p["people"].values()) + p["partners"] + p["nowhere"], 2)


def money_total(conn, start=SPAN[0], end=SPAN[1]):
    """ДДС «Итого деньги» at the end (the money wallets, the supplier left out)."""
    return fl.dds(conn, start, end)["total"]["end"]


# ---- merged orders ------------------------------------------------------------------------------------------------------------------------

def test_merged_orders_with_a_card_prepayment_and_a_cash_prepayment_count_once(world):
    """Заказ А 20 000 оплачен переводом на карту Анне (полная предоплата), заказ Б 20 000 — предоплата 5 000 наличными на точке.
    Объединили в новый заказ В, клиент забрал всё (40 000). Касса: 5 000 (предоплата наличными) + 15 000 остатка наличными = 20 000;
    Анна должна 20 000; итог 40 000 — ровно сумма продажи, ДДС тоже 40 000."""
    conn, pid, ids = world
    a = card(conn, pid)
    b = card(conn, pid, name="Пётр Б.", phone="+7 900 000 00 02")
    prepay_card(conn, a, "anna")
    prepay_cash(conn, b, "5000", partial=True)
    new = order_merge.merge(conn, [a, b], stage(conn, "at_point"), NOW, "o", client_from=a)
    done(conn, new, rest_paid=True)
    assert revenue(conn) == 40000
    k = mc.kassa(conn, *SPAN, NOW)
    assert lines(k)[mc.IN_CASH] == 20000 and k["after"] == 20000
    assert debts(conn) == {"anna": 20000}
    assert once(conn) == 40000 and money_total(conn) == 40000
    assert not fd.wanted(conn)["overpaid"]


def test_a_merged_order_with_a_partners_transfer_is_on_his_hands_once(world):
    """Пётр (участник) принял на карту 7 000 по заказу А, А объединили с Б и продали (40 000): Пётр должен 7 000, в делении прибыли
    «на руках» 7 000 — не больше; касса 33 000; сдал 7 000 — касса 40 000, долг 0, «на руках» 0."""
    conn, pid, ids = world
    a = card(conn, pid)
    b = card(conn, pid, name="Пётр Б.", phone="+7 900 000 00 02")
    receipt(conn, "petr", 7000, order_id=a)
    new = order_merge.merge(conn, [a, b], stage(conn, "at_point"), NOW, "o", client_from=a)
    done(conn, new)
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 33000 and debts(conn) == {"petr": 7000}
    assert hands(conn, *DEC)[ids["petr"]] == 7000
    mc.add_handover(conn, "petr", TODAY, "7000", "", NOW, "t", TODAY)
    conn.commit()
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 40000 and debts(conn) == {"petr": 0}
    assert hands(conn, *DEC)[ids["petr"]] == 0 and once(conn) == 40000 and money_total(conn) == 40000


# ---- a sale from «На ОТХ» -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("office", [False, True])
def test_a_sale_from_oth_is_kassa_and_the_supplier_debt_for_oth(world, office):
    """Клиент заказа А (4 × 5 000, закупка 4 × 4 000) отказался — шины на ОТХ; их купил покупатель с улицы: продала точка («Продать» на
    «Рабочем месте») или офис (перевёл на «Выполнено»). Деньги одинаковы: касса 20 000 «Продажа с ОТХ», долг поставщику за ОТХ 16 000
    (отдельно от обычной закупки), ДДС 20 000."""
    conn, pid, ids = world
    a = card(conn, pid)
    assert orders.move_card(conn, a, stage(conn, "oth"), NOW, "o")
    conn.commit()
    rec = conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code = 'oth'").fetchone()[0]
    # «Продать» of the point, or the office's «Выполнено» of a record of storage (orders._sell_record: the same sale, office=True)
    outcome, answer, ok = order_oth.sell(conn, orders.get_card(conn, rec), "o" if office else "Ольга", NOW, office=office)
    assert ok, answer
    rows = [r for r in fd.wanted(conn)["rows"].values() if r["order_id"] == rec and r["kind"] == "income"]
    assert [(r["article"], r["amount"]) for r in rows] == [(fd.ART_OTH, 20000)]
    assert lines(mc.kassa(conn, *SPAN, NOW))[mc.IN_CASH] == 20000
    s = mc.supplier(conn)
    assert (s["oth"], s["oth_cost"], s["spent"]) == (16000, 16000, 0)
    assert once(conn) == 20000 and money_total(conn) == 20000


# ---- a partial issue with a prepayment ----------------------------------------------------------------------------------------------------

def test_a_partial_issue_of_a_card_prepayment_to_the_point_is_its_debt_once(world):
    """Клиент перевёл 20 000 на карту точки Альфа (полная предоплата), забрал 3 из 4: перевод делится на 15 000 (заказ) + 5 000 (остаток).
    Альфа должна 20 000 — не 25 000 и не 15 000; касса 0. Остаток продан с ОТХ — те же 20 000, касса 0, ДДС 20 000."""
    conn, pid, ids = world
    a = card(conn, pid)
    prepay_card(conn, a, "alfa")
    n = order_partial.issue(conn, a, {item(conn, a): "3"}, NOW, "менеджер")
    assert debts(conn) == {"alfa": 20000} and mc.kassa(conn, *SPAN, NOW)["after"] == 0
    order_oth.sell(conn, orders.get_card(conn, n), "Ольга", "2026-12-12T15:00:00")
    assert revenue(conn) == 20000 and debts(conn) == {"alfa": 20000} and mc.kassa(conn, *SPAN, NOW)["after"] == 0
    assert once(conn) == 20000 and money_total(conn) == 20000


def test_a_partial_issue_of_a_cash_prepayment_is_kassa_once(world):
    """Предоплата 20 000 наличными на точке, клиент забрал 2 из 4 (лишние 10 000 → заказ остатка), остаток продан с ОТХ: касса 20 000,
    долгов нет, ДДС 20 000."""
    conn, pid, ids = world
    a = card(conn, pid)
    prepay_cash(conn, a)
    n = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "менеджер")
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 10000
    order_oth.sell(conn, orders.get_card(conn, n), "Ольга", "2026-12-12T15:00:00")
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 20000 and debts(conn) == {}
    assert once(conn) == 20000 and money_total(conn) == 20000


# ---- a sale reversed, a return to the supplier ---------------------------------------------------------------------------------------------

def test_a_reversed_sale_leaves_kassa_and_the_card_money_stays_a_debt(world):
    """Заказ 20 000 продан 10.12, Пётр принял по нему 2 000 на карту: касса 18 000. Продажу отменили (сторно): касса 0, Пётр по-прежнему
    должен 2 000 — деньги клиента у него (возврат клиенту — отдельное действие); «на руках» 2 000; долг поставщику 0."""
    conn, pid, ids = world
    a = card(conn, pid)
    receipt(conn, "petr", 2000, order_id=a)
    done(conn, a, rest_paid=True)
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 18000 and mc.supplier(conn)["spent"] == 16000
    assert orders.reverse_sales(conn, a, "2026-12-11T10:00:00", "o") == 1
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 0 and debts(conn) == {"petr": 2000}
    assert mc.supplier(conn)["spent"] == 0 and hands(conn, *DEC)[ids["petr"]] == 2000
    assert money_total(conn) == 2000


def test_a_sale_reversed_after_its_period_was_closed_is_a_correction_on_the_first_open_day(world):
    """Продажа 03.12 (20 000) в закрытом периоде 01–07.12 «Деления прибыли»; позже она снята (запись продажи сторнирована): касса за
    01–07.12 — та же 20 000, поправка −20 000 ложится на 08.12; итог кассы 0."""
    conn, pid, ids = world
    a = card(conn, pid)
    done(conn, a, when="2026-12-03T15:00:00")
    assert mc.kassa(conn, "2026-12-01", "2026-12-07", NOW)["after"] == 20000
    conn.commit()
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-07', '{}', ?, 'owner')", (NOW,))
    conn.execute("UPDATE sale SET reversed_at = ? WHERE note = ?", (NOW, "Заказ №%d" % a))
    conn.commit()
    assert mc.kassa(conn, "2026-12-01", "2026-12-07", NOW)["after"] == 20000
    k = mc.kassa(conn, "2026-12-08", "2026-12-31", NOW)
    assert k["before"] == 20000 and lines(k)[mc.IN_CASH] == -20000 and k["after"] == 0


def test_a_return_to_the_supplier_brings_nothing_and_the_prepayment_stays_with_its_receiver(world):
    """Клиент перевёл Анне 5 000 предоплаты, шины приехали, он отказался, их вернули поставщику: продажи нет — касса 0, поставщику
    ничего не должны, Анна должна 5 000 (деньги клиента у неё)."""
    conn, pid, ids = world
    a = card(conn, pid)
    prepay_card(conn, a, "anna", amount="5000", partial=True)
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, orders.RETURN_GIVEN), a))
    conn.commit()
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 0 and debts(conn) == {"anna": 5000}
    s = mc.supplier(conn)
    assert (s["oth"], s["spent"]) == (0, 0)
    assert money_total(conn) == 5000


# ---- a B2B «Пункт выдачи» paid on its card -------------------------------------------------------------------------------------------------

def test_a_b2b_pickup_paid_on_its_card_is_its_debt_once_and_kassa_after_received(tmp_path, monkeypatch):
    """Партнёр выдал наш заказ 20 000; клиент перевёл 5 000 на карту партнёра: партнёр должен 20 000 (15 000 наличными + 5 000 на карте),
    касса 0, в «Должны кассе» людей его нет (он в B2B), в делении прибыли не «на руках» ни у кого и без пометки «не привязано».
    «Получено» 20 000 в «Общую кассу» — касса 20 000, долг 0."""
    from test_b2b_income import _today, pickup
    from test_b2b_money import make
    from test_b2b_partner_cash import given_out
    from tires_sync import b2b_cash
    _today(monkeypatch)
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {}, "points": {}})
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    order_id = given_out(buyer, conn, pid)
    key = "point:%d" % pid
    receipt(conn, key, 5000, order_id=order_id)
    due = b2b_cash.owed_of(conn, "buyer")
    assert (due["cash"], due["card"], due["due"]) == (15000, 5000, 20000)
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 0 and mc.debtors(conn) == []
    found = fs.compute(conn, *DEC)
    assert all(p["hand"] == 0 for p in found["people"]) and not any("не привязанными" in n for n in found["notes"])
    b2b_cash.receive(conn, "buyer", "20000", fl.COMMON, TODAY, "", NOW, "owner")
    conn.commit()
    assert mc.kassa(conn, *SPAN, NOW)["after"] == 20000 and b2b_cash.owed_of(conn, "buyer")["due"] == 0


# ---- 27–30.11 and the points from 01.12 ---------------------------------------------------------------------------------------------------

def test_the_days_27_30_11_are_kassa_and_the_points_payouts_count_from_01_12(world):
    """Заказ выполнен 28.11 (20 000), 29.11 клиент перевёл по нему 4 000 на карту Альфы: касса на начало декабря 16 000, Альфа должна
    4 000. «Сняли с кассы» Альфы 30.11 (1 000) — до 01.12, расчёт с точками закрыт: касса не уменьшается; 02.12 (1 500) — уменьшается."""
    conn, pid, ids = world
    a = card(conn, pid)
    done(conn, a, when="2026-11-28T15:00:00")
    receipt(conn, "alfa", 4000, day="2026-11-29", order_id=a)
    for n, (day, amount) in enumerate((("2026-11-30", 1000), ("2026-12-02", 1500)), 1):      # «Сняли с кассы»: the payment and its mark
        paid = conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?,?,?,?,?,?)",
                            (pid, "cash:%d" % n, amount, day, day + "T12:00:00", "alfa")).lastrowid
        conn.execute("INSERT INTO point_cash (point_id, day, amount, comment, at, author, paid_id) VALUES (?,?,?,?,?,?,?)",
                     (pid, day, amount, "", NOW, "alfa", paid))
    conn.commit()
    k = mc.kassa(conn, *DEC, NOW)
    assert k["before"] == 16000 and lines(k)[mc.OUT_POINTS] == -1500 and k["after"] == 14500
    assert debts(conn) == {"alfa": 4000}
    assert once(conn) == 20000


def test_a_sale_from_oth_in_a_closed_period_keeps_its_row_and_brings_no_correction(world):
    """Строка продажи с ОТХ, записанная в закрытом периоде ещё как «Наличные на точке» (до правки 16.12): после закрытия она не
    меняется, поправок нет — сумма та же; касса за период та же."""
    conn, pid, ids = world
    a = card(conn, pid)
    assert orders.move_card(conn, a, stage(conn, "oth"), "2026-12-03T10:00:00", "o")
    conn.commit()
    rec = conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code = 'oth'").fetchone()[0]
    assert order_oth.sell(conn, orders.get_card(conn, rec), "Ольга", "2026-12-03T15:00:00")[2]
    fd.refresh(conn, NOW)
    conn.execute("UPDATE finance_auto SET article = ? WHERE key = ?", (fd.ART_CASH, "o:%d:cash" % rec))    # as written before the fix
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-07', '{}', ?, 'owner')", (NOW,))
    conn.commit()
    got = fd.refresh(conn, NOW)
    assert got["fixes"] == []
    assert [(r["article"], r["amount"]) for r in fd.stored(conn) if r["order_id"] == rec and r["kind"] == "income"] == [(fd.ART_CASH, 20000)]
    assert mc.kassa(conn, "2026-12-01", "2026-12-07", NOW)["after"] == 20000


def test_a_new_client_of_all_the_tyres_on_oth_is_a_sale_from_oth(world):
    """«Новый клиент» на все шины заказа с «На ОТХ», затем «Выполнено»: продажа с ОТХ (как выплаты точкам, order_report.oth_pieces) —
    долг поставщику за ОТХ 16 000, касса 20 000."""
    from tires_sync import oth_sale
    conn, pid, ids = world
    a = card(conn, pid)
    assert orders.move_card(conn, a, stage(conn, "oth"), NOW, "o", oth_split=False)
    conn.commit()
    new = oth_sale.to_new_client(conn, a, "Олег", "+7 900 000 00 05", NOW, "o")
    done(conn, new)
    s = mc.supplier(conn)
    assert (s["oth"], s["spent"]) == (16000, 0) and lines(mc.kassa(conn, *SPAN, NOW))[mc.IN_CASH] == 20000
    assert once(conn) == 20000
