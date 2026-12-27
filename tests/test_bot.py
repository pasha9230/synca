"""The bot-seller (bot.py, bot_parse.py, bot_telegram.py, panel/routes_bot.py, the owner 2026-12-04/08): the words of a buyer read by
rules; 3–5 offers as the site has them (the photo, the price, the stock in words — never the exact number nor the purchase); «Хочу эти» —
an order «Новый» «Откуда: Бот»; «Позвоните мне» — tasks «Перезвонить»; a question of the terms — «уточнит менеджер»; «как сайт» by
default, the channel «Бот» of «Каналы продаж» on «Свои настройки»; the webhook of Telegram (the secret, a repeat, nothing without the
token); «Подключения → Боты» and «Чаты → Бот» with their rights. Synthetic data only; nothing leaves the test (the transport is a fake)."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from cryptography.fernet import Fernet

from helpers import make_offer
from panel_helpers import login, make_app
from test_mypoint import manager as point_client
from test_roles import PASSWORD
from tires_sync import bot, bot_notify, bot_parse, bot_telegram, channels, message_texts, oth_stock, orders, site_api, store, tasks, users
from tires_sync.models import Season
from tires_sync.secretbox import SecretBox
from tires_sync.settings_store import active_settings

NOW = "2026-10-23T12:00:00"
TOKEN = "123456789:" + "A" * 35


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    monkeypatch.delenv("TIRES_PUBLIC_BASE", raising=False)
    bot._cache.clear()


def offers():
    return [make_offer(goods_id="100", code="TS0", stock=37, base_price=5000.0, studded=True),
            make_offer(goods_id="101", code="TS1", stock=5, base_price=4000.0, studded=False),
            make_offer(goods_id="102", code="TS2", stock=10, base_price=4500.0, season=Season.SUMMER, image=""),
            make_offer(goods_id="103", code="TS3", stock=10, base_price=4500.0, width=225, height=45, diameter=17),
            make_offer(goods_id="104", code="TS4", stock=1, base_price=3000.0)]       # 1 piece: below the site's minimum 2


class Fake:
    """The Telegram of the test: every call kept, «ok» answered."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body):
        name = url.rsplit("/", 1)[1]
        self.calls.append((name, json.loads(body.decode("utf-8")) if body else {}))
        result = {"username": "test_shop_bot"} if name == "getMe" else True
        return 200, {}, json.dumps({"ok": True, "result": result}).encode("utf-8")

    def named(self, name):
        return [p for n, p in self.calls if n == name]


def world(tmp_path):
    fake = Fake()
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 10, 23, 9, 0, 0), SECRET_BOX=SecretBox(Fernet.generate_key()), BOT_HTTP=fake,
                   BOT_HOOK_RUN=lambda work: work(), BOT_LOAD=lambda conn: (offers(), active_settings(conn), None, None))
    owner = app.test_client()
    login(owner)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats", display_name="Ольга")
    users.add_user(conn, "zaman", PASSWORD, NOW, role="partner", display_name="Заман")
    point = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    conn.commit()
    store.set_state(conn, "public_base", "https://panel.example.com")
    return {"app": app, "owner": owner, "conn": conn, "fake": fake, "point": point}


def load_of(conn):
    return lambda: (offers(), active_settings(conn), None, None)


def say(w, event, chat="555"):
    d, outs = bot.handle(w["conn"], "tg", chat, dict({"name": "Иван Тестов", "username": "ivan_test"}, **event), NOW, load_of(w["conn"]))
    return d, outs


# ---- the words ----------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, size", [
    ("нужна зима 205/55 R16", {"width": 205, "profile": 55, "diameter": 16}),
    ("205/55R16", {"width": 205, "profile": 55, "diameter": 16}),
    ("205 55 16 летние", {"width": 205, "profile": 55, "diameter": 16}),
    ("225-45-17", {"width": 225, "profile": 45, "diameter": 17}),
    ("шипы на 17", {"diameter": 17}),
    ("R15 зимние", {"diameter": 15}),
    ("радиус 18", {"diameter": 18}),
    ("205/55", {"width": 205, "profile": 55}),
    ("привет", {}),
])
def test_the_size_is_read_by_rules(text, size):
    assert bot_parse.size(text) == size


def test_the_season_the_studs_and_the_questions():
    assert (bot_parse.season("шипы на 17"), bot_parse.studs("шипы на 17")) == ("winter", True)
    assert (bot_parse.season("нешипованные"), bot_parse.studs("нешипованные")) == ("winter", False)
    assert (bot_parse.season("липучка"), bot_parse.studs("без шипов")) == ("winter", False)
    assert bot_parse.season("летние 16") == "summer" and bot_parse.season("всесезонка") == "all" and bot_parse.studs("лето") is None
    assert all(bot_parse.is_question(t) for t in ("когда привезёте?", "какая гарантия", "можно оплатить картой", "сроки доставки"))
    assert not bot_parse.is_question("зима 205/55 R16") and not bot_parse.is_question("что есть в наличии на 16?")
    assert bot_parse.is_phone("+7 (900) 000-00-01") and not bot_parse.is_phone("205 55 16")


# ---- the offers ---------------------------------------------------------------------------------------------------------------------

def buys(outs):
    return [b[1] for o in outs for row in o.get("buttons") or [] for b in row if b[1].startswith("buy:")]


def test_the_offers_are_the_sites_with_the_stock_in_words_never_the_exact_number_nor_the_purchase(tmp_path):
    w = world(tmp_path)
    d, outs = say(w, {"text": "нужна зима 205/55 R16"})
    assert outs[-1]["buttons"] == [[("Шипованные", "st:1"), ("Без шипов", "st:0")], [("Не важно", "st:any")]]   # the studs: a step
    d, outs = say(w, {"data": "st:any", "label": "Не важно"})
    cards = [o for o in outs if any(b[1].startswith("buy:") for row in o.get("buttons") or [] for b in row)]
    assert [c["buttons"][0][0] for c in cards] == [("Выбрать", "buy:101"), ("Выбрать", "buy:100")]   # cheaper first; summer, 1 piece out
    text = "\n".join(o["text"] for o in outs)
    assert "В наличии: более 24" in text and "В наличии: мало" in text and "37" not in text
    assert "5000" not in text and "5 000" not in text and "4000" not in text      # the purchase never shows
    assert cards[0]["photo"].startswith("https://") and "за 4 шт" in cards[0]["text"]
    d, outs = say(w, {"data": "st:1", "label": "Шипованные"})
    assert buys(outs) == ["buy:100"]
    log = bot.messages(w["conn"], d["id"])
    assert log[0]["dir"] == "in" and log[0]["text"] == "нужна зима 205/55 R16" and "[кнопка] Шипованные" in [m["text"] for m in log]


def test_the_bot_asks_width_profile_radius_then_the_season_and_pages_with_more_and_back(tmp_path, monkeypatch):
    w = world(tmp_path)
    _d, outs = say(w, {"text": "/start"})
    assert "Здравствуйте" in outs[0]["text"] and outs[0]["menu"] and len(outs) == 1
    _d, outs = say(w, {"text": "Подобрать шины"})                                 # the button of the menu under the chat
    assert [b[1] for b in outs[0]["buttons"][0]] == ["wd:205", "wd:225"]           # the width first
    _d, outs = say(w, {"data": "wd:205"})               # 205: one profile, one radius, one season in stock — taken by themselves
    assert outs[0]["text"] == "Шипованные или без шипов?"
    monkeypatch.setattr(bot, "SHOW", 1)
    _d, outs = say(w, {"data": "st:any"})
    assert buys(outs) == ["buy:101"] and ("Ещё (1) »", "more") in outs[-1]["buttons"][0]
    _d, outs = say(w, {"data": "more"})
    assert buys(outs) == ["buy:100"] and outs[-1]["buttons"][0] == [("« Назад", "back")]
    _d, outs = say(w, {"data": "back"})
    assert buys(outs) == ["buy:101"]
    _d, outs = say(w, {"text": "шипы на 15"})
    assert "ничего нет" in outs[0]["text"]


def test_a_question_of_the_terms_goes_to_a_manager(tmp_path):
    w = world(tmp_path)
    _d, outs = say(w, {"text": "Какие сроки доставки и гарантия?"})
    assert "менеджер" in outs[0]["text"] and outs[0]["buttons"] == [[("Позвоните мне", "call")]]
    assert "дн" not in outs[0]["text"]                                              # no made-up term


def add_points(conn):
    """Two points of pickup with addresses (the one of the world has none)."""
    a = conn.execute("INSERT INTO point (name, address, hours) VALUES ('Бета', 'ул. Тестовая, 1', '10–20')").lastrowid
    b = conn.execute("INSERT INTO point (name, address) VALUES ('Гамма', 'пр. Примерный, 2')").lastrowid
    conn.commit()
    return a, b


def checkout(w, goods="100", qty="q:4", point=None, name="Иван", phone="+79000000001", chat="555"):
    """The way from «Выбрать» to the summary; the outs of the summary."""
    say(w, {"data": "buy:" + goods}, chat)
    _d, outs = say(w, {"data": qty}, chat)
    if point is not None:
        assert "ул. Тестовая, 1" in outs[0]["text"]
        _d, outs = say(w, {"data": "p:%d" % point}, chat)
    assert "Как к вам обращаться" in outs[0]["text"]
    _d, outs = say(w, {"text": name}, chat)
    if outs[0].get("ask_phone"):
        _d, outs = say(w, {"phone": phone}, chat)
    return outs


def ok_of(outs):
    return [b[1] for row in outs[0]["buttons"] for b in row if b[1].startswith("ok:")][0]


def test_the_whole_way_from_start_to_an_order_of_the_panel_and_a_second_confirm_makes_none(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _other = add_points(conn)
    say(w, {"text": "/start"})
    say(w, {"text": "205/55 R16 зима"})
    _d, outs = say(w, {"data": "buy:100"})
    assert [b[1] for b in outs[0]["buttons"][0]] == ["q:2", "q:4", "q:other"] and "5 000" not in outs[0]["text"]
    outs = checkout(w, point=point)
    tire = bot.catalog(conn, load_of(conn), NOW[:10])["100"][0]
    price = int(tire["offer"]["price"])
    text = outs[0]["text"]
    assert "4 шт ×" in text and "{:,}".format(price * 4).replace(",", " ") in text and "Бета, ул. Тестовая, 1" in text
    assert "Иван" in text and "+7 900 000-00-01" in text and "подтвердит менеджер" in text and outs[0]["remove_kb"]
    assert not conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]          # nothing until «Подтвердить»
    token = ok_of(outs)
    d, outs = say(w, {"data": token})
    order_id = outs[0]["order_id"]
    card = orders.get_card(conn, order_id)
    assert card["source"] == "bot" and card["stage"]["code"] == "new" and card["client_phone"] == "+79000000001"
    assert card["client_name"] == "Иван" and str(card["point_id"]) == str(point) and card["client"] is not None   # the client of the CRM
    assert conn.execute("SELECT pipeline_id FROM order_stage WHERE id = ?", (card["stage_id"],)).fetchone()[0] == 1
    item = conn.execute("SELECT goods_id, qty, sale_unit FROM order_item WHERE order_id = ?", (order_id,)).fetchone()
    assert item == ("100", 4, price)
    events = " ".join(r[0] for r in conn.execute("SELECT text FROM order_event WHERE order_id = ?", (order_id,)))
    assert "/chats/bot/%d" % d["id"] in events
    assert "принят" in outs[0]["text"] and "Бета" in outs[0]["text"] and outs[0]["menu"]
    assert "5000" not in outs[0]["text"] and "5 000" not in outs[0]["text"]
    _d, outs = say(w, {"data": token})                                               # the same «Подтвердить» again
    assert "уже оформлен" in outs[0]["text"] and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1
    _d, outs = say(w, {"text": "Мои заказы"})
    assert "Заказ №%d" % order_id in outs[0]["text"] and "Принят" in outs[0]["text"] and "5 000" not in outs[0]["text"]
    assert [n["status"] for n in site_api.notices_view(conn, order_id)] == ["Принят"]
    _d, outs = say(w, {"text": "Мои заказы"}, chat="999")                             # another chat: not its orders
    assert "пока нет" in outs[0]["text"]


def stage_of(conn, code):
    return conn.execute("SELECT id FROM order_stage WHERE code = ? AND pipeline_id = 1", (code,)).fetchone()[0]


def test_the_buyer_is_told_the_key_stages_once_an_off_text_is_not_sent_and_a_failure_stops_nothing(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _other = add_points(conn)
    d, outs = say(w, {"data": ok_of(checkout(w, point=point))})
    order_id = outs[0]["order_id"]
    got = []
    moments = iter(range(1, 60))
    at = lambda: "2026-10-23T12:%02d:00" % next(moments)                    # noqa: E731 — a moment of its own each pass

    def sender(chat_id, out):
        got.append((chat_id, out["text"]))
    pick = lambda transport: sender if transport == "tg" else None             # noqa: E731
    assert bot_notify.tick(conn, at(), pick)["sent"] == 0                              # «Новый заказ»: «принят» was the answer itself
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "placed"), order_id))
    conn.commit()
    assert bot_notify.tick(conn, at(), pick)["sent"] == 1 and "оформлен у поставщика" in got[-1][1] and got[-1][0] == "555"
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "moving"), order_id))
    conn.commit()
    assert bot_notify.tick(conn, at(), pick)["sent"] == 0                              # «Едет на точку»: the same step, not again
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "at_point"), order_id))
    conn.commit()

    def broken(chat_id, out):
        raise bot.SendError("нет связи")
    for _ in range(bot_notify.TRIES - 1):                                           # not taken: tried again on the next ticks
        assert bot_notify.tick(conn, at(), lambda t: broken)["failed"] == 1
    assert bot_notify.tick(conn, at(), pick)["sent"] == 1
    assert "можно забирать" in got[-1][1] and "Бета, ул. Тестовая, 1" in got[-1][1] and "5 000" not in got[-1][1]
    message_texts.switch(conn, message_texts.BOT_DONE, False, "owner", NOW)
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "done"), order_id))
    conn.commit()
    assert bot_notify.tick(conn, at(), pick) == {"sent": 0, "failed": 0, "skipped": 1} and len(got) == 2
    assert bot_notify.tick(conn, at(), pick) == {"sent": 0, "failed": 0, "skipped": 0}
    statuses = [n["status"] for n in site_api.notices_view(conn, order_id)]
    assert sorted(statuses) == sorted(["Принят", "Заказ обрабатывается", "Готов к выдаче"])
    texts = [m["text"] for m in bot.messages(conn, d["id"]) if m["dir"] == "out"]
    assert any("можно забирать" in t for t in texts) and any(m["failed"] for m in bot.messages(conn, d["id"]))
    _d, outs = say(w, {"text": "Мои заказы"})
    assert "Выполнен" in outs[0]["text"]


def test_a_failure_given_up_after_the_tries_is_noted_and_the_next_order_still_goes(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    _d, outs = say(w, {"data": ok_of(checkout(w, goods="101", qty="q:2"))})
    first = outs[0]["order_id"]
    _d, outs = say(w, {"data": ok_of(checkout(w, goods="100", qty="q:2", chat="556"))}, chat="556")
    second = outs[0]["order_id"]
    for order_id in (first, second):
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "placed"), order_id))
    conn.commit()
    got = []
    moments = iter(range(1, 60))
    at = lambda: "2026-10-23T12:%02d:00" % next(moments)                    # noqa: E731 — a moment of its own each pass

    def sender(chat_id, out):
        if chat_id == "555":
            raise bot.SendError("заблокировал бота")
        got.append(chat_id)
    for _ in range(bot_notify.TRIES):
        bot_notify.tick(conn, at(), lambda t: sender)
    assert got == ["556"]
    assert [n["delivered"] for n in site_api.notices_view(conn, first)][0] is False
    assert conn.execute("SELECT told FROM bot_order WHERE order_id = ?", (first,)).fetchone()[0] == 1
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "cancel"), second))
    conn.commit()
    bot_notify.tick(conn, at(), lambda t: sender)                                    # cancelled: the pass is over, nothing is sent
    assert conn.execute("SELECT told FROM bot_order WHERE order_id = ?", (second,)).fetchone()[0] == 0 and got == ["556"]
    for code in ("new", "placed", "moving", "at_point"):                         # back in work: a new pass, each step once again
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, code), second))
        conn.commit()
        bot_notify.tick(conn, at(), lambda t: sender)
        bot_notify.tick(conn, at(), lambda t: sender)
    assert got == ["556", "556", "556"]
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "oth"), second))
    conn.commit()
    bot_notify.tick(conn, at(), lambda t: sender)
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "at_point"), second))
    conn.commit()
    bot_notify.tick(conn, at(), lambda t: sender)                                    # from «На ОТХ» back to the point: told again
    assert got == ["556"] * 4


def test_the_bots_texts_switched_off_never_go(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    for key in (message_texts.BOT_ACCEPTED, message_texts.BOT_PLACED, message_texts.BOT_ARRIVED):
        message_texts.switch(conn, key, False, "owner", NOW)
    conn.commit()
    _d, outs = say(w, {"data": ok_of(checkout(w, goods="101", qty="q:2"))})
    order_id = outs[0]["order_id"]
    assert outs[0]["text"] == "Заказ №%d оформлен." % order_id                      # the press is answered, the text is not sent
    got = []
    for code in ("placed", "at_point"):
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, code), order_id))
        conn.commit()
        assert bot_notify.tick(conn, NOW, lambda t: lambda chat, out: got.append(out))["skipped"] == 1
    assert got == []


def test_the_quantity_other_a_changed_price_cancel_and_the_day_limit(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    say(w, {"data": "buy:101"})
    _d, outs = say(w, {"data": "q:other"})
    _d, outs = say(w, {"text": "40"})
    assert "от 1 до 20" in outs[0]["text"]
    _d, outs = say(w, {"text": "6"})                    # 5 in stock: taken, the manager tells — the stock is never told by a refusal
    assert "Как к вам обращаться" in outs[0]["text"] and outs[0]["buttons"][0] == [("Иван Тестов", "nm:keep")]   # one point: by itself
    _d, outs = say(w, {"data": "nm:keep"})
    _d, outs = say(w, {"text": "+7 900 000-00-05"})
    assert "может не оказаться в наличии" in outs[0]["text"] and "6 шт" in outs[0]["text"]
    token = ok_of(outs)
    d = bot.dialog(conn, "tg", "555", "", "", NOW)
    d["state"]["co"]["price"] = 1                                                     # the price changed meanwhile
    bot._save(conn, d, NOW)
    conn.commit()
    _d, outs = say(w, {"data": token})
    assert "Цена изменилась" in outs[0]["text"] and not conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    _d, outs = say(w, {"data": token})                                               # the old summary's button: out of date
    assert "устарела" in outs[0]["text"]
    _d, outs = say(w, {"data": "co:x"})
    assert "отменено" in outs[0]["text"]
    w["owner"].post("/connections/bots", data={"csrf": "tok", "mode": "site", "to": "", "limit": "1"})
    assert bot.day_limit(conn) == 1
    _d, outs = say(w, {"data": ok_of(checkout(w, goods="101", qty="q:2"))})
    assert outs[0]["order_id"]
    _d, outs = say(w, {"data": "buy:100"})                                           # one a day: the second is refused
    assert "уже приняты" in outs[0]["text"] and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1
    w["owner"].post("/connections/bots", data={"csrf": "tok", "mode": "site", "to": "", "limit": "0"})
    assert bot.day_limit(conn) == 1


def test_pozvonite_mne_makes_callback_tasks_and_repeats_and_a_day_limit_hold(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    _d, outs = say(w, {"text": "Связаться"})
    assert "нажмите «Позвоните мне»" in outs[0]["text"] and outs[0]["buttons"] == [[("Позвоните мне", "call")]]   # «ask» off: no promise of an answer here (2026-12-26)
    say(w, {"data": "call"})
    _d, outs = say(w, {"text": "+7 900 000-00-02"})
    assert "перезвонит" in outs[0]["text"]
    rows = conn.execute("SELECT title, assignee FROM callback_task WHERE kind = 'callback'").fetchall()
    assert rows and all("Заявка из бота" in r[0] and "+7 900 000-00-02" in r[0] for r in rows)
    _d, outs = say(w, {"data": "call"})                                             # a second press while the task is open: none more
    assert "уже передана" in outs[0]["text"] and len(conn.execute("SELECT id FROM callback_task").fetchall()) == len(rows)


def test_own_settings_of_the_channel_bot_apply_only_when_chosen(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    bot.save_settings(conn, new_mode="site", to="", now=NOW, author="owner")
    row = channels.bot_row(conn)
    key = channels.extra_key(row["id"])
    channels.set_offs(conn, key, {"studs": ["studded"]}, NOW, "owner")              # the bot's own: no studs
    assert "100" in bot.catalog(conn, load_of(conn), NOW[:10])                       # «как сайт»: its settings do not act
    bot.save_settings(conn, new_mode="own", to="olga", now=NOW, author="owner")
    bot._cache.clear()
    assert "100" not in bot.catalog(conn, load_of(conn), NOW[:10]) and bot.recipients(conn) == ["olga"]
    assert bot.mode(conn) == "own"


# ---- Telegram ------------------------------------------------------------------------------------------------------------------------

def update(uid, text=None, data=None, contact=None, chat=777):
    person = {"id": chat, "first_name": "Пётр", "username": "petr_test"}
    if data is not None:
        return {"update_id": uid, "callback_query": {"id": "q%d" % uid, "data": data, "from": person,
                                                     "message": {"chat": {"id": chat, "type": "private"}}}}
    msg = {"chat": {"id": chat, "type": "private"}, "from": person}
    if contact:
        msg["contact"] = {"phone_number": contact}
    else:
        msg["text"] = text
    return {"update_id": uid, "message": msg}


def turn_on(w):
    r = w["owner"].post("/connections/bots/telegram/token", data={"csrf": "tok", "token": TOKEN})
    assert r.status_code == 302
    r = w["owner"].post("/connections/bots/telegram/on", data={"csrf": "tok"})
    assert r.status_code == 302
    hook = w["fake"].named("setWebhook")[-1]
    assert hook["url"].startswith("https://panel.example.com/hook/telegram/") and hook["secret_token"] == hook["url"].rsplit("/", 1)[1]
    return hook["secret_token"]


def hook(w, secret, body, header=None):
    return w["app"].test_client().post("/hook/telegram/" + secret, data=json.dumps(body), content_type="application/json",
                                       headers={"X-Telegram-Bot-Api-Secret-Token": secret if header is None else header})


def test_nothing_without_the_token_and_the_hook_checks_its_secret(tmp_path):
    w = world(tmp_path)
    assert hook(w, "x" * 30, update(1, "зима 205/55 R16")).status_code == 404
    r = w["owner"].post("/connections/bots/telegram/on", data={"csrf": "tok"})
    assert r.status_code == 302 and not w["fake"].calls                              # no token: nothing asked of Telegram
    secret = turn_on(w)
    assert channels.bot_row(w["conn"]) is not None and bot_telegram.is_on(w["conn"])
    assert hook(w, secret, update(1, "зима 205/55 R16"), header="wrong").status_code == 404
    assert hook(w, "y" * 43, update(1, "зима 205/55 R16"), header="y" * 43).status_code == 404
    assert TOKEN not in json.dumps(w["conn"].execute("SELECT detail FROM audit").fetchall())


def test_the_webhook_answers_from_its_own_thread_as_on_the_server(tmp_path):
    """On the server the work runs in a thread after «ok» has gone: no context of the request there (the journal 2026-12-23/25: «Working
    outside of application context», the buyer got no answer)."""
    import threading
    w = world(tmp_path)
    secret = turn_on(w)

    def in_thread(work):
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
    w["app"].config["BOT_HOOK_RUN"] = in_thread
    w["fake"].calls.clear()
    assert hook(w, secret, update(10, "зима 205/55 R16")).status_code == 200
    assert w["fake"].named("sendMessage") or w["fake"].named("sendPhoto")


def test_the_webhook_answers_through_telegram_and_a_repeat_is_skipped(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    fake = w["fake"]
    fake.calls.clear()
    assert hook(w, secret, update(10, "зима 205/55 R16")).status_code == 200
    asked = len(fake.calls)
    assert hook(w, secret, update(10, "зима 205/55 R16")).status_code == 200
    assert len(fake.calls) == asked                                                  # the same update again: nothing
    hook(w, secret, update(11, data="st:any"))
    photos = fake.named("sendPhoto")
    assert len(photos) == 2 and photos[0]["chat_id"] == "777" and photos[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "buy:101"
    hook(w, secret, update(12, data="buy:100"))
    assert fake.named("answerCallbackQuery")[-1] == {"callback_query_id": "q12"}
    hook(w, secret, update(13, data="q:4"))
    hook(w, secret, update(14, "Пётр"))
    assert fake.named("sendMessage")[-1]["reply_markup"]["keyboard"][0][0]["request_contact"] is True
    hook(w, secret, update(15, contact="+79000000003"))
    menu = fake.named("sendMessage")[-2]["reply_markup"]                               # the phone's keyboard gives way to the menu
    assert [b["text"] for row in menu["keyboard"] for b in row] == ["Подобрать шины", "Мои заказы", "Связаться"] and menu["is_persistent"]
    ok = [b["callback_data"] for row in fake.named("sendMessage")[-1]["reply_markup"]["inline_keyboard"] for b in row][0]
    hook(w, secret, update(16, data=ok))
    hook(w, secret, update(17, data=ok))
    assert w["conn"].execute("SELECT COUNT(*) FROM order_card WHERE source = 'bot'").fetchone()[0] == 1
    hook(w, secret, update(18, "/start"))
    assert fake.named("sendMessage")[-1]["reply_markup"]["keyboard"][0][0]["text"] == "Подобрать шины"
    hook(w, secret, {"update_id": 13, "message": {"chat": {"id": -5, "type": "group"}, "text": "зима"}})   # a group: not read
    assert w["conn"].execute("SELECT COUNT(*) FROM bot_dialog").fetchone()[0] == 1
    w["owner"].post("/connections/bots/telegram/off", data={"csrf": "tok"})
    assert fake.named("deleteWebhook") and hook(w, secret, update(19, "лето")).status_code == 404


# ---- the pages -----------------------------------------------------------------------------------------------------------------------

def test_the_pages_their_rights_and_an_answer_by_hand(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    hook(w, secret, update(20, "привет"))
    conn = w["conn"]
    dialog_id = conn.execute("SELECT id FROM bot_dialog").fetchone()[0]
    page = w["owner"].get("/connections/bots").get_data(as_text=True)
    assert "@test_shop_bot" in page and TOKEN not in page and "Как сайт" in page
    assert "/chats/bot" in w["owner"].get("/chats").get_data(as_text=True)
    page = w["owner"].get("/chats/bot/%d" % dialog_id).get_data(as_text=True)
    assert "Пётр" in page and "привет" in page and "Здравствуйте" in page
    w["fake"].calls.clear()
    r = w["owner"].post("/chats/bot/%d/send" % dialog_id, data={"csrf": "tok", "text": "Добрый день, это менеджер"})
    assert r.status_code == 302 and w["fake"].named("sendMessage")[-1]["text"] == "Добрый день, это менеджер"
    assert bot.messages(conn, dialog_id)[-1]["author"]
    point = point_client(w["app"], conn, w["point"])
    assert point.get("/chats/bot").status_code == 403 and point.get("/connections/bots").status_code == 403
    partner = w["app"].test_client()
    with partner.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zaman", store.get_session_epoch(conn, "zaman"), "tok"
    assert partner.get("/connections/bots").status_code == 200
    assert partner.post("/connections/bots/telegram/off", data={"csrf": "tok"}).status_code == 403


def test_the_channel_bot_in_kanaly_prodazh_has_no_file(tmp_path):
    w = world(tmp_path)
    row = channels.ensure_bot(w["conn"], NOW, "owner")
    assert channels.ensure_bot(w["conn"], NOW, "owner")["id"] == row["id"]
    page = w["owner"].get("/settings/channels").get_data(as_text=True)
    assert "Бот" in page and "как сайт" in page
    assert w["owner"].get("/settings/channels/ch-%d" % row["id"]).status_code == 200
    assert w["app"].test_client().get("/channel-feed/%s.xml" % row["token"]).status_code == 404
