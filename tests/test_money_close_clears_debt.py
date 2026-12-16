"""Закрытие периода «Деления прибыли» гасит долг кассе за его дни (владелец 16.12.2026): принятое на карту, сданное и расходы участника
там уже учтены («на руках», «вернуть расходы»). Точки, не участники и держатель — без изменений. Данные вымышленные."""
from __future__ import annotations

import pytest

from tires_sync import finance_split as fs, money_cash as mc
from test_money_cash import DEC, NOW, debt, hand, receipt, world  # noqa: F401  (фикстура)
from test_money_card_expenses import expense, person


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    from tires_sync import users
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def close(conn, start, end):
    pid = fs.close_period(conn, start, end, NOW, "t")
    conn.commit()
    return pid


def test_without_closed_periods_the_debts_are_as_before(world):
    """Нет закрытых периодов — долг тот же, что по старой формуле (принял − сдал − расходы), «погашено» 0."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000)
    hand(conn, "petr", 1000)
    expense(conn, petr, 400)
    receipt(conn, "anna", 700)
    receipt(conn, "yunona", 2000)
    got = {d["key"]: d for d in mc.debtors(conn)}
    assert got["petr"]["owed"] == 1600 and got["anna"]["owed"] == 700 and got["yunona"]["owed"] == 2000
    assert all(d["cleared"] == 0 for d in got.values())
    assert all(o["src"] != "split_close" for d in got.values() for o in d["ops"])


def test_a_closed_period_pays_off_and_a_reopened_gives_back(world):
    """Пётр принял 3 000 (02.12), сдал 1 000 (03.12) — должен 2 000. Период 01–07.12 закрыт: «на руках» 2 000 вычтено из доли — долг 0.
    Закрытый период убран — долг 2 000 снова."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000, day="2026-12-02")
    hand(conn, "petr", 1000, day="2026-12-03")
    assert debt(conn, "petr") == 2000
    pid = close(conn, "2026-12-01", "2026-12-07")
    assert {p["id"]: p for p in fs.get_period(conn, pid)["result"]["people"]}[petr]["hand"] == 2000
    row = next(d for d in mc.debtors(conn) if d["key"] == "petr")
    assert row["owed"] == 0 and row["cleared"] == 2000
    line = next(o for o in row["ops"] if o["src"] == "split_close")
    assert line["what"].startswith("Погашено делением прибыли за 01.12.2026–07.12.2026") and line["amount"] == -2000
    receipt(conn, "petr", 500, day="2026-12-09")                         # после периода — снова долг
    assert debt(conn, "petr") == 500
    conn.execute("DELETE FROM finance_period WHERE id = ?", (pid,))     # «Отменить закрытие»: долг за период возвращается
    conn.commit()
    assert debt(conn, "petr") == 2500


def test_split_in_two_parts_counts_the_card_once(world):
    """Деление по частям: 01–07.12 (принял 3 000) и 08–14.12 (принял 1 000, расход 1 500). Было: после двух закрытий долг 2 500, хотя
    3 000 и 1 000 уже ушли в «на руках» — двойной счёт. Стало: долг 0; «на руках» частей 3 000 и 0, вернуть 500 — каждая сумма один раз."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "petr", 3000, day="2026-12-02")
    close(conn, "2026-12-01", "2026-12-07")
    assert debt(conn, "petr") == 0
    receipt(conn, "petr", 1000, day="2026-12-09")
    expense(conn, petr, 1500, day="2026-12-10")
    assert debt(conn, "petr") == -500                                     # касса должна ему 500 — вернут делением
    second = person(conn, petr, "2026-12-08", "2026-12-14")
    assert (second["hand"], second["back"]) == (0, 500)
    close(conn, "2026-12-08", "2026-12-14")
    row = next(d for d in mc.debtors(conn) if d["key"] == "petr")
    assert row["owed"] == 0 and row["cleared"] == 3000                    # «на руках» частей: 3 000 + 0 (1 000 закрыто расходом)
    assert [o["amount"] for o in row["ops"] if o["src"] == "split_close"] == [-3000]
    assert [o["amount"] for o in row["ops"] if o["src"] == "split"] == [-1000]       # зачтено из «на руках», 500 — «вернуть»
    # просмотр одной второй недели: долг на начало 0 (первая часть погашена)
    week = next(d for d in mc.debtors(conn, "2026-12-14", start="2026-12-08") if d["key"] == "petr")
    assert week["before"] == 0 and week["owed"] == 0


def test_points_non_participants_and_the_holder_are_not_paid_off(world):
    """Юнона (точка) и Анна (не участник раздела) приняли на карту в закрытом периоде — их долг остаётся; держатель — не должник."""
    conn, ids, petr, boss, keys = world
    receipt(conn, "yunona", 2000, day="2026-12-02")
    receipt(conn, "anna", 700, day="2026-12-02")
    receipt(conn, "boss", 900, day="2026-12-02")
    close(conn, "2026-12-01", "2026-12-07")
    got = {d["key"]: d for d in mc.debtors(conn)}
    assert got["yunona"]["owed"] == 2000 and got["anna"]["owed"] == 700
    assert got["yunona"]["cleared"] == got["anna"]["cleared"] == 0
    assert "boss" not in got


def test_a_point_bound_to_a_participant_is_paid_off(world):
    """Юнона вручную привязана к кошельку Петра (#284): её 5 000 на карту в делении — «на руках» Петра; закрытие гасит и её долг (ревью)."""
    from tires_sync import finance_recipients as fr
    conn, ids, petr, boss, keys = world
    fr.save(conn, [{"key": "yunona", "wallet": "m:%d" % petr}], "owner", NOW, "t")
    conn.commit()
    receipt(conn, "yunona", 5000, day="2026-12-02")
    assert debt(conn, "yunona") == 5000
    pid = close(conn, "2026-12-01", "2026-12-07")
    assert {p["id"]: p for p in fs.get_period(conn, pid)["result"]["people"]}[petr]["hand"] == 5000
    assert debt(conn, "yunona") == 0


def test_the_page_shows_the_paid_off_line(tmp_path, monkeypatch):
    from panel_helpers import login
    from test_finance import app_of
    from test_recipient_auto_wallet import setup
    app, conn = app_of(tmp_path)
    monkeypatch.setattr(fs, "panel_data", lambda conn, start, end, skip: {"accounts": {}, "points": {}})
    ids, petr, keys = setup(conn)
    receipt(conn, "petr", 1000, day="2026-12-02")
    close(conn, "2026-12-01", "2026-12-07")
    owner = app.test_client()
    login(owner)
    page = owner.get("/finance/money?from=2026-12-01&to=2026-12-31").get_data(as_text=True)
    assert "Погашено делением прибыли за 01.12.2026–07.12.2026" in page and "погашено делением прибыли" in page
    assert "data-debt-cleared" in page
