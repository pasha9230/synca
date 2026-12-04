"""An alert that needs a person's action sets a task of «Задачи» (the owner 2026-12-04; alert_tasks.py): once per order and meaning, to the
order's responsible of the office (else the owner's login), closed by itself when the cause is gone (a red record resolved, the handed-over
client taken); the alerts without a task (information, or a task of the system already there) are as before. Fakes only."""
from __future__ import annotations

import sqlite3

import pytest

from tires_sync import alert_tasks, order_alerts, order_notify, orders, store, tasks, users

NOW = "2026-10-23T12:00:00"
LATER = "2026-10-23T13:00:00"

# the records of every converted alert (alert_view) -> its group
CONVERTED = [
    ("reserve", "Менеджеру: «Впишите номер WebMIM заказа №5»: в колокольчике (owner) [резерв:нет-номера]", "yellow", "webmim-number"),
    ("reserve", "Точку не спросить, ещё ли заказ на точке (нет ВК). Узнайте у точки [резерв:точке:2026-10-19T10:00:00]", "yellow", "ask-point"),
    ("reserve", "Точка «Альфа» не ответила до конца рабочего дня, ещё ли заказ на точке. [резерв:точка-молчит:x]", "yellow", "ask-point"),
    ("reserve", "Неизвестно, ушёл ли вопрос точке (прервалась). Узнайте у точки", "yellow", "ask-point"),
    ("reserve", "Позвонить клиенту: резерв истекает", "yellow", "call-client"),
    ("reserve", "Чаты аккаунта Авито не читаются: не узнать… Свяжитесь с клиентом", "yellow", "call-client"),
    ("point", "Клиент не пришёл за заказом (точка «Альфа», резерв до 21.10.2026). Свяжитесь с клиентом", "red", "call-client"),
    ("reserve", "Клиенту «Срок резерва» не отправлено: клиент писал в чат за последние 3 дня. Ответственному: «x»: y", "yellow", "reply-client"),
    ("reserve", "Клиент Иван ответил на напоминание о сроке резерва: «продлите», но резерв не продлён: ошибка [резерв:ответ:12]", "red",
     "extend-reserve"),
    ("reserve", "Не ответил, но на «На ОТХ» заказ не перевести: этап занят [резерв:x]", "red", "move-oth"),
    ("reserve", "7-й день на ОТХ: заказ не переведён на возврат: этап занят", "yellow", "return-move"),
    ("reserve", "Задача возврата не поставлена: поставьте её вручную — Возврат", "yellow", "return-move"),
    ("point", "Точка отдала шины поставщику (возврат): заполните сумму возврата и переведите в «Возврат».", "yellow", "return-amount"),
    ("point", "Точка «Альфа» отметила отказ клиента (причина: дорого), но перевод на «Отмена» не выполнен: нет этапа.", "red", "move-refused"),
    ("handoff", "Клиент хочет заказать шины, нужно проверить и предложить. Точка «Альфа»: R16.", "yellow", "handoff"),
    ("handoff", "Клиента с точки не взяли в работу за 15 минут рабочего времени (ответственный: owner).", "red", "handoff"),
    ("handoff", "Проверьте телефон: точка написала «900» — похоже, не хватает цифры", "yellow", "check-phone"),
    ("handoff", "Точка передала телефон +7 900 000-00-00, но по нему уже есть открытый заказ", "yellow", "check-double"),
    ("notify", "Точка «Альфа» не открыла оповещение за 30 минут: отправлено в Telegram.", "red", "call-point"),
    ("notify", "Клиенту не сообщили, что шины на точке: нет чата. Позвоните.", "yellow", "tell-arrived"),
    ("rule", "Задача не подготовлена: Клиенту: шины приехали", "red", "rule-failed"),
    ("refused", "Перевод не выполнен: нет позиций", "red", "refused"),
    ("chat", "Позиция не добавлена: объявление не найдено", "red", "position"),
    ("chat", "Фото клиенту не отправлено: чат закрыт", "red", "photo"),
    ("chat", "Сообщение клиенту «Шины на точке» не отправлено: чат закрыт", "red", "message"),
    ("chat", "Сообщение клиенту не отправлено («Шины на точке»): чат закрыт", "red", "message"),
    ("chat", "Сообщение точке «Заказ» не отправлено: нет ВК", "red", "message-point"),
    ("field", "Шины с ОТХ взяты не полностью (ошибка): проверьте заказ, не оформляйте его в WebMIM.", "red", "oth-partial"),
    ("field", "Задача возврата закрыта «не возвращаем», но заказ остался на «На возврат»: шины не в продаже", "yellow", "oth-back"),
    ("webmim", "Номер перемещения в заказе «1», а WebMIM даёт счёт 2 (заказ WebMIM 3): сверьте, панель ничего не меняла.", "yellow",
     "webmim-check"),
]
# alerts that set no task: information, or the same meaning covered by a task of the system
NOT_CONVERTED = [
    ("reserve", "Оповещение о конце резерва: в колокольчике (owner) [резерв:due:2026-10-20]", "yellow"),
    ("reserve", "Нужно согласовать на возврат: заказ на ОТХ с 12.10", "yellow"),
    ("point", "Отказ клиента на точке «Альфа»: дорого. Заказ переведён на «На ОТХ», шины остаются на точке нашим товаром.", "red"),
    ("point", "Точка ответила после конца рабочего дня: заказ ещё на точке", "yellow"),
    ("point", "Точка «Альфа» отменила отметку «выдал» по заказу №5 (x): заказ снова на этапе «На точке».", "yellow"),
    ("point", "Заказ передан курьеру ТК: трек-номер не внесён — внесите его в заказ", "yellow"),
    ("handoff", "Точка «Альфа» отменила передачу клиента (x): заказ №5 переведён в «Отмена», брать в работу не нужно.", "yellow"),
    ("notify", "Оповещение не отправлено: у точки нет ВК", "red"),
    ("rule", "Просьба об отзыве из очереди не отправлена: нет чата", "yellow"),
    ("sale", "Продажа не записана автоматически: нет закупки", "yellow"),
    ("sale", "Продажа сторнирована: 2 поз.", "yellow"),
    ("autosend", "Автосообщение клиенту не отправлено («Напоминание» на 21.10 10:00): чат закрыт", "red"),
    ("chat", "Клиент написал после закрытия заказа (2026-10-23 10:00)", "yellow"),
    ("field", "Конфликт: «Выполнено» без позиций не поставлено. Комментарий: нет", "red"),
    ("field", "Вернули поставщику без согласования (исключение офиса). Причина: брак", "yellow"),
    ("field", "Создавший user удален, назначен другой: ответственный прошлого заказа «x» удалён", "yellow"),
    ("field", "Возврат поставщику отменён (был ошибкой): запись хранения снова на «На ОТХ», шины в остатке", "yellow"),
    ("field", "Заказ удалён после приезда шин на точку: начисление точке остаётся «К начислению»", "red"),
    ("sheet", "Нужно действие: заказ не записан в Google-таблицу 55 мин (попыток: 6). Ошибка: 403.", "red"),
    ("reserve", "Позвонить клиенту: резерв истекает", "grey"),                       # grey: no alert
]


@pytest.fixture
def conn(tmp_path):
    c = store.connect(tmp_path / "t.db")
    orders.ensure_pipeline(c, "2026-10-01T10:00:00")
    users.add_user(c, "maria", "пароль-для-теста-1", NOW, role="chats", display_name="Мария")
    c.commit()
    return c


def card(conn, responsible="", phone="+79001112233"):
    card_id = orders.create_card(conn, {"client_name": "Иван", "client_phone": phone}, NOW, "owner")
    if responsible:
        conn.execute("UPDATE order_card SET responsible = ? WHERE id = ?", (responsible, card_id))
    conn.commit()
    return card_id


def open_tasks(conn, card_id):
    return [dict(zip(("id", "title", "assignee", "kind", "created_by", "note", "due_at"), r)) for r in conn.execute(
        "SELECT id, title, assignee, kind, created_by, note, due_at FROM callback_task WHERE order_id = ? AND done_at IS NULL AND cancelled_at IS NULL",
        (card_id,))]


def last_event(conn, card_id) -> int:
    return conn.execute("SELECT MAX(id) FROM order_event WHERE order_id = ? AND kind != 'task'", (card_id,)).fetchone()[0]


@pytest.mark.parametrize("kind,text,level,group", CONVERTED)
def test_a_converted_alert_sets_one_task_to_the_responsible(conn, kind, text, level, group):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", kind, text, level=level)
    orders.add_event(conn, mine, LATER, "система", kind, text, level=level)         # the same alert again: no second task
    conn.commit()
    [task] = open_tasks(conn, mine)
    assert task["assignee"] == "maria" and task["created_by"] == "система"
    assert alert_tasks.task_of(conn, mine, group) == task["id"]
    assert "заказ №%d" % mine in task["title"] and "[резерв:" not in task["note"] and task["due_at"] > NOW[:16]
    assert task["kind"] in tasks.KINDS
    assert order_alerts.open_alerts(conn, "maria", mine)[0]["text"] == text           # the alert stays as it was


@pytest.mark.parametrize("kind,text,level", NOT_CONVERTED)
def test_the_other_alerts_set_no_task(conn, kind, text, level):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", kind, text, level=level)
    conn.commit()
    assert open_tasks(conn, mine) == []


def test_nobody_of_the_office_answers_the_owner_gets_it(conn):
    mine = card(conn)
    conn.execute("UPDATE order_card SET created_by = '' WHERE id = ?", (mine,))
    orders.add_event(conn, mine, NOW, "система", "reserve", "Позвонить клиенту: резерв истекает", level="yellow")
    conn.commit()
    [task] = open_tasks(conn, mine)
    assert task["assignee"] == order_notify.get_owner_login(conn)


def test_one_meaning_one_task(conn):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", "reserve", "Позвонить клиенту: резерв истекает", level="yellow")
    orders.add_event(conn, mine, NOW, "система", "point", "Клиент не пришёл за заказом (точка «Альфа»). Свяжитесь с клиентом", level="red")
    conn.commit()
    assert len(open_tasks(conn, mine)) == 1


def test_a_task_of_the_system_of_the_same_meaning_is_enough(conn):
    mine = card(conn, "maria")
    tasks.add(conn, kind="other", title="Важное · Позвонить, истекает срок резерва", due_at=NOW[:16], note="", now=NOW, author="система",
              assignee="maria", order_id=mine)
    orders.add_event(conn, mine, NOW, "система", "reserve", "Позвонить клиенту: резерв истекает", level="yellow")
    conn.commit()
    assert [t["title"] for t in open_tasks(conn, mine)] == ["Важное · Позвонить, истекает срок резерва"]


def test_a_closed_task_and_the_alert_again_sets_a_new_one(conn):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", "webmim", "Номер перемещения в заказе «1», а WebMIM даёт счёт 2: сверьте", level="yellow")
    conn.commit()
    [first] = open_tasks(conn, mine)
    tasks.close(conn, first["id"], "done", LATER, "maria")
    orders.add_event(conn, mine, LATER, "система", "webmim", "Номер перемещения в заказе «1», а WebMIM даёт счёт 3: сверьте", level="yellow")
    conn.commit()
    [second] = open_tasks(conn, mine)
    assert second["id"] != first["id"]


@pytest.mark.parametrize("kind,text", [
    ("refused", "Перевод не выполнен: нет позиций"),
    ("chat", "Позиция не добавлена: объявление не найдено"),
    ("rule", "Задача не подготовлена: Клиенту: шины приехали"),
    ("chat", "Сообщение клиенту «Шины на точке» не отправлено: чат закрыт"),
])
def test_the_cause_gone_closes_the_task(conn, kind, text):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", kind, text, level="red")
    conn.commit()
    [task] = open_tasks(conn, mine)
    order_alerts.resolve(conn, last_event(conn, mine), LATER, "Мария")
    conn.commit()
    assert open_tasks(conn, mine) == []
    row = conn.execute("SELECT done_at, done_by FROM callback_task WHERE id = ?", (task["id"],)).fetchone()
    assert row == (LATER, "система")
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'callback_done' AND author = 'система'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM order_event WHERE order_id = ? AND kind = 'task'", (mine,)).fetchone()[0] == 0   # no lines


def test_the_task_stays_while_another_red_record_of_its_meaning_is_open(conn):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", "refused", "Перевод не выполнен: нет позиций", level="red")
    first = last_event(conn, mine)
    orders.add_event(conn, mine, NOW, "система", "refused", "Перевод не выполнен: нет клиента", level="red")
    conn.commit()
    order_alerts.resolve(conn, first, LATER, "Мария")
    assert len(open_tasks(conn, mine)) == 1
    order_alerts.resolve(conn, last_event(conn, mine), LATER, "Мария")
    assert open_tasks(conn, mine) == []


def test_one_persons_ack_and_clear_all_leave_the_task(conn):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", "refused", "Перевод не выполнен: нет позиций", level="red")
    conn.commit()
    order_alerts.ack(conn, last_event(conn, mine), "maria", LATER)
    order_alerts.resolve(conn, last_event(conn, mine), LATER, order_alerts.CLEAR_ALL_AUTHOR)
    conn.commit()
    assert len(open_tasks(conn, mine)) == 1


def test_a_refused_move_of_a_person_sets_no_task(conn):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "maria", "refused", "Перевод не выполнен: нет позиций", level="red")
    conn.commit()
    assert open_tasks(conn, mine) == []


@pytest.mark.parametrize("closing", [
    "Клиент взят в работу: открыл заказ (maria).",
    "Точка «Альфа» отменила передачу клиента (x): заказ №5 переведён в «Отмена», брать в работу не нужно.",
])
def test_the_handed_over_client_taken_or_cancelled_closes_the_task(conn, closing):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "менеджер Альфа", "handoff", "Клиент хочет заказать шины, нужно проверить и предложить.", level="yellow")
    conn.commit()
    assert len(open_tasks(conn, mine)) == 1
    orders.add_event(conn, mine, LATER, "maria", "handoff", closing, level="grey" if "взят" in closing else "yellow")
    conn.commit()
    assert open_tasks(conn, mine) == []


def test_an_order_of_a_points_own_account_sets_no_task(conn, monkeypatch):
    from tires_sync import order_points
    mine = card(conn, "maria")
    monkeypatch.setattr(order_points, "of_account", lambda c, o: {"id": 1})
    orders.add_event(conn, mine, NOW, "система", "reserve", "Позвонить клиенту: резерв истекает", level="yellow")
    conn.commit()
    assert open_tasks(conn, mine) == []


def test_a_failure_of_the_task_never_stops_the_record(conn, monkeypatch):
    mine = card(conn, "maria")

    def boom(*a, **k):
        conn.execute("INSERT INTO callback_task (due_at, created_at, created_by) VALUES ('x', 'x', 'half')")
        raise sqlite3.OperationalError("boom")
    monkeypatch.setattr(tasks, "add", boom)
    orders.add_event(conn, mine, NOW, "система", "reserve", "Позвонить клиенту: резерв истекает", level="yellow")
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM order_event WHERE order_id = ? AND text LIKE 'Позвонить%'", (mine,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM callback_task WHERE created_by = 'half'").fetchone()[0] == 0     # rolled back to the savepoint


def test_a_move_of_the_stage_takes_the_handed_over_client(conn):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "менеджер Альфа", "handoff", "Клиент хочет заказать шины, нужно проверить и предложить.", level="yellow")
    conn.commit()
    orders.add_event(conn, mine, LATER, "maria", "stage", "Этап: «Передано с точки» → «В работе»")
    conn.commit()
    assert open_tasks(conn, mine) == []


def test_a_webmim_failure_of_a_persons_press_sets_no_task(conn):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "maria", "webmim", "WebMIM: заказ не создан: нет позиций", level="red")
    conn.commit()
    assert open_tasks(conn, mine) == []


def test_a_point_that_opens_no_alert_gets_one_task(conn):
    point = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    first, second = card(conn, "maria"), card(conn, "maria", "+79001112244")
    conn.execute("UPDATE order_card SET point_id = ? WHERE id IN (?, ?)", (point, first, second))
    for mine in (first, second):
        orders.add_event(conn, mine, NOW, "система", "notify", "Точка «Альфа» не открыла оповещение за 30 минут: отправлено в Telegram.", level="red")
    conn.commit()
    assert len(open_tasks(conn, first)) + len(open_tasks(conn, second)) == 1


@pytest.mark.parametrize("level,made", [("red", True), ("yellow", False)])
def test_an_unclear_answer_asks_to_write_to_the_client(conn, level, made):
    mine = card(conn, "maria")
    orders.add_event(conn, mine, NOW, "система", "reserve", "Клиент Иван ответил на напоминание о сроке резерва неясно: «а?». Сообщение клиенту "
                     "«Уточните»: 402 [резерв:уточнить:x]", level=level)
    conn.commit()
    found = open_tasks(conn, mine)
    assert bool(found) is made
    if made:
        assert found[0]["title"].startswith("Сообщение клиенту не отправлено") and found[0]["note"].startswith("Напишите клиенту вручную.")


def test_a_task_moved_by_a_merge_is_no_more_the_old_orders(conn):
    old, new = card(conn, "maria"), card(conn, "maria", "+79001112244")
    orders.add_event(conn, old, NOW, "система", "reserve", "Позвонить клиенту: резерв истекает", level="yellow")
    conn.commit()
    conn.execute("UPDATE callback_task SET order_id = ? WHERE order_id = ?", (new, old))          # order_merge moves the tasks
    assert alert_tasks.task_of(conn, old, "call-client") is None
    assert alert_tasks.close_group(conn, old, "call-client", LATER, "x") is False
