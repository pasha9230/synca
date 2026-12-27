"""The bot-seller, the scenario of 2026-12-25 (bot_setup, bot_ask, bot_partner; bot.py, bot_order.py, bot_notify.py): every switch is off by
default and the bot then behaves as before; the answers without a manager; a question to the manager in Telegram and his answer back to the
buyer; /start with a mark (size, kanal, partner); delivery and mounting in the order; the request of a partner → «B2B → Заявки»; the notice
of a cancelled order; the page «Подключения → Боты → Ответы и заказ». Synthetic data only; nothing leaves the test (fake transports)."""
from __future__ import annotations

import json

from test_bot import NOW, add_points, load_of, ok_of, say, stage_of, turn_on, world
from tires_sync import (b2b_clients, bot, bot_ask, bot_notify, bot_setup, connections, message_texts, messenger_tg as mt, order_notify,
                        orders, store)

NOTIFY_TOKEN = "654321:ABCDEFGHIJKLMNOPQRSTUV"
OLGA_TG = "7001"


def switch(w, **flags):
    form = {"on_" + k: "1" for k, v in flags.items() if v}
    form.update({"zone_name_%d" % i: n for i, (n, _p) in enumerate(bot_setup.zones(w["conn"]))})
    form.update({"zone_price_%d" % i: str(p) for i, (_n, p) in enumerate(bot_setup.zones(w["conn"]))})
    bot_setup.save(w["conn"], form, NOW, "owner")


def texts(outs):
    return "\n".join(o.get("text") or "" for o in outs)


def datas(outs):
    return [b[1] for o in outs for row in o.get("buttons") or [] for b in row]


# ---- off: as before -------------------------------------------------------------------------------------------------------------------

def test_all_switches_off_by_default_the_bot_is_as_before(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    assert not any(v for k, v in bot_setup.flags(conn).items() if k not in bot_setup.DEFAULT_ON)
    assert bot_setup.DEFAULT_ON == {"staff"} and not message_texts.enabled(conn, message_texts.BOT_CANCELLED)   # the owner 2026-12-26: staff on
    _d, outs = say(w, {"text": "/start size-205-55-r16"})
    assert outs[0]["text"] == bot.GREETING
    _d, outs = say(w, {"text": "/start partner"})
    assert outs[0]["text"] == bot.GREETING
    say(w, {"text": "Связаться"})
    _d, outs = say(w, {"text": "Есть ли у вас скидки на комплект"})
    assert outs[0]["text"] == bot.MANAGER
    for _ in range(3):
        _d, outs = say(w, {"text": "ну что там"})
        assert outs[0]["text"].startswith("Не понял размер")
    assert not conn.execute("SELECT COUNT(*) FROM bot_ask").fetchone()[0]
    say(w, {"data": "buy:101"})
    _d, outs = say(w, {"data": "q:2"})
    assert "Как к вам обращаться" in outs[0]["text"]                                 # no «Как получить»: delivery is off
    assert [label for row in bot.MENU for label in row] == ["Подобрать шины", "Мои заказы", "Связаться"]   # no «партнёр» in the menu


# ---- the answers without a manager ---------------------------------------------------------------------------------------------------

def test_faq_answers_by_the_scenario_and_the_manager_topics(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    add_points(conn)
    switch(w, faq=True)
    _d, outs = say(w, {"text": "Где вы находитесь и до скольки работаете?"})
    assert "Бета, ул. Тестовая, 1" in outs[0]["text"] and "9:00 до 20:00" in outs[0]["text"] and "10–20" not in outs[0]["text"]
    _d, outs = say(w, {"text": "как оплатить"})
    assert outs[0]["text"] == "Оплата при получении."
    _d, outs = say(w, {"text": "сроки доставки?"})
    assert "1–2 дня" in outs[0]["text"] and "990 ₽" in outs[0]["text"] and "1 490 ₽" in outs[0]["text"]
    _d, outs = say(w, {"text": "какого года шины"})
    assert "не обещаем" in outs[0]["text"]
    _d, outs = say(w, {"text": "а скидка будет?"})
    assert "подскажет менеджер" in outs[0]["text"] and datas(outs) == ["call"]       # «ask» off: the call button
    switch(w, faq=True, ask=True)
    _d, outs = say(w, {"text": "нужен счёт на юрлицо"})
    assert "Передал менеджеру" in outs[0]["text"] and conn.execute("SELECT text FROM bot_ask").fetchone()[0] == "нужен счёт на юрлицо"
    _d, outs = say(w, {"text": "гарантия на зима 205/55 R16"})                       # a topic and a size: the answer, then the search
    assert "Брак решаем сами" in outs[0]["text"] and "Шипованные или без шипов?" in texts(outs)
    store.set_state(conn, bot_setup.KEY, json.dumps({"on": {"faq": True}, "texts": {"faq_pay": "Оплата наличными или картой на точке."}}))
    _d, outs = say(w, {"text": "оплата"})
    assert outs[0]["text"] == "Оплата наличными или картой на точке."                 # the owner's text


# ---- a question to the manager -------------------------------------------------------------------------------------------------------

class FakeTg:
    def __init__(self):
        self.calls, self.next_id = [], 500

    def __call__(self, method, url, headers, body):
        name = url.rsplit("/", 1)[-1]
        self.calls.append((name, json.loads(body.decode("utf-8")) if body else {}))
        if name == "sendMessage":
            self.next_id += 1
            return 200, {}, json.dumps({"ok": True, "result": {"message_id": self.next_id}}).encode()
        return 200, {}, json.dumps({"ok": True, "result": {"username": "test_shop_bot"}}).encode()

    def sent(self):
        return [d for n, d in self.calls if n == "sendMessage"]


def ask_world(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    box = w["app"].config["SECRET_BOX"]
    connections.set_secret(conn, box, "telegram", 0, "bot_token", NOTIFY_TOKEN, NOW, "owner")
    order_notify.set_user_chat(conn, "olga", OLGA_TG, NOW, "owner")
    bot.save_settings(conn, new_mode="site", to="olga", now=NOW, author="owner")
    conn.commit()
    return w, box


def test_a_question_goes_to_the_manager_and_his_answer_back_to_the_buyer(tmp_path):
    w, box = ask_world(tmp_path)
    conn = w["conn"]
    turn_on(w)                                                                       # the shop bot on (its answers go through it)
    http = FakeTg()
    switch(w, ask=True)
    _d, outs = say(w, {"text": "Связаться"})
    _d, outs = say(w, {"text": "Подойдут ли шины на мой кроссовер?"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["ask_done"]
    d = bot.dialog(conn, "tg", "555", "", "", NOW)
    assert bot_ask.forward_tick(conn, box, NOW, http) == 1
    sent = http.sent()[-1]
    assert sent["chat_id"] == OLGA_TG and "Подойдут ли шины" in sent["text"] and "ivan_test" in sent["text"]
    assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "botq:%d" % d["id"]
    assert bot_ask.forward_tick(conn, box, NOW, http) == 0                           # once
    news = http.next_id
    reply = {"update_id": 1, "message": {"message_id": 9001, "chat": {"id": int(OLGA_TG), "type": "private"}, "from": {"id": int(OLGA_TG)},
                                         "text": "Да, подойдут", "reply_to_message": {"message_id": news}}}
    assert mt.take(conn, box, reply, NOW, http, NOTIFY_TOKEN)
    to_buyer = [s for s in http.sent() if s["chat_id"] == "555"]
    assert to_buyer and to_buyer[-1]["text"] == "Да, подойдут"
    assert bot.messages(conn, d["id"])[-1]["author"] == "olga" and "Отправлено покупателю" in http.sent()[-1]["text"]
    # «Ответить» then the next text
    say(w, {"text": "Связаться"})
    say(w, {"text": "А ещё вопрос"})
    bot_ask.forward_tick(conn, box, NOW, http)
    press = {"update_id": 2, "callback_query": {"id": "q1", "data": "botq:%d" % d["id"], "from": {"id": int(OLGA_TG)},
                                                "message": {"message_id": http.next_id, "chat": {"id": int(OLGA_TG), "type": "private"}}}}
    assert mt.take(conn, box, press, NOW, http, NOTIFY_TOKEN)
    text = {"update_id": 3, "message": {"message_id": 9003, "chat": {"id": int(OLGA_TG), "type": "private"}, "from": {"id": int(OLGA_TG)},
                                        "text": "Отвечаю"}}
    assert mt.take(conn, box, text, NOW, http, NOTIFY_TOKEN)
    assert [s for s in http.sent() if s["chat_id"] == "555"][-1]["text"] == "Отвечаю"
    # switched off: an answer to the bot is not taken, a question waiting is never sent
    say(w, {"text": "Связаться"})
    say(w, {"text": "третий вопрос"})
    switch(w)
    assert bot_ask.forward_tick(conn, box, NOW, http) == 0
    assert conn.execute("SELECT sent_at FROM bot_ask ORDER BY id DESC LIMIT 1").fetchone()[0] == "off"
    reply["update_id"] = 4
    assert not mt.take(conn, box, reply, NOW, http, NOTIFY_TOKEN)


def test_two_misses_in_a_row_then_the_next_text_goes_to_the_manager(tmp_path):
    w, box = ask_world(tmp_path)
    switch(w, ask=True)
    _d, outs = say(w, {"text": "ну что там"})
    assert outs[0]["text"].startswith("Не понял размер")
    _d, outs = say(w, {"text": "ау"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["ask_again"]
    _d, outs = say(w, {"text": "Хочу узнать про шипы на мой авто"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["ask_done"]
    assert [r[0] for r in w["conn"].execute("SELECT text FROM bot_ask")] == ["Хочу узнать про шипы на мой авто"]
    _d, outs = say(w, {"text": "ну что там"})                                        # the mode was one message only
    assert outs[0]["text"].startswith("Не понял размер")


# ---- /start with a mark ---------------------------------------------------------------------------------------------------------------

def test_start_marks_size_kanal_unknown_and_the_source_in_the_order(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    switch(w, links=True)
    _d, outs = say(w, {"text": "/start size-205-55-r16"})
    assert outs[0]["text"] == "Шипованные или без шипов?"                             # the size taken, the studs asked by the old logic
    d, outs = say(w, {"text": "/start kanal"})
    assert outs[0]["text"] == bot_setup.GREETING_SCENARIO and d["state"]["src"] == "kanal"
    d, outs = say(w, {"text": "/start promo<script>"})
    assert outs[0]["text"] == bot.GREETING and d["state"]["src"] == "promoscript"
    say(w, {"text": "/start kanal"})
    say(w, {"data": "buy:101"})
    say(w, {"data": "q:2"})
    say(w, {"data": "nm:keep"})
    _d, outs = say(w, {"phone": "+79000000001"})
    _d, outs = say(w, {"data": ok_of(outs)})
    assert "пришёл из канала" in orders.get_card(conn, outs[0]["order_id"])["comment"]


# ---- delivery and mounting ------------------------------------------------------------------------------------------------------------

def test_delivery_with_a_zone_and_an_address_and_one_order_of_two_presses(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    switch(w, delivery=True)
    say(w, {"data": "buy:101"})
    _d, outs = say(w, {"data": "q:4"})
    assert datas(outs) == ["dl:pick", "dl:ship", "co:x"]
    _d, outs = say(w, {"data": "dl:ship"})
    assert datas(outs) == ["z:0", "z:1", "z:2", "co:x"] and "1 290 ₽" in outs[0]["text"]
    _d, outs = say(w, {"data": "z:1"})
    assert "Как к вам обращаться" in outs[0]["text"]
    say(w, {"text": "Иван"})
    _d, outs = say(w, {"phone": "+79000000001"})
    assert "адрес доставки" in outs[0]["text"].lower()
    _d, outs = say(w, {"text": "Санкт-Петербург, ул. Примерная, 5"})
    assert "Доставка: Зона 2 — 1 290 ₽" in outs[0]["text"] and "ул. Примерная, 5" in outs[0]["text"] and "Пункт выдачи" not in outs[0]["text"]
    token = ok_of(outs)
    _d, outs = say(w, {"data": token})
    _d, again = say(w, {"data": token})
    assert "уже оформлен" in again[0]["text"] and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1
    card = orders.get_card(conn, outs[0]["order_id"])
    assert "Зона 2 — 1 290 ₽" in card["comment"] and "ул. Примерная, 5" in card["comment"]
    total = conn.execute("SELECT SUM(qty * sale_unit) FROM order_item WHERE order_id = ?", (card["id"],)).fetchone()[0]
    tire = bot.catalog(conn, load_of(conn), NOW[:10])["101"][0]
    assert total == 4 * int(tire["offer"]["price"])                                  # the delivery is not in the sum of the tyres


def test_pickup_asks_mounting_and_the_zones_follow_the_panel(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _other = add_points(conn)
    switch(w, delivery=True)
    say(w, {"data": "buy:101"})
    say(w, {"data": "q:2"})
    _d, outs = say(w, {"data": "dl:pick"})
    assert "ул. Тестовая, 1" in outs[0]["text"]
    _d, outs = say(w, {"data": "p:%d" % point})
    assert datas(outs) == ["mt:1", "mt:0", "co:x"]
    say(w, {"data": "mt:1"})
    say(w, {"text": "Иван"})
    _d, outs = say(w, {"phone": "+79000000001"})
    assert "Монтаж на точке: да" in outs[0]["text"] and "Бета" in outs[0]["text"]
    _d, outs = say(w, {"data": ok_of(outs)})
    assert "Монтаж на точке: да" in orders.get_card(conn, outs[0]["order_id"])["comment"]
    bot_setup.save(conn, {"on_delivery": "1", "zone_name_0": "Город", "zone_price_0": "700"}, NOW, "owner")
    assert bot_setup.zones(conn) == [("Город", 700)]
    say(w, {"data": "buy:101"})
    say(w, {"data": "q:2"})
    _d, outs = say(w, {"data": "dl:ship"})
    assert datas(outs) == ["z:0", "co:x"] and "Город — 700 ₽" in outs[0]["text"]


def test_cancel_on_every_new_step(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    add_points(conn)
    switch(w, delivery=True, partners=True)
    ways = [["buy:101", "q:2"], ["buy:101", "q:2", "dl:ship"], ["buy:101", "q:2", "dl:pick", "p:%d" % conn.execute(
        "SELECT MIN(id) FROM point WHERE address != ''").fetchone()[0]]]
    for way in ways:
        for data in way:
            say(w, {"data": data})
        _d, outs = say(w, {"data": "co:x"})
        assert "отменено" in outs[0]["text"]
    for data in ("buy:101", "q:2", "dl:ship", "z:0"):
        say(w, {"data": data})
    say(w, {"text": "Иван"})
    say(w, {"phone": "+79000000001"})
    d, outs = say(w, {"data": "co:x"})                                              # at the address
    assert "отменено" in outs[0]["text"] and "co" not in d["state"]
    say(w, {"text": "/start partner"})
    d, outs = say(w, {"data": "co:x"})
    assert outs[0]["text"] == "Заявка отменена." and "co" not in d["state"]
    assert not conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]


# ---- the request of a partner ----------------------------------------------------------------------------------------------------------

def test_partner_request_goes_to_b2b_once(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    switch(w, partners=True)
    _d, outs = say(w, {"text": "/start partner"})
    assert "Продаю шины без склада" in json.dumps(outs, ensure_ascii=False) and "%" not in texts(outs)
    _d, outs = say(w, {"data": "pt:next"})
    assert "хотя бы один" in outs[0]["text"]
    say(w, {"data": "pt:f:sell"})
    _d, outs = say(w, {"data": "pt:f:refer"})
    assert ("✓ Передаю клиентов", "pt:f:refer") in outs[0]["buttons"][2]
    _d, outs = say(w, {"data": "pt:next"})
    _d, outs = say(w, {"text": "Шиномонтаж Пример, ул. Примерная, 7"})
    assert "Как к вам обращаться" in outs[0]["text"]
    say(w, {"text": "Пётр"})
    _d, outs = say(w, {"phone": "+79000000009"})
    assert "Шиномонтаж Пример" in outs[0]["text"] and "Передаю клиентов" in outs[0]["text"]
    press = [b[1] for row in outs[0]["buttons"] for b in row if b[1].startswith("pk:")][0]
    d, outs = say(w, {"data": press})
    assert outs[0]["text"] == bot_setup.DEFAULTS["partner_done"]
    _d, outs = say(w, {"data": press})
    assert outs[0]["text"] == bot_setup.DEFAULTS["partner_done"]
    rows = conn.execute("SELECT id, payload FROM b2b_request WHERE kind = 'partner'").fetchall()
    assert len(rows) == 1
    payload = json.loads(rows[0][1])
    assert payload["site_id"].startswith("bot:%d:" % d["id"]) and payload["comment"].startswith("Бот")
    assert payload["formats"] == ["sell", "refer"] and payload["phone"] == "+79000000009" and payload["name"] == "Пётр"
    assert b2b_clients.lead(conn, rows[0][0])["status"] == "new"


# ---- the notice of a cancelled order ---------------------------------------------------------------------------------------------------

def test_the_cancel_is_told_once_only_when_switched_on(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    say(w, {"data": "buy:101"})
    say(w, {"data": "q:2"})
    say(w, {"data": "nm:keep"})
    _d, outs = say(w, {"phone": "+79000000001"})
    _d, outs = say(w, {"data": ok_of(outs)})
    order_id = outs[0]["order_id"]
    got = []
    pick = lambda transport: (lambda chat, out: got.append(out["text"]))            # noqa: E731
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage_of(conn, "cancel"), NOW, order_id))
    conn.commit()
    bot_notify.tick(conn, "2026-10-23T12:05:00", pick)
    assert got == []                                                                 # off by default
    message_texts.switch(conn, message_texts.BOT_CANCELLED, True, "owner", "2026-10-23T12:06:00")
    bot_notify.tick(conn, "2026-10-23T12:07:00", pick)
    assert got == []                                                                 # cancelled before the switch-on: never told
    for code in ("new", "cancel"):
        conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage_of(conn, code), "2026-10-23T12:08:00", order_id))
        conn.commit()
        bot_notify.tick(conn, "2026-10-23T12:09:00", pick)
    bot_notify.tick(conn, "2026-10-23T12:10:00", pick)
    assert len(got) == 1 and "№%d отменён" % order_id in got[0]
    assert message_texts.switch(conn, message_texts.BOT_CANCELLED, False, "owner", NOW) and not message_texts.enabled(conn, message_texts.BOT_CANCELLED)


# ---- the page ---------------------------------------------------------------------------------------------------------------------------

def test_the_page_saves_with_one_button(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    page = w["owner"].get("/connections/bots/setup").get_data(as_text=True)
    assert page.count('type="submit"') + page.count("<button") >= 1 and "Зона 1" in page and "Передал менеджеру" in page
    assert "/connections/bots/setup" in w["owner"].get("/connections/bots").get_data(as_text=True)
    form = {"csrf": "tok", "on_faq": "1", "on_cancel": "1", "zone_name_0": "Город", "zone_price_0": "800", "t_faq_pay": "Оплата на точке."}
    assert w["owner"].post("/connections/bots/setup", data=form).status_code == 302
    assert bot_setup.on(conn, "faq") and not bot_setup.on(conn, "ask") and bot_setup.zones(conn) == [("Город", 800)]
    assert bot_setup.text(conn, "faq_pay") == "Оплата на точке." and message_texts.enabled(conn, message_texts.BOT_CANCELLED)
    w["owner"].post("/connections/bots/setup", data={"csrf": "tok", "zone_name_0": "Город", "zone_price_0": "abc"})
    assert bot_setup.on(conn, "faq")                                                 # a wrong price: nothing saved
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'bot_setup'").fetchone()[0] == 1
