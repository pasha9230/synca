"""ДДС, ошибки разбора 2026-12-15 (данные вымышленные): закрытие периода не переносит деньги точек в «Не указан»; «Сняли с кассы» уходит
из кошелька наличных настроек ДДС; предоплата наличными у B2B-партнёра входит в его «Наличные за выдачу»."""
from __future__ import annotations

import pytest

from tires_sync import b2b_cash, finance_dds as fd, finance_ledger as fl, orders, point_cash, users
from test_finance_dds import base, order, DEC, NOW
from test_recipient_auto_wallet import db as rdb, setup as rsetup, receipts as rreceipts, to_wallet


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def _close(conn, closed_at):
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES "
                 "('2026-12-01', '2026-12-07', '{}', ?, 'owner')", (closed_at,))
    conn.commit()


def test_closing_a_period_keeps_the_card_money_of_the_points_where_it_was(tmp_path):
    """Перевод на карту точки 05.12 лежит в «Наличные у точек»; закрыли неделю 15.12 — остался там же (было: ушёл в «Не указан»)."""
    conn = rdb(tmp_path)
    _ids, _mid, keys = rsetup(conn)
    rreceipts(conn, keys, day="2026-12-05")
    before = to_wallet(conn)
    ends = {w["key"]: w["end"] for w in fl.dds(conn, *DEC)["wallets"]}
    _close(conn, "2026-12-15T10:00:00")
    assert to_wallet(conn) == before and before["yunona"] == fl.POINTS
    assert {w["key"]: w["end"] for w in fl.dds(conn, *DEC)["wallets"]} == ends


def test_a_period_closed_before_the_wallet_by_kind_stays_as_it_was(tmp_path):
    conn = rdb(tmp_path)
    _ids, _mid, keys = rsetup(conn)
    rreceipts(conn, keys, day="2026-12-05")
    _close(conn, "2026-12-10T10:00:00")
    assert to_wallet(conn)["yunona"] == fl.NONE


def test_a_withdrawal_of_a_point_leaves_the_cash_wallet_of_the_settings(tmp_path, monkeypatch):
    """Наличные точек ведутся в «Общей кассе» (настройка ДДС): точка сняла 300 — из «Общей кассы», «Наличные у точек» не уходят в минус."""
    conn, *_ = base(tmp_path, monkeypatch)
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    pid = conn.execute("SELECT id FROM point WHERE name = 'Точка-1'").fetchone()[0]
    conn.commit()
    order(conn, 1, sale=10000)
    monkeypatch.setattr(point_cash, "OVER", 300.0)          # a withdrawal before the point is owed: the rule of before 2026-12-27
    point_cash.add(conn, pid, "2026-12-04", 300, "", NOW, "owner", "2026-12-04")
    conn.commit()
    assert {w["key"]: w["end"] for w in fl.dds(conn, *DEC)["wallets"]}["points"] == 9700                  # default: as before
    fd.save_settings(conn, {"auto_from": "2026-12-01", "cash_wallet": fl.COMMON, "tk_wallet": "none", "prepay_wallet": "none",
                            "cash_days": "7", "supplier_auto": "1"}, NOW, "t")
    conn.commit()
    w = {w["key"]: w["end"] for w in fl.dds(conn, *DEC)["wallets"]}
    assert (w["common"], w["points"]) == (9700, 0)


def test_a_cash_prepayment_left_at_the_partner_is_in_its_debt(tmp_path, monkeypatch):
    """Покупатель оставил партнёру 5 000 наличными предоплатой, при выдаче доплатил 15 000: партнёр должен 20 000 (было 15 000)."""
    from test_b2b_money import make
    from test_b2b_income import _today, pickup
    import test_vk_commands
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    real = test_vk_commands._card

    def with_prepay(conn_, pid_, code="at_point"):
        card = real(conn_, pid_, code=code)
        conn_.execute("UPDATE order_card SET prepay = 1, prepay_amount = 5000, created_at = '2026-12-05T10:00:00' WHERE id = ?", (card,))
        conn_.execute("INSERT INTO order_prepay (order_id, way, full, updated_at, updated_by) VALUES (?, 'cash', 0, ?, 'o')", (card, NOW))
        conn_.commit()
        return card
    from panel_helpers import post
    from test_shop import page
    from test_b2b_income import token
    card = with_prepay(conn, pid)
    tok = token(page(buyer, "/shop/issue?tab=here"), card, "issued")
    post(buyer, "/shop/issue/%d/issued" % card, "tok", token=tok, tab="here", confirm="yes", rest_paid="yes")
    assert orders.get_card(conn, card)["stage"]["code"] == "done"
    rows = [r for r in fd.wanted(conn)["rows"].values() if r["order_id"] == card and r["kind"] == "income"]
    assert sorted(r["amount"] for r in rows) == [5000, 15000]
    due = b2b_cash.owed_of(conn, "buyer")
    assert (due["cash"], due["due"]) == (20000, 20000)


def test_closing_a_period_keeps_a_withdrawal_in_the_cash_wallet_of_the_settings(tmp_path, monkeypatch):
    conn, *_ = base(tmp_path, monkeypatch)
    conn.execute("INSERT INTO point (name) VALUES ('Точка-1')")
    pid = conn.execute("SELECT id FROM point WHERE name = 'Точка-1'").fetchone()[0]
    conn.commit()
    fd.save_settings(conn, {"auto_from": "2026-12-01", "cash_wallet": fl.COMMON, "tk_wallet": "none", "prepay_wallet": "none",
                            "cash_days": "7", "supplier_auto": "1"}, NOW, "t")
    order(conn, 1, sale=10000)
    monkeypatch.setattr(point_cash, "OVER", 300.0)          # a withdrawal before the point is owed: the rule of before 2026-12-27
    point_cash.add(conn, pid, "2026-12-04", 300, "", NOW, "owner", "2026-12-04")
    conn.commit()
    _close(conn, "2026-12-20T10:00:00")
    w = {w["key"]: w["end"] for w in fl.dds(conn, *DEC)["wallets"]}
    assert (w["common"], w["points"]) == (9700, 0)
