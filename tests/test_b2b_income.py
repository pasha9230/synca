"""«Выдача» and «Доход» of a B2B client's panel (routes_shop_b2b, the owner 2026-12-10): shown only when switched on in the card; the
presses are «Рабочее место»'s (the order moves, one press per token, another's order 404); the fee of the issue is the point's own
(order_report via point_payouts), «К начислению» until the chain ends; the figures of «Бонусы» and «KPI» come from the settings."""
from __future__ import annotations

import re

import pytest

from panel_helpers import post
from test_shop import page
from test_b2b_money import make
from test_vk_commands import _card
from tires_sync import b2b_methods as bmeth, b2b_program as bp, orders, point_payouts, users

NOW = "2026-12-10T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def _today(monkeypatch, day="2026-12-10"):
    from tires_sync.panel import routes_shop_b2b
    monkeypatch.setattr(routes_shop_b2b, "local_iso", lambda: day + "T12:00:00")


def pickup(conn, fee="100"):
    orders.ensure_pipeline(conn, NOW)
    bmeth.save(conn, "buyer", {"issues": "1", "fee": fee}, "2026-12-01", NOW, "owner")
    return bmeth.point_of(conn, "buyer")


def token(html, card, action):
    found = re.search(r'action="/shop/issue/%d/%s".*?name="token" value="([0-9a-f]{24})"' % (card, action), html, re.S)
    assert found, (card, action)
    return found.group(1)


def test_nothing_while_switched_off(tmp_path):
    app, buyer, conn = make(tmp_path)
    assert buyer.get("/shop/issue").status_code == 404 and buyer.get("/shop/income").status_code == 404
    html = page(buyer, "/shop")
    assert 'href="/shop/issue"' not in html and 'href="/shop/income"' not in html


def test_the_client_gives_out_and_earns_its_fee(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    card = _card(conn, pid, code="moving")
    html = page(buyer, "/shop/issue?tab=moving")
    assert "Татьяна" in html and "Nokian" in html and "5000" not in re.sub(r"5000100", "", html)     # no money of the order
    tok = token(html, card, "arrived")
    assert post(buyer, "/shop/issue/%d/arrived" % card, "tok", token=tok, tab="moving").status_code == 302
    assert orders.get_card(conn, card)["stage"]["code"] == "at_point"
    assert post(buyer, "/shop/issue/%d/arrived" % card, "tok", token=tok, tab="moving").status_code == 302      # the same press again: nothing
    income = page(buyer, "/shop/income")
    assert "К начислению" in income and "100" in income and "400" in income
    html = page(buyer, "/shop/issue?tab=here")
    tok = token(html, card, "issued")
    post(buyer, "/shop/issue/%d/issued" % card, "tok", token=tok, tab="here")                     # without «Да, выдал»: nothing
    assert orders.get_card(conn, card)["stage"]["code"] == "at_point"
    post(buyer, "/shop/issue/%d/issued" % card, "tok", token=tok, tab="here", confirm="yes")
    assert orders.get_card(conn, card)["stage"]["code"] == "done"
    owed = point_payouts.balance(conn, pid, "2026-12-10")
    assert owed["issue"] == 400                                                                    # 4 tyres × 100 ₽, once
    assert "№ " in page(buyer, "/shop/income") and "к выплате" in page(buyer, "/shop/income")


def test_the_menu_shows_issue_and_income_when_switched_on(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pickup(conn)
    html = page(buyer, "/shop")
    assert 'href="/shop/issue"' in html and 'href="/shop/income"' in html
    cab = page(buyer, "/shop/profile")
    assert "data-cabinet-extra" in cab and "/shop/income" in cab


def test_the_office_reason_is_not_the_clients(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pid = pickup(conn)
    card = _card(conn, pid, code="at_point")
    html = page(buyer, "/shop/issue?tab=here")
    assert "не передала статус" not in html
    tok = token(html, card, "refuse")
    post(buyer, "/shop/issue/%d/refuse" % card, "tok", token=tok, tab="here", reason="other", other="Точка не передала статус")
    post(buyer, "/shop/issue/%d/refuse" % card, "tok", token=tok, tab="here", reason="status")
    assert orders.get_card(conn, card)["stage"]["code"] == "at_point"


def test_another_points_order_is_not_the_clients(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    pickup(conn)
    other = conn.execute("SELECT id FROM point WHERE id NOT IN (SELECT point_id FROM b2b_point) LIMIT 1").fetchone()[0]
    card = _card(conn, other, code="at_point")
    assert "Татьяна" not in page(buyer, "/shop/issue?tab=here")
    assert post(buyer, "/shop/issue/%d/issued" % card, "tok", token="a" * 24, confirm="yes").status_code == 404
    assert orders.get_card(conn, card)["stage"]["code"] == "at_point"


def test_bonus_and_kpi_tabs_from_the_settings(tmp_path, monkeypatch):
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    bp.set_models(conn, "buyer", {"hands": "1"}, NOW, "owner")
    html = page(buyer, "/shop/income")
    assert "Бонусы" in html and "100 ₽" in html and "250 ₽" in html and 'href="/shop/income?tab=income"' not in html
    store_on = {"on": "1"}
    s = bp.settings(conn)
    s.update(store_on and {"on": True})
    from tires_sync import store
    import json
    store.set_state(conn, bp.SETTINGS_KEY, json.dumps(s))
    kpi = page(buyer, "/shop/income?tab=kpi")
    assert "Ваш уровень" in kpi and "Флагман" in kpi and "от 20 заказов или 72 шин" in kpi
