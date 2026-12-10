"""«Настройки → Уведомления → Каналы» (владелец 10.12): Telegram-бот (свой токен, через ретранслятор), ВКонтакте, Max, WhatsApp (только поля
шлюза, ничего не отправляет); у каждого канала свои получатели и галочки «что присылать», кнопка «Тест», «Получить chat id». Подпись
источника в каждом сообщении. Включение не присылает старое. Прежний Telegram панели не меняется. Настоящих отправок нет: транспорт подменён."""
from __future__ import annotations

import json
import urllib.parse

import pytest
from cryptography.fernet import Fernet

from panel_helpers import post
from test_point_rights import bind, world
from test_roles import person
from tires_sync import chat_handover, cli, connections, critical, notify_channels as nc, order_notify, order_points, orders, telegram_news, tg_route, users
from tires_sync.secretbox import SecretBox

NOW = "2026-12-10T12:00:00"
PANEL_BOT = "123456:PANELbot-TEST"
OWN_BOT = "777777:OWNbot-TEST-xyz"
VK_KEY = "vk-test-key"
MAX_TOKEN = "max-test-token-0123456789abcdef"


class Http:
    """Telegram (любой адрес /bot<токен>/), ВКонтакте и Max: запоминает, кому и что ушло."""

    def __init__(self, updates=None):
        self.sent, self.updates = [], updates or []

    def __call__(self, method, url, headers, body):
        if "/bot" in url and "/getUpdates" in url:
            return 200, {}, json.dumps({"ok": True, "result": self.updates}).encode()
        if "/bot" in url and url.endswith("/sendMessage"):
            data = json.loads(body)
            self.sent.append(("tg", url.split("/bot")[1].split("/")[0], str(data["chat_id"]), data["text"]))
            return 200, {}, b'{"ok": true, "result": {}}'
        if "api.vk.com" in url:
            fields = urllib.parse.parse_qs(body.decode())
            self.sent.append(("vk", "", fields["peer_id"][0], fields["message"][0]))
            return 200, {}, b'{"response": 7}'
        if "max.ru" in url:
            self.sent.append(("max", headers.get("Authorization"), url.split("user_id=")[1], json.loads(body)["text"]))
            return 200, {}, b'{"message": {}}'
        raise AssertionError("неожиданный адрес: " + url)

    def of(self, kind):
        return [s for s in self.sent if s[0] == kind]


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def w(tmp_path, monkeypatch):
    w = world(tmp_path)
    bind(w)
    conn = w["conn"]
    person(w["app"], "partner", login_="zaman")
    box = SecretBox(Fernet.generate_key())
    connections.set_config(conn, "telegram", 0, {"chat_id": "1000"}, NOW, "owner")
    connections.set_secret(conn, box, "telegram", 0, "bot_token", PANEL_BOT, NOW, "owner")
    connections.set_secret(conn, box, "vk", 0, "token", VK_KEY, NOW, "owner")
    connections.set_secret(conn, box, "bot_max", 0, "bot_token", MAX_TOKEN, NOW, "owner")
    order_notify.set_user_chat(conn, "zaman", "2001", NOW, "owner")
    conn.commit()
    http = Http()
    w["app"].config.update(SECRET_BOX=box, TG_HTTP=http)
    monkeypatch.setattr(cli, "_http", lambda: http)
    tg_route.bind(None, None)
    w.update(box=box, http=http)
    return w


def _all_on(conn, box, name, to, token=None, kinds=None):
    nc.save(conn, box, name, True, to, kinds or {k: True for k, _ in nc.EVENTS}, NOW, "owner", token=token)


def _callback(conn, phone="+79005550011", name="Иван Тестов"):
    cur = conn.execute("INSERT INTO site_callback (site_id, phone, name, comment, when_code, received_at) VALUES (?,?,?,?,?,?)",
                       ("cb-%s" % phone, phone, name, "Нужны зимние 205/55", "asap", NOW))
    conn.commit()
    return cur.lastrowid


def test_switching_a_channel_on_never_sends_the_past_only_the_new_with_its_source(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    _callback(conn, "+79005550001")                                        # before: never sent
    _all_on(conn, box, "telegram", ["555"], token=OWN_BOT)
    assert nc.look_new(conn, box, NOW, http=http) == 0 and http.sent == []
    _callback(conn, "+79005550002")
    cli._news_look(conn, box, NOW)
    msgs = http.of("tg")
    assert len(msgs) == 1 and msgs[0][1] == OWN_BOT and msgs[0][2] == "555"   # the own bot, not the panel's
    assert "перезвонить — Сайт" in msgs[0][3] and "555-00-02" in msgs[0][3]
    cli._news_look(conn, box, NOW)
    assert len(http.of("tg")) == 1                                          # once


def test_every_new_order_says_where_it_came_from(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    _all_on(conn, box, "vk", ["4242"])
    nc.look_new(conn, box, NOW, http=http)
    site = orders.create_card(conn, {"client_name": "Покупатель сайта", "client_phone": "+79005550101", "source": "site"}, NOW, "site", many_open=True)
    conn.execute("INSERT INTO site_order (order_id, site_order_id, linked_at) VALUES (?, 'S-1', ?)", (site, NOW))
    avito = orders.create_card(conn, {"client_name": "Пётр", "source": "avito"}, NOW, "o", many_open=True)
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (avito, w["petr"]["id"]))
    bot = orders.create_card(conn, {"client_name": "Из бота", "client_phone": "+79005550102", "source": "bot"}, NOW, "bot", many_open=True)
    shop_login = "client1"
    users.add_user(conn, shop_login, "пароль-клиента-1", NOW, role="client")
    conn.execute("UPDATE panel_user_role SET display_name = 'ООО Ромашка' WHERE login = ?", (shop_login,))
    shop = orders.create_card(conn, {"client_name": "Ромашка", "source": "shop"}, NOW, "o", many_open=True)
    conn.execute("INSERT INTO shop_order (order_id, login, created_at) VALUES (?, ?, ?)", (shop, shop_login, NOW))
    manual = orders.create_card(conn, {"client_name": "Без чата", "source": "avito"}, NOW, "o", many_open=True)   # a blank order of the office: no news
    conn.commit()
    nc.look_new(conn, box, NOW, http=http)
    texts = [m[3] for m in http.of("vk")]
    assert all(m[2] == "4242" for m in http.of("vk"))
    assert any("№%d — Сайт" % site in t for t in texts)
    assert any("№%d — Авито (аккаунт %d «Альфа»)" % (avito, w["rust_acc"]) in t for t in texts)
    assert any("№%d — Бот Telegram" % bot in t for t in texts)
    assert any("№%d — B2B: ООО Ромашка" % shop in t for t in texts)
    assert not any("№%d " % manual in t for t in texts)
    assert len(texts) == 4
    assert nc.source_label(conn, orders.create_card(conn, {"client_name": "x", "source": "pvz", "point_id": str(w["rust"])}, NOW, "o",
                                                     many_open=True)) == "Передала точка Альфа"


def test_the_ticks_decide_and_a_handover_goes_with_the_point(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    kinds = {k: k == "handover" for k, _ in nc.EVENTS}
    _all_on(conn, box, "max", ["9001"], kinds=kinds)
    nc.look_new(conn, box, NOW, http=http)
    _callback(conn)                                                          # not ticked: nothing
    point = order_points.get_point(conn, w["rust"])
    chat_handover.request(conn, point, "call", "+79005550033", {"size": "205/55 R16", "season": "", "brand": "", "comment": ""}, "менеджер", NOW)
    nc.look_new(conn, box, NOW, http=http)
    sent = http.of("max")
    assert len(sent) == 1 and sent[0][1] == MAX_TOKEN and sent[0][2] == "9001" and "Альфа" in sent[0][3]


def test_a_burst_sends_at_most_a_batch_and_one_line_of_the_rest(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    _all_on(conn, box, "telegram", ["555"])
    nc.look_new(conn, box, NOW, http=http)
    for i in range(nc.BATCH + 3):
        _callback(conn, "+790055501%02d" % i)
    nc.look_new(conn, box, NOW, http=http)
    texts = [m[3] for m in http.of("tg")]
    assert len(texts) == nc.BATCH + 1 and "и ещё 3" in texts[-1]
    assert all(m[1] == PANEL_BOT for m in http.of("tg"))                   # no own token: the panel's bot


def test_critical_goes_to_the_channels_that_want_it(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    _all_on(conn, box, "telegram", ["555"])
    _all_on(conn, box, "vk", ["4242"], kinds={k: k != "critical" for k, _ in nc.EVENTS})
    critical.tell(conn, box, ["owner"], "Авито не принял сообщение (402)", NOW, vk_http=http)
    assert [m[2] for m in http.of("tg")] == ["555"]
    assert not any(m[2] == "4242" for m in http.of("vk"))


def test_whatsapp_keeps_the_gateway_but_sends_nothing(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    assert nc.get(conn, "whatsapp")["on"] is False
    nc.save(conn, box, "whatsapp", True, ["+79990000000"], {k: True for k, _ in nc.EVENTS}, NOW, "owner", url="https://gw.example.com/api",
            token="gw-key-123")
    got = nc.test(conn, box, "whatsapp", NOW, http=http)
    assert got["sent"] == 0 and "платный" in got["failed"][0]
    assert nc.fanout(conn, box, "critical", "x", NOW, http=http) == 0 and http.sent == []


def test_the_page_owner_saves_tests_and_reads_chat_ids_partner_only_looks(w):
    conn, http = w["conn"], w["http"]
    page = w["owner"].get("/settings/notify/channels").get_data(as_text=True)
    assert "Получить chat id" in page and "WhatsApp" in page and "платный сервис-шлюз" in page
    form = {"on": "1", "token": OWN_BOT, "to": "555\n-1001234567890", **{"kind_" + k: "1" for k, _ in nc.EVENTS}}
    assert post(w["owner"], "/settings/notify/channels/telegram", w["tok"], **form).status_code == 302
    saved = nc.get(conn, "telegram")
    assert saved["on"] and saved["to"] == ["555", "-1001234567890"] and nc.has_own_token(conn, "telegram")
    page = w["owner"].get("/settings/notify/channels").get_data(as_text=True)
    assert OWN_BOT not in page and PANEL_BOT not in page
    assert post(w["owner"], "/settings/notify/channels/telegram/test", w["tok"]).status_code == 302
    assert sorted(m[2] for m in http.of("tg")) == ["-1001234567890", "555"]
    http.updates = [{"update_id": 1, "message": {"chat": {"id": 31337, "first_name": "Тест"}, "text": "/start"}}]
    page = post(w["owner"], "/settings/notify/channels/telegram/chat-ids", w["tok"]).get_data(as_text=True)
    assert "31337" in page and "Тест" in page
    bad = post(w["owner"], "/settings/notify/channels/vk", w["tok"], on="1", to="abc")
    assert bad.status_code == 302 and nc.get(conn, "vk")["on"] is False
    partner, _ = person(w["app"], "partner", login_="p2")
    assert partner.get("/settings/notify/channels").status_code == 200
    assert post(partner, "/settings/notify/channels/telegram", w["tok"], on="0").status_code == 403
    assert nc.get(conn, "telegram")["on"] is True


def test_the_panels_telegram_of_before_is_untouched(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    before = connections.get_config(conn, "telegram_users", 0), connections.get_config(conn, "telegram", 0)
    _all_on(conn, box, "telegram", ["555"], token=OWN_BOT)
    assert (connections.get_config(conn, "telegram_users", 0), connections.get_config(conn, "telegram", 0)) == before
    assert all(telegram_news.is_on(conn, k) for k in telegram_news.KINDS)
    telegram_news.tell_new(conn, box, NOW, tg_http=http)
    point = order_points.get_point(conn, w["rust"])
    chat_handover.request(conn, point, "call", "+79005550044", {"size": "", "season": "", "brand": "", "comment": ""}, "менеджер", NOW)
    cli._news_look(conn, box, NOW)
    panel = sorted(m[2] for m in http.of("tg") if m[1] == PANEL_BOT)
    assert panel == ["1000", "2001"]                                         # the owner's chat and the partner's, as before
    assert [m[2] for m in http.of("tg") if m[1] == OWN_BOT] == ["555"]


def test_an_avito_order_tied_to_a_chat_later_is_told_once_within_24_hours(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    _all_on(conn, box, "vk", ["4242"])
    nc.look_new(conn, box, NOW, http=http)
    fresh = orders.create_card(conn, {"client_name": "Позже привязан", "source": "avito"}, NOW, "o", many_open=True)
    old = orders.create_card(conn, {"client_name": "Старый", "source": "avito"}, "2026-12-08T10:00:00", "o", many_open=True)
    conn.commit()
    nc.look_new(conn, box, NOW, http=http)
    assert http.of("vk") == []                                              # no chat yet: no news
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (fresh, w["petr"]["id"]))
    conn.execute("UPDATE order_card SET avito_chat = 'x' WHERE id = ?", (old,))
    conn.commit()
    nc.look_new(conn, box, "2026-12-10T13:00:00", http=http)
    texts = [m[3] for m in http.of("vk")]
    assert len(texts) == 1 and "№%d — Авито (аккаунт %d" % (fresh, w["rust_acc"]) in texts[0]
    nc.look_new(conn, box, "2026-12-10T13:01:00", http=http)
    assert len(http.of("vk")) == 1                                          # once; the old one (over 24 h) never


def test_a_tiktak_message_to_the_staff_goes_to_the_channels_that_tick_it(w):
    conn, box, http = w["conn"], w["box"], w["http"]
    _all_on(conn, box, "vk", ["4242"])
    _all_on(conn, box, "max", ["9001"], kinds={k: k != "tiktak" for k, _ in nc.EVENTS})
    how = cli._tiktak_tell(conn, box, ["zaman"], "Перезвоните клиенту\nЗаказ №7", NOW)
    assert "2001" in [m[2] for m in http.of("tg")]                          # the panel's Telegram as before
    assert [m[2] for m in http.of("vk")] == ["4242"] and http.of("max") == [] and "каналы" in how
