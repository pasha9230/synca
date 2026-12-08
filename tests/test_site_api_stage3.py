"""The API v1 of the site, stage 3: PATCH /orders/{id} (the name, the phone, the comment, the wish, the point — before the supplier only,
If-Match, never the lines), POST /clients (the client of a phone, the manager's name kept, nothing of the panel given back) and the
webhook offer.unavailable (a position of an open order of the site gone from the site's catalog). Synthetic data only."""
from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet

from helpers import make_offer
from test_site_api import NOW, call, world
from test_site_api_stage2 import _stage, body, fill, priced, three
from tires_sync import clients, orders, site_api, site_hooks, site_orders
from tires_sync.secretbox import SecretBox


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    from tires_sync import users
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def _order(w, monkeypatch, **kw):
    fill(w, three(), {}, monkeypatch)
    return call(w, "POST", "/orders", body(w, expectedTotal=priced(w), **kw)).get_json()["order"]


def _bells(conn):
    return [json.loads(r[0])["text"] for r in conn.execute("SELECT detail FROM audit WHERE action = 'staff_note' ORDER BY id")]


def test_the_client_changes_the_name_phone_comment_and_point_before_the_supplier(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    other = conn.execute("INSERT INTO point (name) VALUES ('Бета')").lastrowid
    conn.commit()
    order = _order(w, monkeypatch)
    oid, lines = order["id"], order["lines"]
    r = call(w, "PATCH", "/orders/%d" % oid, {"client": {"name": "Пётр Тестов", "phone": "8 900 555-77-88"}, "comment": "после обеда",
                                             "pointId": other, "wishDate": "2026-10-25"}, headers={"If-Match": str(order["version"])})
    assert r.status_code == 200, r.get_json()
    got = r.get_json()
    assert got["pendingManager"] is False and got["order"]["version"] == order["version"] + 1
    assert got["order"]["client"]["name"] == "Пётр Тестов" and got["order"]["pointId"] == other and got["order"]["comment"] == "после обеда"
    assert got["order"]["lines"] == lines                                     # the lines never change
    card = orders.get_card(conn, oid)
    assert card["client_name"] == "Пётр Тестов" and card["client_phone"] == "+79005557788" and card["point_id"] == other
    assert "Изменено клиентом на сайте 23.10: комментарий клиента: после обеда; пожелание по дате и времени: 2026-10-25" in card["comment"]
    assert "Самовывоз: Альфа" in card["comment"]                              # what was there stays
    assert any("Клиент изменил заказ с сайта №%d" % oid in t for t in _bells(conn))
    assert conn.execute("SELECT COUNT(*) FROM site_outbox").fetchone()[0] == 0  # the site has its answer: no webhook of its own change


def test_a_stale_version_a_placed_order_and_a_bad_body_are_refused(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    order = _order(w, monkeypatch)
    oid = order["id"]
    r = call(w, "PATCH", "/orders/%d" % oid, {"comment": "x"}, headers={"If-Match": "99"})
    assert r.status_code == 409 and r.get_json()["error"] == "version_conflict" and r.get_json()["current"]["id"] == oid
    assert call(w, "PATCH", "/orders/%d" % oid, {"lines": []}).status_code == 400            # the lines are not the site's to change
    assert call(w, "PATCH", "/orders/%d" % oid, {}).status_code == 400
    assert call(w, "PATCH", "/orders/%d" % oid, {"client": {"phone": "12"}}).status_code == 400
    assert call(w, "PATCH", "/orders/%d" % oid, {"pointId": 9999}).status_code == 400
    assert call(w, "PATCH", "/orders/%d" % oid, {"comment": "x"}, headers={"If-Match": "abc"}).status_code == 400
    assert call(w, "PATCH", "/orders/%d" % oid, {"wishDate": "завтра"}).status_code == 400
    orders.update_card(conn, oid, {"client_name": "Менеджер поправил"}, "2026-10-23T12:30:00", "owner")      # not yet seen by the site
    r = call(w, "PATCH", "/orders/%d" % oid, {"comment": "x"}, headers={"If-Match": str(order["version"])})
    assert r.status_code == 409 and r.get_json()["error"] == "version_conflict" and r.get_json()["current"]["version"] == order["version"] + 1
    assert call(w, "PATCH", "/orders/424242", {"comment": "x"}).status_code == 404
    orders.move_card(conn, oid, _stage(conn, "placed"), "2026-10-23T13:00:00", "owner", changes={"delivery_date": "2026-10-25"})
    before = orders.get_card(conn, oid)
    for _ in range(2):
        r = call(w, "PATCH", "/orders/%d" % oid, {"client": {"name": "Другой"}})
        assert r.status_code == 202 and r.get_json()["pendingManager"] is True and r.get_json()["order"]["status"] == "placed"
    after = orders.get_card(conn, oid)
    assert (after["client_name"], after["comment"]) == (before["client_name"], before["comment"])     # not applied after the supplier
    assert sum("хочет изменить заказ №%d" % oid in t for t in _bells(conn)) == 1                     # one row, however many tries


def test_a_delivery_order_keeps_its_way_and_a_repeat_key_answers_the_same(tmp_path, monkeypatch):
    w = world(tmp_path)
    order = _order(w, monkeypatch, way="delivery", pointId=None,
                   delivery={"city": "Санкт-Петербург", "street": "Тестовая", "house": "1", "recipient": "Иван Тестов", "recipientPhone": "+79005550123"})
    oid = order["id"]
    r = call(w, "PATCH", "/orders/%d" % oid, {"pointId": w["point"]})
    assert r.status_code == 400
    first = call(w, "PATCH", "/orders/%d" % oid, {"comment": "звонить"}, idem="p-1")
    again = call(w, "PATCH", "/orders/%d" % oid, {"comment": "звонить"}, idem="p-1")
    assert first.status_code == again.status_code == 200 and again.get_json()["order"]["version"] == first.get_json()["order"]["version"]
    assert orders.get_card(w["conn"], oid)["comment"].count("комментарий клиента: звонить") == 1


def test_a_test_order_changes_without_the_panel(tmp_path, monkeypatch):
    w = world(tmp_path)
    order = _order(w, monkeypatch, siteOrderId="T-9", test=True)
    r = call(w, "PATCH", "/orders/%d" % order["id"], {"client": {"name": "Тест Тестов"}}, headers={"If-Match": "1"})
    assert r.status_code == 200 and r.get_json()["order"]["client"]["name"] == "Тест Тестов" and r.get_json()["order"]["version"] == 2
    assert w["conn"].execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 0


# ---- POST /clients ---------------------------------------------------------------------------------------------------------------------

def test_a_client_is_made_once_per_phone_and_the_managers_name_is_kept(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    r = call(w, "POST", "/clients", {"name": "Анна Тестова", "phone": "+7 900 555-11-22", "email": "a@example.com"})
    assert r.status_code == 201
    got = r.get_json()
    assert got["created"] is True and got["client"]["phone"] == "+79005551122" and got["client"]["email"] == "a@example.com"
    cid = got["client"]["id"]
    assert clients.get_client(conn, cid)["name"] == "Анна Тестова"
    conn.execute("UPDATE client SET name = 'Анна (менеджер)', note = 'внутренняя заметка' WHERE id = ?", (cid,))
    conn.commit()
    again = call(w, "POST", "/clients", {"name": "Аня", "phone": "89005551122"})
    assert again.status_code == 200 and again.get_json() == {"client": {"id": cid, "name": "Аня", "phone": "+79005551122"}, "created": False}
    assert "менеджер" not in again.get_data(as_text=True) and "заметка" not in again.get_data(as_text=True)
    assert clients.get_client(conn, cid)["name"] == "Анна (менеджер)"
    assert conn.execute("SELECT COUNT(*) FROM client").fetchone()[0] == 1
    assert call(w, "POST", "/clients", {"name": "x", "phone": "123"}).status_code == 400
    assert call(w, "POST", "/clients", {"name": "x", "phone": "+79005551122"}, key="wrong").status_code == 403


# ---- offer.unavailable -----------------------------------------------------------------------------------------------------------------

def test_a_position_gone_from_the_site_tells_the_open_orders_holding_it(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    site_api.save_settings(conn, min_stock_text="2", on=True, to="", now=NOW, author="owner", hook_url="https://site.example.com/hook")
    site_hooks.issue_secret(conn, SecretBox(Fernet.generate_key()), NOW, "owner")
    open_one = _order(w, monkeypatch)["id"]
    placed = call(w, "POST", "/orders", body(w, siteOrderId="S-2", expectedTotal=priced(w))).get_json()["order"]["id"]
    orders.move_card(conn, placed, _stage(conn, "placed"), "2026-10-23T13:00:00", "owner", changes={"delivery_date": "2026-10-25"})
    site_orders.sync(conn, "2026-10-23T13:01:00")
    conn.execute("DELETE FROM site_outbox")
    conn.commit()
    low = three()
    low[0] = make_offer(goods_id="100", code="TS0", stock=1, base_price=5000.0)        # below the minimum of 2: gone from the site
    done = fill(w, low, {}, monkeypatch, now="2026-10-23T14:00:00")
    assert done["removed"] == 1
    events = [json.loads(r[0]) for r in conn.execute("SELECT body FROM site_outbox WHERE type = 'offer.unavailable'")]
    assert len(events) == 1 and events[0]["data"] == {"ids": ["100"], "orderIds": [open_one]}          # the placed one is the supplier's
    assert any("№%d: позиции больше нет" % open_one in t for t in _bells(conn))
    assert fill(w, low, {}, monkeypatch, now="2026-10-23T15:00:00")["removed"] == 0              # once per going
    assert conn.execute("SELECT COUNT(*) FROM site_outbox WHERE type = 'offer.unavailable'").fetchone()[0] == 1


def test_a_position_gone_with_no_order_sends_nothing(tmp_path, monkeypatch):
    w = world(tmp_path)
    fill(w, three(), {}, monkeypatch)
    fill(w, three()[:2], {}, monkeypatch)
    assert w["conn"].execute("SELECT COUNT(*) FROM audit WHERE action = 'site_offer_unavailable'").fetchone()[0] == 0


def test_a_long_comment_of_the_manager_is_never_cut(tmp_path, monkeypatch):
    w = world(tmp_path)
    oid = _order(w, monkeypatch)["id"]
    long = "М" * (orders.MAX_COMMENT - 100)
    orders.update_card(w["conn"], oid, {"comment": long}, "2026-10-23T12:30:00", "owner")
    assert call(w, "PATCH", "/orders/%d" % oid, {"comment": "К" * 500}).status_code == 200
    text = orders.get_card(w["conn"], oid)["comment"]
    assert text.startswith(long) and len(text) <= orders.MAX_COMMENT and text.endswith("…")


def test_the_same_phone_twice_at_once_makes_one_client(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    real = clients._by_phone
    calls = []

    def racing(c, phone):                     # the other request wrote the phone between the look and the write
        calls.append(phone)
        if len(calls) == 1:
            return None
        return real(c, phone)
    first = call(w, "POST", "/clients", {"name": "Первый", "phone": "+79005553344"}).get_json()["client"]["id"]
    monkeypatch.setattr(clients, "_by_phone", racing)
    again = call(w, "POST", "/clients", {"name": "Второй", "phone": "+79005553344"}).get_json()
    assert again["client"]["id"] == first and again["created"] is False
    assert conn.execute("SELECT COUNT(*) FROM client").fetchone()[0] == 1
