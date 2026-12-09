"""Телеграм офиса при режиме «в Telegram только критичное» (решение владельца 07.12): «Точка передала клиента» (чат, звонок, форма, ВК) и
«Новый B2B-заказ» уходят в Telegram активным администраторам, партнёрам и операторам с привязанным чатом — по одному сообщению на
передачу/заказ, никогда точке и клиенту. В «Настройки → Уведомления» — отдельные переключатели, включены по умолчанию. Настоящих отправок
нет: транспорт подменён."""
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from panel_helpers import post
from test_critical import Http
from test_point_rights import bind, world
from test_roles import person
from tires_sync import chat_handover, cli, connections, critical, order_notify, order_points, orders, telegram_news, users
from tires_sync.secretbox import SecretBox

NOW = "2026-12-07T12:00:00"
BOT = "123456:ABCdef-TEST"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def w(tmp_path, monkeypatch):
    assert critical.TELEGRAM_ONLY_CRITICAL is True                       # the mode of the server: only the critical go to Telegram
    w = world(tmp_path)
    bind(w)
    conn = w["conn"]
    w["manager"], _ = person(w["app"], "point", w["rust"])
    person(w["app"], "partner", login_="zaman")
    person(w["app"], "chats", login_="oper")
    person(w["app"], "partner", login_="gone")
    person(w["app"], "viewer", login_="look")
    users.set_active(conn, "gone", False, NOW, "owner")
    box = SecretBox(Fernet.generate_key())
    connections.set_config(conn, "telegram", 0, {"chat_id": "1000"}, NOW, "owner")       # the owner's chat of the alerts
    connections.set_secret(conn, box, "telegram", 0, "bot_token", BOT, NOW, "owner")
    for login, chat in (("zaman", "2001"), ("oper", "2002"), ("gone", "2003"), ("look", "2004"), ("point1", "2009")):
        order_notify.set_user_chat(conn, login, chat, NOW, "owner")
    http = Http()
    w["app"].config.update(SECRET_BOX=box, TG_HTTP=http)
    monkeypatch.setattr(cli, "_http", lambda: http)
    w.update(box=box, http=http)
    return w


OFFICE = ["1000", "2001", "2002"]                                       # the owner, the partner, the operator: never the point, the
                                                                         # viewer, the switched-off partner


def _request(w, kind, phone):
    point = order_points.get_point(w["conn"], w["rust"])
    return chat_handover.request(w["conn"], point, kind, phone, {"size": "205/55 R16", "season": "", "brand": "", "comment": "4 шт"},
                                 "менеджер Альфа", NOW)["id"]


def test_a_handover_of_every_source_goes_to_the_office_once_while_only_the_critical_go(w):
    conn, http = w["conn"], w["http"]
    assert telegram_news.tell_new(conn, w["box"], NOW, tg_http=http) == 0                 # the first look only remembers where it is
    ids = [_request(w, "call", "+79005550011"), _request(w, "page", "+79005550022"), _request(w, "vk", "+79005550033")]
    ids.append(chat_handover.hand(conn, w["rust"], w["petr"]["id"], "менеджер Альфа", NOW)["id"])
    assert telegram_news.tell_new(conn, w["box"], NOW, tg_http=http) == 4
    assert sorted(http.tg) == sorted(OFFICE * 4)                                           # one message per handover and person
    assert telegram_news.tell_new(conn, w["box"], NOW, tg_http=http) == 0 and len(http.tg) == 12     # never twice
    cli._news_look(conn, w["box"], NOW)
    assert len(http.tg) == 12


def test_the_point_pressing_in_the_panel_tells_the_office_at_once_and_the_minute_does_not_repeat_it(w):
    conn, http = w["conn"], w["http"]
    telegram_news.tell_new(conn, w["box"], "2026-12-07T09:00:00", tg_http=http)            # the mark is there already
    assert post(w["manager"], "/chats/%d/handoff" % w["petr"]["id"], "tok").status_code == 302
    assert sorted(http.tg) == sorted(OFFICE)
    cli._news_look(conn, w["box"], NOW)
    assert sorted(http.tg) == sorted(OFFICE)


def test_a_handover_switched_off_stays_off_telegram_and_the_settings_name_it_plainly(w):
    conn, http = w["conn"], w["http"]
    page = w["owner"].get("/settings/notify").get_data(as_text=True)
    for kind, name in (("handover", "Точка передала клиента"), ("b2b_order", "Новый B2B-заказ")):
        assert 'data-telegram-news="%s"' % kind in page and name in page
    assert "включено" in page and "ритичн" not in page.split("data-telegram-news")[1]
    telegram_news.tell_new(conn, w["box"], NOW, tg_http=http)
    assert post(w["owner"], "/settings/notify/telegram", "tok", kind="handover", on="0").status_code == 302
    assert not telegram_news.is_on(conn, "handover") and telegram_news.is_on(conn, "b2b_order")
    _request(w, "call", "+79005550011")
    telegram_news.tell_new(conn, w["box"], NOW, tg_http=http)
    assert http.tg == []
    post(w["owner"], "/settings/notify/telegram", "tok", kind="handover", on="1")
    assert telegram_news.is_on(conn, "handover")
    assert w["manager"].post("/settings/notify/telegram", data={"csrf": "tok", "kind": "handover", "on": "0"}).status_code in (302, 403)
    assert telegram_news.is_on(conn, "handover")


def test_other_news_still_do_not_go_to_telegram(w):
    how = order_notify.tell_people(w["conn"], w["box"], ["zaman"], "Обычная новость", tg_http=w["http"], now=NOW)
    assert w["http"].tg == [] and "только критичное" in how


# --- «Новый B2B-заказ» -----------------------------------------------------------------------------------------------------------------

def _b2b_chats(tg):
    import json
    return sorted(json.loads(c[3])["chat_id"] for c in tg.calls if "sendMessage" in c[1] and "Новый B2B-заказ" in json.loads(c[3])["text"])


def test_a_new_b2b_order_goes_to_the_office_once_while_only_the_critical_go(tmp_path):
    from test_b2b_orders_tab import placed
    assert critical.TELEGRAM_ONLY_CRITICAL is True
    s = placed(tmp_path)                                                  # the owner (1000), the partner-manager zaman1 (555), oper1 (777)
    assert _b2b_chats(s["tg"]) == ["1000", "555", "777"]                  # the viewer and the client: never
    assert telegram_news.tell_new(s["conn"], s["app"].config["SECRET_BOX"], NOW, tg_http=s["tg"]) == 0
    assert _b2b_chats(s["tg"]) == ["1000", "555", "777"]                  # the minute of the chats does not repeat it


def test_a_new_b2b_order_switched_off_stays_off_telegram(tmp_path, monkeypatch):
    from test_b2b_orders_tab import placed
    real = telegram_news.is_on
    monkeypatch.setattr(telegram_news, "is_on", lambda conn, kind: False if kind == "b2b_order" else real(conn, kind))
    s = placed(tmp_path)
    assert _b2b_chats(s["tg"]) == []


# --- «Списание КМ» (the owner 2026-12-08: nothing forgotten) -----------------------------------------------------------------------------

def test_km_news_go_to_telegram_while_only_the_critical_go_and_its_switch_stops_them(w, monkeypatch):
    from tires_sync import km_auto
    conn, http = w["conn"], w["http"]
    page = w["owner"].get("/settings/notify").get_data(as_text=True)
    assert 'data-telegram-news="km"' in page and "Списание КМ" in page and "в Telegram администратору" in page
    monkeypatch.setattr(km_auto, "tick", lambda c, now, tell, box=None: (tell(["owner"], "Tires Sync, Списание КМ: файл на списание"), "ок")[1])
    monkeypatch.setattr(cli, "load_box", lambda key_file: w["box"])
    cli._km_auto(conn, "key")
    assert http.tg == ["1000"]                                           # the owner's chat, though only the critical go to Telegram
    assert post(w["owner"], "/settings/notify/telegram", "tok", kind="km", on="0").status_code == 302
    assert not telegram_news.is_on(conn, "km")
    monkeypatch.setattr(km_auto, "tick", lambda c, now, tell, box=None: (tell(["owner"], "Tires Sync, Списание КМ: напоминание"), "ок")[1])
    cli._km_auto(conn, "key")                                            # another text: the guard of repeats does not hide it
    assert http.tg == ["1000"]                                           # switched off: the bell, not Telegram
