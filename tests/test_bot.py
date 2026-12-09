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
from tires_sync import bot, bot_parse, bot_telegram, channels, oth_stock, orders, store, tasks, users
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

def test_the_offers_are_the_sites_with_the_stock_in_words_never_the_exact_number_nor_the_purchase(tmp_path):
    w = world(tmp_path)
    d, outs = say(w, {"text": "нужна зима 205/55 R16"})
    cards = [o for o in outs if any(b[1].startswith("buy:") for row in o.get("buttons") or [] for b in row)]
    assert [c["buttons"][0][0][1] for c in cards] == ["buy:101", "buy:100"]          # cheaper first; summer and the 1 piece are out
    text = "\n".join(o["text"] for o in outs)
    assert "В наличии: более 24" in text and "В наличии: мало" in text and "37" not in text
    assert "5000" not in text and "5 000" not in text and "4000" not in text      # the purchase never shows
    assert cards[0]["photo"].startswith("https://") and "за 4 шт" in cards[0]["text"]
    assert any(("Только шипы", "st:1") in row for o in outs for row in o.get("buttons") or [])
    d, outs = say(w, {"data": "st:1", "label": "Только шипы"})
    assert [b[1] for o in outs for row in o.get("buttons") or [] for b in row if b[1].startswith("buy:")] == ["buy:100"]
    log = bot.messages(w["conn"], d["id"])
    assert log[0]["dir"] == "in" and log[0]["text"] == "нужна зима 205/55 R16" and "[кнопка] Только шипы" in [m["text"] for m in log]


def test_the_bot_asks_the_size_step_by_step_and_takes_a_single_choice_by_itself(tmp_path):
    w = world(tmp_path)
    _d, outs = say(w, {"text": "/start"})
    assert "Здравствуйте" in outs[0]["text"] and [b[1] for b in outs[0]["buttons"][0]] == ["d:16", "d:17"]
    _d, outs = say(w, {"data": "d:17"})                                          # one 225/45 R17: taken, the offers at once
    assert any(b[1] == "buy:103" for o in outs for row in o.get("buttons") or [] for b in row)
    _d, outs = say(w, {"text": "шипы на 15"})
    assert "ничего нет" in outs[0]["text"]


def test_a_question_of_the_terms_goes_to_a_manager(tmp_path):
    w = world(tmp_path)
    _d, outs = say(w, {"text": "Какие сроки доставки и гарантия?"})
    assert "менеджер" in outs[0]["text"] and outs[0]["buttons"] == [[("Позвоните мне", "call")]]
    assert "дн" not in outs[0]["text"]                                              # no made-up term


def test_hochu_eti_makes_an_order_of_the_bot_after_the_phone(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    say(w, {"text": "зима 205/55 R16"})
    _d, outs = say(w, {"data": "buy:100"})
    assert outs[0].get("ask_phone") and not conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    _d, outs = say(w, {"phone": "+79000000001"})
    order_id = outs[0]["order_id"]
    card = orders.get_card(conn, order_id)
    assert card["source"] == "bot" and card["client_phone"] == "+79000000001" and card["stage"]["code"] == "new"
    item = conn.execute("SELECT goods_id, qty, sale_unit FROM order_item WHERE order_id = ?", (order_id,)).fetchone()
    tire = bot.catalog(conn, load_of(conn), NOW[:10])["100"][0]
    assert item == ("100", 4, tire["offer"]["price"]) and outs[0]["remove_kb"]
    assert orders.SOURCES["bot"] == "Бот"
    _d, outs = say(w, {"data": "buy:101"})                                         # the phone is known: no question
    assert outs[0]["order_id"] != order_id
    _d, outs = say(w, {"data": "buy:100"})
    assert "уже принята" in outs[0]["text"] and not outs[0].get("order_id")


def test_pozvonite_mne_makes_callback_tasks_and_repeats_and_a_day_limit_hold(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    say(w, {"data": "call"})
    _d, outs = say(w, {"text": "+7 900 000-00-02"})
    assert "перезвонит" in outs[0]["text"]
    rows = conn.execute("SELECT title, assignee FROM callback_task WHERE kind = 'callback'").fetchall()
    assert rows and all("Заявка из бота" in r[0] and "+7 900 000-00-02" in r[0] for r in rows)
    _d, outs = say(w, {"data": "call"})                                             # a second press while the task is open: none more
    assert "уже передана" in outs[0]["text"] and len(conn.execute("SELECT id FROM callback_task").fetchall()) == len(rows)
    _d, outs = say(w, {"data": "buy:100"})
    _d, outs = say(w, {"data": "buy:100"})                                          # the same tyres again: the order made is told
    assert "уже принята" in outs[0]["text"] and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1
    monkeypatch.setattr(bot, "DAY_LIMIT", 1)
    _d, outs = say(w, {"data": "buy:101"})
    assert "уже переданы" in outs[0]["text"] and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == 1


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


def test_the_webhook_answers_through_telegram_and_a_repeat_is_skipped(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    fake = w["fake"]
    fake.calls.clear()
    assert hook(w, secret, update(10, "зима 205/55 R16")).status_code == 200
    photos = fake.named("sendPhoto")
    assert len(photos) == 2 and photos[0]["chat_id"] == "777" and photos[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "buy:101"
    assert hook(w, secret, update(10, "зима 205/55 R16")).status_code == 200
    assert len(fake.named("sendPhoto")) == 2                                         # the same update again: nothing
    hook(w, secret, update(11, data="buy:100"))
    assert fake.named("answerCallbackQuery")[-1] == {"callback_query_id": "q11"}
    assert fake.named("sendMessage")[-1]["reply_markup"]["keyboard"][0][0]["request_contact"] is True
    hook(w, secret, update(12, contact="+79000000003"))
    assert w["conn"].execute("SELECT COUNT(*) FROM order_card WHERE source = 'bot'").fetchone()[0] == 1
    hook(w, secret, {"update_id": 13, "message": {"chat": {"id": -5, "type": "group"}, "text": "зима"}})   # a group: not read
    assert w["conn"].execute("SELECT COUNT(*) FROM bot_dialog").fetchone()[0] == 1
    w["owner"].post("/connections/bots/telegram/off", data={"csrf": "tok"})
    assert fake.named("deleteWebhook") and hook(w, secret, update(14, "лето")).status_code == 404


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
