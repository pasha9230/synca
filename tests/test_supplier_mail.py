"""«Письма поставщику» (supplier_mail, mail_book; the owner 2026-12-08/09): «Подключения → Почта» — several Gmail boxes (the app password of
each encrypted, «Проверить» only signs in), the book of recipients, the defaults of each section; ONE choice (mail_book.choice) for the
card, «Списание КМ» and the schedule; the templates; a KM file sent by letter gets «Отправил» by itself; the list with «Повторить».
No real mail: smtplib is replaced by a fake."""
from __future__ import annotations

import datetime as dt
import smtplib
import sqlite3

import pytest
from cryptography.fernet import Fernet

from panel_helpers import login, make_app, post
from test_km_files import warehouses  # noqa: F401 — the made-up warehouse of the files of MIM
from test_km_section import DONE_AT, done
from test_roles import person
from tires_sync import connections, km_auto, km_files, mail_book as book, orders, store, supplier_mail as mail
from tires_sync.secretbox import SecretBox

NOW = "2026-12-08T12:00:00"


class FakeSMTP:
    """smtplib.SMTP of a test: records sign-ins and letters; `fail` makes the step of that name raise."""
    sent, logins, fail = [], [], {}

    def __init__(self, host, port, timeout=None):
        assert (host, port) == ("smtp.gmail.com", 587)
        if "connect" in self.fail:
            raise OSError("no route")
        self.tls = False

    def ehlo(self):
        return 250, b"ok"

    def starttls(self, context=None):
        self.tls = True

    def login(self, user, password):
        assert self.tls, "the password goes only after STARTTLS"
        if "login" in self.fail:
            raise smtplib.SMTPAuthenticationError(535, b"bad")
        FakeSMTP.logins.append((user, password))

    def send_message(self, msg):
        if "send" in self.fail:
            raise smtplib.SMTPDataError(554, b"rejected")
        FakeSMTP.sent.append(msg)
        return {}

    def quit(self):
        pass

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], {}
    monkeypatch.setattr(mail, "SMTP", FakeSMTP)
    return FakeSMTP


def app_mail(tmp_path, ready=True):
    """ready: the box shop@ (password), the recipients «Менеджер MIM» and «Бухгалтерия», the defaults of both sections: from shop@ to the
    manager, copy to the sender."""
    app = make_app(tmp_path, SECRET_BOX=SecretBox(Fernet.generate_key()), NOW=lambda: dt.datetime(2026, 12, 8, 9, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, DONE_AT)
    if ready:
        box = app.config["SECRET_BOX"]
        sid = book.add_sender(conn, box, {"address": "shop@example.com", "password": "abcd efgh ijkl mnop"}, NOW, "owner")
        manager = book.save_recipient(conn, {"name": "Менеджер MIM", "email": "manager@example.com", "role": "Менеджер MIM"}, NOW, "owner")
        book.save_recipient(conn, {"name": "Бухгалтерия", "email": "buh@example.com", "role": "Бухгалтерия"}, NOW, "owner")
        for purpose in book.PURPOSES:
            book.save_defaults(conn, purpose, {"mail_pick": "1", "mail_sender": str(sid), "mail_to": [str(manager)], "cc_self": "1",
                                               "cc_self_shown": "1"}, NOW, "owner")
    return app, conn


def ids(conn):
    return {s["address"]: s["id"] for s in book.senders(conn)}, {r["email"]: r["id"] for r in book.recipients(conn)}


# ---- «Подключения → Почта» ---------------------------------------------------------------------------------------------------------------

def test_boxes_keep_their_passwords_encrypted_and_the_check_only_signs_in(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path, ready=False)
    client = app.test_client()
    tok = login(client)
    page = client.get("/connections/mail").get_data(as_text=True)
    assert 'href="/connections/mail"' in page and "data-mail-no-boxes" in page
    assert 'href="https://myaccount.google.com/apppasswords"' in page and "Двухэтапную проверку" in page and "16 букв" in page
    assert "«Панель»" in page and "администратор Google запретил пароли приложений" in page
    assert book.choice(conn, "order")["problems"][0].startswith("нет ни одного ящика")
    post(client, "/connections/mail/senders", tok, address="Shop@example.com", password="abcd efgh ijkl mnop", label="Основной")
    post(client, "/connections/mail/senders", tok, address="second@example.com", password="qrst uvwx yzab cdef")
    boxes, _ = ids(conn)
    assert set(boxes) == {"shop@example.com", "second@example.com"}
    for raw in conn.execute("SELECT ciphertext FROM secret WHERE kind = 'mail_sender'"):
        assert "abcd" not in raw[0] and "qrst" not in raw[0]                                   # encrypted, as the other secrets
    assert book.password(conn, app.config["SECRET_BOX"], boxes["second@example.com"]) == "qrstuvwxyzabcdef"    # spaces dropped
    page = client.get("/connections/mail").get_data(as_text=True)
    assert "abcd" not in page and "qrst" not in page and page.count("data-mail-check>") == 2
    post(client, "/connections/mail/senders/%d/check" % boxes["second@example.com"], tok)
    assert fake_smtp.logins == [("second@example.com", "qrstuvwxyzabcdef")] and fake_smtp.sent == []   # signed in, no letter
    assert "second@example.com: вход в Gmail выполнен" in client.get("/connections/mail").get_data(as_text=True)
    post(client, "/connections/mail/senders", tok, address="третий@example.com", password="abcd")
    post(client, "/connections/mail/senders", tok, address="x@example.com", password="пароль")
    assert set(ids(conn)[0]) == {"shop@example.com", "second@example.com"}                      # refused: not Latin
    post(client, "/connections/mail/senders/%d" % boxes["shop@example.com"], tok, label="Основной", password="")   # empty: kept
    assert book.sender(conn, boxes["shop@example.com"])["has_password"]


def test_the_book_of_recipients_and_the_defaults(tmp_path):
    app, conn = app_mail(tmp_path)
    client = app.test_client()
    tok = login(client)
    post(client, "/connections/mail/recipients", tok, name="Склад", email="sklad@example.com", role="Склад")
    boxes, people = ids(conn)
    assert set(people) == {"manager@example.com", "buh@example.com", "sklad@example.com"}
    post(client, "/connections/mail/recipients", tok, name="Плохой", email="not an address")
    assert len(book.recipients(conn)) == 3
    post(client, "/connections/mail/defaults", tok, purpose="km", mail_pick="1", mail_sender=str(boxes["shop@example.com"]),
         mail_to=[str(people["manager@example.com"]), str(people["sklad@example.com"])], mail_cc=str(people["buh@example.com"]), cc_self_shown="1")
    c = book.choice(conn, "km")
    assert c["to_addr"] == ["manager@example.com", "sklad@example.com"] and c["cc_addr"] == ["buh@example.com"] and not c["cc_self"]
    assert book.choice(conn, "order")["to_addr"] == ["manager@example.com"]                       # the other section keeps its own
    post(client, "/connections/mail/recipients/%d/switch" % people["sklad@example.com"], tok, on="0")
    assert book.choice(conn, "km")["to_addr"] == ["manager@example.com"]                          # switched off: out of every choice
    page = client.get("/connections/mail").get_data(as_text=True)
    assert 'data-mail-defaults="order"' in page and 'data-mail-defaults="km"' in page


def test_the_old_single_box_moves_into_the_book(tmp_path):
    app = make_app(tmp_path, SECRET_BOX=SecretBox(Fernet.generate_key()))
    conn = store.connect(app.config["DB_PATH"])
    box = app.config["SECRET_BOX"]
    connections.set_config(conn, "mail", 0, {"address": "old@example.com", "to": "manager@example.com", "cc_self": True}, NOW, "owner")
    connections.set_secret(conn, box, "mail", 0, "app_password", "abcdefghijklmnop", NOW, "owner")
    connections.set_config(conn, "km_auto", 0, {"mail_to": "km@example.com", "mail_cc": "copy@example.com"}, NOW, "owner")
    conn.commit()
    c = book.choice(conn, "order")
    assert c["sender"]["address"] == "old@example.com" and c["sender"]["has_password"] and not c["problems"]
    assert c["to_addr"] == ["manager@example.com"] and c["cc_addr"] == ["old@example.com"]
    assert book.password(conn, box, c["sender_id"]) == "abcdefghijklmnop"
    km = book.choice(conn, "km")
    assert km["to_addr"] == ["km@example.com"] and km["cc_addr"] == ["copy@example.com", "old@example.com"]
    book.migrate_legacy(conn)
    assert len(book.senders(conn)) == 1 and len(book.recipients(conn)) == 3                      # once


def test_a_wrong_password_is_told_in_plain_words(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    fake_smtp.fail = {"login": True}
    with pytest.raises(mail.MailError, match="не принял ящик"):
        mail.check(conn, app.config["SECRET_BOX"], ids(conn)[0]["shop@example.com"])


def test_only_the_administrator_sets_the_mail_a_partner_sends(tmp_path):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    partner, _ = person(app, "partner")
    assert partner.post("/connections/mail/senders", data={"csrf": "tok", "address": "x@example.com"}).status_code == 403
    assert partner.post("/connections/mail/defaults", data={"csrf": "tok", "purpose": "order"}).status_code == 403
    assert partner.get("/orders/%d/mim-mail" % cid).status_code == 200
    assert partner.get("/supplier-mail").status_code == 200
    for role in ("viewer", "chats"):
        other, _ = person(app, role)
        assert other.get("/orders/%d/mim-mail" % cid).status_code == 403
        assert other.post("/orders/%d/mim-mail" % cid, data={"csrf": "tok", "key": "order", "subject": "a", "body": "b"}).status_code == 403
        assert other.get("/supplier-mail").status_code == 403


# ---- sending ----------------------------------------------------------------------------------------------------------------------------

def test_write_to_the_supplier_from_the_card_with_the_chosen_box_and_people(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    box = app.config["SECRET_BOX"]
    second = book.add_sender(conn, box, {"address": "second@example.com", "password": "qrstuvwxyzabcdef"}, NOW, "owner")
    cid = done(conn)
    conn.execute("UPDATE order_card SET webmim_number = 'M-777' WHERE id = ?", (cid,))
    conn.commit()
    client = app.test_client()
    tok = login(client)
    assert 'href="/orders/%d/mim-mail"' % cid in client.get("/orders/%d" % cid).get_data(as_text=True)
    page = client.get("/orders/%d/mim-mail?t=correction" % cid).get_data(as_text=True)
    assert "Корректировка заказа M-777" in page and 'data-mail-pick="order"' in page and "second@example.com" in page
    _, people = ids(conn)
    assert 'value="%d" checked data-mail-to-id' % people["manager@example.com"] in page                    # the default ticked
    post(client, "/orders/%d/mim-mail" % cid, tok, key="order", subject="Заявка M-777", body="Добрый день! Прошу оформить.")
    msg = fake_smtp.sent[-1]                                                                     # the defaults: shop@ → manager, copy to self
    assert msg["From"] == "shop@example.com" and msg["To"] == "manager@example.com" and msg["Cc"] == "shop@example.com"
    post(client, "/orders/%d/mim-mail" % cid, tok, key="order", subject="Заявка M-777", body="Ещё раз.", mail_pick="1",
         mail_sender=str(second), mail_to=[str(people["manager@example.com"]), str(people["buh@example.com"])])
    msg = fake_smtp.sent[-1]
    assert msg["From"] == "second@example.com" and msg["To"] == "manager@example.com, buh@example.com" and msg["Cc"] == "second@example.com"
    assert fake_smtp.logins[-1] == ("second@example.com", "qrstuvwxyzabcdef")
    row = mail.listing_mails(conn)[0]
    assert row["status"] == "sent" and row["from_addr"] == "second@example.com" and row["sender_id"] == second and row["order_id"] == cid
    events = [e["text"] for e in orders.list_events(conn, cid)]
    assert "Письмо поставщику «Заявка на заказ» отправлено на manager@example.com, buh@example.com" in events
    card = orders.get_card(conn, cid)
    assert "₽" not in mail.draft(conn, "order", card)["body"]                                    # positions without the prices


def test_a_letter_with_a_gap_or_an_off_template_or_nobody_chosen_is_not_sent(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    box = app.config["SECRET_BOX"]
    with pytest.raises(mail.MailError, match="пустые места"):
        mail.send(conn, box, key="order", subject="Заказ", body="Номер [Номер заказа WebMIM]", now=NOW, author="owner", order_id=cid)
    mail.switch(conn, "question", False, NOW, "owner")
    with pytest.raises(mail.MailError, match="выключен"):
        mail.send(conn, box, key="question", subject="Вопрос", body="Текст", now=NOW, author="owner", order_id=cid)
    with pytest.raises(mail.MailError, match="не выбран получатель"):
        mail.send(conn, box, key="order", subject="Заказ", body="Текст", now=NOW, author="owner", order_id=cid,
                  form={"mail_pick": "1", "mail_sender": str(ids(conn)[0]["shop@example.com"])})
    book.forget_password(conn, ids(conn)[0]["shop@example.com"], NOW, "owner")
    with pytest.raises(mail.MailError, match="нет пароля"):
        mail.send(conn, box, key="order", subject="Заказ", body="Текст", now=NOW, author="owner", order_id=cid)
    assert fake_smtp.sent == [] and mail.listing_mails(conn) == []                               # nothing kept, nothing sent


def test_a_failed_letter_is_kept_and_repeated(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    client = app.test_client()
    tok = login(client)
    fake_smtp.fail = {"send": True}
    post(client, "/orders/%d/mim-mail" % cid, tok, key="return", subject="Возврат", body="Прошу согласовать возврат.")
    row = mail.listing_mails(conn)[0]
    assert row["status"] == "error" and "ошибкой" in row["error"] and fake_smtp.sent == []
    page = client.get("/supplier-mail?st=error").get_data(as_text=True)
    assert "data-retry" in page and "Ошибка (1)" in page
    fake_smtp.fail = {}
    post(client, "/supplier-mail/%d/retry" % row["id"], tok)
    again = mail.get(conn, row["id"])
    assert again["status"] == "sent" and again["tries"] == 2 and fake_smtp.sent[0]["From"] == "shop@example.com"
    with pytest.raises(mail.MailError, match="уже отправлено"):
        mail.retry(conn, app.config["SECRET_BOX"], row["id"], NOW, "owner")


def test_the_templates_change_check_variables_and_reset(tmp_path):
    app, conn = app_mail(tmp_path)
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/templates/supplier").get_data(as_text=True)
    for name in ("Заявка на заказ", "Корректировка заказа", "Возврат / согласование возврата", "Вопрос по позиции", "Списание КМ"):
        assert name in page
    post(client, "/orders/templates/supplier", tok, key="order", subject="Заказ {order_label}", body="Позиции:\n{items_supplier}\n{nope}")
    assert mail.template(conn, "order")["subject"] == "Заявка на заказ {order_label}"            # an unknown variable: refused
    post(client, "/orders/templates/supplier", tok, key="order", subject="Заказ {order_label}", body="Позиции:\n{items_supplier}")
    assert mail.template(conn, "order")["changed"]
    post(client, "/orders/templates/supplier/reset", tok, key="order")
    assert not mail.template(conn, "order")["changed"]


# ---- «Списание КМ» ------------------------------------------------------------------------------------------------------------------------

def test_the_km_file_by_letter_gets_sent_by_itself(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    one = done(conn)
    fid = km_files.make_ours(conn, [one], dt.date(2026, 12, 8), NOW, "owner")
    client = app.test_client()
    tok = login(client)
    assert 'href="/orders/km/files/%d/mail"' % fid in client.get("/orders/km/files/%d" % fid).get_data(as_text=True)
    page = client.get("/orders/km/files/%d/mail" % fid).get_data(as_text=True)
    assert 'data-mail-pick="km"' in page and ".xlsx" in page and "сам получит «Отправил»" in page and fake_smtp.sent == []
    _, people = ids(conn)
    post(client, "/orders/km/files/%d/mail" % fid, tok, subject="Списание КМ — 08.12.2026", body="Во вложении файл.", mail_pick="1",
         mail_sender=str(ids(conn)[0]["shop@example.com"]), mail_to=str(people["buh@example.com"]))
    msg = fake_smtp.sent[0]
    assert msg["To"] == "buh@example.com"
    files = list(msg.iter_attachments())
    assert len(files) == 1 and files[0].get_content() == km_files.file_data(conn, fid)[1]
    f = km_files.get_file(conn, fid)
    assert f["status"] == km_files.SENT and f["sent_by"] == "owner"                              # «Отправил» by itself (2026-12-09)
    assert orders.get_card(conn, one)["codes_written_off_at"]
    row = mail.listing_mails(conn)[0]
    assert row["km_file_id"] == fid and row["template"] == "km" and row["status"] == "sent"


def test_a_km_letter_that_failed_leaves_the_file_unsent_and_its_retry_marks_it(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    fid = km_files.make_ours(conn, [done(conn)], dt.date(2026, 12, 8), NOW, "owner")
    box = app.config["SECRET_BOX"]
    fake_smtp.fail = {"send": True}
    got = mail.send_km_file(conn, box, fid, NOW, "owner")
    assert not got["ok"] and km_files.get_file(conn, fid)["status"] == km_files.NEW
    fake_smtp.fail = {}
    again = mail.retry(conn, box, got["id"], NOW, "owner")
    assert again["ok"] and again["marked"] is not None and km_files.get_file(conn, fid)["status"] == km_files.SENT


def test_the_schedule_sends_the_file_by_letter_only_when_switched_on(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    box = app.config["SECRET_BOX"]
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    monday = dt.datetime(2026, 12, 14, 10, 7)
    assert monday.weekday() == 0
    told = []
    made = km_auto.run_schedules(conn, monday, lambda logins, text: told.append(text) or "ok", box)
    assert len(made) == 1 and fake_smtp.sent == [] and km_files.get_file(conn, made[0])["status"] == km_files.NEW   # off by default
    km_files.send(conn, made[0], "2026-12-14", NOW, "owner")                                     # sent by hand: the queue is empty again
    done(conn)
    km_auto.save_settings(conn, {**{k: "1" for k in km_auto.SWITCHES}, "unsent_days": "1", "answer_days": "2", "old_days": "14"}, NOW, "owner")
    assert km_auto.settings(conn)["mail_auto"]
    made = km_auto.run_schedules(conn, monday + dt.timedelta(days=7), lambda logins, text: told.append(text) or "ok", box)
    assert len(made) == 1 and len(fake_smtp.sent) == 1 and fake_smtp.sent[0]["To"] == "manager@example.com"
    f = km_files.get_file(conn, made[0])
    assert f["status"] == km_files.SENT and f["sent_by"] == "авто"
    assert mail.listing_mails(conn)[0]["auto"] == 1


def test_send_supplier_mail_for_the_automatic_actions(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    box = app.config["SECRET_BOX"]
    with pytest.raises(mail.MailError, match="У заказа нет"):                                     # no number of MIM: not sent
        mail.send_supplier_mail(conn, box, "return", orders.get_card(conn, cid), NOW)
    conn.execute("UPDATE order_card SET webmim_number = 'M-1' WHERE id = ?", (cid,))
    conn.commit()
    mail.save_template(conn, "question", "Вопрос {order_label}", "Заказ {order_label}", NOW, "owner")
    got = mail.send_supplier_mail(conn, box, "question", orders.get_card(conn, cid), NOW)
    assert got["ok"] and mail.get(conn, got["id"])["auto"] == 1 and fake_smtp.sent[-1]["Subject"] == "Вопрос M-1"


def test_a_letter_gone_but_not_recorded_says_so_and_the_km_letter_never_goes_from_an_order(tmp_path, fake_smtp, monkeypatch):
    app, conn = app_mail(tmp_path)
    cid = done(conn)

    def busy(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(mail, "_record", busy)
    with pytest.raises(mail.MailError, match="УШЛО"):
        mail.send(conn, app.config["SECRET_BOX"], key="order", subject="Заказ", body="Текст", now=NOW, author="owner", order_id=cid)
    assert len(fake_smtp.sent) == 1
    client = app.test_client()
    tok = login(client)
    post(client, "/orders/%d/mim-mail" % cid, tok, key="km", subject="КМ", body="без файла")
    assert len(fake_smtp.sent) == 1


def test_a_scheduled_letter_that_went_without_the_mark_never_asks_to_send_again(tmp_path, fake_smtp, monkeypatch):
    app, conn = app_mail(tmp_path)
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    km_auto.save_settings(conn, {**{k: "1" for k in km_auto.SWITCHES}, "unsent_days": "1", "answer_days": "2", "old_days": "14"}, NOW, "owner")

    def refuse(*a, **k):
        raise km_files.FileError("Этот файл отправить нельзя.")
    monkeypatch.setattr(km_files, "send", refuse)
    told = []
    made = km_auto.run_schedules(conn, dt.datetime(2026, 12, 14, 10, 7), lambda logins, text: told.append(text) or "ok", app.config["SECRET_BOX"])
    assert len(made) == 1 and len(fake_smtp.sent) == 1
    assert len(told) == 1 and "ушёл письмом, но «Отправил» не поставлено" in told[0] and "повторно файл не отправляйте" in told[0]
    assert not conn.execute("SELECT 1 FROM callback_task WHERE title LIKE 'Списание КМ: отправить файл%'").fetchone()
