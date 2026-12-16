"""Расход участника из денег, принятых на карту, уменьшает его долг кассе (владелец 16.12.2026): долг = принял − сдал − такие расходы;
в «Делении прибыли» такой расход сначала уменьшает «на руках», сверх — «вернуть расходы»; итог человека тот же. Данные вымышленные."""
from __future__ import annotations

import pytest

from tires_sync import finance, finance_split as fs, money_cash as mc
from test_money_cash import DEC, NOW, TODAY, debt, hand, receipt, world  # noqa: F401  (фикстура)


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    from tires_sync import users
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def expense(conn, member, amount, day="2026-12-08", article="Реклама", wallet=None):
    finance.add_expense(conn, day, article, str(amount), "", NOW, "t", wallet=wallet if wallet is not None else "m:%d" % member)
    conn.commit()


def person(conn, member_id, start=DEC[0], end=DEC[1]):
    return {p["id"]: p for p in fs.compute(conn, start, end)["people"]}[member_id]


def was(monkeypatch, conn, fn):
    """«Было»: то же без нового правила (расходы из денег на карте не учитываются в долге)."""
    with monkeypatch.context() as m:
        m.setattr(mc, "card_expenses", lambda *a, **k: [])
        return fn()


def test_an_expense_lessens_the_debt_and_the_hands_the_result_is_the_same(world, monkeypatch):
    """Пётр принял на карту 3 000, сдал 1 000, оплатил рекламу 500 из своих: было — должен 2 000, «на руках» 2 000, вернуть 500;
    стало — должен 1 500, «на руках» 1 500, вернуть 0; итог деления прибыли тот же."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000)
    hand(conn, "petr", 1000)
    expense(conn, petr, 500)
    before_debt = was(monkeypatch, conn, lambda: debt(conn, "petr"))
    before = was(monkeypatch, conn, lambda: person(conn, petr))
    assert before_debt == 2000 and before["hand"] == 2000 and before["back"] == 500
    after = person(conn, petr)
    assert debt(conn, "petr") == 1500
    assert after["hand"] == 1500 and after["back"] == 0 and after["paid"] == before["paid"] == 500
    assert after["result"] == before["result"]
    row = next(d for d in mc.debtors(conn) if d["key"] == "petr")
    assert row["spent"] == 500 and any(o["src"] == "expense" and o["amount"] == -500 and o["what"].startswith("Расход: Реклама")
                                       for o in row["ops"])


def test_an_expense_above_the_debt_is_paid_back(world, monkeypatch):
    """Принял 2 000, оплатил расходы 2 600: долг −600 (касса должна ему), «на руках» 0, вернуть расходы 600; итог тот же."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 2000)
    expense(conn, petr, 2600)
    before = was(monkeypatch, conn, lambda: person(conn, petr))
    after = person(conn, petr)
    assert debt(conn, "petr") == -600
    assert (after["hand"], after["back"]) == (0, 600) and (before["hand"], before["back"]) == (2000, 2600)
    assert after["result"] == before["result"]
    with pytest.raises(mc.CashError):                              # ничего не должен — «Сдал в кассу» не принимается
        hand(conn, "petr", 1)


def test_other_expenses_and_the_holder_do_not_change(world, monkeypatch):
    """Расход из «Общей кассы», расход держателя из своих, расход Петра до 27.11 — долг и деление прибыли как раньше."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000)
    receipt(conn, "boss", 1000)
    expense(conn, petr, 300, wallet="common")
    expense(conn, boss, 400)
    expense(conn, petr, 200, day="2026-11-20")
    for start in (DEC[0], "2026-11-01"):
        before = was(monkeypatch, conn, lambda: (debt(conn, "petr"), person(conn, petr, start), person(conn, boss, start)))
        assert (debt(conn, "petr"), person(conn, petr, start), person(conn, boss, start)) == before
    assert debt(conn, "petr") == 3000


def test_a_closed_period_is_not_touched(world, monkeypatch):
    """Период 01–07.12 закрыт до правила #300: его расход 500 там уже «вернуть расходы», принятое 3 000 — «на руках». Закрытые цифры те
    же. С 16.12 закрытие гасит долг: было — должен 3 000 (и снова 3 000 «на руках» уже вычтено в делении — двойной счёт), стало — 0."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000, day="2026-12-02")
    expense(conn, petr, 500, day="2026-12-03")
    pid = was(monkeypatch, conn, lambda: fs.close_period(conn, "2026-12-01", "2026-12-07", NOW, "t"))
    conn.commit()
    stored = fs.get_period(conn, pid)["result"]
    assert {p["id"]: p for p in stored["people"]}[petr]["hand"] == 3000
    assert debt(conn, "petr") == 0
    assert fs.get_period(conn, pid)["result"] == stored
    expense(conn, petr, 700, day="2026-12-09")
    assert debt(conn, "petr") == -700                                     # было 2 300; стало: касса должна ему 700
    assert person(conn, petr, "2026-12-08", DEC[1])["back"] == 700        # в открытом периоде нет принятого на карту — вернуть


def test_a_period_closed_by_the_rule_keeps_the_debt_lessened(world):
    """Период 01–07.12 закрыт уже по правилу #300: «на руках» в акте 2 100 (3 000 − 500 − 400). Было: долг 2 100 после закрытия; стало:
    закрытие гасит его — 0, в раскрытии «Расходы из денег на карте» −900 и «Погашено делением прибыли за 01.12.2026–07.12.2026» −2 100."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000, day="2026-12-02")
    expense(conn, petr, 500, day="2026-12-03")
    expense(conn, petr, 400, day="2026-12-05")
    assert debt(conn, "petr") == 2100
    pid = fs.close_period(conn, "2026-12-01", "2026-12-07", NOW, "t")
    conn.commit()
    p = {x["id"]: x for x in fs.get_period(conn, pid)["result"]["people"]}[petr]
    assert (p["hand"], p["back"]) == (2100, 0)
    assert debt(conn, "petr") == 0
    row = next(d for d in mc.debtors(conn) if d["key"] == "petr")
    assert [o["amount"] for o in row["ops"] if o["src"] == "split"] == [-900]
    assert [(o["amount"], o["day"]) for o in row["ops"] if o["src"] == "split_close"] == [(-2100, "2026-12-07")]
    assert row["cleared"] == p["hand"] == 2100


def test_a_points_payout_the_accrual_replaces_is_not_counted(world, monkeypatch):
    """«Выплата точкам» из своих в днях, где начисление точкам считается само, в делении прибыли не учитывается — и долг не уменьшает."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000)
    expense(conn, petr, 600, article=fs.POINTS_ARTICLE)
    assert debt(conn, "petr") == 3000
    assert person(conn, petr)["hand"] == was(monkeypatch, conn, lambda: person(conn, petr))["hand"] == 3000


def test_the_page_shows_the_expense_in_the_debt(tmp_path):
    from panel_helpers import login
    from test_finance import app_of
    from test_recipient_auto_wallet import setup
    app, conn = app_of(tmp_path)
    ids, petr, keys = setup(conn)
    receipt(conn, "petr", 1000)
    expense(conn, petr, 1300, article="Связь")
    owner = app.test_client()
    login(owner)
    page = owner.get("/finance/money?from=2026-12-01&to=2026-12-31").get_data(as_text=True)
    assert "Расход: Связь" in page and "оплатил расходы" in page and "Касса должна ему (вернуть расходы)" in page
