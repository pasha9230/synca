"""«Финансы → Деньги» (the owner 2026-12-15, money_cash): one Касса; a transfer on the card of anybody but the holder of the assets is his
debt to Касса until «Сдал в кассу»; «на руках» of the split = taken − handed over, the holder's card is Касса; the supplier's debt for ОТХ
apart; the settings. «Было → станет» on made-up data: only what the model describes changes. The names and the sums are made up."""
from __future__ import annotations

import json

import pytest
from panel_helpers import login, make_app, post

from tires_sync import finance, finance_dds as fd, finance_ledger as fl, finance_recipients as fr, finance_split as fs, money_cash as mc, users
from test_finance_dds import order
from test_recipient_auto_wallet import db, setup

NOW = "2026-12-14T12:00:00"
TODAY = "2026-12-14"
DEC = ("2026-12-01", "2026-12-31")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Пётр — партнёр (логин petr), Хозяин — держатель активов (логин boss), Анна — оператор, точки Юнона (вход yunona) и Янино, B2B-партнёр."""
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {}, "points": {}})
    conn = db(tmp_path)
    ids, petr, keys = setup(conn)
    users.add_user(conn, "boss", "длинный-пароль-1", NOW, role="owner", display_name="Хозяин")
    boss = fs.add_member(conn, "Хозяин", "holder", NOW, "t")
    conn.execute("UPDATE split_member SET logins = ? WHERE id = ?", (json.dumps(["boss"]), boss))
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    conn.commit()
    keys["boss"] = "boss"
    return conn, ids, petr, boss, keys


def receipt(conn, key, amount, day="2026-12-05", order_id=""):
    names = fr.label_fn(conn, "owner")
    finance.add_receipt(conn, day, key, str(amount), str(order_id), "", NOW, "t", {key}, names)
    conn.commit()


def hand(conn, key, amount, day="2026-12-06"):
    mc.add_handover(conn, key, day, str(amount), "", NOW, "t", TODAY)
    conn.commit()


def debt(conn, key):
    return {d["key"]: d["owed"] for d in mc.debtors(conn)}.get(key, 0.0)


def wallets(conn):
    return {w["key"]: w["end"] for w in fl.dds(conn, *DEC)["wallets"]}


def test_who_is_who(world):
    conn, ids, petr, boss, keys = world
    got = {k: r["kind"] for k, r in mc.roles(conn).items()}
    assert got["boss"] == "kassa" and got["petr"] == "person" and got["anna"] == "person"
    assert got["yunona"] == "point" and got[keys["yanino"]] == "point" and got[keys["b2b"]] == "b2b"


def test_cash_at_our_point_is_kassa_and_a_point_card_is_its_debt(world):
    """Заказ 10 000 продан на Точке-1, из них 2 000 клиент перевёл на карту Юноны: касса 8 000, Юнона должна 2 000; сдала 1 500 — касса
    9 500, должна 500. Кошельки ДДС: перевод на карту точки там же, где был; сдача — перевод в «Общую кассу», «Итого деньги» то же."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=10000)
    receipt(conn, "yunona", 2000, order_id=1)
    before = wallets(conn)
    k = mc.kassa(conn, *DEC)
    assert k["after"] == 8000 and debt(conn, "yunona") == 2000
    assert {l["key"]: l["amount"] for l in k["lines"]}[mc.IN_CASH] == 8000
    hand(conn, "yunona", 1500)
    assert mc.kassa(conn, *DEC)["after"] == 9500 and debt(conn, "yunona") == 500
    after = wallets(conn)
    assert after[fl.COMMON] == before.get(fl.COMMON, 0) + 1500 and after[fl.POINTS] == before[fl.POINTS] - 1500
    assert sum(v for w, v in after.items() if fl.is_money(w)) == sum(v for w, v in before.items() if fl.is_money(w))


def test_a_person_owes_until_he_hands_over_and_his_hands_in_the_split(world):
    """Пётр принял на карту 3 000 — должен 3 000, касса не меняется; сдал 1 000 — касса +1 000, «на руках» в делении прибыли 2 000
    (было бы 3 000 — двойной счёт). Анна (не участник) — тоже должна."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000)
    receipt(conn, "anna", 700)
    assert mc.kassa(conn, *DEC)["after"] == 0
    assert debt(conn, "petr") == 3000 and debt(conn, "anna") == 700
    people = {p["id"]: p for p in fs.compute(conn, *DEC)["people"]}
    assert people[petr]["hand"] == 3000
    hand(conn, "petr", 1000)
    hand(conn, "anna", 700)
    assert mc.kassa(conn, *DEC)["after"] == 1700 and debt(conn, "petr") == 2000 and debt(conn, "anna") == 0
    assert {p["id"]: p for p in fs.compute(conn, *DEC)["people"]}[petr]["hand"] == 2000
    rows = [r for r in fl.entries(conn, *DEC) if r["src"] == "handover"]
    assert {(r["from"], r["to"], r["amount"]) for r in rows} == {("m:%d" % petr, fl.COMMON, 1000), (fl.NONE, fl.COMMON, 700)}


def test_the_holders_card_is_kassa_never_on_his_hands(world):
    conn, ids, petr, boss, keys = world
    receipt(conn, "boss", 4000)
    k = mc.kassa(conn, *DEC)
    assert k["after"] == 4000 and k["card"] == 4000 and debt(conn, "boss") == 0
    assert {p["id"]: p for p in fs.compute(conn, *DEC)["people"]}.get(boss, {"hand": 0})["hand"] == 0


def test_the_start_is_27_11_inclusive(world):
    """Остаток кассы 0 — на начало 27.11; заказ, выполненный 27.11, и перевод на карту Юноны 28.11 — в учёте (касса и долг точки);
    26.11 — нет. «Точки с 01.12» — только выплаты точкам."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=5000, day="2026-11-27")
    order(conn, 2, sale=3000, day="2026-11-26")
    receipt(conn, "yunona", 900, day="2026-11-28", order_id=1)
    k = mc.kassa(conn, "2026-11-27", "2026-12-31")
    assert k["before"] == 0 and k["after"] == 4100
    assert {l["key"]: l["amount"] for l in k["lines"]}[mc.IN_CASH] == 4100
    assert debt(conn, "yunona") == 900


def test_the_refusals(world):
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 1000)
    with pytest.raises(finance.FinanceError, match="Больше"):
        mc.add_handover(conn, "petr", "2026-12-06", "1500", "", NOW, "t", TODAY)
    with pytest.raises(finance.FinanceError, match="не позже"):
        mc.add_handover(conn, "petr", "2026-12-20", "100", "", NOW, "t", TODAY)
    with pytest.raises(finance.FinanceError, match="Получено"):
        mc.add_handover(conn, keys["b2b"], "2026-12-06", "100", "", NOW, "t", TODAY)
    with pytest.raises(finance.FinanceError, match="должен кассе"):
        mc.add_handover(conn, "boss", "2026-12-06", "100", "", NOW, "t", TODAY)
    hand(conn, "petr", 400)
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-07', '{}', ?, 'owner')", (NOW,))
    conn.commit()
    with pytest.raises(finance.FinanceError, match="закрыт"):
        mc.add_handover(conn, "petr", "2026-12-06", "100", "", NOW, "t", TODAY)
    hid = mc.handovers(conn)[0]["id"]
    with pytest.raises(finance.FinanceError, match="закрыт"):
        mc.cancel_handover(conn, hid, NOW, "t")
    assert debt(conn, "petr") == 0                    # 16.12: закрытый период погасил долг 600 (он в «на руках» деления прибыли)
    with pytest.raises(finance.FinanceError, match="ничего не должен"):
        mc.add_handover(conn, "petr", "2026-12-09", "600", "", NOW, "t", TODAY)
    receipt(conn, "petr", 600, day="2026-12-08")
    mc.add_handover(conn, "petr", "2026-12-09", "600", "", NOW, "t", TODAY)
    assert debt(conn, "petr") == 0


def test_cancel_gives_the_debt_back(world):
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 1000)
    hand(conn, "petr", 1000)
    mc.cancel_handover(conn, mc.handovers(conn)[0]["id"], NOW, "t")
    conn.commit()
    assert debt(conn, "petr") == 1000 and mc.kassa(conn, *DEC)["after"] == 0
    assert any(e["action"] == "handover_undo" for e in finance.list_events(conn) if e["kind"] == "money")


def test_the_supplier_debt_for_oth_apart_and_the_prepayment_off_by_default(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=10000, cost=7000)
    s = mc.supplier(conn)
    assert s["oth"] == 0 and s["prepay"] is None and s["prepay_on"] is False and s["spent"] == 7000
    mc.save_settings(conn, {"supplier_prepay": "1", "start_balance": "0"}, NOW, "t")
    fl.add(conn, {"day": "2026-12-02", "amount": "20000", "kind": "transfer", "article": "Оплата поставщику", "from": fl.COMMON,
                  "to": fl.SUPPLIER, "account": "", "order": "", "comment": ""}, NOW, "t")
    conn.commit()
    s = mc.supplier(conn)
    assert s["prepay"] == 13000
    k = mc.kassa(conn, *DEC)
    assert {l["key"]: l["amount"] for l in k["lines"]}[mc.OUT_SUPPLIER] == -20000


def test_the_settings_and_the_start_balance(world):
    conn, ids, petr, boss, keys = world
    assert mc.settings(conn)["start"] == "2026-11-27" and mc.settings(conn)["points_from"] == "2026-12-01"
    assert mc.save_settings(conn, {"start_balance": "50 000"}, NOW, "t")
    conn.commit()
    assert mc.kassa(conn, *DEC)["after"] == 50000
    assert any("остаток кассы" in e["text"] for e in finance.list_events(conn) if e["kind"] == "money")
    assert all(w["key"] != mc.BANK for w in fl.wallets(conn))
    mc.save_settings(conn, {"bank": "1"}, NOW, "t")
    assert any(w["key"] == mc.BANK for w in fl.wallets(conn))


def test_the_page_and_the_function(tmp_path):
    """«Сдал в кассу» — только администратор по умолчанию: партнёр видит страницу без кнопки, его POST — 403; администратор отмечает."""
    from test_finance import app_of, as_user
    app, conn = app_of(tmp_path)
    users.add_user(conn, "anna", "длинный-пароль-1", NOW, role="chats", display_name="Анна")
    conn.commit()
    receipt(conn, "anna", 500, day="2026-11-29")
    part = as_user(app, conn, "part", "partner")
    page = part.get("/finance/money").get_data(as_text=True)
    assert "Анна" in page and "data-handover-form" not in page
    assert part.post("/finance/money/handover", data={"csrf": "tok", "receiver": "anna", "amount": "500", "day": "2026-11-29"}).status_code == 403
    owner = app.test_client()
    tok = login(owner)
    page = owner.get("/finance/money").get_data(as_text=True)
    assert "data-handover-form" in page
    post(owner, "/finance/money/handover", tok, receiver="anna", amount="500", day="2026-11-29")
    assert debt(conn, "anna") == 0


def test_review_296_a_hand_over_before_the_transfer_and_a_repeated_press_are_refused(world):
    """Ревью #296: «Сдал» датой раньше перевода — отказ; повторное нажатие сверх долга — отказ, записано одно «Сдал»."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 1000, day="2026-12-05")
    with pytest.raises(finance.FinanceError, match="ничего не должен"):
        mc.add_handover(conn, "petr", "2026-12-04", "1000", "", NOW, "t", TODAY)
    hand(conn, "petr", 1000)
    with pytest.raises(finance.FinanceError, match="ничего не должен"):
        hand(conn, "petr", 1000)
    assert len(mc.handovers(conn)) == 1 and debt(conn, "petr") == 0


def test_review_296_a_b2b_receipt_into_a_wallet_out_of_the_kassa_is_not_kassa(world):
    """Ревью #296: «Получено» от B2B-партнёра в кошелёк участника не держателя — не приход кассы; в «Общую кассу» — приход."""
    from tires_sync import b2b_cash
    conn, ids, petr, boss, keys = world
    start, end = "2026-12-01", "2026-12-31"
    receipt(conn, keys["b2b"], 1000)                                              # a transfer on the partner's card: its debt, not Касса
    before = mc.kassa(conn, start, end, NOW, "owner")["after"]
    b2b_cash.receive(conn, "shop1", "700", "m:%d" % petr, "2026-12-06", "", NOW, "t")
    assert mc.kassa(conn, start, end, NOW, "owner")["after"] == before          # into the partner Пётр's wallet: never Касса
    b2b_cash.receive(conn, "shop1", "300", fl.COMMON, "2026-12-06", "", NOW, "t")
    assert mc.kassa(conn, start, end, NOW, "owner")["after"] == before + 300
