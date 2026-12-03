"""The bell the owner asked for on 2026-12-04: twice the size and seen, the number of «Уведомления» on it, plain texts without service marks,
and a link that opens the very event in the order. Only the showing changed: the records keep their text (marks included)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from test_alerts_page import NOW, card, event, setup
from tires_sync import alert_view, orders, users

STATIC = Path(__file__).resolve().parents[1] / "src" / "tires_sync" / "panel" / "static"
MARK = re.compile(r"\[[a-zа-яё]+:", re.I)
LOGIN = "zmanager7"                                    # a made-up login; its person is «Анна»
NAMES = {LOGIN: "Анна"}


def _css(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_the_bell_is_twice_its_old_size_with_volume_and_a_bright_badge():
    css = _css("bell.css")
    btn = re.search(r"\.bell-btn\{([^}]*)\}", css).group(1)
    assert "width:56px" in btn and "height:56px" in btn                         # was 28px
    assert "box-shadow" in btn and "linear-gradient" in btn                     # volume, not flat
    assert re.search(r"\.bell-btn \.i\{width:34px;height:34px", css)            # was 17px
    assert re.search(r"\.bell-badge\{[^}]*background:var\(--warn-500\)", css)
    assert re.search(r"\.bell-badge--red\{background:var\(--err-600\)\}", css)
    assert ".bell-badge[hidden]{display:none}" in css
    mobile = _css("office-mobile.css")                                          # the phone: still a finger's size, the badge seen
    assert "body.ofc .bell-btn{width:48px;height:48px}" in mobile and "body.ofc .bell-badge{" in mobile


def _badge(html):
    found = re.search(r'<span class="bell-badge([^"]*)" id="bell-badge" aria-hidden="true"( hidden)?>([^<]*)</span>', html)
    assert found, "no badge in the bell"
    return found.group(3), "bell-badge--red" in found.group(1), bool(found.group(2))


def test_no_alerts_no_badge_and_the_badge_counts_the_rows(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    assert _badge(client.get("/").get_data(as_text=True))[2] is True                   # 0: hidden
    cid = card(conn, "Ольга")
    event(conn, cid, "notify", "Оповещение не отправлено: нет ВК")
    other = card(conn, "Пётр")
    event(conn, other, "reserve", "Оповещение о конце резерва: в колокольчике (%s) [резерв:before:2026-10-21]" % LOGIN)
    html = client.get("/").get_data(as_text=True)
    number, red, hidden = _badge(html)
    assert (number, red, hidden) == ("2", True, False)
    assert client.get("/alerts/feed").get_json()["count"] == 2                  # bell.js keeps the badge by the same count
    assert 'href="/tasks"' in html                                              # «Задачи» stay their own section, a link under the list


def test_the_feed_reads_plain_and_links_to_the_event(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    users.add_user(conn, LOGIN, "password-123", NOW, display_name="Анна")
    conn.commit()
    cid = card(conn, "Ольга")
    rid = event(conn, cid, "reserve", "Оповещение о конце резерва: в колокольчике (%s) [резерв:before:2026-10-21]" % LOGIN)
    item = client.get("/alerts/feed").get_json()["items"][0]
    assert item["title"] == "Резерв заканчивается завтра"
    assert "21.10.2026" in item["text"] and "Свяжитесь с клиентом" in item["action"]
    assert item["details"].startswith("Заказ № %d · Ольга" % cid)
    assert item["href"] == "/orders/%d?ev=%d&focus=reserve#ev-%d" % (cid, rid, rid)
    shown = " ".join(str(v) for v in item.values())
    assert not MARK.search(shown) and LOGIN not in shown and "колокольчик" not in shown
    page = client.get("/alerts").get_data(as_text=True)
    assert "Резерв заканчивается завтра" in page and 'href="/orders/%d?ev=%d&amp;focus=reserve#ev-%d"' % (cid, rid, rid) in page
    assert "[резерв:" not in page and LOGIN not in page
    card_page = client.get("/orders/%d?ev=%d&focus=reserve" % (cid, rid)).get_data(as_text=True)
    assert 'id="ev-%d"' % rid in card_page and "[резерв:" not in card_page      # the journal: the record lit, no service marks
    stored = conn.execute("SELECT text FROM order_event WHERE id = ?", (rid,)).fetchone()[0]
    assert "[резерв:before:2026-10-21]" in stored                               # the record itself keeps its mark (order_reserve._done)


def test_an_old_record_without_a_mark_still_shows(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    cid = card(conn, "Ольга")
    event(conn, cid, "reserve", "Оповещение о конце резерва")
    item = client.get("/alerts/feed").get_json()["items"][0]
    assert item["title"] == "Срок резерва подходит к концу" and item["href"].startswith("/orders/%d?ev=" % cid)


# one record of each kind the panel makes for the bell (red, yellow): the words the code writes, with marks and a login where it puts them
KINDS = [
    ("reserve", "Оповещение о конце резерва: в колокольчике (%s) [резерв:due:2026-10-20]" % LOGIN, "Резерв заканчивается сегодня"),
    ("reserve", "Оповещение о конце резерва: Telegram: не отправляется, туда только критичное; в колокольчике (%s) [резерв:due:2026-10-18]"
     % LOGIN, "Срок резерва истёк"),
    ("reserve", "Менеджеру: «Впишите номер WebMIM заказа №5»: в колокольчике (%s) [резерв:нет-номера]" % LOGIN, "Нет номера заказа WebMIM"),
    ("reserve", "Точку не спросить, ещё ли заказ на точке (нет ВК). Узнайте у точки, забрал ли клиент заказ [резерв:точке:2026-10-19T10:00:00]",
     "Точку не удалось спросить о заказе"),
    ("reserve", "Точка «Альфа» не ответила до конца рабочего дня, ещё ли заказ на точке. Узнайте у точки, забрал ли клиент заказ "
     "[резерв:точка-молчит:2026-10-19T10:00:00]", "Точка не ответила, забрал ли клиент заказ"),
    ("reserve", "Позвонить клиенту: резерв истекает", "Позвоните клиенту"),
    ("reserve", "Клиенту «Срок резерва» не отправлено: клиент писал в чат за последние 3 дня. Ответственному: «x»: y "
     "[резерв:клиент-писал:2026-10-19T10:00:00]", "Напоминание о резерве не отправлено"),
    ("reserve", "Клиент Иван ответил на напоминание о сроке резерва: «продлите», но резерв не продлён: ошибка [резерв:ответ:12]",
     "Резерв не продлён автоматически"),
    ("reserve", "Чаты аккаунта Авито не читаются: не узнать… Свяжитесь с клиентом [резерв:чаты-не-читаются:2026-10-19T10:00:00]",
     "Не видно ответа клиента о резерве"),
    ("reserve", "Нужно согласовать на возврат: заказ на ОТХ с 12.10", "Нужно согласовать возврат с поставщиком"),
    ("reserve", "7-й день на ОТХ: заказ не переведён на возврат: этап занят", "7-й день на ОТХ: заказ не переведён на возврат"),
    ("point", "Точка отдала шины поставщику (возврат): заполните сумму возврата и переведите в «Возврат».", "Точка вернула шины поставщику"),
    ("point", "Точка отдала шины с ОТХ поставщику по акту МХ-3: заполните сумму возврата и переведите заказ в «Возврат».",
     "Точка вернула шины поставщику"),
    ("point", "Отказ клиента на точке «Альфа»: дорого. Заказ переведён на «На ОТХ», шины остаются на точке нашим товаром.",
     "Клиент отказался от заказа на точке"),
    ("point", "Клиент не пришёл за заказом (точка «Альфа», резерв до 21.10.2026). Свяжитесь с клиентом", "Клиент не пришёл за заказом"),
    ("handoff", "Клиент хочет заказать шины, нужно проверить и предложить. Точка «Альфа»: +7 900 000-00-00, R16. Ответственный: %s. "
     "Взять в работу за 15 минут." % LOGIN, "Точка передала клиента"),
    ("handoff", "Клиента с точки не взяли в работу за 15 минут рабочего времени (ответственный: %s)." % LOGIN,
     "Клиента с точки не взяли в работу вовремя"),
    ("handoff", "Точка «Альфа» отменила передачу клиента (%s): заказ №5 переведён в «Отмена», брать в работу не нужно." % LOGIN,
     "Точка отменила передачу клиента"),
    ("notify", "Оповещение не отправлено: у точки нет ВК", "Оповещение сотруднику не доставлено"),
    ("notify", "Точка «Альфа» не открыла оповещение за 30 минут: отправлено в Telegram.", "Точка не открыла оповещение"),
    ("notify", "Клиенту не сообщили, что шины на точке: нет чата. Позвоните.", "Клиенту не сообщили, что шины на точке"),
    ("rule", "Задача не подготовлена: Клиенту: шины приехали", "Автодействие не выполнено"),
    ("rule", "Просьба об отзыве из очереди не отправлена: нет чата", "Просьба об отзыве не отправлена"),
    ("sale", "Продажа не записана автоматически: нет закупки", "Продажа не записана"),
    ("sale", "Продажа сторнирована: 2 поз.", "Продажа отменена (сторно)"),
    ("refused", "Перевод не выполнен: нет позиций", "Этап заказа не сменён"),
    ("chat", "Сообщение клиенту не отправлено («Шины на точке»): чат закрыт", "Сообщение клиенту не отправлено"),
    ("autosend", "Автосообщение клиенту не отправлено («Напоминание» на 21.10 10:00): чат закрыт", "Сообщение клиенту не отправлено"),
    ("field", "Конфликт: «Выполнено» без позиций не поставлено. Комментарий: нет", "«Выполнено» без позиций не поставлено"),
    ("field", "Шины с ОТХ взяты не полностью (ошибка): проверьте заказ, не оформляйте его в WebMIM.", "Шины с ОТХ взяты не полностью"),
    ("sheet", "Нужно действие: заказ не записан в Google-таблицу 55 мин (попыток: 6). Ошибка: 403.", "Заказ не записан в Google-таблицу"),
    ("webmim", "Номер перемещения в заказе «1», а WebMIM даёт счёт 2 (заказ WebMIM 3): сверьте, панель ничего не меняла.",
     "WebMIM: нужно сверить"),
]


@pytest.mark.parametrize("kind,text,title", KINDS)
def test_each_kind_has_a_plain_title_and_no_service_marks(kind, text, title):
    shown = alert_view.describe({"id": 1, "order_id": 5, "kind": kind, "text": text, "level": "red", "at": "2026-10-20T12:00:00"}, NAMES)
    assert shown["title"] == title
    assert shown["action"], "nothing says what to do"
    words = " ".join((shown["title"], shown["text"], shown["action"]))
    assert not MARK.search(words) and LOGIN not in words
    assert "колокольчик" not in words.lower()


def test_an_unknown_record_is_shown_cleaned_under_its_kind():
    shown = alert_view.describe({"id": 1, "order_id": 5, "kind": "point", "text": "Что-то новое (%s) [резерв:x:1]" % LOGIN, "level": "yellow"},
                                NAMES)
    assert shown == {"title": "Сообщение точки", "text": "Что-то новое (Анна)", "action": "Откройте заказ и проверьте.", "focus": "",
                     "plain": True}


def test_a_group_row_of_one_order_names_its_events():
    rows = [{"id": 9, "order_id": 5, "kind": "notify", "text": "Оповещение не отправлено: нет ВК", "level": "red", "at": "2026-10-20T12:00:00"},
            {"id": 8, "order_id": 5, "kind": "reserve", "text": "Оповещение о конце резерва: x [резерв:before:2026-10-21]", "level": "yellow",
             "at": "2026-10-20T11:00:00"}]
    shown = alert_view.view({"order_id": 5, "level": "red", "at": "2026-10-20T12:00:00", "rows": rows, "more": 0,
                             "order": {"label": "777", "client": "Ольга", "point": "Альфа"}})
    assert shown["title"] == "Оповещение сотруднику не доставлено"
    assert "Резерв заканчивается завтра" in shown["text"] and "[" not in shown["text"]
    assert shown["details"] == "Заказ № 777 · Ольга · точка «Альфа» · 20.10.2026"
    assert shown["href"] == "/orders/5?ev=9#ev-9"


def test_the_card_lights_the_event_and_opens_its_part():
    js = _css("app.js")
    assert 'args.get("ev")' in js and "is-target" in js and 'reserve: \'[name="reserve_until"]\'' in js


def test_the_journal_of_the_card_reads_plain_and_keeps_the_clients_words():
    assert alert_view.journal_text({"kind": "reserve", "at": "2026-10-20T10:00:00",
                                    "text": "Оповещение о конце резерва: в колокольчике (%s) [резерв:due:2026-10-18]" % LOGIN}) == (
        "Срок резерва истёк. Резерв закончился 18.10.2026. Сотрудникам отправлено оповещение.")
    assert alert_view.journal_text({"kind": "handoff", "text": "Клиент взят в работу: вручную (%s)." % LOGIN}) == "Клиент взят в работу: вручную."
    words = "Клиент написал: [x:y] (abc)"
    assert alert_view.journal_text({"kind": "chat", "text": words}) == words


@pytest.mark.parametrize("kind,text", [("note", "Купить шины Nokian (hakka) 4 шт [ВАЖНО: позвонить]"), ("field", "Трек (cdek) внесён"),
                                       ("item", "Добавлено: Ikon (nordman) × 4"), ("note", "%s, позвони" % LOGIN)])
def test_a_persons_note_and_ordinary_records_are_shown_as_written(kind, text):
    assert alert_view.journal_text({"kind": kind, "text": text}, NAMES) == text          # the review 04.12: only the service marks go
