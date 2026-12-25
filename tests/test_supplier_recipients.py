"""«Работа с поставщиком → Адресаты» (the owner 2026-12-25): the book of the recipients in the panel — what for and for which point, add /
edit / switch off / delete (and back), the ticks with their actions, «Выгрузить», the history; a letter of a kind (and of a point) gets the
matching recipients ticked by itself, sent only by a person's button. No real mail."""
from __future__ import annotations

import pytest

from panel_helpers import login, post
from test_roles import person
from test_supplier_mail import FakeSMTP, app_mail  # noqa: F401 — the fake Gmail and the panel with a box
from test_supplier_returns import a_return
from tires_sync import mail_book as book, orders, supplier_mail as mail, supplier_returns as sr
from tires_sync import order_points as points

NOW = "2026-12-08T12:00:00"


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], {}
    monkeypatch.setattr(mail, "SMTP", FakeSMTP)
    return FakeSMTP


def by_email(conn, deleted=False):
    return {r["email"]: r for r in book.recipients(conn, deleted=deleted)}


def other_point(conn):
    return points.save_point(conn, dict(name="Гамма", manager_name="Ольга", channel="vk", vk_peer_id="2000000099"))


def test_the_tab_adds_edits_and_the_history_keeps_was_and_became(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    pid = other_point(conn)
    client = app.test_client()
    tok = login(client)
    page = client.get("/supplier/recipients").get_data(as_text=True)
    assert 'href="/supplier/recipients"' in page and "data-supplier-tabs" in page and "data-xport" in page and "data-bulk-bar" in page
    assert "manager@example.com" in page and "не задано" in page
    post(client, "/supplier/recipients/add", tok, name="Возвраты Гамма", email="ret@example.com", role="Склад", point=str(pid),
         uses=["returns", "km"], uses_shown="1")
    r = by_email(conn)["ret@example.com"]
    assert r["uses"] == ["returns", "km"] and r["point_id"] == pid and r["point_text"] == "Гамма" and r["active"]
    post(client, "/supplier/recipients/%d" % r["id"], tok, name="Возвраты Гамма", email="ret2@example.com", role="Склад", point="",
         uses=["returns"], uses_shown="1")
    r = by_email(conn)["ret2@example.com"]
    assert r["uses"] == ["returns"] and r["point_id"] is None
    hist = book.history(conn)
    assert hist[0]["word"] == "Изменён" and any("почта: «ret@example.com» → «ret2@example.com»" in c for c in hist[0]["changes"])
    assert any("точка: «Гамма» → «все точки»" in c for c in hist[0]["changes"])
    assert "Изменён" in client.get("/supplier/recipients").get_data(as_text=True)
    assert fake_smtp.sent == []                                         # nothing goes by itself
    # a bad point or e-mail changes nothing
    post(client, "/supplier/recipients/%d" % r["id"], tok, name="X", email="no-mail", point="")
    post(client, "/supplier/recipients/%d" % r["id"], tok, name="X", email="x@example.com", point="99999")
    assert by_email(conn)["ret2@example.com"]["name"] == "Возвраты Гамма"
    # the old form of «Подключения → Почта» (no «Для чего» / «Точка») keeps them
    post(client, "/connections/mail/recipients/%d" % r["id"], tok, name="Склад", email="ret2@example.com", role="Склад")
    assert by_email(conn)["ret2@example.com"]["uses"] == ["returns"]


def test_bulk_off_delete_and_back_with_filters_and_export(tmp_path):
    app, conn = app_mail(tmp_path)
    client = app.test_client()
    tok = login(client)
    people = by_email(conn)
    both = [str(people["manager@example.com"]["id"]), str(people["buh@example.com"]["id"])]
    post(client, "/supplier/recipients/bulk", tok, ids=both, how="off")
    assert not any(r["active"] for r in book.recipients(conn))
    assert book.recipients(conn, active_only=True) == []
    page = client.get("/supplier/recipients?f=off").get_data(as_text=True)
    assert "manager@example.com" in page and "buh@example.com" in page
    post(client, "/supplier/recipients/bulk", tok, ids=both[:1], how="delete")
    assert "manager@example.com" not in by_email(conn) and "manager@example.com" in by_email(conn, deleted=True)
    row = 'data-rec="%s"' % both[0]
    assert row not in client.get("/supplier/recipients").get_data(as_text=True)          # (its e-mail stays in the history below)
    assert row in client.get("/supplier/recipients?f=deleted").get_data(as_text=True)
    assert book.choice(conn, "order")["problems"]                      # the default «Кому» was deleted: the letter would not go
    post(client, "/supplier/recipients/bulk", tok, ids=both, how="on")    # a deleted one is not switched on by «Включить»
    assert "manager@example.com" not in by_email(conn)
    post(client, "/supplier/recipients/bulk", tok, ids=both[:1], how="restore")
    assert by_email(conn)["manager@example.com"]["active"] is False
    words = [h["word"] for h in book.history(conn)]
    assert words[:3] == ["Возвращён", "Включён", "Удалён"]
    got = client.get("/supplier/recipients/export?xf=csv&f=off")
    assert got.status_code == 200 and "manager@example.com" in got.get_data(as_text=True)
    assert "buh@example.com" not in client.get("/supplier/recipients/export?xf=csv&f=returns").get_data(as_text=True)


def test_the_letter_ticks_the_recipients_set_for_its_kind_and_point_the_person_still_decides(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = a_return(conn)
    pid = orders.get_card(conn, cid)["point_id"]
    gamma = other_point(conn)
    general = book.save_recipient(conn, {"name": "Общий", "email": "all@example.com", "uses_shown": "1", "uses": ["general"]}, NOW, "owner")
    ret_all = book.save_recipient(conn, {"name": "Возвраты", "email": "ret@example.com", "uses_shown": "1", "uses": ["returns"]}, NOW, "owner")
    ret_beta = book.save_recipient(conn, {"name": "Возвраты Бета", "email": "beta@example.com", "uses_shown": "1", "uses": ["returns"],
                                          "point": str(pid)}, NOW, "owner")
    # the closest match wins: this kind and this point → this kind for all → «Общее»
    assert [r["id"] for r in book.matching(conn, "returns", pid)] == [ret_beta]
    assert [r["id"] for r in book.matching(conn, "returns", gamma)] == [ret_all]
    assert [r["id"] for r in book.matching(conn, "km", pid)] == [general]
    assert book.choice(conn, "order", use="returns", point_id=pid)["to_addr"] == ["beta@example.com"]
    assert book.choice(conn, "order")["to_addr"] == ["manager@example.com"]           # no kind: the defaults as before
    book.bulk(conn, [ret_beta], "off", NOW, "owner")
    assert book.choice(conn, "order", use="returns", point_id=pid)["to_addr"] == ["ret@example.com"]
    book.bulk(conn, [ret_beta], "on", NOW, "owner")

    client = app.test_client()
    tok = login(client)
    draft = sr.make_draft(conn, sr.rows(conn, "2026-12-08"), pid, NOW, "owner")
    page = client.get("/supplier/returns/drafts/%d" % draft).get_data(as_text=True)
    assert "data-mail-auto" in page and 'value="%d" checked data-mail-to-id="%d"' % (ret_beta, ret_beta) in page
    assert fake_smtp.sent == []
    # the person changes «Кому» before sending: the form's choice wins
    post(client, "/supplier/returns/drafts/%d/send" % draft, tok, subject="Возвраты", body="Прошу согласовать.", mail_pick="1",
         mail_sender=str(book.senders(conn)[0]["id"]), mail_to=[str(ret_all)])
    assert len(fake_smtp.sent) == 1 and fake_smtp.sent[0]["To"] == "ret@example.com"
    # the order letter «Возврат» of the card: the returns' recipients of its point; «Заявка»: nobody set — the defaults
    page = client.get("/orders/%d/mim-mail?t=return" % cid).get_data(as_text=True)
    assert 'value="%d" checked' % ret_beta in page
    page = client.get("/orders/%d/mim-mail?t=order" % cid).get_data(as_text=True)
    assert "data-mail-auto" in page and 'value="%d" checked' % general in page            # «Общее» fits any letter


def test_only_the_office_with_the_right_manages_the_recipients(tmp_path):
    app, conn = app_mail(tmp_path)
    cid = a_return(conn)
    point, _ = person(app, "point", point_id=orders.get_card(conn, cid)["point_id"])
    assert point.get("/supplier/recipients").status_code in (302, 403)
    assert "data-rec-list" not in point.get("/supplier/recipients", follow_redirects=True).get_data(as_text=True)


def test_a_letter_sent_by_itself_keeps_the_defaults(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    book.save_recipient(conn, {"name": "Общий", "email": "all@example.com", "uses_shown": "1", "uses": ["general", "km"]}, NOW, "owner")
    assert book.choice(conn, "km", use="km")["to_addr"] == ["all@example.com"]
    got = mail.send(conn, app.config["SECRET_BOX"], key="order", subject="Тема", body="Текст", now=NOW, author=mail.AUTO, auto=True)
    assert got["ok"] and fake_smtp.sent[-1]["To"] == "manager@example.com"
