"""The API v1 of the site, stage 2 (site_catalog, site_orders, site_hooks): the catalog (the minimal stock, the exact stock of the supplier and
of the points, the pages, the rev, the changes and removed), the offers and the points; the orders (made as the catalog of the clients,
409 price_changed / out_of_stock, Idempotency-Key, the same siteOrderId, a test order never in the panel, the cancel before the supplier
only, the statuses for the buyer with their moments, the version and the rev); the webhooks (nothing without the address, the signature,
the tries again, «не дошло» with one task). Synthetic data only; no request leaves the test (the transport is a fake)."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime

import pytest

from helpers import make_offer
from test_site_api import NOW, call, world
from tires_sync import oth_stock, orders, site_api, site_catalog, site_hooks, site_orders, store
from tires_sync.secretbox import SecretBox
from tires_sync.settings_store import active_settings

from cryptography.fernet import Fernet


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    from tires_sync import users
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def fill(w, offers, at_points=None, monkeypatch=None, now=NOW, unavailable=()):
    if monkeypatch is not None:
        monkeypatch.setattr(oth_stock, "by_point", lambda conn: dict(at_points or {}))
    conn = w["conn"]
    items = site_catalog.build(conn, offers, active_settings(conn), None, None, now[:10])
    return site_catalog.refresh(conn, items, now, unavailable)


def three():
    return [make_offer(goods_id=str(100 + i), code="TS%d" % i, stock=10, base_price=5000.0 + i) for i in range(3)]


# ---- the catalog ----------------------------------------------------------------------------------------------------------------------

def test_the_catalog_keeps_the_minimum_gives_exact_stock_and_never_the_purchase(tmp_path, monkeypatch):
    w = world(tmp_path)
    offers = [make_offer(goods_id="1", stock=1), make_offer(goods_id="2", stock=1), make_offer(goods_id="3", stock=37)]
    fill(w, offers, {("2", w["point"]): 3}, monkeypatch)
    items = call(w, "GET", "/catalog").get_json()["items"]
    assert [i["id"] for i in items] == ["2", "3"]                      # «1»: 1 piece in all, below the default 2
    two = items[0]["offer"]
    assert two["totalQty"] == 4 and {"kind": "supplier", "qty": 1} in two["stock"]
    assert {"kind": "point", "pointId": w["point"], "qty": 3, "readyDate": NOW[:10]} in two["stock"]
    assert items[1]["offer"]["totalQty"] == 37 and items[1]["offer"]["price"] > 0
    assert "5000" not in json.dumps(items) and "base_price" not in json.dumps(items)
    site_api.save_settings(w["conn"], min_stock_text="5", on=True, to="", now=NOW, author="owner")
    fill(w, offers, {("2", w["point"]): 3}, monkeypatch)
    assert [i["id"] for i in call(w, "GET", "/catalog").get_json()["items"]] == ["3"]


def test_the_rev_grows_only_with_a_change_and_the_changes_bring_removed(tmp_path, monkeypatch):
    w = world(tmp_path)
    assert fill(w, three(), {}, monkeypatch)["rev"] == 1
    assert fill(w, three(), {}, monkeypatch) == {"rev": 1, "changed": 0, "removed": 0}
    dearer = three()
    dearer[1] = make_offer(goods_id="101", code="TS1", stock=10, base_price=9000.0)
    done = fill(w, dearer[:2], {}, monkeypatch)                         # 101 dearer, 102 gone
    assert done == {"rev": 2, "changed": 1, "removed": 1}
    r = call(w, "GET", "/catalog/changes?since_rev=1").get_json()
    assert [i["id"] for i in r["items"]] == ["101"] and r["removed"] == ["102"] and r["rev"] == 2 and r["items"][0]["rev"] == 2
    assert call(w, "GET", "/catalog/changes").status_code == 400
    assert call(w, "GET", "/catalog/102").status_code == 404 and call(w, "GET", "/catalog/100").get_json()["rev"] == 1
    assert call(w, "GET", "/health").get_json()["rev"] == 2
    assert fill(w, [], {}, monkeypatch).get("skipped")                  # an empty load never empties the catalog
    assert fill(w, [make_offer(goods_id="s2-1", stock=9)], {}, monkeypatch, unavailable=(1,))["removed"] == 0   # supplier 1 not read


def test_the_pages_the_offers_and_the_points(tmp_path, monkeypatch):
    w = world(tmp_path)
    fill(w, three(), {}, monkeypatch)
    first = call(w, "GET", "/catalog?limit=2").get_json()
    assert [i["id"] for i in first["items"]] == ["100", "101"] and first["nextCursor"] == "101"
    second = call(w, "GET", "/catalog?limit=2&cursor=" + first["nextCursor"]).get_json()
    assert [i["id"] for i in second["items"]] == ["102"] and second["nextCursor"] is None
    assert call(w, "GET", "/catalog?limit=501").status_code == 400
    offers = call(w, "GET", "/offers?ids=102,nope,100").get_json()
    assert [o["id"] for o in offers] == ["102", "100"]
    assert call(w, "GET", "/offers?ids=" + ",".join(str(i) for i in range(201))).status_code == 400
    w["conn"].execute("INSERT INTO point (name, webmim_address_id, where_text) VALUES ('Тест-точка', '', '')")
    w["conn"].commit()
    pts = call(w, "GET", "/points").get_json()
    assert [p["name"] for p in pts] == ["Альфа"] and pts[0]["pickup"] is False and pts[0]["site"]["slotMinutes"] == 60


# ---- the orders -----------------------------------------------------------------------------------------------------------------------

def body(w, **kw):
    data = {"siteOrderId": "S-1", "lines": [{"goodsId": "100", "qty": 4}], "expectedTotal": 0, "client": {"name": "Иван Тестов", "phone": "+79005550123"},
            "way": "point", "pointId": w["point"], "comment": "позвоните", "withMounting": True}
    data.update(kw)
    return data


def priced(w):
    return call(w, "GET", "/catalog/100").get_json()["offer"]["price"] * 4


def test_an_order_is_made_as_the_catalog_of_the_clients_and_repeats_answer_the_same(tmp_path, monkeypatch):
    w = world(tmp_path)
    fill(w, three(), {}, monkeypatch)
    total = priced(w)
    r = call(w, "POST", "/orders", body(w, expectedTotal=total + 50), idem="k-0")
    assert r.status_code == 409 and r.get_json()["error"] == "price_changed" and r.get_json()["offers"][0]["id"] == "100"
    r = call(w, "POST", "/orders", body(w, expectedTotal=total * 3, lines=[{"goodsId": "100", "qty": 12}]))
    assert r.status_code == 409 and r.get_json()["error"] == "out_of_stock"
    assert call(w, "POST", "/orders", body(w, lines=[{"goodsId": "nope", "qty": 1}])).get_json()["error"] == "out_of_stock"
    r = call(w, "POST", "/orders", body(w, expectedTotal=total), idem="k-1")
    assert r.status_code == 201
    order = r.get_json()["order"]
    assert r.get_json()["replayed"] is False
    assert order["status"] == "accepted" and order["version"] == 1 and order["total"] == total and order["siteOrderId"] == "S-1"
    assert order["history"] == [{"status": "accepted", "at": order["createdAt"]}] and order["statusAt"] == order["createdAt"]
    conn = w["conn"]
    card = orders.get_card(conn, order["id"])
    assert card["source"] == "site" and card["stage"]["code"] == "new" and card["items"][0]["sale_unit"] == total / 4
    assert card["items"][0]["supplier_price"] == 5000.0 and "Самовывоз: Альфа" in card["comment"] and "С шиномонтажом" in card["comment"]
    assert conn.execute("SELECT COUNT(*) FROM webmim_create").fetchone()[0] == 0                # nothing goes to the supplier by itself
    again = call(w, "POST", "/orders", body(w, expectedTotal=total), idem="k-1")
    assert again.status_code == 201 and again.get_json()["replayed"] is True and again.get_json()["order"]["id"] == order["id"]
    other_key = call(w, "POST", "/orders", body(w, expectedTotal=total), idem="k-2")
    assert other_key.status_code == 200 and other_key.get_json()["replayed"] is True and other_key.get_json()["order"]["id"] == order["id"]
    assert call(w, "POST", "/orders", body(w, expectedTotal=total + 1), idem="k-1").status_code == 422
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1
    assert call(w, "POST", "/orders/quote", {"lines": [{"goodsId": "100", "qty": 4}]}).get_json()["total"] == total


def test_a_test_order_is_never_an_order_of_the_panel(tmp_path, monkeypatch):
    w = world(tmp_path)
    fill(w, three(), {}, monkeypatch)
    r = call(w, "POST", "/orders", body(w, siteOrderId="T-1", expectedTotal=priced(w), test=True))
    order = r.get_json()["order"]
    assert r.status_code == 201 and order["id"] < 0 and order["test"] is True
    assert w["conn"].execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 0
    assert call(w, "GET", "/orders/%d" % order["id"]).get_json()["siteOrderId"] == "T-1"
    cancelled = call(w, "POST", "/orders/%d/cancel" % order["id"], {"reason": "проверка"}).get_json()["order"]
    assert cancelled["status"] == "cancelled" and cancelled["version"] == 2


def _stage(conn, code):
    return orders.role_stage(conn, code)["id"]


def test_the_statuses_for_the_buyer_their_moments_the_version_and_the_changes(tmp_path, monkeypatch):
    w = world(tmp_path)
    fill(w, three(), {}, monkeypatch)
    oid = call(w, "POST", "/orders", body(w, expectedTotal=priced(w))).get_json()["order"]["id"]
    conn = w["conn"]
    start = call(w, "GET", "/orders/changes?since_rev=0").get_json()
    assert [o["id"] for o in start["orders"]] == [oid] and start["rev"] >= 1
    orders.move_card(conn, oid, _stage(conn, "placed"), "2026-10-23T13:00:00", "owner", changes={"delivery_date": "2026-10-25"})
    orders.move_card(conn, oid, _stage(conn, "moving"), "2026-10-23T14:00:00", "owner")
    seen = call(w, "GET", "/orders/%d" % oid).get_json()
    assert seen["status"] == "placed" and seen["stage"]["code"] == "moving" and seen["statusAt"] == "2026-10-23T14:00:00+03:00"
    assert seen["supplierPlaced"] is True and seen["cancellable"] is False
    orders.move_card(conn, oid, _stage(conn, "at_point"), "2026-10-24T10:00:00", "owner")
    assert site_orders.sync(conn, "2026-10-24T10:01:00") == 1
    seen = call(w, "GET", "/orders/%d" % oid).get_json()
    assert seen["status"] == "ready" and [h["status"] for h in seen["history"]] == ["accepted", "placed", "ready"]
    assert seen["history"][-1]["at"] == "2026-10-24T10:00:00+03:00" and seen["version"] == 3
    later = call(w, "GET", "/orders/changes?since_rev=%d" % start["rev"]).get_json()
    assert [o["version"] for o in later["orders"]] == [3] and later["rev"] > start["rev"]
    assert call(w, "GET", "/orders/changes?since_rev=%d" % later["rev"]).get_json()["orders"] == []
    assert site_orders.sync(conn, "2026-10-24T10:02:00") == 0                  # nothing changed: the version stays
    r = call(w, "POST", "/orders/%d/cancel" % oid, {"reason": "передумал"})
    assert r.status_code == 409 and r.get_json()["error"] == "in_work"
    assert call(w, "GET", "/orders/999").status_code == 404


def test_the_client_cancels_before_the_supplier(tmp_path, monkeypatch):
    w = world(tmp_path)
    fill(w, three(), {}, monkeypatch)
    oid = call(w, "POST", "/orders", body(w, expectedTotal=priced(w))).get_json()["order"]["id"]
    r = call(w, "POST", "/orders/%d/cancel" % oid, {"reason": "передумал"})
    order = r.get_json()["order"]
    assert r.status_code == 200 and order["status"] == "cancelled" and "отменил клиент" in order["cancelReason"]
    assert orders.get_card(w["conn"], oid)["stage"]["code"] == "cancel"
    assert call(w, "POST", "/orders/%d/cancel" % oid, {}).get_json()["order"]["status"] == "cancelled"
    assert call(w, "POST", "/orders/12345/cancel", {}).status_code == 404


# ---- the webhooks ---------------------------------------------------------------------------------------------------------------------

class Site:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, Exception):
            raise answer
        return answer, {}, b""


def test_no_address_no_webhook(tmp_path, monkeypatch):
    w = world(tmp_path)
    fill(w, three(), {}, monkeypatch)
    oid = call(w, "POST", "/orders", body(w, expectedTotal=priced(w))).get_json()["order"]["id"]
    orders.move_card(w["conn"], oid, _stage(w["conn"], "cancel"), "2026-10-23T13:00:00", "owner", changes={"cancel_reason": "другое: тест"})
    site_orders.sync(w["conn"], "2026-10-23T13:01:00")
    assert w["conn"].execute("SELECT COUNT(*) FROM site_outbox").fetchone()[0] == 0
    box = SecretBox(Fernet.generate_key())
    assert site_hooks.flush(w["conn"], box, Site([]), NOW, lambda: 1700000000) == {"sent": 0, "failed": 0, "retry": 0}


def test_a_webhook_is_signed_tried_again_and_told_when_it_never_comes(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    box = SecretBox(Fernet.generate_key())
    site_api.save_settings(conn, min_stock_text="2", on=True, to="", now=NOW, author="owner", hook_url="https://site.example.com/hook")
    secret = site_hooks.issue_secret(conn, box, NOW, "owner")
    fill(w, three(), {}, monkeypatch)                                       # a catalog.changed ping
    oid = call(w, "POST", "/orders", body(w, expectedTotal=priced(w))).get_json()["order"]["id"]
    orders.move_card(conn, oid, _stage(conn, "cancel"), "2026-10-23T13:00:00", "owner", changes={"cancel_reason": "другое: тест"})
    assert site_orders.sync(conn, "2026-10-23T13:01:00") == 1
    kinds = [r[0] for r in conn.execute("SELECT type FROM site_outbox ORDER BY id")]
    assert kinds == ["catalog.changed", "order.cancelled"]
    site = Site([200, 200])
    assert site_hooks.flush(conn, box, site, "2026-10-23T13:02:00", lambda: 1700000000)["sent"] == 2
    _m, url, headers, raw = site.calls[1]
    want = hmac.new(secret.encode(), b"1700000000." + raw, hashlib.sha256).hexdigest()
    assert url == "https://site.example.com/hook" and headers["X-TS-Signature"] == "t=1700000000,v1=" + want
    event = json.loads(raw)
    assert headers["X-TS-Event-Id"] == event["id"] and event["type"] == "order.cancelled" and event["data"]["id"] == oid
    assert event["data"]["version"] == 2 and event["data"]["status"] == "cancelled"
    site_hooks.enqueue(conn, "catalog.changed", {"rev": 9, "changed": 1, "removed": 0}, "2026-10-23T14:00:00")
    clock = datetime.fromisoformat("2026-10-23T14:00:00")
    failing = Site([OSError("down")] * 10)
    for step in range(7):
        due = conn.execute("SELECT next_at FROM site_outbox WHERE status = 'pending'").fetchone()[0]
        assert site_hooks.flush(conn, box, failing, due, lambda: 1700000000)["sent"] == 0
        if step == 0:
            assert due == clock.isoformat() and conn.execute("SELECT next_at FROM site_outbox WHERE status = 'pending'").fetchone()[0] == "2026-10-23T14:01:00"
    row = conn.execute("SELECT status, attempts FROM site_outbox ORDER BY id DESC LIMIT 1").fetchone()
    assert row == ("failed", 7) and len(failing.calls) == 7
    assert conn.execute("SELECT COUNT(*) FROM callback_task WHERE title LIKE 'Сайт не получил%'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'site_hook_failed'").fetchone()[0] == 1
    site_hooks._task(conn, "catalog.changed", "HTTP 500", "2026-10-25T10:00:00")              # one open task at a time
    assert conn.execute("SELECT COUNT(*) FROM callback_task WHERE title LIKE 'Сайт не получил%'").fetchone()[0] == 1


def test_the_page_keeps_an_https_address_and_shows_the_secret_once(tmp_path):
    w = world(tmp_path)
    with pytest.raises(ValueError):
        site_hooks.clean_url("http://site.example.com/hook")
    from panel_helpers import post
    r = post(w["owner"], "/connections/site", "tok", min_stock="2", callbacks="1", to="", hook_url="https://site.example.com/h")
    assert r.status_code == 302 and site_hooks.url(w["conn"]) == "https://site.example.com/h"
    w["app"].config["SECRET_BOX"] = SecretBox(Fernet.generate_key())
    page = post(w["owner"], "/connections/site/hook-secret", "tok").get_data(as_text=True)
    assert "data-site-secret" in page and site_hooks.has_secret(w["conn"])
    assert "data-site-secret" not in w["owner"].get("/connections/site").get_data(as_text=True)


@pytest.mark.parametrize("bad", ["https://localhost/h", "https://127.0.0.1/h", "https://10.0.0.5/h", "https://192.168.1.2:8443/h",
                                 "https://169.254.169.254/latest", "https://[::1]/h", "https://intranet/h", "https://panel.internal/h",
                                 "https://name@site.example.com/h", "https://site.example.com:99999/h"])
def test_the_webhook_address_is_never_inside_the_server_network(bad):
    with pytest.raises(ValueError):
        site_hooks.clean_url(bad)
    assert site_hooks.clean_url("https://site.example.com:8443/hook") == "https://site.example.com:8443/hook"


def test_no_secret_or_too_many_waiting_queues_nothing(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    site_api.save_settings(conn, min_stock_text="2", on=True, to="", now=NOW, author="owner", hook_url="https://site.example.com/hook")
    assert site_hooks.enqueue(conn, "catalog.changed", {"rev": 1}, NOW) is None                  # no secret: nothing could be signed
    site_hooks.issue_secret(conn, SecretBox(Fernet.generate_key()), NOW, "owner")
    monkeypatch.setattr(site_hooks, "PENDING_MAX", 2)
    assert site_hooks.enqueue(conn, "catalog.changed", {"rev": 1}, NOW) and site_hooks.enqueue(conn, "catalog.changed", {"rev": 2}, NOW)
    assert site_hooks.enqueue(conn, "catalog.changed", {"rev": 3}, NOW) is None and site_hooks.pending(conn) == 2


def test_points_never_send_the_managers_name_or_phone():
    """A person's data (the manager of a point) is not sent to the site until the owner says so (2026-12-07)."""
    import inspect
    from tires_sync import site_catalog
    src = inspect.getsource(site_catalog.points)
    assert '"managerName": ""' in src and 'phone = ""' in src


# ---- the photos ------------------------------------------------------------------------------------------------------------------------

def _own(offer, links, card=None):
    from tires_sync import photo_library
    key = photo_library.set_key_for(offer).text()
    cards = {"%s#%s" % (key, photo_library.card_variant(offer, False)): card} if card else {}
    cards["%s#%s" % (key, photo_library.card_variant(offer, True))] = "https://cdn.example.com/photos/x4.jpg"     # the set's card: never on the site
    return photo_library.OwnPhotos({key: links}, cards, frozenset(links))


def test_the_photos_of_one_tire_own_first_then_the_supplier_only_https(tmp_path, monkeypatch):
    from tires_sync import photo_library
    w = world(tmp_path)
    one = make_offer(goods_id="1", image="https://img.example.com/1.jpg")
    plain = make_offer(goods_id="2", image="http://img.example.com/2.jpg", model_raw="Other Model")
    links = ["https://cdn.example.com/photos/34.jpg", "https://cdn.example.com/photos/set4.jpg", "http://cdn.example.com/photos/crop.jpg"]
    own = _own(one, links, card="https://cdn.example.com/photos/x1.jpg")
    seen = []
    monkeypatch.setattr(photo_library, "own_photos_for", lambda conn, account_id, base: seen.append(account_id) or own)
    fill(w, [one, plain], {}, monkeypatch)
    items = {i["id"]: i for i in call(w, "GET", "/catalog").get_json()["items"]}
    assert items["1"]["images"] == ["https://cdn.example.com/photos/34.jpg", "https://cdn.example.com/photos/set4.jpg",
                                    "https://cdn.example.com/photos/x1.jpg", "https://img.example.com/1.jpg"]
    assert items["2"]["images"] == []                                   # no own set, the supplier's link is not https
    assert all(isinstance(u, str) for i in items.values() for u in i["images"]) and seen == [1]


def test_without_own_photos_the_supplier_link_and_a_new_photo_is_a_change(tmp_path, monkeypatch):
    from tires_sync import photo_library
    w = world(tmp_path)
    box = SecretBox(Fernet.generate_key())
    site_api.save_settings(w["conn"], min_stock_text="2", on=True, to="", now=NOW, author="owner", hook_url="https://site.example.com/hook")
    site_hooks.issue_secret(w["conn"], box, NOW, "owner")
    offer = make_offer(goods_id="1", image="https://img.example.com/1.jpg")
    assert fill(w, [offer], {}, monkeypatch)["rev"] == 1                # own photos off (the default): the supplier's link
    assert call(w, "GET", "/catalog/1").get_json()["images"] == ["https://img.example.com/1.jpg"]
    assert fill(w, [offer], {}, monkeypatch)["changed"] == 0
    monkeypatch.setattr(photo_library, "own_photos_for", lambda conn, account_id, base: _own(offer, ["https://cdn.example.com/photos/a.jpg"]))
    assert fill(w, [offer], {}, monkeypatch) == {"rev": 2, "changed": 1, "removed": 0}
    assert call(w, "GET", "/catalog/1").get_json()["images"] == ["https://cdn.example.com/photos/a.jpg", "https://img.example.com/1.jpg"]
    kinds = [r[0] for r in w["conn"].execute("SELECT type FROM site_outbox ORDER BY id")]
    assert kinds == ["catalog.changed", "catalog.changed"]


def test_the_site_photos_never_change_the_avito_links():
    from tires_sync import photo_library
    offer = make_offer(goods_id="1", image="https://img.example.com/1.jpg")
    own = _own(offer, ["https://cdn.example.com/photos/a.jpg", "https://cdn.example.com/photos/b.jpg"], card="https://cdn.example.com/photos/x1.jpg")
    before = [photo_library.image_urls(own, offer, pack, offer.image) for pack in (False, True)]
    site_catalog.images(own, offer)
    assert [photo_library.image_urls(own, offer, pack, offer.image) for pack in (False, True)] == before
    assert before[1][2] == "https://cdn.example.com/photos/x4.jpg"      # the ad of a set keeps the card of four
