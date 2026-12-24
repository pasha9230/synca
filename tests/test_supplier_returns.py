"""«Работа с поставщиком» (the owner 2026-12-24): the group of tabs «Списание КМ», «Возвраты», «Письма», «Шаблоны»; the returns to the
supplier by point and their states, the letter of a point made as a draft by the schedule and sent only by a person (an event in each
order's journal), the card «Возвраты ждут письма» of the Home; the own templates of letters, offered in «Тик-Так». No real mail."""
from __future__ import annotations

from datetime import datetime

import pytest

from panel_helpers import login, post
from test_order_reserve import card_at, stage as stage_id
from test_roles import person
from test_supplier_mail import FakeSMTP, app_mail  # noqa: F401 — the fake Gmail and the panel with a box
from tires_sync import order_oth, orders, supplier_mail as mail, supplier_returns as sr, tiktak

T = "2026-12-01T10:00:00"
ON_RETURN = "2026-12-02T10:00:00"


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], {}
    monkeypatch.setattr(mail, "SMTP", FakeSMTP)
    return FakeSMTP


def a_return(conn):
    """An order of the point «Бета» on «Согласование возврата» (as the 7th day of «На ОТХ» puts it)."""
    cid = card_at(conn, "oth", T)
    assert orders.move_card(conn, cid, stage_id(conn, orders.RETURN_AGREE), ON_RETURN, "o")
    conn.commit()
    return cid


def state(conn, cid, today="2026-12-08"):
    return next(r["state"] for r in sr.rows(conn, today) if r["card"]["id"] == cid)


def test_a_return_waits_for_a_letter_the_draft_is_sent_only_by_a_person_and_each_order_hears_it(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    one, two = a_return(conn), a_return(conn)
    client = app.test_client()
    tok = login(client)
    page = client.get("/supplier/returns").get_data(as_text=True)
    assert 'data-return="%d" data-state="wait"' % one in page and 'data-return="%d" data-state="wait"' % two in page
    assert "data-supplier-tabs" in page and 'href="/supplier/mail"' in page and 'href="/orders/km"' in page
    assert sr.waiting_count(conn) == 2
    home = client.get("/").get_data(as_text=True)
    assert "Возвраты ждут письма" in home and "/supplier/returns?st=wait" in home

    # the schedule (by default once a week, Monday 10:00) makes the draft; nothing is sent
    assert sr.schedule(conn)["mode"] == "weekly"
    assert sr.tick(conn, datetime(2026, 12, 10, 12, 7)) == []            # the first run after the update: only remembers the moment
    made = sr.tick(conn, datetime(2026, 12, 14, 10, 7))                  # the next Monday
    assert len(made) == 1 and fake_smtp.sent == []
    assert sr.tick(conn, datetime(2026, 12, 14, 11, 7)) == []            # the same slot: not again
    draft = sr.get_draft(conn, made[0])
    assert draft["status"] == sr.DRAFT and draft["orders"] == [one, two] and draft["created_by"] == sr.AUTO
    page = client.get("/supplier/returns/drafts/%d" % draft["id"]).get_data(as_text=True)
    assert "Проверить и отправить" in page and "data-confirm" in page and "Точка Бета" in page
    assert "заказов: 2" in page and "Nokian" in page

    post(client, "/supplier/returns/drafts/%d/send" % draft["id"], tok, subject="Возвраты Бета", body="Прошу согласовать возврат.")
    assert len(fake_smtp.sent) == 1
    post(client, "/supplier/returns/drafts/%d/send" % draft["id"], tok, subject="Возвраты Бета", body="Ещё раз.")     # a second press
    assert len(fake_smtp.sent) == 1 and fake_smtp.sent[0]["To"] == "manager@example.com"
    assert sr.get_draft(conn, draft["id"])["status"] == sr.SENT
    for cid in (one, two):
        events = orders.list_events(conn, cid)
        assert any(e["kind"] == mail.EVENT_KIND and "Возвраты точки" in e["text"] and "отправлено" in e["text"] for e in events)
        assert state(conn, cid) == sr.MAILED
    assert sr.waiting_count(conn) == 0
    journal = client.get("/supplier/mail").get_data(as_text=True)
    assert 'href="/orders/%d"' % one in journal and 'href="/orders/%d"' % two in journal
    assert "Возвраты ждут письма" not in client.get("/").get_data(as_text=True)


def test_agreed_pickup_and_taken_from_the_tab_with_the_journal_of_the_order(tmp_path):
    app, conn = app_mail(tmp_path)
    cid = a_return(conn)
    client = app.test_client()
    tok = login(client)
    post(client, "/supplier/returns/agree", tok, order=str(cid), return_date="2026-12-09")
    plan = order_oth.return_plan(conn, cid)
    assert plan and plan["return_date"] == "2026-12-09"
    assert state(conn, cid, "2026-12-08") == sr.AGREED and state(conn, cid, "2026-12-09") == sr.PICKUP
    assert any("согласован с поставщиком" in e["text"] for e in orders.list_events(conn, cid))
    post(client, "/supplier/returns/taken", tok, order=str(cid))
    assert order_oth.return_plan(conn, cid)["signed_at"]
    assert state(conn, cid, "2026-12-09") == sr.TAKEN


def test_only_the_office_with_the_right_sees_the_tab_never_a_point(tmp_path):
    app, conn = app_mail(tmp_path)
    cid = a_return(conn)
    pid = orders.get_card(conn, cid)["point_id"]
    point, _ = person(app, "point", point_id=pid)
    for url in ("/supplier/returns", "/supplier", "/supplier/mail", "/supplier/templates"):
        assert point.get(url).status_code in (302, 403), url
        assert "data-returns-table" not in point.get(url, follow_redirects=True).get_data(as_text=True)
    viewer, _ = person(app, "viewer")
    assert viewer.get("/supplier/returns").status_code == 403
    partner, _ = person(app, "partner")
    assert partner.get("/supplier/returns").status_code == 200


def test_the_former_addresses_lead_to_the_new_ones(tmp_path):
    app, conn = app_mail(tmp_path)
    client = app.test_client()
    login(client)
    assert client.get("/supplier-mail?st=error").headers["Location"].endswith("/supplier/mail?st=error")
    assert client.get("/orders/templates/supplier").headers["Location"].endswith("/supplier/templates")
    assert client.get("/supplier").headers["Location"].endswith("/supplier/returns")
    assert client.get("/supplier/templates").status_code == 200 and client.get("/supplier/mail").status_code == 200


def test_an_own_template_is_made_offered_in_the_card_and_in_tiktak_and_deleted(tmp_path):
    app, conn = app_mail(tmp_path)
    client = app.test_client()
    tok = login(client)
    post(client, "/supplier/templates/new", tok, name="Перенос даты", subject="Перенос по {order_label}", body="Позиции:\n{items_supplier}", on="1")
    key = mail.own_keys(conn)[0]
    assert mail.template(conn, key)["name"] == "Перенос даты" and mail.is_order_template(conn, key)
    post(client, "/supplier/templates/new", tok, name="Плохой", subject="X", body="{nope}")
    assert len(mail.own_keys(conn)) == 1                                     # an unknown variable is refused
    page = client.get("/supplier/templates").get_data(as_text=True)
    assert 'data-mail-template="%s"' % key in page and "data-own" in page and "data-mail-new" in page
    assert 'data-mail-template="returns"' in page
    cid = a_return(conn)
    assert "Перенос даты" in client.get("/orders/%d/mim-mail?t=%s" % (cid, key)).get_data(as_text=True)
    action = tiktak.check_action(conn, {"kind": "supplier_mail", "mail": key})
    assert action["mail"] == key and "Перенос даты" in tiktak.describe_action(conn, action)
    assert ">Перенос даты</option>" in client.get("/orders/settings/tiktak/new").get_data(as_text=True)
    post(client, "/supplier/templates/delete", tok, key="order")                 # a built-in one: never deleted
    assert mail.is_order_template(conn, "order")
    post(client, "/supplier/templates/delete", tok, key=key)
    assert not mail.is_order_template(conn, key) and mail.names(conn)[key] == "Перенос даты (удалён)"
    with pytest.raises(tiktak.TikTakError):
        tiktak.check_action(conn, {"kind": "supplier_mail", "mail": key})


@pytest.mark.parametrize("s, now, last, want", [
    ({"mode": "off", "weekday": 0, "time": "10:00", "days": 7}, datetime(2026, 12, 14, 12), None, None),
    ({"mode": "weekly", "weekday": 0, "time": "10:00", "days": 7}, datetime(2026, 12, 16, 12), None, datetime(2026, 12, 14, 10)),
    ({"mode": "weekly", "weekday": 2, "time": "10:00", "days": 7}, datetime(2026, 12, 16, 9), None, datetime(2026, 12, 9, 10)),
    ({"mode": "daily", "weekday": 0, "time": "09:30", "days": 7}, datetime(2026, 12, 16, 9), None, datetime(2026, 12, 15, 9, 30)),
    ({"mode": "every", "weekday": 0, "time": "10:00", "days": 3}, datetime(2026, 12, 16, 12), datetime(2026, 12, 14, 10), None),
    ({"mode": "every", "weekday": 0, "time": "10:00", "days": 3}, datetime(2026, 12, 17, 12), datetime(2026, 12, 14, 10), datetime(2026, 12, 17, 10)),
])
def test_the_slots_of_the_schedule(s, now, last, want):
    assert sr.latest_slot(s, now, last) == want


def test_the_schedule_is_saved_and_off_makes_no_draft(tmp_path):
    app, conn = app_mail(tmp_path)
    a_return(conn)
    client = app.test_client()
    tok = login(client)
    post(client, "/supplier/returns/schedule", tok, mode="off", weekday="0", time="10:00", days="7")
    assert sr.schedule(conn)["mode"] == "off" and sr.tick(conn, datetime(2026, 12, 21, 10, 7)) == []
    post(client, "/supplier/returns/schedule", tok, mode="daily", weekday="0", time="25:00", days="7")
    assert sr.schedule(conn)["mode"] == "off"                                 # a wrong time is refused
