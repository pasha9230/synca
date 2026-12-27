"""The bot-seller, the owner's answers of 2026-12-26 (bot_ask, bot_order, bot_partner, bot_telegram, bot_setup): the new order and the partner's
request of the bot → the people of the bot's requests in Telegram with «Открыть в панели» (switch «staff», ON by default; the bell always), the
warning of «Ответы и заказ» when that reaches nobody's Telegram; «Мои заказы»: «Маршрут», «Вопрос по заказу», «Отменить» (only a request to
the manager, once); «Изменить кол-во / точку / получение» in the summary; a photo of the buyer → the manager with «Ответить». Synthetic data
only; nothing leaves the test (fake transports)."""
from __future__ import annotations

import json

from test_bot import NOW, TOKEN, add_points, checkout, ok_of, say, turn_on, world
from test_bot_scenario import NOTIFY_TOKEN, OLGA_TG, ask_world, datas, switch
from tires_sync import bot, bot_ask, bot_setup, bot_telegram, connections, messenger_tg as mt, order_notify, orders

PHOTO = b"\xff\xd8\xff\xe0" + b"jpeg-bytes" * 10


class FakeTg:
    """The Bot API of the test: sendMessage / sendPhoto (JSON or multipart), getFile, the file itself; `fail_file` — the file is never got."""

    def __init__(self, fail_file=False):
        self.calls, self.next_id, self.fail_file = [], 700, fail_file

    def __call__(self, method, url, headers, body):
        name = url.rsplit("/", 1)[-1]
        if "/file/bot" in url:
            self.calls.append(("file", url))
            return (500, {}, b"") if self.fail_file else (200, {}, PHOTO)
        ctype = (headers or {}).get("Content-Type", "")
        payload = body if ctype.startswith("multipart/") else (json.loads(body.decode("utf-8")) if body else {})
        self.calls.append((name, payload))
        if name in ("sendMessage", "sendPhoto"):
            self.next_id += 1
            return 200, {}, json.dumps({"ok": True, "result": {"message_id": self.next_id}}).encode()
        if name == "getFile":
            return 200, {}, json.dumps({"ok": True, "result": {"file_path": "photos/file_1.jpg", "file_size": len(PHOTO)}}).encode()
        return 200, {}, json.dumps({"ok": True, "result": {}}).encode()

    def named(self, name):
        return [p for n, p in self.calls if n == name]


def order_from_bot(w, **kw):
    """The way to «Подтвердить» and the press: the number of the order."""
    _d, outs = say(w, {"data": ok_of(checkout(w, **kw))}, kw.get("chat", "555"))
    return outs[0]["order_id"]


def bell_rows(conn):
    return [json.loads(r[0]) for r in conn.execute("SELECT detail FROM audit WHERE action = 'staff_note' ORDER BY id")]


def labels(outs):
    return [b[0] for o in outs for row in o.get("buttons") or [] for b in row]


# ---- 1. the new order and the partner's request → the responsible in Telegram ------------------------------------------------------------

def test_a_new_order_goes_to_the_responsible_in_telegram_with_open_in_panel_by_default(tmp_path):
    w, box = ask_world(tmp_path)
    conn = w["conn"]
    assert bot_setup.on(conn, "staff") and bot_setup.flags(conn)["staff"]               # on by default (the owner 2026-12-26)
    assert not any(v for k, v in bot_setup.flags(conn).items() if k != "staff")        # the rest — off
    order_id = order_from_bot(w)
    assert any("Заказ из бота" in r.get("text", "") and "olga" in r.get("to", []) for r in bell_rows(conn))    # the bell stays
    http = FakeTg()
    assert bot_ask.forward_tick(conn, box, NOW, http) == 1
    sent = http.named("sendMessage")[-1]
    assert sent["chat_id"] == OLGA_TG and ("№%d" % order_id) in sent["text"] and "подтвердите" in sent["text"]
    keys = sent["reply_markup"]["inline_keyboard"][0]
    assert keys == [{"text": "Открыть в панели", "url": "https://panel.example.com/orders/%d" % order_id}]
    assert bot_ask.forward_tick(conn, box, NOW, http) == 0                               # once
    assert conn.execute("SELECT COUNT(*) FROM msgr_tg").fetchone()[0] == 0               # no «Ответить» on a news
    switch(w)                                                                            # «staff» switched off: the bell only
    assert not bot_setup.on(conn, "staff")
    second = order_from_bot(w, chat="556")
    assert bot_ask.forward_tick(conn, box, NOW, http) == 0
    assert conn.execute("SELECT sent_at FROM bot_ask WHERE kind = 'order' AND ref = ?", (second,)).fetchone()[0] == "off"
    assert any(("№%d" % second) in r.get("text", "") for r in bell_rows(conn))


def test_without_telegram_of_the_responsible_the_order_is_in_the_bell_and_the_page_warns(tmp_path):
    w = world(tmp_path)
    page = w["owner"].get("/connections/bots/setup").get_data(as_text=True)
    assert "data-bot-staff-warning" in page and "не выбран" in page and "Бот уведомлений не настроен" in page
    (tmp_path / "b").mkdir()
    w2, box = ask_world(tmp_path / "b")
    assert bot_ask.warning(w2["conn"], box) == ""                                       # chosen, Telegram bound, the bot of the notifications
    assert "data-bot-staff-warning" not in w2["owner"].get("/connections/bots/setup").get_data(as_text=True)
    order_notify.set_user_chat(w2["conn"], "olga", "", NOW, "owner")
    w2["conn"].commit()
    assert "не подключён Telegram" in bot_ask.warning(w2["conn"], box)
    order_id = order_from_bot(w2)
    assert bot_ask.forward_tick(w2["conn"], box, NOW, FakeTg()) == 0
    assert w2["conn"].execute("SELECT sent_at FROM bot_ask WHERE kind = 'order'").fetchone()[0] == "none"
    assert any(("№%d" % order_id) in r.get("text", "") for r in bell_rows(w2["conn"]))  # not lost silently: the bell
    switch(w2)
    assert not bot_setup.flags(w2["conn"])["staff"] and bot_ask.warning(w2["conn"], box) == ""            # nothing goes to Telegram: no warning


def test_a_partners_request_goes_to_the_bots_responsible_in_telegram(tmp_path):
    w, box = ask_world(tmp_path)
    conn = w["conn"]
    switch(w, partners=True, staff=True)
    say(w, {"text": "/start partner"})
    say(w, {"data": "pt:f:sell"})
    say(w, {"data": "pt:next"})
    say(w, {"text": "Шиномонтаж Пример, ул. Примерная, 7"})
    say(w, {"text": "Пётр"})
    _d, outs = say(w, {"phone": "+79000000009"})
    press = [b[1] for row in outs[0]["buttons"] for b in row if b[1].startswith("pk:")][0]
    say(w, {"data": press})
    say(w, {"data": press})                                                              # a second press: one request, one message
    lead = [r for r in bell_rows(conn) if "Заявка партнёра" in r.get("text", "")]
    assert len(lead) == 1 and lead[0]["to"] == ["olga"]                                  # the bot's responsible, not the site's
    http = FakeTg()
    assert bot_ask.forward_tick(conn, box, NOW, http) == 1
    sent = http.named("sendMessage")[-1]
    assert sent["chat_id"] == OLGA_TG and "Заявка партнёра" in sent["text"] and "Пётр" in sent["text"]
    assert sent["reply_markup"]["inline_keyboard"][0] == [{"text": "Открыть в панели", "url": "https://panel.example.com/b2b/requests"}]
    assert conn.execute("SELECT COUNT(*) FROM bot_ask WHERE kind = 'lead'").fetchone()[0] == 1


# ---- 2. «Мои заказы» and «Изменить» ----------------------------------------------------------------------------------------------------

def test_my_orders_route_question_and_cancel_only_as_a_request(tmp_path):
    w, box = ask_world(tmp_path)
    conn = w["conn"]
    point, _other = add_points(conn)
    order_id = order_from_bot(w, point=point)
    _d, outs = say(w, {"text": "Мои заказы"})
    assert "buttons" not in outs[0]                                                      # off by default: as before
    switch(w, orders_more=True, ask=True, staff=True)
    _d, outs = say(w, {"text": "Мои заказы"})
    row = outs[0]["buttons"][0]
    assert row[0][0] == "Маршрут №%d" % order_id and row[0][1].startswith("https://yandex.ru/maps/")
    assert row[1:] == [("Вопрос №%d" % order_id, "oq:%d" % order_id), ("Отменить №%d" % order_id, "ox:%d" % order_id)]
    # «Вопрос по заказу»: the next text → the manager with the number
    _d, outs = say(w, {"data": "oq:%d" % order_id})
    assert outs[0]["text"] == bot_setup.DEFAULTS["order_ask"]
    _d, outs = say(w, {"text": "Можно забрать завтра вечером?"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["ask_done"]
    q = [r for r in bot_ask.rows(conn) if r["kind"] == "q"]
    assert q[-1]["text"] == "По заказу №%d: Можно забрать завтра вечером?" % order_id and q[-1]["ref"] == order_id
    # «Отменить»: asked again, then one request; the order is not cancelled
    _d, outs = say(w, {"data": "ox:%d" % order_id})
    assert datas(outs) == ["oxy:%d" % order_id, "oxn:%d" % order_id] and bot_setup.DEFAULTS["cancel_sure"] in outs[0]["text"]
    _d, outs = say(w, {"data": "oxy:%d" % order_id})
    assert outs[0]["text"] == bot_setup.DEFAULTS["cancel_done"]
    for again in ("oxy", "ox"):
        _d, outs = say(w, {"data": "%s:%d" % (again, order_id)})
        assert outs[0]["text"] == bot_setup.DEFAULTS["cancel_again"]
    assert conn.execute("SELECT COUNT(*) FROM bot_ask WHERE kind = 'cancel' AND ref = ?", (order_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT s.code FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (order_id,)).fetchone()[0] == "new"
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'bot_cancel_ask'").fetchone()[0] == 1
    assert any(("отменить заказ №%d" % order_id) in r.get("text", "") for r in bell_rows(conn))
    http = FakeTg()
    assert bot_ask.forward_tick(conn, box, NOW, http) == 3                               # the order, the question, the cancel
    texts = [m["text"] for m in http.named("sendMessage")]
    question = [m for m in http.named("sendMessage") if "Вопрос по заказу №%d" % order_id in m["text"]][0]
    assert [k["text"] for k in question["reply_markup"]["inline_keyboard"][0]] == ["Ответить", "Открыть заказ", "Переписка"]
    cancel = [m for m in http.named("sendMessage") if "просит отменить заказ №%d" % order_id in m["text"]][0]
    assert "не отменял" in cancel["text"] and cancel["reply_markup"]["inline_keyboard"][0][0]["text"] == "Ответить"
    assert len(texts) == 3
    # a stranger's order, an unknown one: no buttons work
    for data in ("ox:%d" % (order_id + 50), "oq:abc"):
        _d, outs = say(w, {"data": data})
        assert "устарела" in outs[0]["text"]
    _d, outs = say(w, {"data": "ox:%d" % order_id}, chat="999")
    assert "устарела" in outs[0]["text"]


def test_summary_change_quantity_and_point_keeps_the_rest(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    a, b = add_points(conn)
    outs = checkout(w, point=a)
    assert "ed:qty" not in datas(outs)                                                   # off by default
    say(w, {"data": "co:x"})
    switch(w, orders_more=True)
    outs = checkout(w, point=a)
    assert ["ed:qty", "ed:point"] == [x for x in datas(outs) if x.startswith("ed:")]
    old = ok_of(outs)
    _d, outs = say(w, {"data": "ed:qty"})
    assert datas(outs)[:3] == ["q:2", "q:4", "q:other"]
    _d, outs = say(w, {"data": "q:2"})
    assert "Проверьте заказ" in outs[0]["text"] and "2 шт ×" in outs[0]["text"] and "Имя: Иван" in outs[0]["text"] and "Бета" in outs[0]["text"]
    _d, outs = say(w, {"data": "ed:point"})
    assert "Где удобно забрать" in outs[0]["text"]
    _d, outs = say(w, {"data": "p:%d" % b})
    summary = [o for o in outs if "Проверьте заказ" in (o.get("text") or "")]
    assert summary, outs
    summary = summary[0]
    assert "Гамма" in summary["text"] and "2 шт ×" in summary["text"] and "+7" in summary["text"]
    _d, stale = say(w, {"data": old})
    assert "устарела" in stale[0]["text"]
    _d, done = say(w, {"data": ok_of([summary])})
    card = orders.get_card(conn, done[0]["order_id"])
    assert card["point_id"] in (b, str(b))
    assert conn.execute("SELECT qty FROM order_item WHERE order_id = ?", (card["id"],)).fetchone()[0] == 2


def test_summary_with_delivery_changes_how_it_is_received(tmp_path):
    w = world(tmp_path)
    switch(w, orders_more=True, delivery=True)
    say(w, {"data": "buy:101"})
    say(w, {"data": "q:4"})
    say(w, {"data": "dl:ship"})
    say(w, {"data": "z:0"})
    say(w, {"text": "Иван"})
    say(w, {"phone": "+79000000001"})
    _d, outs = say(w, {"text": "Санкт-Петербург, ул. Примерная, 5"})
    assert "Изменить получение" in labels(outs)
    _d, outs = say(w, {"data": "ed:how"})
    assert datas(outs) == ["dl:pick", "dl:ship", "co:x"]
    _d, outs = say(w, {"data": "dl:pick"})
    _d, outs = say(w, {"data": "mt:0"})
    assert "Пункт выдачи" in outs[0]["text"] and "Доставка" not in outs[0]["text"] and "4 шт ×" in outs[0]["text"]


# ---- 3. a photo of the buyer ------------------------------------------------------------------------------------------------------------

def photo_update(sizes=None, caption="Вот такие стоят"):
    sizes = sizes or [{"file_id": "small-id", "file_size": 900, "width": 90, "height": 60},
                      {"file_id": "big-id", "file_size": 90000, "width": 1280, "height": 960}]
    return {"update_id": 77, "message": {"message_id": 5, "chat": {"id": 555, "type": "private"}, "from": {"id": 555, "first_name": "Иван"},
                                         "photo": sizes, "caption": caption}}


def test_telegram_photo_event_takes_the_largest_size():
    chat, event, _q = bot_telegram.event_of(photo_update())
    assert chat == "555" and event["photo"] == "big-id" and event["caption"] == "Вот такие стоят" and not event.get("text")
    huge = [{"file_id": "huge", "file_size": 30 * 1024 * 1024, "width": 9000, "height": 9000}, {"file_id": "ok", "file_size": 1000}]
    assert bot_telegram.event_of(photo_update(huge))[1]["photo"] == "ok"


def test_a_photo_goes_to_the_manager_downloaded_and_uploaded_with_answer(tmp_path):
    w, box = ask_world(tmp_path)
    conn = w["conn"]
    turn_on(w)                                                                           # the bot of the buyers: another token
    _d, outs = say(w, {"photo": "big-id", "caption": "Вот такие стоят"})
    assert outs[0]["text"].startswith("Я понимаю только текст")                          # off by default: as before
    switch(w, photos=True)
    _d, outs = say(w, {"photo": "big-id", "caption": "Вот такие стоят"})
    assert outs[0]["text"].startswith("Я понимаю только текст")                          # needs «ask» too
    switch(w, photos=True, ask=True, staff=True)
    d, outs = say(w, {"photo": "big-id", "caption": "Вот такие стоят"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["ask_done"]
    assert bot.messages(conn, d["id"])[-2]["text"] == "[фото] Вот такие стоят"
    row = [r for r in bot_ask.rows(conn) if r["kind"] == "photo"][0]
    assert row["file"] == "big-id" and row["text"] == "Вот такие стоят"
    http = FakeTg()
    assert bot_ask.forward_tick(conn, box, NOW, http) == 1
    assert http.named("getFile")[-1] == {"file_id": "big-id"}
    files = [u for n, u in http.calls if n == "file"]
    assert files and TOKEN in files[0]                                                   # the bot of the buyers downloads it
    body = http.named("sendPhoto")[-1]
    assert isinstance(body, bytes) and PHOTO in body and OLGA_TG.encode() in body
    assert "Фото из бота".encode("utf-8") in body and b"botq:%d" % d["id"] in body
    tg_msg = conn.execute("SELECT chat_id FROM msgr_tg").fetchone()
    assert tg_msg[0] == -d["id"]                                                         # «Ответить» / a reply goes back to the buyer
    reply = {"update_id": 1, "message": {"message_id": 9001, "chat": {"id": int(OLGA_TG), "type": "private"}, "from": {"id": int(OLGA_TG)},
                                         "text": "Подойдут", "reply_to_message": {"message_id": http.next_id}}}
    assert mt.take(conn, box, reply, NOW, http, NOTIFY_TOKEN)
    assert bot.messages(conn, d["id"])[-1]["text"] == "Подойдут"


def test_a_photo_not_downloaded_is_retried_then_told_in_words(tmp_path):
    w, box = ask_world(tmp_path)
    conn = w["conn"]
    turn_on(w)
    switch(w, photos=True, ask=True)
    say(w, {"photo": "big-id", "caption": ""})
    http = FakeTg(fail_file=True)
    assert bot_ask.forward_tick(conn, box, NOW, http) == 0
    assert bot_ask.forward_tick(conn, box, NOW, http) == 0
    assert bot_ask.forward_tick(conn, box, NOW, http) == 1                               # the third try: the words instead
    sent = http.named("sendMessage")[-1]
    assert "прислал фото" in sent["text"] and sent["reply_markup"]["inline_keyboard"][0][0]["text"] == "Ответить"
    assert not http.named("sendPhoto")


def test_a_photo_with_one_bot_for_both_is_sent_by_its_file_id(tmp_path):
    w, box = ask_world(tmp_path)
    conn = w["conn"]
    turn_on(w)
    connections.set_secret(conn, box, "telegram", 0, "bot_token", TOKEN, NOW, "owner")
    conn.commit()
    switch(w, photos=True, ask=True)
    say(w, {"photo": "big-id", "caption": "шина"})
    http = FakeTg()
    assert bot_ask.forward_tick(conn, box, NOW, http) == 1
    sent = http.named("sendPhoto")[-1]
    assert sent["photo"] == "big-id" and sent["chat_id"] == OLGA_TG and "шина" in sent["caption"]
    assert not http.named("getFile")
