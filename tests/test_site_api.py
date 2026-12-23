"""The API v1 of the site of the shop, stage 1 (site_api.py, panel/routes_site.py, the owner 2026-12-07): the bearer key (none, wrong,
revoked — refused), Idempotency-Key, the body limit, «Перезвоните мне» (a task «Перезвонить» to the recipients, the bell, a repeat, the
night, the statuses) and «Уведомления клиенту» (a repeat, an unknown order, the block of the card, «Позвонили клиенту», never a point).
Synthetic data only."""
from __future__ import annotations

import json
import re
from datetime import datetime

import pytest

from panel_helpers import login, make_app, post
from test_mypoint import manager
from test_roles import PASSWORD
from tires_sync import critical, orders, site_api, store, tasks, users

NOW = "2026-10-23T12:00:00"
PHONE = "+79005550101"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def world(tmp_path, hour=9):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 10, 23, hour, 0, 0))
    owner = app.test_client()
    login(owner)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    users.add_user(conn, "zaman", PASSWORD, NOW, role="partner", display_name="Заман")
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats", display_name="Ольга")
    users.add_user(conn, "watcher", PASSWORD, NOW, role="viewer")
    point = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    conn.commit()
    key = site_api.issue_key(conn)
    return {"app": app, "owner": owner, "conn": conn, "key": key, "point": point, "api": app.test_client()}


def call(w, method, path, body=None, key=None, idem=None, raw=None, headers=None):
    head = dict(headers or {})
    if key is not False:
        head["Authorization"] = "Bearer " + (key or w["key"])
    if idem:
        head["Idempotency-Key"] = idem
    data = raw if raw is not None else (json.dumps(body) if body is not None else None)
    return w["api"].open("/api/site/v1" + path, method=method, data=data, headers=head, content_type="application/json")


def request_body(**fields):
    body = {"siteId": "cb-1", "phone": "8 (900) 555-01-01", "name": "Тестовый Покупатель", "comment": "Подойдут ли шины 205/55 R16?",
            "when": "asap", "night": False, "page": "/catalog/test", "createdAt": "2026-10-23T11:59:00+03:00"}
    body.update(fields)
    return body


def card(conn, point_id=None, source="site"):
    card_id = orders.create_card(conn, {"client_name": "Тест", "client_phone": PHONE, "point_id": str(point_id) if point_id else "", "source": source},
                                 NOW, "owner", many_open=True)
    conn.commit()
    return card_id


# ---- the key -----------------------------------------------------------------------------------------------------------------------

def test_no_key_a_wrong_key_and_a_revoked_key_are_refused_without_a_session(tmp_path):
    w = world(tmp_path)
    for key in (False, "wrong"):
        r = call(w, "GET", "/health", key=key)
        assert r.status_code == 403 and r.get_json()["error"] == "unauthorized"
        assert "Set-Cookie" not in r.headers
    r = call(w, "GET", "/health")
    data = r.get_json()
    assert r.status_code == 200 and data["ok"] is True and data["rev"] == 0 and data["cycleAt"] == data["cycle_at"]
    assert "Set-Cookie" not in r.headers
    new = site_api.issue_key(w["conn"])                                    # a new key revokes the old one
    assert call(w, "GET", "/health").status_code == 403 and call(w, "GET", "/health", key=new).status_code == 200
    site_api.revoke_key(w["conn"])
    assert call(w, "GET", "/health", key=new).status_code == 403
    assert call(w, "POST", "/callbacks", request_body(), key=new).status_code == 403
    assert w["conn"].execute("SELECT COUNT(*) FROM site_callback").fetchone()[0] == 0
    assert w["conn"].execute("SELECT value FROM app_state WHERE key = ?", (site_api.TOKEN_KEY,)).fetchone()[0] in ("",)   # only a digest, now none


def test_only_the_digest_is_kept_and_an_unknown_route_answers_json(tmp_path):
    w = world(tmp_path)
    stored = store.get_state(w["conn"], site_api.TOKEN_KEY)
    assert stored != w["key"] and len(stored) == 64
    r = call(w, "GET", "/bookings")                                        # not made yet (stage 3); /catalog came with stage 2
    assert r.status_code == 404 and r.get_json()["error"] == "not_found"


def test_the_body_over_one_megabyte_is_refused(tmp_path):
    w = world(tmp_path)
    r = call(w, "POST", "/callbacks", raw=b"{" + b" " * (1024 * 1024 + 10) + b"}")
    assert r.status_code == 413 and r.get_json()["error"] == "invalid"
    r = call(w, "POST", "/callbacks", raw=b"not json")
    assert r.status_code == 400 and r.get_json()["error"] == "invalid"


# ---- the key page --------------------------------------------------------------------------------------------------------------------

def test_the_administrator_issues_the_key_once_and_the_partner_cannot(tmp_path):
    w = world(tmp_path)
    page = post(w["owner"], "/connections/site/key", "tok")
    text = page.get_data(as_text=True)
    found = re.search(r"<code>([A-Za-z0-9_-]{40,})</code>", text)
    assert page.status_code == 200 and found and page.headers["Cache-Control"] == "no-store"
    assert call(w, "GET", "/health", key=found.group(1)).status_code == 200 and call(w, "GET", "/health").status_code == 403
    assert found.group(1) not in w["owner"].get("/connections/site").get_data(as_text=True)          # shown once
    partner = w["app"].test_client()
    with partner.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zaman", store.get_session_epoch(w["conn"], "zaman"), "tok"
    assert partner.get("/connections/site").status_code == 200
    assert post(partner, "/connections/site/key", "tok").status_code == 403
    assert post(partner, "/connections/site/key/revoke", "tok").status_code == 403
    assert post(w["owner"], "/connections/site/key/revoke", "tok").status_code == 302
    assert not site_api.has_key(w["conn"])


def test_the_settings_minimal_stock_the_switch_and_the_manager(tmp_path):
    w = world(tmp_path)
    assert site_api.min_stock(w["conn"]) == 2 and site_api.callbacks_on(w["conn"])
    assert 'value="2"' in w["owner"].get("/connections/site").get_data(as_text=True)
    post(w["owner"], "/connections/site", "tok", min_stock="4", to="olga")
    assert site_api.min_stock(w["conn"]) == 4 and not site_api.callbacks_on(w["conn"]) and site_api.recipients(w["conn"]) == ["olga"]
    post(w["owner"], "/connections/site", "tok", min_stock="-1", callbacks="1")
    assert site_api.min_stock(w["conn"]) == 4                              # refused as a whole
    post(w["owner"], "/connections/site", "tok", min_stock="3", callbacks="1", to="watcher")
    assert site_api.manager(w["conn"]) == "olga"                           # an observer never takes the requests


# ---- «Перезвоните мне» ------------------------------------------------------------------------------------------------------------------

def open_tasks(conn):
    return [tasks.get(conn, r[0]) for r in conn.execute("SELECT id FROM callback_task WHERE done_at IS NULL AND cancelled_at IS NULL ORDER BY id")]


def test_a_request_makes_one_task_per_recipient_and_a_bell_row_and_a_repeat_makes_none(tmp_path):
    w = world(tmp_path)
    r = call(w, "POST", "/callbacks", request_body(), idem="k-1")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "id": 1}
    made = open_tasks(w["conn"])
    assert sorted(t["assignee"] for t in made) == sorted(["owner", "olga", "zaman"])           # as «Передать клиента»
    t = made[0]
    assert t["kind"] == "callback" and t["due_at"] == "2026-10-23T12:00" and "Сайт" in t["note"] and "как можно скорее" in t["note"]
    assert "Подойдут ли шины" in t["note"] and "Тестовый Покупатель" in t["title"]
    client_id = t["client_id"]
    assert w["conn"].execute("SELECT phone FROM client_phone WHERE client_id = ?", (client_id,)).fetchone()[0] == PHONE
    bell = critical.bell_rows(w["conn"], "olga", "2026-10-23T12:00:00", critical.NOTE)
    assert bell and "Перезвоните мне" in bell[0]["text"]
    again = call(w, "POST", "/callbacks", request_body(comment="другое"), idem="k-2")       # the same siteId: the same request
    assert again.get_json() == {"ok": True, "id": 1} and len(open_tasks(w["conn"])) == 3
    replay = call(w, "POST", "/callbacks", request_body(), idem="k-1")                      # the same key and body: the same reply
    assert replay.status_code == 200 and replay.get_json() == {"ok": True, "id": 1}
    wrong = call(w, "POST", "/callbacks", request_body(siteId="cb-9"), idem="k-1")          # the same key, another body
    assert wrong.status_code == 422 and wrong.get_json()["error"] == "idempotency_mismatch"
    assert w["conn"].execute("SELECT COUNT(*) FROM site_callback").fetchone()[0] == 1
    other = call(w, "POST", "/callbacks", request_body(siteId="cb-2"))                      # the same phone: the same client
    assert other.get_json()["id"] == 2 and open_tasks(w["conn"])[-1]["client_id"] == client_id


def test_a_request_of_the_night_is_due_at_nine_with_its_mark(tmp_path):
    w = world(tmp_path, hour=22)                                           # 01:00 in Moscow
    call(w, "POST", "/callbacks", request_body(night=True))
    t = open_tasks(w["conn"])[0]
    assert t["due_at"] == "2026-10-24T09:00" and site_api.NIGHT in t["note"]
    page = w["owner"].get("/tasks?tab=all").get_data(as_text=True)
    assert "Оставлена ночью — звонить утром после 9:00" in page and 'href="tel:%s"' % PHONE in page
    assert "Источник: Сайт" in page and "Вопрос клиента: Подойдут ли шины" in page


@pytest.mark.parametrize("when, now, due", [("morning", "2026-10-23T13:00", "2026-10-24T09:00"), ("day", "2026-10-23T13:00", "2026-10-23T13:00"),
                                            ("evening", "2026-10-23T13:00", "2026-10-23T17:00"), ("asap", "2026-10-23T08:10", "2026-10-23T09:00")])
def test_the_time_to_call_follows_the_window(when, now, due):
    assert site_api.due_of(when, now) == due


@pytest.mark.parametrize("fields", [dict(siteId=""), dict(phone="12"), dict(when="night"), dict(night="yes"), dict(createdAt="вчера")])
def test_a_bad_request_is_refused_and_makes_nothing(tmp_path, fields):
    w = world(tmp_path)
    r = call(w, "POST", "/callbacks", request_body(**fields))
    assert r.status_code == 400 and r.get_json()["error"] == "invalid" and r.get_json()["message"]
    assert not open_tasks(w["conn"])


def test_the_switch_off_keeps_the_site_repeating(tmp_path):
    w = world(tmp_path)
    store.set_state(w["conn"], site_api.CALLBACKS_KEY, "0")
    r = call(w, "POST", "/callbacks", request_body(), idem="k-off")
    assert r.status_code == 503 and r.get_json()["error"] == "busy" and not open_tasks(w["conn"])
    store.set_state(w["conn"], site_api.CALLBACKS_KEY, "1")
    assert call(w, "POST", "/callbacks", request_body(), idem="k-off").get_json() == {"ok": True, "id": 1}   # not kept: taken now


def test_the_statuses_of_a_request(tmp_path):
    w = world(tmp_path)
    call(w, "POST", "/callbacks", request_body())
    assert post(w["owner"], "/site/callbacks/1/no_answer", "tok").status_code == 302
    assert w["conn"].execute("SELECT status FROM site_callback").fetchone()[0] == "no_answer" and len(open_tasks(w["conn"])) == 3
    post(w["owner"], "/site/callbacks/1/called", "tok")
    assert w["conn"].execute("SELECT status, status_by FROM site_callback").fetchone() == ("called", "owner") and not open_tasks(w["conn"])
    post(w["owner"], "/site/callbacks/1/no_answer", "tok")                 # «перезвонили» is final but for «закрыть»
    assert w["conn"].execute("SELECT status FROM site_callback").fetchone()[0] == "called"
    post(w["owner"], "/site/callbacks/1/closed", "tok")
    assert w["conn"].execute("SELECT status FROM site_callback").fetchone()[0] == "closed"
    call(w, "POST", "/callbacks", request_body(siteId="cb-2"))
    post(w["owner"], "/site/callbacks/2/closed", "tok")
    assert not open_tasks(w["conn"]) and w["conn"].execute("SELECT COUNT(*) FROM callback_task WHERE cancelled_at IS NOT NULL").fetchone()[0] == 3
    watcher = w["app"].test_client()
    with watcher.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "watcher", store.get_session_epoch(w["conn"], "watcher"), "tok"
    assert post(watcher, "/site/callbacks/1/closed", "tok").status_code == 403


def test_a_task_done_in_tasks_marks_the_request_called(tmp_path):
    w = world(tmp_path)
    call(w, "POST", "/callbacks", request_body())
    first = open_tasks(w["conn"])[0]
    post(w["owner"], "/tasks/%d/done" % first["id"], "tok", result="договорились")
    assert w["conn"].execute("SELECT status FROM site_callback").fetchone()[0] == "called" and not open_tasks(w["conn"])
    call(w, "POST", "/callbacks", request_body(siteId="cb-2"))
    for t in open_tasks(w["conn"]):
        post(w["owner"], "/tasks/%d/cancel" % t["id"], "tok")
    assert w["conn"].execute("SELECT status FROM site_callback WHERE id = 2").fetchone()[0] == "closed"


def test_the_chosen_manager_alone_gets_the_task(tmp_path):
    w = world(tmp_path)
    store.set_state(w["conn"], site_api.MANAGER_KEY, "olga")
    call(w, "POST", "/callbacks", request_body())
    assert [t["assignee"] for t in open_tasks(w["conn"])] == ["olga"]


# ---- «Уведомления клиенту» -------------------------------------------------------------------------------------------------------------

def notices(**fields):
    body = {"siteOrderId": "S-1", "notices": [{"channel": "sms", "status": "accepted", "delivered": True, "at": "2026-10-23T12:01:00+03:00"},
                                              {"channel": "tg", "status": "ready", "delivered": False, "at": "2026-10-23T12:02:00+03:00"}]}
    body.update(fields)
    return body


def test_the_notices_are_kept_once_and_an_unknown_order_is_404(tmp_path):
    w = world(tmp_path)
    order = card(w["conn"])
    r = call(w, "POST", "/orders/%d/notices" % order, notices(), idem="n-1")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "count": 2}
    r = call(w, "POST", "/orders/%d/notices" % order, notices(), idem="n-2")              # the same channel + at: not doubled
    assert r.get_json() == {"ok": True, "count": 2}
    assert site_api.notices_of(w["conn"], order) == notices()["notices"]
    r = call(w, "POST", "/orders/999/notices", notices())
    assert r.status_code == 404 and r.get_json()["error"] == "not_found"
    bad = call(w, "POST", "/orders/%d/notices" % order, notices(notices=[{"channel": "email", "status": "x", "delivered": True, "at": "2026-10-23T12:00:00+03:00"}]))
    assert bad.status_code == 400
    w["conn"].execute("INSERT INTO site_order (order_id, site_order_id) VALUES (?, 'S-7')", (order,))
    w["conn"].commit()
    assert call(w, "POST", "/orders/%d/notices" % order, notices()).status_code == 404       # the link of the site says another order
    assert call(w, "POST", "/orders/555/notices", notices(siteOrderId="S-7")).get_json()["count"] == 2   # found by the link
    other = orders.create_card(w["conn"], {"client_name": "Другой", "client_phone": "+79990000002", "point_id": ""}, NOW, "owner")
    w["conn"].commit()                                         # an unlinked order never takes the notices of a siteOrderId linked elsewhere
    assert call(w, "POST", "/orders/%d/notices" % other, notices(siteOrderId="S-7")).get_json()["count"] == 2   # not the site's: as 555
    assert site_api.notices_of(w["conn"], other) == []
    unlinked = card(w["conn"])                                 # an order of the site not linked: the link elsewhere is refused
    assert call(w, "POST", "/orders/%d/notices" % unlinked, notices(siteOrderId="S-7")).status_code == 404
    assert site_api.notices_of(w["conn"], unlinked) == []


def test_the_site_writes_only_its_own_orders_and_another_is_the_same_404_as_none(tmp_path):
    """The owner 2026-12-24 «сайт к сайту»: the key of the site never writes «Уведомления клиенту» to an order of another channel, and its
    answer is the one of a number that is not there (nobody can try the numbers)."""
    w = world(tmp_path)
    own = card(w["conn"])                                      # «Откуда» «Сайт» (an old order of the site, no link): works
    made = card(w["conn"], source="")                          # made by the site's POST /orders: linked in site_order
    w["conn"].execute("INSERT INTO site_order (order_id, site_order_id) VALUES (?, 'S-9')", (made,))
    w["conn"].commit()
    assert call(w, "POST", "/orders/%d/notices" % own, notices(siteOrderId="")).status_code == 200
    assert call(w, "POST", "/orders/%d/notices" % made, notices(siteOrderId="S-9")).status_code == 200
    assert call(w, "POST", "/orders/%d/notices" % made, notices(siteOrderId="")).status_code == 200
    missing = call(w, "POST", "/orders/99999/notices", notices(siteOrderId=""))
    for source in ("", "avito", "repeat", "pvz", "shop", "bot"):
        alien = card(w["conn"], source=source)
        r = call(w, "POST", "/orders/%d/notices" % alien, notices(siteOrderId=""))
        assert (r.status_code, r.get_json()) == (missing.status_code, missing.get_json()) == (404, {"error": "not_found", "message": "нет заказа"})
        r = call(w, "POST", "/orders/%d/notices" % alien, notices(siteOrderId="S-404"))
        assert (r.status_code, r.get_json()) == (404, missing.get_json())
        assert site_api.notices_of(w["conn"], alien) == []


def test_the_card_shows_the_notices_and_the_call_button_to_the_office_never_to_a_point(tmp_path):
    w = world(tmp_path)
    order = card(w["conn"], w["point"])
    call(w, "POST", "/orders/%d/notices" % order, notices())
    page = w["owner"].get("/orders/%d" % order).get_data(as_text=True)
    assert "Уведомления клиенту" in page and "Telegram" in page and "Готов к выдаче" in page and "✗" in page and "✓" in page
    assert 'action="/orders/%d/notices/call"' % order in page
    assert post(w["owner"], "/orders/%d/notices/call" % order, "tok").status_code == 302
    found = site_api.notices_of(w["conn"], order)
    assert len(found) == 3 and found[0] == {"channel": "call", "status": "accepted", "delivered": True, "at": "2026-10-23T12:00:00+03:00"}
    assert w["conn"].execute("SELECT author FROM order_notice WHERE channel = 'call'").fetchone()[0] == "owner"
    point = manager(w["app"], w["conn"], w["point"])
    text = point.get("/orders/%d" % order).get_data(as_text=True)
    assert "Уведомления клиенту" not in text and "notices/call" not in text
    assert post(point, "/orders/%d/notices/call" % order, "tok").status_code == 403
    assert len(site_api.notices_of(w["conn"], order)) == 3
