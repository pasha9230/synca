"""«Календарь» (due_calendar, routes_calendar; the owner 2026-12-01): every source lands on its day, the rights of the sources hold (a point
its own, no money without the right), the filters narrow, an empty day is said so, and the page only reads."""
from __future__ import annotations

import sqlite3
from datetime import datetime

from panel_helpers import login, make_app, post
from test_mypoint import manager
from tires_sync import connections, due_calendar as cal, orders, store, users

NOW = "2026-12-10T12:00:00"                     # Moscow; the panel clock is UTC (09:00)
PASSWORD = "пароль-для-теста-1"


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 9, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    users.add_user(conn, "zaman", PASSWORD, NOW, role="partner", display_name="Заман")
    users.add_user(conn, "lena", PASSWORD, NOW, role="chats", display_name="Лена")
    alpha = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    beta = conn.execute("INSERT INTO point (name) VALUES ('Бета')").lastrowid
    conn.commit()
    return app, client, tok, conn, alpha, beta


def as_user(app, conn, login_):
    other = app.test_client()
    with other.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = login_, store.get_session_epoch(conn, login_), "tok"
    return other


def card(conn, point_id=None, name="Иван", stage="new", **cols):
    phone = "+7900%07d" % (1000000 + conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0])     # one open order a client
    card_id = orders.create_card(conn, {"client_name": name, "client_phone": phone, "point_id": str(point_id) if point_id else ""},
                                 "2026-12-01T10:00:00", "owner")
    sets = dict(cols, stage_id=conn.execute("SELECT id FROM order_stage WHERE code = ?", (stage,)).fetchone()[0])
    conn.execute("UPDATE order_card SET %s WHERE id = ?" % ", ".join("%s = ?" % k for k in sets), list(sets.values()) + [card_id])
    conn.commit()
    return card_id


def task(conn, due, title, assignee="owner", order_id=None, done=None):
    cur = conn.execute("INSERT INTO callback_task (order_id, due_at, assignee, note, created_at, created_by, done_at, kind, title) "
                       "VALUES (?, ?, ?, '', ?, 'owner', ?, 'other', ?)", (order_id, due, assignee, NOW, done, title))
    conn.commit()
    return cur.lastrowid


def world(conn, alpha, beta):
    ids = {}
    ids["moving"] = card(conn, alpha, "Пётр", "moving", delivery_date="2026-12-12", delivery_time="14:00", responsible="zaman")
    ids["late_moving"] = card(conn, beta, "Ольга", "placed", delivery_date="2026-12-08")
    ids["reserve"] = card(conn, alpha, "Анна", "at_point", reserve_until="2026-12-11")
    conn.execute("INSERT INTO app_state (key, value) VALUES ('oth_ask_since', '2026-12-01T00:00:00')")   # the rule of the 7th day ticks
    ids["oth"] = card(conn, beta, "Борис", "oth", entered_at="2026-12-05T10:00:00")             # the 7th day: 11.12
    ids["return"] = card(conn, alpha, "Вера", "return_given")
    conn.execute("INSERT INTO oth_return_plan (order_id, agreed_at, agreed_by, return_date) VALUES (?, ?, 'owner', '2026-12-14')",
                 (ids["return"], NOW))
    ids["won"] = card(conn, alpha, "Гена", "done", entered_at="2026-12-09T16:20:00")
    ids["autosend"] = card(conn, beta, "Дина", "talk")
    conn.execute("INSERT INTO order_autosend (order_id, kind, due_at, text, status, created_at, created_by, updated_at) "
                 "VALUES (?, 'ask', '2026-12-15T11:00', 'Здравствуйте', 'pending', ?, 'owner', ?)", (ids["autosend"], NOW, NOW))
    conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?, 'order:1', 300, '2026-12-03', "
                 "'2026-12-03T18:00:00', 'owner')", (alpha,))
    conn.execute("INSERT INTO point_adjust (point_id, day, amount, reason, at, author) VALUES (?, '2026-12-04', -150, 'Недостача', ?, 'owner')",
                 (beta, NOW))
    ids["task"] = task(conn, "2026-12-16T10:30", "Позвонить поставщику", "zaman")
    ids["late_task"] = task(conn, "2026-12-02T09:00", "Сверить остатки", "owner")
    conn.commit()
    return ids


def office(**kw):
    return cal.Scope(login="owner", office=True, money=True, finance=True, **kw)


def on(found, kind):
    return [(e["day"], e["title"]) for e in found if e["type"] == kind]


def test_every_source_lands_on_its_day(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    ids = world(conn, alpha, beta)
    found = cal.events(conn, "2026-11-30", "2026-12-31", NOW, office())
    days = {e["type"]: set() for e in found}
    for e in found:
        days[e["type"]].add(e["day"])
    assert days["delivery"] == {"2026-12-12", "2026-12-08"}
    assert days["reserve"] == {"2026-12-11"} and days["oth"] == {"2026-12-11"} and days["return"] == {"2026-12-14"}
    assert days["won"] == {"2026-12-09"} and days["autosend"] == {"2026-12-15"}
    assert days["payout"] == {"2026-12-03"} and days["adjust"] == {"2026-12-04"}
    assert days["task"] == {"2026-12-16", "2026-12-02"}
    assert "2026-12-06" in days["report"] and "2026-12-31" in days["report"]           # the Sundays and the end of the month
    late = {(e["type"], e["order_id"] or e.get("task_id")) for e in found if e["late"]}
    assert ("delivery", ids["late_moving"]) in late and ("task", ids["late_task"]) in late
    assert ("delivery", ids["moving"]) not in late
    moving = next(e for e in found if e["order_id"] == ids["moving"])
    assert moving["time"] == "14:00" and moving["href"] == "/orders/%d" % ids["moving"]
    assert [e["task_id"] for e in cal.overdue(conn, NOW, office()) if e["type"] == "task"] == [ids["late_task"]]


def test_a_done_task_is_grey_a_cancelled_one_is_gone_and_an_arrived_delivery_is_done(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    task(conn, "2026-12-03T10:00", "Сделано", done="2026-12-03T11:00:00")
    gone = task(conn, "2026-12-03T12:00", "Отменено")
    conn.execute("UPDATE callback_task SET cancelled_at = ? WHERE id = ?", (NOW, gone))
    arrived = card(conn, alpha, "Пётр", "at_point", delivery_date="2026-12-04")
    conn.execute("INSERT INTO order_arrival (order_id, arrived_at, author, point_id, pieces) VALUES (?, '2026-12-04T15:00:00', 'gamma', ?, 4)",
                 (arrived, alpha))
    conn.commit()
    found = cal.events(conn, "2026-12-01", "2026-12-07", NOW, office())
    assert [(e["title"], e["done"], e["late"]) for e in found if e["type"] == "task"] == [("Другое: Сделано", True, False)]
    delivery = [e for e in found if e["type"] == "delivery"]
    assert len(delivery) == 1 and delivery[0]["done"] and "Приехал 04.12" in delivery[0]["note"]


def test_a_point_sees_its_own_orders_and_tasks_only_and_never_money(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    ids = world(conn, alpha, beta)
    gamma = manager(app, conn, alpha)
    task(conn, "2026-12-12T10:00", "Задача точки", "gamma", ids["moving"])
    page = gamma.get("/calendar?view=month&day=2026-12-10")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Пётр" in html and "Анна" in html and "Задача точки" in html
    for hidden in ("Ольга", "Борис", "Дина", "Позвонить поставщику", "Сверить остатки", "Рассчитан", "Корректировка", "Отчёт за", "Автосообщение",
                   "Аккаунт Авито", "Бета"):
        assert hidden not in html, hidden
    sc = cal.Scope(login="gamma", point=alpha)
    assert set(sc.types()) == {"task", "delivery", "reserve", "oth", "return", "won", "wait"}
    assert {e["point_id"] for e in cal.events(conn, "2026-11-30", "2026-12-31", NOW, sc) if e["type"] != "task"} == {alpha}
    assert gamma.get("/calendar?point=%d&t=payout" % beta).status_code == 200               # a filter of another point says nothing
    assert "Ольга" not in gamma.get("/calendar?point=%d&day=2026-12-08&view=day" % beta).get_data(as_text=True)


def test_no_money_without_the_right_and_the_reports_only_for_the_owner_and_the_partner(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    world(conn, alpha, beta)
    lena = as_user(app, conn, "lena")
    html = lena.get("/calendar?day=2026-12-10").get_data(as_text=True)
    assert "Пётр" in html and "Рассчитан" not in html and "Корректировка:" not in html and "Отчёт за" not in html
    assert "Позвонить поставщику" in html                                                   # the office sees the tasks as «Все»
    html = as_user(app, conn, "zaman").get("/calendar?day=2026-12-10").get_data(as_text=True)
    assert "Рассчитан: точка «Альфа»" in html and "Корректировка: точка «Бета»" in html and "Отчёт за неделю" in html
    users.add_user(conn, "watcher", PASSWORD, NOW, role="viewer")
    html = as_user(app, conn, "watcher").get("/calendar?day=2026-12-10").get_data(as_text=True)
    assert "Пётр" in html and "Позвонить поставщику" not in html and "<h2>Новая задача" not in html  # only the own tasks, no form
    users.add_user(conn, "buyer", PASSWORD, NOW, role="client")
    assert as_user(app, conn, "buyer").get("/calendar").status_code == 403


def test_the_filters_narrow(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    ids = world(conn, alpha, beta)
    account = connections.create_account(conn, "Тестовый", NOW, "owner")
    conn.execute("INSERT INTO avito_chat (account_id, chat_id, order_id) VALUES (?, 'c1', ?)", (account, ids["reserve"]))
    conn.commit()
    span = ("2026-11-30", "2026-12-31")
    only = cal.events(conn, *span, NOW, office(), cal.Filters(types=["reserve", "task"]))
    assert {e["type"] for e in only} == {"reserve", "task"}
    by_point = cal.events(conn, *span, NOW, office(), cal.Filters(point=beta))
    assert {e["order_id"] for e in by_point if e["order_id"]} == {ids["late_moving"], ids["oth"], ids["autosend"]}
    assert {e["type"] for e in by_point if not e["order_id"]} == {"adjust"}                  # Бета's; a report, Альфа's payout and the tasks fall out
    by_person = cal.events(conn, *span, NOW, office(), cal.Filters(person="zaman"))
    assert {(e["type"], e["order_id"]) for e in by_person} == {("delivery", ids["moving"]), ("task", None)}
    by_account = cal.events(conn, *span, NOW, office(), cal.Filters(account=account))
    assert [e["order_id"] for e in by_account] == [ids["reserve"]]
    html = client.get("/calendar?day=2026-12-10&t=reserve").get_data(as_text=True)
    assert "Анна" in html and "Пётр" not in html


def test_an_empty_day_the_views_and_the_page_only_reads(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    world(conn, alpha, beta)
    client.get("/tasks")                                # the frame of any page keeps its own marks (app_state): taken before the snapshot
    snapshot = {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("callback_task", "order_card", "order_event", "app_state")}
    html = client.get("/calendar?view=day&day=2026-12-17").get_data(as_text=True)
    assert "На этот день событий нет." in html and 'value="2026-12-17"' in html                # the task form takes the day
    for view in ("month", "week", "day"):
        page = client.get("/calendar?view=%s&day=2026-12-10" % view)
        assert page.status_code == 200, view
    assert client.get("/calendar?view=bad&day=not-a-day").status_code == 200
    week = client.get("/calendar?view=week&day=2026-12-10").get_data(as_text=True)
    assert "Пётр" in week and "Сверить остатки" in week                                    # 12.12 in the week; the late task in «Просрочено»
    conn2 = sqlite3.connect(app.config["DB_PATH"])
    assert {t: conn2.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in snapshot} == snapshot
    assert post(client, "/tasks/new", tok, kind="other", title="Встреча", date="2026-12-17", time="15:00",
                back="/calendar?view=day&day=2026-12-17").headers["Location"].endswith("/calendar?view=day&day=2026-12-17")
    assert "Встреча" in client.get("/calendar?view=day&day=2026-12-17").get_data(as_text=True)


def test_the_menu_has_the_calendar_for_the_office_and_the_point(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    assert 'href="/calendar"' in client.get("/tasks").get_data(as_text=True)
    gamma = manager(app, conn, alpha)
    assert 'href="/calendar"' in gamma.get("/my-point").get_data(as_text=True)


def test_the_seventh_day_of_oth_only_for_what_the_rule_moves(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    old = card(conn, alpha, "Старый", "oth", entered_at="2026-11-20T10:00:00")
    span = ("2026-11-20", "2026-12-31")
    assert on(cal.events(conn, *span, NOW, office()), "oth") == []                           # the rule never ticked: nothing moves
    conn.execute("INSERT INTO app_state (key, value) VALUES ('oth_ask_since', '2026-11-25T00:00:00')")
    fresh = card(conn, alpha, "Новый", "oth", entered_at="2026-12-01T10:00:00")
    kept = card(conn, alpha, "Оставлен", "oth", entered_at="2026-12-02T10:00:00")
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, '1')", ("oth_no_return:%d:20261202100000" % kept,))
    nopoint = card(conn, None, "Без точки", "oth", entered_at="2026-12-02T10:00:00")
    conn.commit()
    found = [(e["order_id"], e["day"], e["late"]) for e in cal.events(conn, *span, NOW, office()) if e["type"] == "oth"]
    assert found == [(fresh, "2026-12-07", True)], (old, kept, nopoint)


def test_a_closing_of_the_payouts_is_shown_once(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    for item in ("order:1", "order:2"):
        conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?, ?, 300, '2026-12-05', "
                     "'2026-12-05T18:00:00', 'owner')", (alpha, item))
    conn.execute("INSERT INTO point_close (upto, point_id, at, author, amount, count, detail) VALUES ('2026-11-30', ?, '2026-12-05T18:00:00', "
                 "'owner', 600, 2, '{\"ids\": [1, 2]}')", (alpha,))
    conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?, 'order:3', 300, '2026-12-05', "
                 "'2026-12-05T19:00:00', 'owner')", (alpha,))
    conn.commit()
    titles = [t for _, t in on(cal.events(conn, "2026-12-01", "2026-12-07", NOW, office()), "payout")]
    assert titles == ["Закрыт расчёт по 30.11: точка «Альфа» — 600 ₽", "Рассчитан: точка «Альфа» — 300 ₽"]


def test_the_owner_working_as_a_point_sees_that_point_only(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    ids = world(conn, alpha, beta)
    manager(app, conn, alpha)
    task(conn, "2026-12-12T10:00", "Задача менеджера точки", "gamma", ids["moving"])
    with client.session_transaction() as session:
        session["as_point"] = alpha
    html = client.get("/calendar?day=2026-12-10").get_data(as_text=True)
    assert "Пётр" in html and "Задача менеджера точки" in html
    for hidden in ("Ольга", "Борис", "Позвонить поставщику", "Сверить остатки", "Рассчитан", "Отчёт за", "Аккаунт Авито"):
        assert hidden not in html, hidden
    html = client.get("/calendar?view=day&day=2026-12-08").get_data(as_text=True)
    assert "Ольга" not in html and "офису — задача" not in html


def waiting(conn, point_id, name, stay):
    return card(conn, point_id, name, "wait", entered_at=stay)


def wait_task(conn, card_id, stay, rule, made, title="Позиция появилась: предложите клиенту", status="pending", result=""):
    cur = conn.execute("INSERT INTO order_task (order_id, rule_id, entered_at, kind, stage_id, status, title, result, created_at) "
                       "VALUES (?, ?, ?, 'remind', 0, ?, ?, ?, ?)", (card_id, rule, stay, status, title, result, made))
    conn.commit()
    return cur.lastrowid


def test_the_waiting_list_lands_on_its_days(tmp_path):
    from tires_sync import order_wait as ow
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    stay = "2026-12-02T10:00:00"
    told = waiting(conn, alpha, "Жанна", stay)                                     # the offer went by itself on 04.12, no answer
    conn.execute("INSERT INTO order_event (order_id, at, author, kind, text) VALUES (?, '2026-12-04T11:30:00', 'лист ожидания', 'chat', ?)",
                 (told, ow.TOLD + "текст"))
    answered = waiting(conn, alpha, "Захар", stay)                                 # a manager sent the form's words on 05.12; the client answered
    by_form = wait_task(conn, answered, stay, ow.TASK_EXACT, "2026-12-03T09:00:00", status="done")
    conn.execute("INSERT INTO chat_send_log (token, chat_row, at, author, status) VALUES (?, 1, '2026-12-05T12:00:00', 'owner', 'sent')",
                 ("o%dt%d" % (answered, by_form),))
    wait_task(conn, answered, stay, ow.TASK_REPLY, "2026-12-06T10:00:00", title=ow.TITLE_YES)
    tasked = waiting(conn, beta, "Ирина", stay)                                    # only the task «Есть аналоги» on 03.12
    wait_task(conn, tasked, stay, ow.TASK_ANALOG, "2026-12-03T09:00:00", title=ow.TITLE_ANALOG)
    plain = waiting(conn, beta, "Кира", "2026-12-01T15:00:00")                     # nothing found yet
    old = waiting(conn, alpha, "Лев", stay)                                        # a task of the former stay is not this one
    wait_task(conn, old, "2026-11-20T10:00:00", ow.TASK_EXACT, "2026-11-21T09:00:00")
    left = card(conn, alpha, "Марк", "placed", entered_at="2026-12-03T10:00:00")  # left the stage: nothing
    conn.execute("INSERT INTO order_event (order_id, at, author, kind, text) VALUES (?, '2026-12-03T09:00:00', 'лист ожидания', 'chat', ?)",
                 (left, ow.TOLD + "текст"))
    conn.commit()
    found = [e for e in cal.events(conn, "2026-11-30", "2026-12-31", NOW, office()) if e["type"] == "wait"]
    got = {(e["order_id"], e["day"], e["title"].split(", заказ")[0].split(": заказ")[0], e["done"]) for e in found}
    assert got == {
        (told, "2026-12-04", "Лист ожидания: предложение отправлено", True),
        (told, "2026-12-04", "Лист ожидания: ждём ответ клиента", False),
        (answered, "2026-12-05", "Лист ожидания: предложение отправлено", True),
        (tasked, "2026-12-03", "Лист ожидания: задача поставлена", False),
        (plain, "2026-12-01", "В листе ожидания с 01.12", False),
        (old, "2026-12-02", "В листе ожидания с 02.12", False),
    }
    wait = next(e for e in found if e["order_id"] == told and not e["done"])
    assert "ждём ответ с 04.12, прошло дней: 6" in wait["note"] and wait["href"] == "/orders/%d" % told and not wait["late"]
    assert not [e for e in cal.overdue(conn, NOW, office()) if e["type"] == "wait"]   # no term: never late
    assert [e for e in cal.events(conn, "2026-12-10", "2026-12-31", NOW, office()) if e["type"] == "wait"] == []
    # the filter of the type, the point's own only
    only = cal.events(conn, "2026-11-30", "2026-12-31", NOW, office(), cal.Filters(types=["wait"]))
    assert {e["type"] for e in only} == {"wait"}
    assert not [e for e in cal.events(conn, "2026-11-30", "2026-12-31", NOW, office(), cal.Filters(types=["task"])) if e["type"] == "wait"]
    mine = cal.events(conn, "2026-11-30", "2026-12-31", NOW, cal.Scope(login="gamma", point=beta))
    assert {e["order_id"] for e in mine if e["type"] == "wait"} == {tasked, plain}
    html = client.get("/calendar?view=month&day=2026-12-04&t=wait").get_data(as_text=True)
    assert "Лист ожидания" in html and "Жанна" in html and "Пётр" not in html
    gamma = manager(app, conn, alpha)
    html = gamma.get("/calendar?view=month&day=2026-12-04").get_data(as_text=True)
    assert "Жанна" in html and "Кира" not in html and "Ирина" not in html
