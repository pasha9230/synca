"""Автосообщения клиенту в «Настройка → Шаблоны сообщений» (the owner 2026-12-01): the texts that go to the client by themselves may name the
order's data through variables ({order_label}, {items}, {total}, {point}, {point_address}, {hold_until}…); the defaults stay word for word
the texts sent before; a value the order lacks never prints «None» or «{…}»; «Предпросмотр» on an example order; changing: as before."""
from __future__ import annotations

from datetime import datetime

import pytest

from panel_helpers import login, make_app, shared_mark_of
from test_order_wait_auto import WORDS, env, price_of, run, tire, waiting  # noqa: F401  (env: the fixture)
from test_stuck_sending import Sender
from tires_sync import message_texts as mt, order_autosend, order_templates as tpl, order_wait, orders, store, users

NOW = "2026-10-12T12:00:00"
CLIENT_DEFAULTS = {        # the texts the client got before this change, word for word
    mt.WAIT_FOUND: "Добрый день. Ранее вас добавляли в лист ожидания, «{name}» появилось в наличии у нас на складе. Цена: {price} за штуку. "
                   "Актуально ещё? Это авто-сообщение. Можете ответить: Да — тогда позову менеджера. Нет — тогда закрою это ожидание и не "
                   "будем вас беспокоить.",
    mt.WAIT_ANALOG: "Добрый день. Ранее вас добавляли в лист ожидания: у нас на складе появился аналог — «{name}». Цена: {price} за штуку. "
                    "Актуально ещё? Это авто-сообщение. Можете ответить: Да — тогда позову менеджера. Нет — тогда закрою это ожидание и не "
                    "будем вас беспокоить.",
    mt.RESERVE_CLARIFY: "Уточните, пожалуйста: вы уже забрали заказ? Напишите «забрал», если забрали, или «продлить», если нужно ещё два дня.",
    "reserve_client": "Здравствуйте! Планируете забрать заказ? резерв истекает сегодня. Если планируете забрать, сообщите дату",
    "autosend_ask": "Здравствуйте! Подскажите, пожалуйста, вы решили, будете брать шины? Если остались вопросы, напишите, мы ответим.",
    "autosend_deal": "Здравствуйте! Пишем, как договаривались. Подскажите, пожалуйста, всё в силе?",
}


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def test_the_client_defaults_are_the_old_texts_word_for_word(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    for key, old in CLIENT_DEFAULTS.items():
        assert mt.BY_KEY[key]["default"] == old, key
        assert mt.body(conn, key) == old, key                      # nothing saved: the sender takes the old text
    assert mt.text(conn, mt.RESERVE_CLARIFY) == CLIENT_DEFAULTS[mt.RESERVE_CLARIFY]


def test_every_client_text_offers_the_orders_variables_and_refuses_unknown_ones():
    for item in mt.TEXTS:
        if item["to"] != "client":
            continue
        assert set(tpl.VARIABLES) <= set(item["variables"]), item["key"]
        for name in ("order_label", "order_no", "items", "total", "point", "point_address", "hold_until"):
            body = item["default"] + " Заказ №{%s}" % name
            assert mt.check(item, body)[0] == body
        with pytest.raises(orders.OrderError, match=r"Неизвестная подстановка: \{номер\}"):
            mt.check(item, item["default"] + " {номер}")


def _card(conn, webmim=""):
    orders.ensure_pipeline(conn, NOW)
    card = orders.create_card(conn, {"client_name": "Иван"}, NOW, "worker2")
    if webmim:
        conn.execute("UPDATE order_card SET webmim_number = ? WHERE id = ?", (webmim, card))
        conn.commit()
    return orders.get_card(conn, card)


def test_order_label_is_the_webmim_number_else_the_panels_and_never_empty(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    bare = _card(conn)
    placed = _card(conn, webmim="5550001")
    assert tpl.values(conn, bare, NOW)["order_label"] == str(bare["id"])
    assert tpl.values(conn, placed, NOW)["order_label"] == "5550001"
    assert tpl.render(conn, bare, "Заказ №{order_label}", NOW) == ("Заказ №%d" % bare["id"], [])


def test_an_empty_value_prints_neither_none_nor_braces(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    card = _card(conn)                                             # no WebMIM number, no point, no positions
    text, missing = tpl.render(conn, card, "Заказ {webmim_number}, точка {point}.", NOW)
    assert "None" not in text and "{" not in text and missing        # lacking: such a text does not go by itself (send_to_client)
    shown = mt.preview(conn, mt.RESERVE_CLARIFY, "Заказ {webmim_number}, №{order_label}", card, NOW)
    assert shown["text"] == "Заказ [Номер заказа WebMIM], №%d" % card["id"] and shown["missing"] == ["Номер заказа WebMIM"]
    assert "None" not in shown["text"]


def test_the_preview_fills_the_order_names_own_values_and_unknown_ones(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    card = _card(conn, webmim="5550001")
    shown = mt.preview(conn, mt.WAIT_FOUND, "«{name}» по {price}. Заказ №{order_label}, {client_name}. {nope}", card, NOW)
    assert shown == {"text": "«[Наименование шины]» по [Цена за штуку]. Заказ №5550001, Иван. {nope}", "unknown": ["nope"], "missing": [],
                     "order": str(card["id"])}
    assert mt.preview(conn, mt.RESERVE_CLARIFY, None, card, NOW)["text"] == CLIENT_DEFAULTS[mt.RESERVE_CLARIFY]     # the text saved now
    assert mt.example_order(conn) is None                         # no order with a position yet
    with pytest.raises(orders.OrderError):
        mt.example_order(conn, 999999)


def test_the_waitlist_offer_goes_with_the_orders_number_when_the_text_names_it(env):
    conn, _chat = env
    item = mt.BY_KEY[mt.WAIT_FOUND]
    mt.save(conn, mt.WAIT_FOUND, item["default"] + " Заказ №{order_label}.", "owner", NOW)
    card, sender = waiting(env), Sender()
    assert run(conn, sender, [tire()])["exact"] == [card]
    assert sender.sent == [WORDS % ("Ikon Autograph 205/55 R16", "8 500 ₽") + " Заказ №%d." % card]


def test_the_waitlist_offer_with_a_value_the_order_lacks_does_not_go_by_itself(env):
    conn, _chat = env
    mt.save(conn, mt.WAIT_FOUND, mt.BY_KEY[mt.WAIT_FOUND]["default"] + " WebMIM {webmim_number}.", "owner", NOW)
    card, sender = waiting(env), Sender()
    run(conn, sender, [tire()])
    assert sender.sent == []                                       # never «WebMIM .» nor «WebMIM None.»
    form = order_wait.form_text(conn, orders.get_card(conn, card), [tire()], price_of, kind="exact")
    assert form.endswith("WebMIM [Номер заказа WebMIM].") and tpl.unfilled(form)     # the manager's form: the gap is named, never sent as is


def test_the_waitlist_default_still_goes_word_for_word(env):
    conn, _chat = env
    card, sender = waiting(env), Sender()
    assert run(conn, sender, [tire()])["exact"] == [card]
    assert sender.sent == [WORDS % ("Ikon Autograph 205/55 R16", "8 500 ₽")]


def test_the_autosend_form_fills_the_orders_values(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    card = _card(conn, webmim="5550001")
    assert order_autosend.form_text(conn, card["id"], "ask") == CLIENT_DEFAULTS["autosend_ask"]          # the default as before
    conn.execute("INSERT INTO order_template (name, audience, body) VALUES (?, 'client', ?)",
                 (tpl.AUTOSEND_ASK_SAMPLE[0], "Заказ №{order_label}: решили? {transfer_number}"))
    conn.commit()
    assert order_autosend.form_text(conn, card["id"], "ask") == "Заказ №5550001: решили? [Номер перемещения]"


def _app(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 10, 12, 9, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    return app, conn


def test_the_preview_route_answers_the_owner_and_never_saves(tmp_path):
    app, conn = _app(tmp_path)
    client = app.test_client()
    tok = login(client)
    card = _card(conn, webmim="5550001")
    page = client.get("/orders/templates").get_data(as_text=True)
    assert "data-preview" in page and 'id="tpl-preview-order"' in page and 'data-vars="' in page
    r = client.post("/orders/templates/text/preview", data={"csrf": tok, "key": mt.RESERVE_CLARIFY, "body": "Заказ №{order_label}",
                                                            "order": str(card["id"])}, headers={"X-Requested-With": "fetch"})
    assert r.get_json() == {"ok": True, "text": "Заказ №5550001", "unknown": [], "missing": [], "order": str(card["id"])}
    assert mt.body(conn, mt.RESERVE_CLARIFY) == CLIENT_DEFAULTS[mt.RESERVE_CLARIFY]           # nothing saved
    bad = client.post("/orders/templates/text/preview", data={"csrf": tok, "key": mt.RESERVE_CLARIFY, "body": "x", "order": "abc"})
    assert bad.get_json()["ok"] is False


@pytest.mark.parametrize("role", ["point", "chats"])
def test_who_may_not_change_the_texts_neither_saves_nor_previews(tmp_path, role):
    app, conn = _app(tmp_path)
    users.add_user(conn, role + "1", "длинный-пароль-1", NOW, role=role,
                   point_id=conn.execute("INSERT INTO point (name) VALUES ('Т')").lastrowid if role == "point" else None)
    conn.commit()
    other = app.test_client()
    with other.session_transaction() as session:
        session.update(user=role + "1", epoch=store.get_session_epoch(conn, role + "1"), csrf="tok", pw=shared_mark_of(app))
    body = CLIENT_DEFAULTS[mt.RESERVE_CLARIFY] + " №{order_label}"
    assert other.post("/orders/templates/text", data={"csrf": "tok", "key": mt.RESERVE_CLARIFY, "body": body}).status_code in (302, 403)
    assert mt.body(conn, mt.RESERVE_CLARIFY) == CLIENT_DEFAULTS[mt.RESERVE_CLARIFY]
    assert other.post("/orders/templates/text/preview", data={"csrf": "tok", "key": mt.RESERVE_CLARIFY, "body": "x"}).status_code == 403


def test_the_owner_saves_a_client_text_with_the_orders_variables(tmp_path):
    app, conn = _app(tmp_path)
    client = app.test_client()
    tok = login(client)
    body = CLIENT_DEFAULTS["reserve_client"] + " Заказ №{order_label}, {items}, {total} ₽, {point}, {point_address}, до {hold_until}."
    client.post("/orders/templates/text", data={"csrf": tok, "key": "reserve_client", "body": body})
    assert mt.body(conn, "reserve_client") == body


def _as(app, conn, role):
    users.add_user(conn, role + "1", "длинный-пароль-1", NOW, role=role)
    conn.commit()
    other = app.test_client()
    with other.session_transaction() as session:
        session.update(user=role + "1", epoch=store.get_session_epoch(conn, role + "1"), csrf="tok", pw=shared_mark_of(app))
    return other


def test_the_partner_changes_resets_and_previews_the_texts_like_the_owner(tmp_path):
    """The owner 2026-12-01: the partner changes «Шаблоны сообщений» and looks at «Предпросмотр»; the switch of the waitlist stays the owner's."""
    app, conn = _app(tmp_path)
    partner = _as(app, conn, "partner")
    card = _card(conn, webmim="5550001")
    page = partner.get("/orders/templates").get_data(as_text=True)
    assert 'action="/orders/templates/text"' in page and "data-preview" in page and 'id="tpl-preview-order"' in page
    assert 'action="/orders/templates/wait-auto"' not in page and "Включает и выключает администратор." in page
    body = CLIENT_DEFAULTS[mt.RESERVE_CLARIFY] + " №{order_label}"
    assert partner.post("/orders/templates/text", data={"csrf": "tok", "key": mt.RESERVE_CLARIFY, "body": body}).status_code == 302
    assert mt.body(conn, mt.RESERVE_CLARIFY) == body
    r = partner.post("/orders/templates/text/preview", data={"csrf": "tok", "key": mt.RESERVE_CLARIFY, "body": "Заказ №{order_label}",
                                                             "order": str(card["id"])})
    assert r.get_json()["ok"] is True and r.get_json()["text"] == "Заказ №5550001"
    partner.post("/orders/templates/text/reset", data={"csrf": "tok", "key": mt.RESERVE_CLARIFY})
    assert mt.body(conn, mt.RESERVE_CLARIFY) == CLIENT_DEFAULTS[mt.RESERVE_CLARIFY]
    was = order_wait.auto_on(conn)
    assert partner.post("/orders/templates/wait-auto", data={"csrf": "tok", "on": "0" if was else "1"}).status_code == 403
    assert order_wait.auto_on(conn) == was


def test_the_viewer_neither_saves_nor_previews(tmp_path):
    app, conn = _app(tmp_path)
    viewer = _as(app, conn, "viewer")
    body = CLIENT_DEFAULTS[mt.RESERVE_CLARIFY] + " №{order_label}"
    assert viewer.post("/orders/templates/text", data={"csrf": "tok", "key": mt.RESERVE_CLARIFY, "body": body}).status_code == 403
    assert mt.body(conn, mt.RESERVE_CLARIFY) == CLIENT_DEFAULTS[mt.RESERVE_CLARIFY]
    assert viewer.post("/orders/templates/text/preview", data={"csrf": "tok", "key": mt.RESERVE_CLARIFY, "body": "x"}).status_code == 403
