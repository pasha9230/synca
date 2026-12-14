"""The Max transport of the bot-seller (bot_max.py, the owner 2026-12-08): the token and the address of the API, the subscription (the
webhook with its secret), the updates of a dialog (a message, a button, a contact, «Начать»), the buttons drawn as Max has them, a
repeat skipped, nothing without the token, «Чаты → Бот» answers through Max. Synthetic data only; nothing leaves the test."""
from __future__ import annotations

import json

import pytest

from test_bot import setup, world  # noqa: F401 — the fixture of the bot's tests
from tires_sync import bot, bot_max

TOKEN = "max-test-token-" + "a" * 30


class Fake:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, json.loads(body.decode("utf-8")) if body else None))
        result = {"user_id": 1, "name": "Шины тест", "username": "shiny_test_bot"} if url.endswith("/me") else {"success": True}
        return 200, {}, json.dumps(result).encode("utf-8")

    def to(self, path):
        return [c for c in self.calls if path in c[1]]


@pytest.fixture
def w(tmp_path):
    found = world(tmp_path)
    fake = Fake()
    found["app"].config["BOT_HTTP"] = fake
    found["fake"] = fake
    return found


def turn_on(w):
    assert w["owner"].post("/connections/bots/max/token", data={"csrf": "tok", "token": TOKEN, "api": ""}).status_code == 302
    assert w["owner"].post("/connections/bots/max/on", data={"csrf": "tok"}).status_code == 302
    sub = [c for c in w["fake"].calls if c[0] == "POST" and c[1].endswith("/subscriptions")][-1]
    assert sub[1].startswith(bot_max.API) and sub[2]["Authorization"] == TOKEN
    assert sub[3]["url"].startswith("https://panel.example.com/hook/max/") and sub[3]["secret"] == sub[3]["url"].rsplit("/", 1)[1]
    assert sub[3]["secret"] not in json.dumps(bot_max.config(w["conn"]))             # the address with its secret: never in the open
    page = w["owner"].get("/connections/bots").get_data(as_text=True)
    assert "shiny_test_bot" in page and "Telegram" in page and TOKEN not in page and sub[3]["secret"] not in page
    return sub[3]["secret"]


def hook(w, secret, body, header=None):
    return w["app"].test_client().post("/hook/max/" + secret, data=json.dumps(body), content_type="application/json",
                                       headers={"X-Max-Bot-Api-Secret": secret if header is None else header})


def message(mid, text=None, contact=None, user=42):
    body = {"mid": mid, "text": text or ""}
    if contact:
        body["attachments"] = [{"type": "contact", "payload": {"vcf_info": "BEGIN:VCARD\nTEL;TYPE=cell:%s\nEND:VCARD" % contact}}]
    return {"update_type": "message_created", "timestamp": 1, "message": {"sender": {"user_id": user, "name": "Мария Тест"},
                                                                          "recipient": {"chat_id": 9, "chat_type": "dialog"}, "body": body}}


def button(cid, payload, user=42):
    return {"update_type": "message_callback", "timestamp": 2, "callback": {"callback_id": cid, "payload": payload,
                                                                            "user": {"user_id": user, "name": "Мария Тест"}}}


def test_nothing_without_the_token_and_the_secret_is_checked(w):
    assert hook(w, "x" * 30, message("m1", "зима 205/55 R16")).status_code == 404
    w["owner"].post("/connections/bots/max/on", data={"csrf": "tok"})
    assert not w["fake"].calls
    secret = turn_on(w)
    assert hook(w, secret, message("m1", "зима"), header="wrong").status_code == 404
    assert w["owner"].post("/connections/bots/max/token", data={"csrf": "tok", "api": "http://bad"}).status_code == 302
    assert bot_max.api_base(w["conn"]) == bot_max.API


def test_a_dialog_in_max_offers_orders_and_skips_a_repeat(w):
    secret = turn_on(w)
    fake = w["fake"]
    fake.calls.clear()
    assert hook(w, secret, message("m1", "зима 205/55 R16")).status_code == 200
    assert "шип" in fake.to("/messages?user_id=42")[-1][3]["text"].lower()           # studded and not: the bot asks
    hook(w, secret, button("cb0", "st:any"))
    sent = [c for c in fake.to("/messages?user_id=42")]
    cards = [c for c in sent if any(a["type"] == "image" for a in c[3]["attachments"])]
    assert len(cards) == 2
    kb = [a for a in cards[0][3]["attachments"] if a["type"] == "inline_keyboard"][0]["payload"]["buttons"]
    assert kb[0][0] == {"type": "callback", "text": "Выбрать", "payload": "buy:101"}
    hook(w, secret, message("m1", "зима 205/55 R16"))
    assert len(fake.to("/messages?user_id=42")) == len(sent)                        # the same mid: nothing
    hook(w, secret, button("cb1", "buy:100"))
    assert fake.to("/answers?callback_id=cb1")
    hook(w, secret, button("cb2", "q:4"))
    hook(w, secret, button("cb3", "nm:keep"))                                       # one point: taken by itself; the name of Max
    ask = fake.to("/messages?user_id=42")[-1][3]["attachments"][0]["payload"]["buttons"][0][0]
    assert ask["type"] == "request_contact"
    hook(w, secret, message("m2", contact="+79000000004"))
    last = fake.to("/messages?user_id=42")[-1][3]
    ok = [b for row in last["attachments"][0]["payload"]["buttons"] for b in row if b["payload"].startswith("ok:")][0]
    assert "Мария Тест" in last["text"] and not w["conn"].execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    hook(w, secret, button("cb4", ok["payload"]))
    row = w["conn"].execute("SELECT source, client_phone, client_name FROM order_card").fetchone()
    assert row == ("bot", "+79000000004", "Мария Тест")
    menu = fake.to("/messages?user_id=42")[-1][3]["attachments"][0]["payload"]["buttons"]
    assert [b["payload"] for r in menu for b in r] == ["pick", "orders", "contact"]   # Max: the menu as buttons of the message
    hook(w, secret, {"update_type": "message_created", "message": {"sender": {"user_id": 5}, "recipient": {"chat_type": "chat"},
                                                                   "body": {"mid": "g1", "text": "зима"}}})
    assert w["conn"].execute("SELECT transport, COUNT(*) FROM bot_dialog").fetchone() == ("max", 1)
    hook(w, secret, {"update_type": "bot_started", "timestamp": 3, "user": {"user_id": 77, "name": "Новый"}})
    assert "Здравствуйте" in fake.to("/messages?user_id=77")[0][3]["text"]


def test_chats_bot_answers_through_max_and_off_unsubscribes(w):
    secret = turn_on(w)
    hook(w, secret, message("m1", "привет"))
    dialog_id = w["conn"].execute("SELECT id FROM bot_dialog").fetchone()[0]
    assert "Max" in w["owner"].get("/chats/bot/%d" % dialog_id).get_data(as_text=True)
    w["owner"].post("/chats/bot/%d/send" % dialog_id, data={"csrf": "tok", "text": "Менеджер на связи"})
    assert w["fake"].to("/messages?user_id=42")[-1][3]["text"] == "Менеджер на связи"
    w["owner"].post("/connections/bots/max/off", data={"csrf": "tok"})
    assert [c for c in w["fake"].calls if c[0] == "DELETE" and "/subscriptions?url=" in c[1]]
    assert hook(w, secret, message("m9", "лето")).status_code == 404
    assert bot.messages(w["conn"], dialog_id)[-1]["text"] == "Менеджер на связи"


def test_an_update_without_an_id_is_never_taken_for_a_repeat():
    assert bot_max.update_id({"update_type": "message_callback", "callback": {"payload": "new"}}) == ""
    assert bot_max.update_id({"update_type": "bot_started", "user": {"user_id": 1}}) == ""


def test_the_phone_of_a_contact_card():
    assert bot_max.phone_of([{"type": "contact", "payload": {"vcf_info": "BEGIN:VCARD\r\nTEL;TYPE=cell:+7 900 000-00-05\r\nEND:VCARD"}}]) \
        == "+7 900 000-00-05"
    assert bot_max.phone_of([{"type": "contact", "payload": {"max_info": {"phone": "79000000006"}}}]) == "79000000006"
    assert bot_max.phone_of([]) == ""
