"""«Письма поставщику» (supplier_mail, the owner 2026-12-08): «Подключения → Почта» (Gmail, the app password encrypted, «Проверить» only
signs in), the templates (variables of the order, on/off, the KM one is that of «Списание КМ»), «Написать поставщику» of the card,
«Отправить файл письмом» of «Списание КМ», the list with «Повторить». No real mail: smtplib is replaced by a fake."""
from __future__ import annotations

import smtplib

import pytest
from cryptography.fernet import Fernet

from panel_helpers import login, make_app, post
from test_km_files import warehouses  # noqa: F401 — the made-up warehouse of the files of MIM
from test_km_section import DONE_AT, done
from test_roles import person
from tires_sync import km_files, orders, store, supplier_mail as mail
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
    app = make_app(tmp_path, SECRET_BOX=SecretBox(Fernet.generate_key()), NOW=lambda: __import__("datetime").datetime(2026, 12, 8, 9, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, DONE_AT)
    if ready:
        mail.save_config(conn, app.config["SECRET_BOX"], {"address": "shop@example.com", "to": "manager@example.com", "cc_self": "1",
                                                          "password": "abcd efgh ijkl mnop"}, NOW, "owner")
    return app, conn


def test_the_settings_keep_the_password_encrypted_and_the_check_only_signs_in(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path, ready=False)
    client = app.test_client()
    tok = login(client)
    page = client.get("/connections/mail").get_data(as_text=True)
    assert 'href="/connections/mail"' in page and "data-mail-lacking" in page and "не задан" in page
    assert mail.lacking(conn) == ["ваш адрес Gmail", "пароль приложения Gmail", "почта менеджера MIM"]
    post(client, "/connections/mail", tok, address="shop@example.com", to="manager@example.com", cc_self="1", password="abcd efgh ijkl mnop")
    raw = conn.execute("SELECT ciphertext FROM secret WHERE kind = 'mail'").fetchone()[0]
    assert "abcd" not in raw                                                                     # encrypted, as the other secrets
    assert mail._password(conn, app.config["SECRET_BOX"]) == "abcdefghijklmnop"                  # Gmail's groups: spaces dropped
    assert mail.ready(conn) and mail.config(conn) == {"address": "shop@example.com", "to": "manager@example.com", "cc_self": True}
    page = client.get("/connections/mail").get_data(as_text=True)
    assert "abcd" not in page and "data-mail-ready" in page
    post(client, "/connections/mail/check", tok)
    assert fake_smtp.logins == [("shop@example.com", "abcdefghijklmnop")] and fake_smtp.sent == []      # signed in, no letter
    assert "вход в Gmail выполнен" in client.get("/connections/mail").get_data(as_text=True)
    post(client, "/connections/mail", tok, address="not an address", to="manager@example.com")
    assert mail.config(conn)["address"] == "shop@example.com"                                    # refused: kept as it was
    post(client, "/connections/mail", tok, address="shop@example.com", to="manager@example.com")   # the password left empty: kept
    assert mail.ready(conn) and mail.config(conn)["cc_self"] is False


def test_a_wrong_password_is_told_in_plain_words(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    fake_smtp.fail = {"login": True}
    with pytest.raises(mail.MailError, match="не принял адрес или пароль"):
        mail.check(conn, app.config["SECRET_BOX"])


def test_only_the_administrator_sets_the_mail_a_partner_sends(tmp_path):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    partner, _ = person(app, "partner")
    assert partner.post("/connections/mail", data={"csrf": "tok", "address": "x@example.com"}).status_code == 403
    assert partner.get("/orders/%d/supplier-mail" % cid).status_code == 200
    assert partner.get("/supplier-mail").status_code == 200
    for role in ("viewer", "chats"):
        other, _ = person(app, role)
        assert other.get("/orders/%d/supplier-mail" % cid).status_code == 403
        assert other.post("/orders/%d/supplier-mail" % cid, data={"csrf": "tok", "key": "order", "subject": "a", "body": "b"}).status_code == 403
        assert other.get("/supplier-mail").status_code == 403


def test_write_to_the_supplier_from_the_card(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    conn.execute("UPDATE order_card SET webmim_number = 'M-777' WHERE id = ?", (cid,))
    conn.commit()
    client = app.test_client()
    tok = login(client)
    assert 'href="/orders/%d/supplier-mail"' % cid in client.get("/orders/%d" % cid).get_data(as_text=True)
    page = client.get("/orders/%d/supplier-mail?t=correction" % cid).get_data(as_text=True)
    assert "Корректировка заказа M-777" in page and "manager@example.com" in page and "shop@example.com" in page   # to, and the copy to self
    card = orders.get_card(conn, cid)
    got = mail.draft(conn, "order", card)
    assert "M-777" in got["subject"] and " шт" in got["body"] and "₽" not in got["body"]         # positions without the prices
    post(client, "/orders/%d/supplier-mail" % cid, tok, key="order", subject="Заявка M-777", body="Добрый день! Прошу оформить.")
    assert len(fake_smtp.sent) == 1
    msg = fake_smtp.sent[0]
    assert msg["To"] == "manager@example.com" and msg["Cc"] == "shop@example.com" and msg["From"] == "shop@example.com"
    assert msg["Subject"] == "Заявка M-777" and "Прошу оформить" in msg.get_content()
    row = mail.listing_mails(conn)[0]
    assert row["status"] == "sent" and row["order_id"] == cid and row["template"] == "order" and not row["auto"]
    events = [e["text"] for e in orders.list_events(conn, cid)]
    assert "Письмо поставщику «Заявка на заказ» отправлено на manager@example.com" in events
    assert "Заявка M-777" in client.get("/supplier-mail").get_data(as_text=True)


def test_a_letter_with_a_gap_or_an_off_template_or_no_mail_is_not_sent(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    box = app.config["SECRET_BOX"]
    with pytest.raises(mail.MailError, match="пустые места"):
        mail.send(conn, box, key="order", subject="Заказ", body="Номер [Номер заказа WebMIM]", now=NOW, author="owner", order_id=cid)
    mail.switch(conn, "question", False, NOW, "owner")
    with pytest.raises(mail.MailError, match="выключен"):
        mail.send(conn, box, key="question", subject="Вопрос", body="Текст", now=NOW, author="owner", order_id=cid)
    conn.execute("DELETE FROM secret WHERE kind = 'mail'")
    conn.commit()
    with pytest.raises(mail.MailError, match="Почта не настроена"):
        mail.send(conn, box, key="order", subject="Заказ", body="Текст", now=NOW, author="owner", order_id=cid)
    assert fake_smtp.sent == [] and mail.listing_mails(conn) == []                               # nothing kept, nothing sent


def test_a_failed_letter_is_kept_and_repeated(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    client = app.test_client()
    tok = login(client)
    fake_smtp.fail = {"send": True}
    post(client, "/orders/%d/supplier-mail" % cid, tok, key="return", subject="Возврат", body="Прошу согласовать возврат.")
    row = mail.listing_mails(conn)[0]
    assert row["status"] == "error" and "ошибкой" in row["error"] and fake_smtp.sent == []
    assert any(e["text"].startswith("Письмо поставщику «Возврат / согласование возврата» не отправлено") for e in orders.list_events(conn, cid))
    page = client.get("/supplier-mail?st=error").get_data(as_text=True)
    assert "data-retry" in page and "Ошибка (1)" in page
    fake_smtp.fail = {}
    post(client, "/supplier-mail/%d/retry" % row["id"], tok)
    again = mail.get(conn, row["id"])
    assert again["status"] == "sent" and again["tries"] == 2 and len(fake_smtp.sent) == 1 and fake_smtp.sent[0]["Subject"] == "Возврат"
    with pytest.raises(mail.MailError, match="уже отправлено"):
        mail.retry(conn, app.config["SECRET_BOX"], row["id"], NOW, "owner")


def test_the_templates_change_check_variables_and_reset(tmp_path):
    app, conn = app_mail(tmp_path)
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/templates/supplier").get_data(as_text=True)
    for name in ("Заявка на заказ", "Корректировка заказа", "Возврат / согласование возврата", "Вопрос по позиции", "Списание КМ"):
        assert name in page
    assert 'href="/orders/km?tab=schedule"' in page                                              # the KM one: one place to change it
    post(client, "/orders/templates/supplier", tok, key="order", subject="Заказ {order_label}", body="Позиции:\n{items_supplier}\n{nope}")
    assert mail.template(conn, "order")["subject"] == "Заявка на заказ {order_label}"            # an unknown variable: refused
    post(client, "/orders/templates/supplier", tok, key="order", subject="Заказ {order_label}", body="Позиции:\n{items_supplier}")
    t = mail.template(conn, "order")
    assert t["subject"] == "Заказ {order_label}" and t["changed"]
    post(client, "/orders/templates/supplier/switch", tok, key="order", on="0")
    assert not mail.template(conn, "order")["enabled"] and mail.template(conn, "order")["subject"] == "Заказ {order_label}"
    post(client, "/orders/templates/supplier/reset", tok, key="order")
    t = mail.template(conn, "order")
    assert not t["changed"] and not t["enabled"]                                                 # the text back, the switch stays


def test_the_km_file_goes_attached_by_hand_only(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    one = done(conn)
    fid = km_files.make_ours(conn, [one], __import__("datetime").date(2026, 12, 8), NOW, "owner")
    client = app.test_client()
    tok = login(client)
    assert 'href="/orders/km/files/%d/mail"' % fid in client.get("/orders/km/files/%d" % fid).get_data(as_text=True)
    page = client.get("/orders/km/files/%d/mail" % fid).get_data(as_text=True)
    assert "Списание КМ" in page and ".xlsx" in page and "manager@example.com" in page and fake_smtp.sent == []
    post(client, "/orders/km/files/%d/mail" % fid, tok, subject="Списание КМ — 08.12.2026", body="Во вложении файл.")
    msg = fake_smtp.sent[0]
    files = [p for p in msg.iter_attachments()]
    assert len(files) == 1 and files[0].get_filename().endswith(".xlsx") and files[0].get_content() == km_files.file_data(conn, fid)[1]
    assert km_files.get_file(conn, fid)["status"] == km_files.NEW                                 # «Отправил» stays the person's
    row = mail.listing_mails(conn)[0]
    assert row["km_file_id"] == fid and row["template"] == "km" and row["status"] == "sent"


def test_send_supplier_mail_for_the_automatic_actions(tmp_path, fake_smtp):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    card = orders.get_card(conn, cid)
    box = app.config["SECRET_BOX"]
    with pytest.raises(mail.MailError, match="У заказа нет"):                                     # no number of MIM: not sent
        mail.send_supplier_mail(conn, box, "return", card, NOW)
    conn.execute("UPDATE order_card SET webmim_number = 'M-1' WHERE id = ?", (cid,))
    conn.commit()
    card = orders.get_card(conn, cid)
    mail.save_template(conn, "question", "Вопрос {order_label}", "Заказ {order_label}", NOW, "owner")
    got = mail.send_supplier_mail(conn, box, "question", card, NOW)
    assert got["ok"] and mail.get(conn, got["id"])["auto"] == 1 and mail.get(conn, got["id"])["author"] == "авто"
    assert fake_smtp.sent[-1]["Subject"] == "Вопрос M-1"


def test_a_letter_gone_but_not_recorded_says_so_and_bad_inputs_are_refused(tmp_path, fake_smtp, monkeypatch):
    app, conn = app_mail(tmp_path)
    cid = done(conn)
    box = app.config["SECRET_BOX"]
    with pytest.raises(mail.MailError, match="латинские"):
        mail.save_config(conn, box, {"address": "shop@example.com", "to": "manager@example.com", "password": "пароль"}, NOW, "owner")
    with pytest.raises(mail.MailError, match="не похоже"):
        mail.save_config(conn, box, {"address": "магазин@example.com", "to": "manager@example.com"}, NOW, "owner")

    def busy(*a, **k):
        raise __import__("sqlite3").OperationalError("database is locked")
    monkeypatch.setattr(mail, "_record", busy)
    with pytest.raises(mail.MailError, match="УШЛО"):
        mail.send(conn, box, key="order", subject="Заказ", body="Текст", now=NOW, author="owner", order_id=cid)
    assert len(fake_smtp.sent) == 1
    client = app.test_client()
    tok = login(client)
    post(client, "/orders/%d/supplier-mail" % cid, tok, key="km", subject="КМ", body="без файла")
    assert len(fake_smtp.sent) == 1                                                              # the KM letter never goes from an order
