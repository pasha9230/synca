"""The site's form «Стать партнёром» (POST /api/site/v1/leads, the owner 2026-12-07): a lead of «B2B → Заявки» (b2b_request kind
«partner»): the key, Idempotency-Key and a repeat by siteId as /callbacks, the formats, a bad body → 400 as the mock, the bell of the
recipients, the digit of «B2B», the card (the formats in Russian, the phone, the source), «В работе», «Отклонить», «Создать клиента».
Synthetic data only."""
from __future__ import annotations

import pytest

from panel_helpers import post
from test_site_api import call, cheap_hashes, world  # noqa: F401 - the fixture is used by every test
from tires_sync import b2b_clients as b2b, critical, site_api, store


def lead_body(**fields):
    body = {"siteId": "P-1", "name": "Тестовый Партнёр", "phone": "8 (900) 555-02-02", "address": "Шиномонтаж Тест, СПб, ул. Тестовая, 1",
            "formats": ["sell", "pickup"], "comment": "Готовы начать с января", "createdAt": "2026-10-23T11:59:00.000Z"}
    body.update(fields)
    return body


def bell(conn, login):
    return [r["text"] for r in critical.bell_rows(conn, login, "2026-10-23T12:00:00", critical.NOTE)]


def test_a_lead_is_a_request_of_b2b_with_the_bell_and_a_repeat_is_the_same(tmp_path):
    w = world(tmp_path)
    r = call(w, "POST", "/leads", lead_body(), idem="l-1")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "id": 1}
    (req,) = b2b.requests(w["conn"], "new")
    assert req["kind"] == "partner" and req["kind_label"] == "Стать партнёром" and req["login"] == ""
    assert req["payload"]["phone"] == "+79005550202" and req["format_labels"] == ["Продаёт без склада", "Пункт выдачи"]
    for login_ in ("owner", "zaman", "olga"):                                          # nobody chosen: as «Передать клиента»
        assert any("Стать партнёром" in t and "Тестовый Партнёр" in t for t in bell(w["conn"], login_))
    assert not bell(w["conn"], "watcher")
    again = call(w, "POST", "/leads", lead_body(comment="другое"), idem="l-2")         # the same siteId: the same lead
    assert again.get_json() == {"ok": True, "id": 1}
    assert call(w, "POST", "/leads", lead_body(), idem="l-1").get_json() == {"ok": True, "id": 1}
    wrong = call(w, "POST", "/leads", lead_body(siteId="P-9"), idem="l-1")
    assert wrong.status_code == 422 and wrong.get_json()["error"] == "idempotency_mismatch"
    assert w["conn"].execute("SELECT COUNT(*) FROM b2b_request").fetchone()[0] == 1
    assert len([t for t in bell(w["conn"], "olga") if "Стать партнёром" in t]) == 1
    assert call(w, "POST", "/leads", lead_body(siteId="P-2", formats=["refer", "refer"])).get_json()["id"] == 2
    assert b2b.lead(w["conn"], 2)["payload"]["formats"] == ["refer"]


def test_the_chosen_manager_alone_gets_the_bell(tmp_path):
    w = world(tmp_path)
    store.set_state(w["conn"], site_api.MANAGER_KEY, "olga")
    call(w, "POST", "/leads", lead_body())
    assert bell(w["conn"], "olga") and not bell(w["conn"], "zaman")


@pytest.mark.parametrize("fields, message", [(dict(siteId=""), "нужны siteId, phone, formats"), (dict(phone=None), "нужны siteId, phone, formats"),
                                             (dict(formats="sell"), "нужны siteId, phone, formats"), (dict(phone="12"), "phone"),
                                             (dict(formats=[]), "formats"), (dict(formats=["sell", "shop"]), "formats"), (dict(formats=[{"a": 1}]), "formats"),
                                             (dict(name=5), "name"), (dict(createdAt="вчера"), "createdAt")])
def test_a_bad_lead_is_refused_as_the_mock_and_makes_nothing(tmp_path, fields, message):
    w = world(tmp_path)
    r = call(w, "POST", "/leads", lead_body(**fields))
    assert r.status_code == 400 and r.get_json()["error"] == "invalid" and message in r.get_json()["message"]
    assert w["conn"].execute("SELECT COUNT(*) FROM b2b_request").fetchone()[0] == 0
    assert call(w, "POST", "/leads", raw="{не json").get_json() == {"error": "invalid", "message": "не JSON"}


def test_without_the_key_403_and_the_switch_off_503(tmp_path):
    w = world(tmp_path)
    for key in (False, "wrong"):
        r = call(w, "POST", "/leads", lead_body(), key=key)
        assert r.status_code == 403 and r.get_json()["error"] == "unauthorized"
    store.set_state(w["conn"], site_api.CALLBACKS_KEY, "0")
    assert call(w, "POST", "/leads", lead_body()).status_code == 503
    assert w["conn"].execute("SELECT COUNT(*) FROM b2b_request").fetchone()[0] == 0


def test_the_card_of_a_lead_the_digit_in_work_and_rejected(tmp_path):
    w = world(tmp_path)
    call(w, "POST", "/leads", lead_body())
    call(w, "POST", "/leads", lead_body(siteId="P-2", formats=["refer"], comment=None))
    owner = w["owner"]
    html = owner.get("/b2b/requests").get_data(as_text=True)
    assert 'title="Заявки клиентов ждут ответа">2</span>' in html and "data-lead" in html and "Шиномонтаж Тест" in html
    card = owner.get("/b2b/requests/1").get_data(as_text=True)
    for text in ("Продаёт без склада", "Пункт выдачи", "Шиномонтаж Тест, СПб, ул. Тестовая, 1", "Готовы начать с января",
                 'href="tel:+79005550202"', "Сайт", "Тестовый Партнёр", 'href="/b2b/new?lead=1"'):
        assert text in card
    assert "Передаёт клиентов" in owner.get("/b2b/requests/2").get_data(as_text=True)
    assert post(owner, "/b2b/requests/1/work", "tok").status_code == 302
    assert b2b.lead(w["conn"], 1)["status"] == "in_work" and b2b.pending_count(w["conn"]) == 1
    assert "В работе" in owner.get("/b2b/requests?status=in_work").get_data(as_text=True)
    post(owner, "/b2b/requests/1/reject", "tok", reason="")
    assert b2b.lead(w["conn"], 1)["status"] == "in_work"
    post(owner, "/b2b/requests/1/reject", "tok", reason="Не наш район")
    found = b2b.lead(w["conn"], 1)
    assert found["status"] == "rejected" and found["reason"] == "Не наш район"
    journal = owner.get("/b2b/requests/1").get_data(as_text=True)
    assert "взята в работу" in journal and "отклонена: Не наш район" in journal and "Создать клиента" not in journal
    assert owner.get("/b2b/requests/99").status_code == 404


def test_create_client_from_a_lead(tmp_path):
    w = world(tmp_path)
    call(w, "POST", "/leads", lead_body())
    owner = w["owner"]
    form = owner.get("/b2b/new?lead=1").get_data(as_text=True)
    assert 'name="lead" value="1"' in form and 'value="Шиномонтаж Тест, СПб, ул. Тестовая, 1"' in form
    assert 'value="Сайт"' in form and 'value="Продаёт без склада, Пункт выдачи"' in form and "Готовы начать с января" in form
    r = post(owner, "/b2b/new", "tok", lead="1", login="partner1", password="Secret-pass-123", name="Шиномонтаж Тест",
             phone="+79005550202", source="Сайт", tags="Продаёт без склада, Пункт выдачи", notes="из заявки", kind="", manager="",
             level_id="", started_on="", legal_name="", inn="", legal_address="")
    assert r.status_code == 302 and r.headers["Location"].endswith("/b2b/c/partner1")
    found = b2b.lead(w["conn"], 1)
    assert found["status"] == "accepted" and found["login"] == "partner1" and b2b.pending_count(w["conn"]) == 0
    assert [c["name"] for c in b2b.contacts(w["conn"], "partner1")] == ["Тестовый Партнёр"]
    info = b2b.info(w["conn"], "partner1")
    assert info["source"] == "Сайт" and info["tag_list"] == ["Продаёт без склада", "Пункт выдачи"]
    assert "создан клиент" in owner.get("/b2b/requests/1").get_data(as_text=True)
    assert "Заявка уже рассмотрена" in owner.get("/b2b/new?lead=1", follow_redirects=True).get_data(as_text=True)


def test_the_partner_looks_and_cannot_change_a_lead(tmp_path):
    from test_b2b_clients import as_user
    w = world(tmp_path)
    call(w, "POST", "/leads", lead_body())
    zaman = as_user(w["app"], w["conn"], "zaman")
    assert zaman.get("/b2b/requests/1").status_code == 200
    assert zaman.post("/b2b/requests/1/work", data={"csrf": "tok"}).status_code == 403
    assert b2b.lead(w["conn"], 1)["status"] == "new"
