"""«Заказы → Списание КМ → Расписание и отправка» (the owner 2026-12-07, stage 3, km_auto): a schedule makes the file of the whole queue once
a slot (an empty queue — none, a schedule off — none), then a task and the Telegram; the reminders (a file not sent, an answer to MIM not
sent, orders waiting long) — a task + the Telegram, one an event, closed by themselves when the cause goes; the fields of the letter kept,
the variables put in, no letter sent; the owner and the partner change, the operator looks, a point and a viewer never."""
from __future__ import annotations

import datetime as dt

from panel_helpers import login, post
from test_km_files import mim, warehouses  # noqa: F401 — the made-up warehouse of the files of MIM
from test_km_section import app_with_orders, done
from test_roles import person
from tires_sync import cli, km_auto, km_files, orders, store
from tires_sync.cli import main

NOW = "2026-11-21T12:00:00"
MON = dt.date(2026, 11, 23)
TODAY_FILE = dt.date(2026, 11, 23)
assert MON.weekday() == 0


def at(day, hh, mm=7):
    return dt.datetime(day.year, day.month, day.day, hh, mm)


class Tell:
    def __init__(self):
        self.sent = []

    def __call__(self, logins, text):
        self.sent.append((tuple(logins), text))
        return "ok"


def open_tasks(conn):
    return conn.execute("SELECT id, title, assignee FROM callback_task WHERE done_at IS NULL AND cancelled_at IS NULL ORDER BY id").fetchall()


def ours(conn):
    return [f for f in km_files.list_files(conn) if f["kind"] == km_files.OURS]


# ---- the schedules ----------------------------------------------------------------------------------------------------------------------

def test_a_slot_makes_the_file_of_the_whole_queue_once_with_a_task_and_the_telegram(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two = done(conn), done(conn, "shipped")
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    tell = Tell()
    assert km_auto.run_schedules(conn, at(MON, 9, 30), tell) == [] and ours(conn) == []          # before its time
    assert km_auto.run_schedules(conn, at(MON - dt.timedelta(days=1), 11), tell) == []           # another day of the week
    made = km_auto.run_schedules(conn, at(MON, 10), tell)
    assert len(made) == 1
    f = km_files.get_file(conn, made[0])
    assert f["created_by"] == "авто" and sorted(o["id"] for o in f["orders"]) == sorted([one, two]) and f["status"] == km_files.NEW
    assert km_auto.run_schedules(conn, at(MON, 11), tell) == [] and km_auto.run_schedules(conn, at(MON, 23, 50), tell) == []   # no double
    assert len(ours(conn)) == 1
    tasks = open_tasks(conn)
    assert len(tasks) == 1 and "отправить файл на списание" in tasks[0][1]
    from tires_sync import order_notify
    assert tasks[0][2] == order_notify.get_owner_login(conn)
    assert len(tell.sent) == 1 and "сформирован файл на списание (2 зак." in tell.sent[0][1]
    assert tell.sent[0][1].endswith("панель → Заказы → Списание КМ")                          # no address of the panel set: the section
    assert km_files.history(conn)[0]["how"] == "авто"
    assert km_auto.run_schedules(conn, at(MON + dt.timedelta(days=7), 10), tell) == []              # its orders wait in the file not sent
    assert km_auto.next_run(conn, at(MON, 11)) == dt.datetime(2026, 11, 30, 10, 0)


def test_an_empty_queue_makes_no_file_and_its_slot_is_spent(tmp_path):
    app, conn = app_with_orders(tmp_path)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    tell = Tell()
    assert km_auto.run_schedules(conn, at(MON, 10), tell) == [] and ours(conn) == [] and tell.sent == [] and open_tasks(conn) == []
    done(conn)
    assert km_auto.run_schedules(conn, at(MON, 11), tell) == [] and ours(conn) == []


def test_a_schedule_switched_off_or_deleted_makes_nothing(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    sid = km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    assert km_auto.toggle_schedule(conn, sid, NOW, "owner") is False
    assert km_auto.run_schedules(conn, at(MON, 10), Tell()) == [] and ours(conn) == []
    assert km_auto.toggle_schedule(conn, sid, NOW, "owner") is True
    km_auto.delete_schedule(conn, sid, NOW, "owner")
    assert km_auto.schedules(conn) == [] and km_auto.run_schedules(conn, at(MON, 10), Tell()) == []


def test_the_switch_of_the_task_and_the_telegram(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    km_auto.save_settings(conn, {"unsent_days": "1", "answer_days": "2", "old_days": "14"}, NOW, "owner")        # every switch off
    tell = Tell()
    assert len(km_auto.run_schedules(conn, at(MON, 10), tell)) == 1 and tell.sent == [] and open_tasks(conn) == []


def test_the_schedules_are_checked(tmp_path):
    app, conn = app_with_orders(tmp_path)
    km_auto.add_schedule(conn, "4", "09:30", NOW, "owner")
    for day, time in (("7", "10:00"), ("x", "10:00"), ("1", "25:00"), ("1", "9:00"), ("4", "09:30")):
        try:
            km_auto.add_schedule(conn, day, time, NOW, "owner")
        except km_auto.AutoError:
            continue
        raise AssertionError((day, time))
    assert [(s["day_name"], s["at"]) for s in km_auto.schedules(conn)] == [("Пт", "09:30")]
    assert km_auto.when_text(km_auto.next_run(conn, at(MON, 10))) == "Пт 27.11, 09:30"


def test_the_tick_of_orders_makes_the_file_once(tmp_path, monkeypatch):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    conn.close()
    monkeypatch.setattr(cli, "moscow_now", lambda: dt.datetime(2026, 11, 23, 10, 7, 0))
    assert main(["orders-tick", "--db", app.config["DB_PATH"]]) == 0
    assert main(["orders-tick", "--db", app.config["DB_PATH"]]) == 0
    conn = store.connect(app.config["DB_PATH"])
    assert len(ours(conn)) == 1


# ---- the reminders ----------------------------------------------------------------------------------------------------------------------

def test_a_file_not_sent_is_reminded_once_by_day_and_closed_when_sent(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    fid = km_files.make_ours(conn, [one], dt.date(2026, 11, 21), "2026-11-21T12:00:00", "owner")
    km_auto.save_settings(conn, {"remind_unsent": "1", "unsent_days": "1", "answer_days": "2", "old_days": "60"}, NOW, "owner")
    tell = Tell()
    assert km_auto.remind(conn, dt.datetime(2026, 11, 22, 11, 0), tell) == []                    # not a day yet
    assert km_auto.remind(conn, dt.datetime(2026, 11, 22, 12, 30), tell) == ["unsent:%d" % fid]
    assert km_auto.remind(conn, dt.datetime(2026, 11, 22, 18, 0), tell) == [] and len(tell.sent) == 1 and len(open_tasks(conn)) == 1
    assert "не отправлен" in tell.sent[0][1]
    km_files.send(conn, fid, "2026-11-22", "2026-11-22T19:00:00", "owner")
    assert km_auto.remind(conn, dt.datetime(2026, 11, 22, 20, 0), tell) == [] and open_tasks(conn) == []
    task = conn.execute("SELECT done_by FROM callback_task").fetchone()
    assert task[0] == "система" and conn.execute("SELECT COUNT(*) FROM km_remind").fetchone()[0] == 0


def test_no_reminder_at_night_and_a_task_closed_by_a_person_comes_again_another_day(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    km_files.make_ours(conn, [one], dt.date(2026, 11, 21), "2026-11-21T12:00:00", "owner")
    km_auto.save_settings(conn, {"remind_unsent": "1", "unsent_days": "1", "answer_days": "2", "old_days": "60"}, NOW, "owner")
    tell = Tell()
    assert km_auto.remind(conn, dt.datetime(2026, 11, 23, 3, 0), tell) == [] and tell.sent == []
    assert len(km_auto.remind(conn, dt.datetime(2026, 11, 23, 9, 0), tell)) == 1
    from tires_sync import tasks
    tasks.close(conn, open_tasks(conn)[0][0], "done", "2026-11-23T09:30:00", "owner")
    assert km_auto.remind(conn, dt.datetime(2026, 11, 23, 15, 0), tell) == []                    # the same day: never twice
    assert len(km_auto.remind(conn, dt.datetime(2026, 11, 24, 10, 0), tell)) == 1 and len(tell.sent) == 2


def test_the_task_of_a_file_of_the_schedule_gives_way_to_its_reminder(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    km_auto.save_settings(conn, {"send_file": "1", "remind_unsent": "1", "unsent_days": "1", "answer_days": "2", "old_days": "60"}, NOW, "owner")
    km_auto.run_schedules(conn, at(MON, 10), Tell())
    assert len(open_tasks(conn)) == 1
    km_auto.remind(conn, at(MON + dt.timedelta(days=1), 11), Tell())
    tasks = open_tasks(conn)
    assert len(tasks) == 1 and "не отправлен" in tasks[0][1]


def test_an_answer_to_mim_not_sent_is_reminded_after_its_days(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    fid = km_files.upload(conn, mim([("Nokian 205/55/16", "Склад Бета", 4)]), "m.xlsx", "2026-11-21", "", dt.date(2026, 11, 21),
                          "2026-11-21T12:00:00", "owner")
    km_auto.save_settings(conn, {"remind_answer": "1", "unsent_days": "1", "answer_days": "2", "old_days": "60"}, NOW, "owner")
    tell = Tell()
    assert km_auto.remind(conn, dt.datetime(2026, 11, 22, 13, 0), tell) == []
    assert km_auto.remind(conn, dt.datetime(2026, 11, 23, 13, 0), tell) == ["answer:%d" % fid] and "ответ не отправлен" in tell.sent[0][1]
    km_files.send(conn, fid, "2026-11-23", "2026-11-23T14:00:00", "owner")
    assert km_auto.remind(conn, dt.datetime(2026, 11, 23, 15, 0), tell) == [] and open_tasks(conn) == []
    assert orders.get_card(conn, one)["codes_written_off_at"] == "2026-11-23"


def test_orders_waiting_long_are_one_summary_closed_when_the_limit_is_not_reached(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn), done(conn)                                              # since 05.11: 16 days on 21.11
    tell = Tell()
    now = dt.datetime(2026, 11, 21, 12, 0)
    assert km_auto.remind(conn, now, tell) == ["old"]
    assert len(open_tasks(conn)) == 1 and "2 заказа ждут списания дольше 14 дней" in tell.sent[0][1]
    assert km_auto.remind(conn, now, tell) == [] and len(tell.sent) == 1
    km_auto.save_settings(conn, {"remind_old": "1", "unsent_days": "1", "answer_days": "2", "old_days": "20"}, NOW, "owner")
    assert km_auto.remind(conn, now, tell) == [] and open_tasks(conn) == []


# ---- the letter -------------------------------------------------------------------------------------------------------------------------

def test_the_fields_of_the_letter_are_kept_the_variables_put_in_and_no_letter_is_sent(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    assert km_auto.preview(conn) is None
    km_files.make_ours(conn, [one], dt.date(2026, 11, 21), "2026-11-21T12:00:00", "owner")
    km_auto.save_mail(conn, {"mail_to": "mim@example.com", "mail_cc": "", "mail_subject": "КМ {дата}",
                             "mail_body": "{вид_файла}: списать {шт_списать}, не списывать {шт_не_списывать}. {комментарий}{нет}"}, NOW, "owner")
    s = km_auto.settings(conn)
    assert s["mail_to"] == "mim@example.com" and s["mail_subject"] == "КМ {дата}"
    got = km_auto.preview(conn)
    assert got["subject"] == "КМ 21.11.2026" and got["body"] == "файл на списание: списать 4, не списывать 0. {нет}"
    for bad in ({"mail_to": "not mail"}, {"mail_to": "a@example.com", "mail_cc": "x@"}):
        try:
            km_auto.save_mail(conn, bad, NOW, "owner")
        except km_auto.AutoError:
            continue
        raise AssertionError(bad)
    assert km_auto.settings(conn)["mail_to"] == "mim@example.com"
    client = app.test_client()
    login(client)
    page = client.get("/orders/km?tab=schedule").get_data(as_text=True)
    assert '<input type="checkbox" disabled data-km-mail-switch>' in page and "«Отправить файл письмом»" in page             # 2026-12-08: by hand from a file (supplier_mail), never by itself
    assert "data-km-mail-preview" in page and "КМ 21.11.2026" in page and 'value="mim@example.com"' in page
    assert not [r for r in app.url_map.iter_rules() if "km" in r.rule and ("send-mail" in r.rule or "letter" in r.rule)]


# ---- the pages and the rights -----------------------------------------------------------------------------------------------------------

def test_the_pages_the_overview_and_the_rights(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    client = app.test_client()
    tok = login(client)
    assert "не настроен" in client.get("/orders/km").get_data(as_text=True)
    assert post(client, "/orders/km/schedule/add", tok, weekday="0", at="10:00").status_code == 302
    sid = km_auto.schedules(conn)[0]["id"]
    page = client.get("/orders/km").get_data(as_text=True)
    assert "Пн 30.11, 10:00" in page and "Последняя отправка" in page                       # the panel's clock: Thursday 26.11, 12:00
    fid = km_files.make_ours(conn, [one], dt.date(2026, 11, 26), "2026-11-26T11:00:00", "авто")
    page = client.get("/orders/km").get_data(as_text=True)
    assert 'data-km-todo-unsent="%d"' % fid in page and "(по расписанию)" in page
    km_files.send(conn, fid, "2026-11-26", "2026-11-26T11:30:00", "owner")
    page = client.get("/orders/km").get_data(as_text=True)
    assert 'data-km-todo-unsent' not in page and "✓ Файл на списание отправлен 26.11" in page
    assert post(client, "/orders/km/settings", tok, send_file="1", unsent_days="3", answer_days="2", old_days="14").status_code == 302
    s = km_auto.settings(conn)
    assert s["send_file"] and not s["remind_unsent"] and s["unsent_days"] == 3
    post(client, "/orders/km/settings", tok, unsent_days="0", answer_days="2", old_days="14")
    assert km_auto.settings(conn)["unsent_days"] == 3                                            # refused: kept as it was
    chats, _ = person(app, "chats")
    page = chats.get("/orders/km?tab=schedule").get_data(as_text=True)
    assert 'data-km-schedule="%d"' % sid in page and 'action="/orders/km/schedule/add"' not in page
    for url in ("/orders/km/schedule/add", "/orders/km/schedule/%d/toggle" % sid, "/orders/km/schedule/%d/delete" % sid, "/orders/km/settings",
                "/orders/km/mail"):
        assert chats.post(url, data={"csrf": "tok", "weekday": "1", "at": "11:00", "mail_to": "x@example.com"}).status_code == 403
    for role in ("viewer", "point"):
        other, _ = person(app, role, point_id=orders.get_card(conn, one)["point_id"] if role == "point" else None)
        assert other.get("/orders/km?tab=schedule").status_code == 403
        assert other.post("/orders/km/schedule/%d/delete" % sid, data={"csrf": "tok"}).status_code == 403
    partner, _ = person(app, "partner")
    assert partner.post("/orders/km/schedule/%d/toggle" % sid, data={"csrf": "tok"}).status_code == 302
    assert km_auto.schedules(conn)[0]["active"] == 0 and len(km_auto.schedules(conn)) == 1


# ---- the review of 2026-12-07 (stage 3) --------------------------------------------------------------------------------------------------

def test_a_run_that_died_after_its_slot_gives_the_slot_back(tmp_path, monkeypatch):
    """The slot and the file are one saving: a process killed between them (the file not made) leaves no slot spent."""
    app, conn = app_with_orders(tmp_path)
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")

    def killed(rows):
        raise SystemExit("killed")
    monkeypatch.setattr(km_files, "ours_book", killed)
    try:
        km_auto.run_schedules(conn, at(MON, 10), Tell())
    except SystemExit:
        pass
    conn.rollback()                                                    # what a dead process leaves: nothing not saved
    monkeypatch.undo()
    assert len(km_auto.run_schedules(conn, at(MON, 11), Tell())) == 1 and len(ours(conn)) == 1


def test_the_time_after_the_last_tick_of_the_day_is_refused(tmp_path):
    app, conn = app_with_orders(tmp_path)
    for late in ("23:08", "23:30", "23:59"):
        try:
            km_auto.add_schedule(conn, "0", late, NOW, "owner")
        except km_auto.AutoError as err:
            assert "раз в час в :07" in str(err) and "до 23:07" in str(err)
            continue
        raise AssertionError(late)
    assert km_auto.add_schedule(conn, "0", "23:07", NOW, "owner")
    client = app.test_client()
    login(client)
    assert "расписание на сегодня с уже прошедшим временем сработает в ближайший час" in client.get("/orders/km?tab=schedule").get_data(as_text=True)


def test_an_order_of_a_file_not_sent_goes_into_no_other_file(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    km_auto.add_schedule(conn, "2", "10:00", NOW, "owner")
    km_auto.save_settings(conn, {"send_file": "1", "unsent_days": "9", "answer_days": "9", "old_days": "60"}, NOW, "owner")
    first = km_auto.run_schedules(conn, at(MON, 10), Tell())
    tell = Tell()
    tasks_before = len(open_tasks(conn))
    assert km_auto.run_schedules(conn, at(MON + dt.timedelta(days=2), 10), tell) == [] and len(ours(conn)) == 1
    assert tell.sent == [] and len(open_tasks(conn)) == tasks_before
    try:
        km_files.make_ours(conn, [one], TODAY_FILE, NOW, "owner")                                  # the button: the same rule
    except km_files.FileError as err:
        assert "не отправлен" in str(err)
    else:
        raise AssertionError("a second file of the same order")
    two = done(conn)
    later = km_auto.run_schedules(conn, at(MON + dt.timedelta(days=7), 10), Tell())
    assert len(later) == 1 and [o["id"] for o in km_files.get_file(conn, later[0])["orders"]] == [two] and first


def test_a_failure_of_the_telegram_stops_nothing_and_a_lasting_failure_is_one_task(tmp_path, monkeypatch):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")

    def broken(logins, text):
        raise RuntimeError("telegram down")
    assert km_auto.tick(conn, at(MON, 10), broken).startswith("Списание КМ: файлов по расписанию 1")
    (tmp_path / "b").mkdir()
    conn2_app, conn2 = app_with_orders(tmp_path / "b")
    done(conn2)
    km_auto.add_schedule(conn2, "0", "10:00", NOW, "owner")

    def failing(rows):
        raise ValueError("bad book")
    monkeypatch.setattr(km_files, "ours_book", failing)
    km_auto.tick(conn2, at(MON, 10), Tell())
    km_auto.tick(conn2, at(MON, 11), Tell())
    fails = [t for t in open_tasks(conn2) if "не смог сформировать" in t[1]]
    assert len(fails) == 1 and ours(conn2) == []
    monkeypatch.undo()
    assert len(km_auto.run_schedules(conn2, at(MON, 12), Tell())) == 1
    assert not [t for t in open_tasks(conn2) if "не смог сформировать" in t[1]]


def test_the_task_given_way_says_so_and_a_double_schedule_is_refused_by_the_base(tmp_path):
    import sqlite3
    app, conn = app_with_orders(tmp_path)
    done(conn)
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    km_auto.save_settings(conn, {"send_file": "1", "remind_unsent": "1", "unsent_days": "1", "answer_days": "2", "old_days": "60"}, NOW, "owner")
    km_auto.run_schedules(conn, at(MON, 10), Tell())
    km_auto.remind(conn, at(MON + dt.timedelta(days=1), 11), Tell())
    closed = conn.execute("SELECT note FROM callback_task WHERE done_at IS NOT NULL").fetchall()
    result = conn.execute("SELECT detail FROM audit WHERE action = 'callback_done'").fetchall()
    assert len(closed) == 1 and "заменено напоминанием" in result[-1][0]
    try:
        conn.execute("INSERT INTO km_schedule (weekday, at, active, created_at, created_by) VALUES (0, '10:00', 1, '', '')")
    except sqlite3.IntegrityError:
        conn.rollback()
    else:
        raise AssertionError("a double schedule in the base")
