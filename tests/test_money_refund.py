"""«Вернули клиенту» (the owner 2026-12-16, money_refund): the client's money on a card for an order cancelled, deleted, returned to the
supplier (or more than sold) given back — the debt of the one who took it lessens (or Касса, from Касса); in ДДС the client's money going
back (no expense: the split's profit is the same); never more than may be given back; a closed period refuses. Made-up names and sums."""
from __future__ import annotations

import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_dds as fd, finance_ledger as fl, finance_split as fs, money_cash as mc, money_refund as mr, users
from test_finance_dds import order, receipt as raw_receipt
from test_money_cash import DEC, NOW, TODAY, cheap_hashes, debt, receipt, wallets, world  # noqa: F401  (fixtures)


def refund(conn, oid, key, amount, from_kassa=False, day="2026-12-08"):
    rid = mr.add_refund(conn, oid, key, day, str(amount), from_kassa, "", NOW, "t", TODAY)
    conn.commit()
    return rid


def hand_of(conn, member):
    return {p["id"]: p for p in fs.compute(conn, *DEC)["people"]}.get(member, {"hand": 0})["hand"]


def kassa_after(conn):
    return mc.kassa(conn, *DEC)["after"]


def money_total(conn):
    return round(sum(v for w, v in wallets(conn).items() if fl.is_money(w)), 2)


def test_without_refunds_nothing_changes_and_an_order_in_work_gives_nothing(world):
    """Нет возвратов — долги, касса, ДДС как были; заказ в работе (предоплата) — вернуть нечего, отказ."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="placed")
    order(conn, 2, sale=10000)
    receipt(conn, "petr", 3000, order_id=1)
    receipt(conn, "yunona", 2000, order_id=2)
    was = (debt(conn, "petr"), debt(conn, "yunona"), kassa_after(conn), money_total(conn), hand_of(conn, petr))
    assert was == (3000, 2000, 8000, 13000, 3000)
    assert mr.open_sums(conn) == []                                       # 1 — в работе, 2 — продан на всю сумму
    with pytest.raises(finance.FinanceError, match="нечего возвращать"):
        mr.add_refund(conn, 1, "petr", "2026-12-08", "100", False, "", NOW, "t", TODAY)
    assert (debt(conn, "petr"), debt(conn, "yunona"), kassa_after(conn), money_total(conn), hand_of(conn, petr)) == was


def test_a_cancelled_order_given_back_by_the_one_who_took_it(world):
    """Пётр принял на карту 3 000 по заказу, заказ отменили; вернул клиенту 1 000: долг 3 000 → 2 000, «на руках» 2 000, касса та же,
    в ДДС «приход» −1 000 из его кошелька; прибыль раздела та же; запись в журнале заказа и в раскрытии строки «Должны кассе»."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 3000, order_id=1)
    item = mr.open_sums(conn)[0]
    assert (item["order_id"], item["receiver"], item["available"], item["why"]) == (1, "petr", 3000, "заказ отменён")
    shown = mr.preview(conn, 1, "petr", "1000", False)
    assert (shown["was"], shown["will"], shown["from_kassa"]) == (3000, 2000, False)
    net_before, kassa_before, money_before = fs.compute(conn, *DEC)["total"]["net"], kassa_after(conn), money_total(conn)
    refund(conn, 1, "petr", 1000)
    assert debt(conn, "petr") == 2000 and hand_of(conn, petr) == 2000
    assert kassa_after(conn) == kassa_before and money_total(conn) == money_before - 1000
    assert fs.compute(conn, *DEC)["total"]["net"] == net_before
    rows = [r for r in fl.entries(conn, *DEC) if r["src"] == "refund"]
    assert [(r["kind"], r["amount"], r["to"], r["article"]) for r in rows] == [("income", -1000, "m:%d" % petr, "Вернули клиенту")]
    d = next(d for d in mc.debtors(conn) if d["key"] == "petr")
    assert d["refunded"] == 1000 and any(o["src"] == "refund" and "заказ №1" in o["what"] for o in d["ops"])
    assert any("Вернули клиенту" in e[0] for e in conn.execute("SELECT text FROM order_event WHERE order_id = 1"))
    assert mr.open_sums(conn)[0]["available"] == 2000


def test_never_more_than_taken(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="return")
    receipt(conn, "petr", 3000, order_id=1)
    with pytest.raises(finance.FinanceError, match="Больше, чем можно вернуть"):
        mr.add_refund(conn, 1, "petr", "2026-12-08", "3000.50", False, "", NOW, "t", TODAY)
    refund(conn, 1, "petr", 2500)
    with pytest.raises(finance.FinanceError, match="Больше, чем можно вернуть"):
        mr.add_refund(conn, 1, "petr", "2026-12-08", "600", False, "", NOW, "t", TODAY)
    refund(conn, 1, "petr", 500)
    with pytest.raises(finance.FinanceError, match="нечего возвращать"):
        mr.add_refund(conn, 1, "petr", "2026-12-08", "1", False, "", NOW, "t", TODAY)
    with pytest.raises(finance.FinanceError, match="нечего возвращать"):
        mr.add_refund(conn, 1, "anna", "2026-12-08", "1", False, "", NOW, "t", TODAY)     # Анна по заказу ничего не принимала
    assert debt(conn, "petr") == 0


def test_the_days_and_a_closed_period(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 3000, order_id=1)
    with pytest.raises(finance.FinanceError, match="не позже"):
        mr.add_refund(conn, 1, "petr", "2026-12-20", "100", False, "", NOW, "t", TODAY)
    with pytest.raises(finance.FinanceError, match="начинается"):
        mr.add_refund(conn, 1, "petr", "2026-11-20", "100", False, "", NOW, "t", TODAY)
    rid = refund(conn, 1, "petr", 500, day="2026-12-06")
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-07', '{}', ?, 'owner')", (NOW,))
    conn.commit()
    with pytest.raises(finance.FinanceError, match="закрыт"):
        mr.add_refund(conn, 1, "petr", "2026-12-06", "100", False, "", NOW, "t", TODAY)
    with pytest.raises(finance.FinanceError, match="закрыт"):
        mr.cancel_refund(conn, rid, NOW, "t")
    refund(conn, 1, "petr", 100, day="2026-12-09")                         # открытый день — можно
    assert mr.open_sums(conn)[0]["available"] == 2400


def test_the_holder_gives_back_from_kassa(world):
    """Держатель кассы принял 4 000 по удалённому заказу (в кассе); вернули 4 000 — касса 4 000 → 0 («Вернули клиентам (из кассы)»)."""
    conn, ids, petr, boss, keys = world
    raw_receipt(conn, 77, 4000, day="2026-12-05", login_name="boss")        # заказа №77 нет в базе — удалён после перевода
    assert kassa_after(conn) == 4000
    item = mr.open_sums(conn)[0]
    assert item["why"] == "заказ удалён" and item["kind"] == "kassa"
    shown = mr.preview(conn, 77, "boss", "4000", False)
    assert shown["from_kassa"] and (shown["was"], shown["will"]) == (4000, 0)
    refund(conn, 77, "boss", 4000)
    k = mc.kassa(conn, *DEC)
    assert k["after"] == 0 and {l["key"]: l["amount"] for l in k["lines"]}[mc.OUT_REFUND] == -4000
    assert mr.refunds(conn)[0]["from_kassa"] == 1
    assert hand_of(conn, boss) == 0


def test_a_point_and_from_kassa_for_a_debtor(world):
    """Юнона приняла 2 000 по заказу, вернувшемуся поставщику: вернула сама 500 — её долг 1 500, касса та же; вернули из кассы 1 000 —
    касса −1 000, долг Юноны тот же (1 500)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="return")
    receipt(conn, "yunona", 2000, order_id=1)
    k0 = kassa_after(conn)
    refund(conn, 1, "yunona", 500)
    assert debt(conn, "yunona") == 1500 and kassa_after(conn) == k0
    refund(conn, 1, "yunona", 1000, from_kassa=True)
    assert debt(conn, "yunona") == 1500 and kassa_after(conn) == k0 - 1000
    rows = {r["from_kassa"]: r["to"] for r in fl.entries(conn, *DEC) if r["src"] == "refund"}
    assert rows == {False: fl.POINTS, True: fl.COMMON}


def test_a_partial_sale_gives_back_the_rest_once(world):
    """Пётр принял 10 000, продали на 6 000: лишнее 4 000. Вернул 4 000 — долг 6 000, «на руках» 6 000; в ДДС нет «переплаты» и нет
    наличных за этот заказ; прибыль раздела та же (без задвоения)."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=6000)
    receipt(conn, "petr", 10000, order_id=1)
    assert [o["order_id"] for o in fd.wanted(conn)["overpaid"]] == [1]
    item = mr.open_sums(conn)[0]
    assert (item["available"], item["sold"]) == (4000, 6000)
    net = fs.compute(conn, *DEC)["total"]["net"]
    refund(conn, 1, "petr", 4000)
    assert debt(conn, "petr") == 6000 and hand_of(conn, petr) == 6000
    got = fd.wanted(conn)
    assert got["overpaid"] == [] and "o:1:cash" not in got["rows"]
    assert fs.compute(conn, *DEC)["total"]["net"] == net
    assert mr.open_sums(conn) == []


def test_cancel_gives_the_debt_back(world):
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 3000, order_id=1)
    rid = refund(conn, 1, "petr", 3000)
    assert debt(conn, "petr") == 0
    mr.cancel_refund(conn, rid, NOW, "t")
    conn.commit()
    assert debt(conn, "petr") == 3000 and hand_of(conn, petr) == 3000
    with pytest.raises(finance.FinanceError, match="уже отменена"):
        mr.cancel_refund(conn, rid, NOW, "t")


def test_the_page_the_confirmation_and_the_function(tmp_path):
    """Только администратор по умолчанию: партнёр видит без кнопок, его POST — 403; администратор: «Дальше» — «было → станет», запись
    только после «Подтвердить»; в карточке заказа — ссылка «Вернули клиенту»."""
    from test_finance import app_of, as_user
    app, conn = app_of(tmp_path)
    users.add_user(conn, "anna", "длинный-пароль-1", NOW, role="chats", display_name="Анна")
    conn.commit()
    order(conn, 5, code="cancel")
    receipt(conn, "anna", 500, day="2026-11-29", order_id=5)
    part = as_user(app, conn, "part", "partner")
    page = part.get("/finance/money/refund?order=5").get_data(as_text=True)
    assert "№5" in page and "data-refund-form" not in page
    assert part.post("/finance/money/refund", data={"csrf": "tok", "order_id": "5", "receiver": "anna", "amount": "500",
                                                    "day": "2026-11-29", "confirm": "1"}).status_code == 403
    owner = app.test_client()
    tok = login(owner)
    assert "data-refund-open-link" in owner.get("/finance/money").get_data(as_text=True)
    card = owner.get("/orders/5").get_data(as_text=True)
    assert "data-card-refund-open" in card and "/finance/money/refund?order=5" in card
    page = owner.get("/finance/money/refund?receiver=anna").get_data(as_text=True)
    assert "data-refund-form" in page
    shown = owner.post("/finance/money/refund", data={"csrf": tok, "order_id": "5", "receiver": "anna", "amount": "200", "day": "2026-11-29",
                                                      "from_kassa": "0", "back_order": "5"}).get_data(as_text=True)
    assert "data-refund-confirm" in shown and "500,00" in shown.replace(" ", " ").replace(" ", "") or "500" in shown
    assert mr.refunds(conn) == [] and debt(conn, "anna") == 500
    post(owner, "/finance/money/refund", tok, order_id="5", receiver="anna", amount="200", day="2026-11-29", from_kassa="0", confirm="1",
         back_order="5")
    assert debt(conn, "anna") == 300
    assert "data-card-refunds" in owner.get("/orders/5").get_data(as_text=True)


def test_review_305_a_transfer_is_never_cut_below_what_was_given_back(world):
    """Ревью #305: перевод, по которому вернули клиенту, нельзя удалить или уменьшить ниже возвращённого — сначала «Отменить»."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, code="cancel")
    receipt(conn, "petr", 5000, order_id=1)
    rid = finance.list_receipts(conn, "2026-12-01", "2026-12-31")[0]["id"]
    names = lambda key: key                                                  # noqa: E731
    refund(conn, 1, "petr", 4000)
    with pytest.raises(finance.FinanceError, match="Сначала отмените"):
        finance.delete_receipt(conn, rid, NOW, "t", names)
    conn.rollback()
    with pytest.raises(finance.FinanceError, match="Сначала отмените"):
        finance.update_receipt(conn, rid, "2026-12-05", "petr", "3000", "1", "", NOW, "t", {"petr"}, names)
    conn.rollback()
    finance.update_receipt(conn, rid, "2026-12-05", "petr", "4000", "1", "", NOW, "t", {"petr"}, names)    # не ниже возвращённого — можно
    conn.commit()
    assert debt(conn, "petr") == 0


def test_review_305_a_partial_issue_with_its_rest_in_work_and_the_preview_limit(world):
    """Ревью #305: у заказа частичной выдачи остаток ещё в работе — лишнее на карте = предоплата остатка, вернуть нельзя; «Дальше» с
    суммой больше доступной — отказ сразу."""
    conn, ids, petr, boss, keys = world
    order(conn, 1, sale=6000)
    order(conn, 2, code="at_point")                                   # остаток в работе («На ОТХ» — уже не в работе, 2026-12-16)
    receipt(conn, "petr", 10000, order_id=1)
    conn.execute("INSERT INTO app_state (key, value) VALUES ('partial_rest:2', '{\"from\": 1}')")
    conn.commit()
    assert mr.open_sums(conn) == []
    conn.execute("UPDATE order_card SET stage_id = (SELECT stage_id FROM order_card WHERE id = 1) WHERE id = 2")
    conn.commit()
    assert mr.open_sums(conn)[0]["available"] == 4000
    with pytest.raises(finance.FinanceError, match="Больше, чем можно вернуть"):
        mr.preview(conn, 1, "petr", "4500", False)
