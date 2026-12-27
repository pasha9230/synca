"""The faults found by the map of the bot's ways (2026-12-26): a greeting at the head of a request, the commands with the switches off,
«Связаться» without the questions to the manager, the consent before a number outside the checkout, the marks of /start in Max, «Другое»
quantity and the texts of the catalog. Synthetic data only; nothing leaves the test."""
from __future__ import annotations

import json

from test_bot import NOW, add_points, load_of, say, world
from test_bot import setup  # noqa: F401 — the fixture of the bot's tests
from test_bot_scenario import datas, switch, texts
from tires_sync import bot, bot_max, bot_order, bot_parse, bot_setup


# ---- 1. a greeting is only a short greeting ------------------------------------------------------------------------------------------

def test_a_greeting_with_a_size_is_a_request_and_a_short_one_is_a_greeting():
    assert bot_parse.is_hello("/start") and bot_parse.is_hello("/start kanal")
    assert bot_parse.is_hello("Привет") and bot_parse.is_hello("Добрый день!") and bot_parse.is_hello("Меню")
    assert not bot_parse.is_hello("Привет, нужна зима 205/55 R16")
    assert not bot_parse.is_hello("Добрый день, есть зимние шипованные?")
    assert not bot_parse.is_hello("Здравствуйте, какие сроки доставки?")
    assert not bot_parse.is_hello("Добрый день подскажите пожалуйста есть ли у вас что-нибудь")


def test_a_greeting_with_a_size_searches_that_size(tmp_path):
    w = world(tmp_path)
    _d, outs = say(w, {"text": "Привет, нужна зима 205/55 R16"})
    assert "Здравствуйте! Я помогу" not in texts(outs)
    d, _o = say(w, {"text": "Меню"})
    assert "q" not in d["state"] or not d["state"]["q"].get("width")


def test_a_greeting_during_the_checkout_keeps_it(tmp_path):
    w = world(tmp_path)
    say(w, {"data": "buy:100"})
    d, outs = say(w, {"text": "Добрый день"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["co_hello"] and "co:x" in datas(outs)
    assert d["state"]["co"]["step"] == "qty" and d["state"]["co"]["goods"] == "100"
    d, outs = say(w, {"data": "q:4"})
    assert d["state"]["co"]["qty"] == 4
    d, outs = say(w, {"text": "/start"})                            # the command itself still starts anew
    assert "co" not in d["state"]


def test_menu_and_nachat_during_the_checkout_start_anew_as_before(tmp_path):
    w = world(tmp_path)
    for word in ("Меню", "Начать", "старт"):
        say(w, {"data": "buy:100"})
        d, outs = say(w, {"text": word})
        assert "co" not in d["state"] and outs[0]["text"] != bot_setup.DEFAULTS["co_hello"]


def test_a_checkout_left_long_ago_is_not_kept_by_a_greeting(tmp_path):
    w = world(tmp_path)
    d, _o = say(w, {"data": "buy:100"})
    assert d["state"]["co_at"] == NOW
    state = dict(d["state"], co_at="2026-10-22T05:00:00")              # the last step 31 hours before
    w["conn"].execute("UPDATE bot_dialog SET state = ? WHERE id = ?", (json.dumps(state, ensure_ascii=False), d["id"]))
    w["conn"].commit()
    d, outs = say(w, {"text": "Здравствуйте"})
    assert "co" not in d["state"] and "co_at" not in d["state"] and outs[0]["text"] != bot_setup.DEFAULTS["co_hello"]


def test_a_greeting_during_the_request_of_a_partner_starts_anew(tmp_path):
    w = world(tmp_path)
    switch(w, partners=True, links=True)
    d, _o = say(w, {"text": "/start partner"})
    assert (d["state"].get("co") or {}).get("flow") == "partner"
    d, outs = say(w, {"text": "Привет"})
    assert outs[0]["text"] != bot_setup.DEFAULTS["co_hello"] and "co" not in d["state"]


def test_the_new_texts_are_the_owners(tmp_path, monkeypatch):
    w = world(tmp_path)
    form = {"t_qty_size": "Нужно число.", "t_points_none": "Звоните.", "t_points_head": "Точки:"}
    form.update({"zone_name_%d" % i: n for i, (n, _p) in enumerate(bot_setup.zones(w["conn"]))})
    form.update({"zone_price_%d" % i: str(p) for i, (_n, p) in enumerate(bot_setup.zones(w["conn"]))})
    bot_setup.save(w["conn"], form, NOW, "owner")
    with monkeypatch.context() as m:
        m.setattr(bot_order, "points", lambda conn: [])                  # no points of pickup
        _d, outs = say(w, {"text": "/adresa"})
    assert outs[0]["text"] == "Звоните."
    add_points(w["conn"])
    _d, outs = say(w, {"text": "/adresa"})
    assert outs[0]["text"].startswith("Точки:\n")
    say(w, {"data": "buy:100"})
    say(w, {"data": "q:other"})
    _d, outs = say(w, {"text": "205/55 R16"})
    assert outs[0]["text"] == "Нужно число."


# ---- 2. the commands always work ----------------------------------------------------------------------------------------------------

def test_the_commands_work_with_every_switch_off(tmp_path):
    w = world(tmp_path)
    add_points(w["conn"])
    _d, outs = say(w, {"text": "/zakazy"})
    assert "Заказов из этого чата пока нет" in outs[0]["text"]
    _d, outs = say(w, {"text": "/vopros@test_shop_bot"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["contact_call"] and "call" in datas(outs)
    _d, outs = say(w, {"text": "/adresa"})
    assert "ул. Тестовая, 1" in outs[0]["text"] and "пр. Примерный, 2" in outs[0]["text"]
    assert "Не понял размер" not in texts(outs)


def test_adresa_with_faq_on_is_the_text_of_the_panel(tmp_path):
    w = world(tmp_path)
    add_points(w["conn"])
    switch(w, faq=True)
    _d, outs = say(w, {"text": "/adresa"})
    assert outs[0]["text"].startswith("Наши точки:") and "ежедневно" in outs[0]["text"]


# ---- 3. «Связаться» tells the truth --------------------------------------------------------------------------------------------------

def test_svyazatsya_promises_an_answer_here_only_when_the_questions_go(tmp_path):
    w = world(tmp_path)
    d, outs = say(w, {"text": "Связаться"})
    assert "ответит в этом чате" not in outs[0]["text"] and outs[0]["text"] == bot_setup.DEFAULTS["contact_call"]
    assert not d["state"].get("ask")
    switch(w, ask=True)
    d, outs = say(w, {"text": "Связаться"})
    assert "ответит в этом чате" in outs[0]["text"] and d["state"].get("ask") == 1
    switch(w, catalog=True)                                         # the catalog, «ask» off: no promise either
    _d, outs = say(w, {"text": "Связаться"})
    assert "ответит в этом чате" not in outs[0]["text"] and bot_setup.DEFAULTS["contact_call"] in outs[0]["text"]


def test_the_text_of_svyazatsya_is_the_owners(tmp_path):
    w = world(tmp_path)
    form = {"t_contact_call": "Звоните нам."}
    form.update({"zone_name_%d" % i: n for i, (n, _p) in enumerate(bot_setup.zones(w["conn"]))})
    form.update({"zone_price_%d" % i: str(p) for i, (_n, p) in enumerate(bot_setup.zones(w["conn"]))})
    bot_setup.save(w["conn"], form, NOW, "owner")
    _d, outs = say(w, {"text": "Связаться"})
    assert outs[0]["text"] == "Звоните нам."


# ---- 4. the consent before a number outside the checkout -----------------------------------------------------------------------------

def test_pozvonite_mne_with_the_contacts_on_asks_the_consent_first(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    switch(w, contacts=True)
    d, outs = say(w, {"data": "call"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["contact_ask"] and outs[0]["ask_phone"] and outs[0]["consent"]
    assert not d["phone"] and not conn.execute("SELECT COUNT(*) FROM bot_consent").fetchone()[0]
    d, outs = say(w, {"phone": "+79000000007", "contact_own": True})
    assert "перезвонит" in outs[0]["text"] and d["phone"] == "+79000000007"
    assert tuple(conn.execute("SELECT version, how, phone FROM bot_consent").fetchone()) == (1, "contact", "+79000000007")
    _d, outs = say(w, {"data": "call"})                              # the consent is there: no second ask
    assert "уже передана" in outs[0]["text"]


def test_a_number_written_unasked_with_the_contacts_on_is_kept_only_after_the_consent(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    switch(w, contacts=True)
    d, outs = say(w, {"text": "+7 900 000-00-08"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["contact_ask"] and outs[0]["consent"] and not d["phone"]
    d, outs = say(w, {"text": "+7 900 000-00-08"})
    assert d["phone"] == "+79000000008" and "записал" in outs[0]["text"]
    assert conn.execute("SELECT how FROM bot_consent").fetchone()[0] == "typed"


def test_the_contacts_off_the_number_is_taken_as_before(tmp_path):
    w = world(tmp_path)
    d, outs = say(w, {"data": "call"})
    assert outs[0]["text"] == bot.ASK_PHONE and not outs[0].get("consent")
    d, outs = say(w, {"text": "+7 900 000-00-09"})
    assert "перезвонит" in outs[0]["text"] and not w["conn"].execute("SELECT COUNT(*) FROM bot_consent").fetchone()[0]
    d, outs = say(w, {"text": "+7 900 000-00-10"}, chat="556")
    assert d["phone"] == "+79000000010" and "записал" in outs[0]["text"]


# ---- 7. Max: the marks of /start -----------------------------------------------------------------------------------------------------

def test_max_bot_started_with_a_payload_is_start_with_the_mark(tmp_path):
    update = {"update_type": "bot_started", "timestamp": 5, "chat_id": 9, "user": {"user_id": 77, "name": "Новый"},
              "payload": "size-205-55-r16"}
    uid, event, _cb = bot_max.event_of(update)
    assert uid == "77" and event["text"] == "/start size-205-55-r16"
    assert bot_max.event_of({"update_type": "bot_started", "user": {"user_id": 77}})[1]["text"] == "/start"
    w = world(tmp_path)
    switch(w, links=True)
    d, outs = bot.handle(w["conn"], "max", uid, event, NOW, load_of(w["conn"]))
    assert d["state"]["src"] == "size-205-55-r16" and d["state"]["q"]["width"] == 205
    _u, event, _c = bot_max.event_of(dict(update, payload="kanal", user={"user_id": 78}))
    d, outs = bot.handle(w["conn"], "max", "78", event, NOW, load_of(w["conn"]))
    assert d["state"]["src"] == "kanal" and outs[0]["text"] == bot_setup.text(w["conn"], "greet_kanal")


# ---- 8. «Другое» quantity and the texts of the catalog -------------------------------------------------------------------------------

def test_a_size_on_other_quantity_is_asked_again(tmp_path):
    w = world(tmp_path)
    say(w, {"data": "buy:100"})
    say(w, {"data": "q:other"})
    d, outs = say(w, {"text": "205 55 16"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["qty_size"] and d["state"]["co"]["step"] == "qty_other" and "qty" not in d["state"]["co"]
    d, _o = say(w, {"text": "3"})
    assert d["state"]["co"]["qty"] == 3


def test_the_hints_name_the_catalog_when_it_is_on(tmp_path):
    w = world(tmp_path)
    _d, outs = say(w, {"text": "/zakazy"})
    assert "«Подобрать шины»" in outs[0]["text"]
    _d, outs = say(w, {"data": "zzz"})
    assert "«Подобрать шины»" in outs[0]["text"]
    switch(w, catalog=True)
    _d, outs = say(w, {"text": "/zakazy"}, chat="557")
    assert "«Каталог»" in outs[0]["text"] and "Подобрать шины" not in outs[0]["text"]
    _d, outs = say(w, {"data": "ok:old"}, chat="557")
    assert "«Каталог»" in outs[0]["text"]
    _d, outs = say(w, {"data": "ph:new"}, chat="557")
    assert "«Каталог»" in outs[0]["text"]


def test_the_hint_of_the_page_of_the_bots_is_current(tmp_path):
    w = world(tmp_path)
    page = w["owner"].get("/connections/bots").get_data(as_text=True)
    assert "«Хочу эти» создаёт" not in page and "«Выбрать» под шиной" in page
