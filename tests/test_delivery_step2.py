"""«Доставки», шаг 2 (the owner 2026-12-18): the driver takes what a point / a B2B partner / a B2B client owes Касса (their debt less, his
more, Касса the same until his «Сдал в кассу»), the expenses of a run (from the money collected — never more than he holds; from his own —
«Касса должна водителю»), a client took a part (the rest in the car or on ОТХ of a point), «Оставил на ОТХ точки», «В машине» in his panel,
in «Доставки» and in «Остатки по местам». Names, addresses and sums are made up."""
from __future__ import annotations

import pytest

from panel_helpers import post
from test_delivery import NOW, TODAY, as_user, assign, card, first_row, setup, stage_of, token
from tires_sync import b2b_cash, b2b_money as bm, delivery, finance, finance_ledger as fl, money_cash as mc, orders, stock_places, users


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def names(key):
    return key


def kassa(conn):
    return mc.kassa(conn, "2026-12-01", "2026-12-31")["after"]


def test_taken_from_a_point_moves_its_debt_to_the_driver(tmp_path):
    """Точке перевели на карту 3 000 (она должна кассе 3 000). Водитель забрал 2 000: точка должна 1 000, водитель 2 000, касса та же;
    «Сдал в кассу» водителя — касса +2 000. Больше долга — отказ; отменить забор после сдачи — отказ."""
    app, owner, tok, conn, point = setup(tmp_path)
    a = card(conn, point_id=point)
    finance.add_receipt(conn, TODAY, "pa", "3000", "", "", NOW, "owner", {"pa"}, names)
    conn.commit()
    before = kassa(conn)
    assert mc.owed_of(conn, "pa") == 3000
    assign(owner, tok, [a])
    d = as_user(app, conn, "drv1")
    row = first_row(conn, a)
    page = d.get("/driver/stop/%d" % row).get_data(as_text=True)
    assert "должна кассе" in page
    post(d, "/driver/stop/%d/money" % row, "tok", token=token(d, "/driver/stop/%d" % row), source="point|pa", amount="5000", way="cash")
    assert mc.owed_of(conn, "drv1") == 0                                          # more than the point owes: refused
    post(d, "/driver/stop/%d/money" % row, "tok", token=token(d, "/driver/stop/%d" % row), source="point|pa", amount="2000", way="cash")
    assert mc.owed_of(conn, "pa") == 1000 and mc.owed_of(conn, "drv1") == 2000
    assert kassa(conn) == before                                                  # in the driver's hands, not in Касса
    rows = [r for r in fl.entries(conn, "2026-12-01", "2026-12-31") if r["src"] == "handover"]
    assert len(rows) == 1 and rows[0]["to"] != fl.COMMON                          # ДДС: into the driver's money
    assert "Забрал у точки «Точка А»" in d.get("/driver/money").get_data(as_text=True)
    mc.add_handover(conn, "drv1", TODAY, "2000", "", NOW, "owner", TODAY)
    conn.commit()
    assert mc.owed_of(conn, "drv1") == 0 and kassa(conn) == before + 2000
    via = conn.execute("SELECT id FROM money_handover WHERE via_driver = 'drv1'").fetchone()[0]
    with pytest.raises(mc.CashError):
        mc.cancel_handover(conn, via, NOW, "owner")


def test_taken_from_a_b2b_partner(tmp_path):
    """Партнёр «Пункт выдачи» должен 5 000 (переводы клиентов ему на карту). Водитель забрал 3 000: долг партнёра 2 000, водитель 3 000,
    касса та же; «Сдал в кассу» водителя — касса +3 000."""
    app, owner, tok, conn, point = setup(tmp_path)
    gid = conn.execute("INSERT INTO point (name, address) VALUES ('Гамма', 'ул. Третья, 3')").lastrowid
    conn.execute("INSERT INTO b2b_point (login, point_id, created_at, author) VALUES ('shop1', ?, ?, 'owner')", (gid, NOW))
    conn.commit()
    a = card(conn, point_id=gid)
    finance.add_receipt(conn, TODAY, "point:%d" % gid, "5000", "", "", NOW, "owner", {"point:%d" % gid}, names)
    conn.commit()
    due = b2b_cash.owed_of(conn, "shop1")
    assert due and due["due"] == 5000
    before = kassa(conn)
    assign(owner, tok, [a])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, a))
    assert stop["kind"] == "b2b_point" and [s["key"] for s in stop["money"]["sources"]] == ["b2b_cash"]
    with pytest.raises(delivery.DeliveryError):
        delivery.take_money(conn, "drv1", stop, "6000", "cash", "", TODAY, NOW, "drv1", "owner", source="b2b_cash")
    delivery.take_money(conn, "drv1", stop, "3000", "cash", "", TODAY, NOW, "drv1", "owner", source="b2b_cash")
    assert b2b_cash.owed_of(conn, "shop1")["due"] == 2000 and mc.owed_of(conn, "drv1") == 3000
    assert kassa(conn) == before
    mc.add_handover(conn, "drv1", TODAY, "3000", "", NOW, "owner", TODAY)
    conn.commit()
    assert kassa(conn) == before + 3000 and mc.owed_of(conn, "drv1") == 0
    cid = conn.execute("SELECT id FROM b2b_cash WHERE via_driver = 'drv1'").fetchone()[0]
    with pytest.raises(b2b_cash.CashError):                                       # handed over already: not undone
        b2b_cash.undo(conn, "shop1", cid, NOW, "owner")


def test_a_b2b_client_debt_of_all_its_orders(tmp_path):
    """Клиент должен по двум заказам (один в рейсе): водитель забирает долг по обоим, сначала старый."""
    app, owner, tok, conn, point = setup(tmp_path)
    old = card(conn, role="done", point=point, b2b=True, total=3000)
    b = card(conn, point=point, b2b=True, total=10000)
    assign(owner, tok, [b])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    assert stop["money"]["due"] == 13000
    parts = delivery.take_money(conn, "drv1", stop, "5000", "cash", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    assert parts == [(old, 3000.0), (b, 2000.0)]
    assert bm.order_pay(conn, old)["due"] == 0 and bm.order_pay(conn, b)["due"] == 8000 and mc.owed_of(conn, "drv1") == 5000


def test_expenses_of_a_run(tmp_path):
    """Из собранных — не больше, чем на руках (долг водителя меньше); из своих — «Касса должна водителю»; расход в «Расходах» (общий),
    касса его не считает (деньги водителя); закрытый период — отказ; удалили в «Финансах» — долг вернулся."""
    app, owner, tok, conn, point = setup(tmp_path)
    b = card(conn, point=point, b2b=True)
    assign(owner, tok, [b])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    delivery.take_money(conn, "drv1", stop, "1000", "cash", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    before = kassa(conn)
    with pytest.raises(delivery.DeliveryError):
        delivery.add_expense(conn, "drv1", "fuel", "1500", "collected", "", TODAY, NOW, "drv1", "owner")
    d = as_user(app, conn, "drv1")
    post(d, "/driver/expense", "tok", token=token(d, "/driver/money"), amount="800", article="fuel", source="collected", comment="АЗС")
    assert mc.owed_of(conn, "drv1") == 200
    post(d, "/driver/expense", "tok", token=token(d, "/driver/money"), amount="500", article="parking", source="own")
    assert mc.owed_of(conn, "drv1") == -300
    assert "Касса должна вам" in d.get("/driver/money").get_data(as_text=True)
    rows = conn.execute("SELECT article, amount, wallet FROM finance_expense WHERE deleted_at = '' ORDER BY id").fetchall()
    assert rows == [("Бензин", 800.0, ""), ("Парковка", 500.0, "")]
    assert kassa(conn) == before
    eid = conn.execute("SELECT id FROM finance_expense WHERE article = 'Парковка'").fetchone()[0]
    finance.delete_expense(conn, eid, NOW, "owner")
    conn.commit()
    assert mc.owed_of(conn, "drv1") == 200
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at) VALUES ('2026-12-15', '2026-12-21', '{}', '2026-12-17')")
    conn.commit()
    with pytest.raises(delivery.DeliveryError):
        delivery.add_expense(conn, "drv1", "other", "100", "own", "", TODAY, NOW, "drv1", "owner")


def test_a_client_took_a_part_the_rest_in_the_car_then_on_oth(tmp_path):
    """Клиент взял 2 из 4: заказ «Выполнено» на 2 шт; остаток 2 шт — в машине («В машине», «Доставки», «Остатки по местам» — на
    водителе), не в «Нужно отвезти»; «Оставил на ОТХ точки» → заказ остатка на ОТХ точки с приездом 2 шт."""
    app, owner, tok, conn, point = setup(tmp_path)
    b = card(conn, role="moving", point=point, b2b=True, total=10000, pieces=4)
    assign(owner, tok, [b])
    d = as_user(app, conn, "drv1")
    row = first_row(conn, b)
    page = d.get("/driver/stop/%d" % row).get_data(as_text=True)
    assert "Клиент взял часть" in page
    item = orders.get_card(conn, b)["items"][0]["id"]
    post(d, "/driver/stop/%d/partial-issue" % row, "tok", token=token(d, "/driver/stop/%d" % row), row=str(row), dest="car",
         **{"qty_%d" % item: "2"})
    assert stage_of(conn, b) == "done" and orders.get_card(conn, b)["items"][0]["qty"] == 2
    rest = conn.execute("SELECT order_id, id FROM delivery WHERE status = 'car'").fetchone()
    assert rest is not None
    rest_id, car_row = rest
    rc = orders.get_card(conn, rest_id)
    assert rc["stage"]["code"] == "moving" and not rc.get("point_id") and rc["items"][0]["qty"] == 2
    assert rest_id not in {c["id"] for c in delivery.candidates(conn, TODAY)}
    assert "№%d" % rest_id in d.get("/driver/car").get_data(as_text=True)
    assert "В машинах у водителей" in owner.get("/deliveries").get_data(as_text=True)
    places = [r for r in stock_places.rows(conn, ["g1"]) if r["order_id"] == rest_id]
    assert [r["kind"] for r in places] == ["driver"] and "Водитель Один" in places[0]["place"]
    assert any(a["kind"] == "car" for a in delivery.alerts(conn, "2026-12-18"))
    assert post(owner, "/deliveries/%d/remove" % car_row, tok).status_code == 302
    assert delivery.row(conn, car_row)["removed_at"] == ""                         # a rest in the car is not taken off
    post(d, "/driver/car/%d/drop" % car_row, "tok", token=token(d, "/driver/car"), point=str(point))
    rc = orders.get_card(conn, rest_id)
    assert rc["stage"]["code"] == "oth" and rc["point_id"] == point
    assert conn.execute("SELECT point_id, pieces FROM order_arrival WHERE order_id = ?", (rest_id,)).fetchall() == [(point, 2)]
    assert delivery.in_car(conn, "drv1") == []


def test_a_client_took_a_part_the_rest_left_on_oth(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    other = conn.execute("INSERT INTO point (name, address) VALUES ('Бета', 'ул. Вторая, 2')").lastrowid
    conn.commit()
    b = card(conn, role="moving", point=point, b2b=True, total=10000, pieces=4)
    assign(owner, tok, [b])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    item = orders.get_card(conn, b)["items"][0]["id"]
    rest = delivery.partial_issue(conn, "drv1", stop, first_row(conn, b), {item: "3"}, "oth", other, NOW, "drv1")
    rc = orders.get_card(conn, rest)
    assert rc["stage"]["code"] == "oth" and rc["point_id"] == other and rc["items"][0]["qty"] == 1
    assert conn.execute("SELECT point_id, pieces FROM order_arrival WHERE order_id = ?", (rest,)).fetchall() == [(other, 1)]
    assert delivery.row(conn, first_row(conn, b))["status"] == "delivered"


def test_a_point_stop_unloaded_in_part(tmp_path):
    """Две позиции на точку, выгрузил одну: она «На точке», вторая — у водителя в машине (и в «Остатках по местам» на водителе)."""
    app, owner, tok, conn, point = setup(tmp_path)
    a = card(conn, role="moving", point_id=point)
    b = card(conn, role="moving", point_id=point)
    assign(owner, tok, [a, b])
    for cid in (a, b):
        delivery.mark_picked(conn, "drv1", [first_row(conn, cid)], NOW, "drv1")
    d = as_user(app, conn, "drv1")
    ra = first_row(conn, a)
    assert "Доставил отмеченные" in d.get("/driver/stop/%d" % ra).get_data(as_text=True)
    post(d, "/driver/stop/%d/delivered" % ra, "tok", token=token(d, "/driver/stop/%d" % ra), pick="1", row=[str(ra)])
    assert stage_of(conn, a) == "at_point" and stage_of(conn, b) == "moving"
    assert [r["order_id"] for r in delivery.in_car(conn, "drv1")] == [b]
    assert {r["kind"] for r in stock_places.rows(conn, ["g1"]) if r["order_id"] == b} == {"driver"}
    assert {r["kind"] for r in stock_places.rows(conn, ["g1"]) if r["order_id"] == a} == {"at_point"}


def test_money_before_equals_after_without_drivers_step2(tmp_path):
    """Без водителей: долги, касса, ДДС те же (новые колонки пустые, новых строк нет)."""
    app, owner, tok, conn, point = setup(tmp_path)
    finance.add_receipt(conn, TODAY, "pa", "1200", "", "", NOW, "owner", {"pa"}, names)
    finance.add_expense(conn, TODAY, "Бензин", "300", "", NOW, "owner")
    mc.add_handover(conn, "pa", TODAY, "200", "", NOW, "owner", TODAY)
    conn.commit()
    debts = mc.debtors(conn)
    assert [(x["key"], x["owed"]) for x in debts] == [("pa", 1000.0)]
    assert delivery.driver_ops(conn) == [] and delivery.ledger_rows(conn, "2026-12-01", "2026-12-31") == []
    assert [r for r in fl.entries(conn, "2026-12-01", "2026-12-31") if r["src"] == "handover"][0]["to"] == fl.COMMON


def test_a_driver_bound_to_a_participant_or_kassa_takes_nothing(tmp_path, monkeypatch):
    """Ревью 18.12: водитель, привязанный к кошельку участника или кассы, — деньги через него не записываются (иначе «Деление прибыли»
    посчитает их дважды)."""
    app, owner, tok, conn, point = setup(tmp_path)
    b = card(conn, point=point, b2b=True)
    assign(owner, tok, [b])
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    real = mc.roles

    def bound(c, main_login="owner"):
        out = real(c, main_login)
        out["drv1"] = dict(out.get("drv1") or {"key": "drv1", "label": "drv1", "wallet": "", "point_kind": False}, kind="person", member=1)
        return out
    monkeypatch.setattr(mc, "roles", bound)
    with pytest.raises(delivery.DeliveryError):
        delivery.take_money(conn, "drv1", stop, "100", "cash", "", TODAY, NOW, "drv1", "owner")
    with pytest.raises(delivery.DeliveryError):
        delivery.add_expense(conn, "drv1", "fuel", "100", "own", "", TODAY, NOW, "drv1", "owner")
    assert conn.execute("SELECT COUNT(*) FROM finance_expense").fetchone()[0] == 0


def test_the_alert_of_a_rest_goes_when_the_office_moved_it(tmp_path):
    """Остаток в машине офис сам перевёл (поставил точку / сменил этап) — тревога «Остаток в машине» уходит."""
    app, owner, tok, conn, point = setup(tmp_path)
    b = card(conn, role="moving", point=point, b2b=True, total=10000, pieces=4)
    assign(owner, tok, [b])
    d = as_user(app, conn, "drv1")
    row = first_row(conn, b)
    item = orders.get_card(conn, b)["items"][0]["id"]
    post(d, "/driver/stop/%d/partial-issue" % row, "tok", token=token(d, "/driver/stop/%d" % row), row=str(row), dest="car",
         **{"qty_%d" % item: "2"})
    rest_id = conn.execute("SELECT order_id FROM delivery WHERE status = 'car'").fetchone()[0]
    assert any(a["kind"] == "car" for a in delivery.alerts(conn, "2026-12-18"))
    conn.execute("UPDATE order_card SET point_id = ? WHERE id = ?", (point, rest_id))
    conn.commit()
    assert not any(a["kind"] == "car" for a in delivery.alerts(conn, "2026-12-18"))
