"""«Тик-Так» (tiktak.py, the owner 2026-12-08): own automations «Когда → Если → Сделать». A new one is off; only what happens after it is
switched on is acted on; each occasion once; an action that fails never stops the others; limits and a guard against loops; «Проверить на
заказе» writes nothing. A fake Avito only: nothing goes out."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from test_chats_sync import FakeClient, chat, db, msg
from tires_sync import chats, custom_fields, finance, order_autosend, order_templates as tpl, orders, store, tiktak

T0 = "2026-12-08T09:00:00"
ON = "2026-12-08T10:00:00"
LATER = "2026-12-08T10:05:00"


@pytest.fixture
def env(tmp_path):
    conn, account = db(tmp_path)
    orders.ensure_pipeline(conn, T0)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", text="Здравствуйте")]], {"c1": [msg("m1", "Здравствуйте", read=1)]}), account, T0)
    row = chats.list_chats(conn)[0]["id"]
    card = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+79990000001"}, T0, "worker2")
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (card, row))
    conn.commit()
    return conn, row, card


def stage(conn, code):
    return next(s["id"] for s in orders.list_stages(conn) if s["code"] == code)


def make(conn, trigger, actions, conds=None, **kw):
    return tiktak.save(conn, None, name=kw.pop("name", "Тест"), trigger=trigger, conds=conds or {}, actions=actions, now=T0, who="owner", **kw)


def logs(conn):
    return [(r["status"], r["result"]) for r in tiktak.journal(conn)]


def tags(conn, card):
    return orders.get_card(conn, card)["tags"]


def client_wrote(conn, row, when, text="Ещё думаю", direction="in"):
    ts = int(datetime.fromisoformat(when).replace(tzinfo=timezone(timedelta(hours=3))).timestamp())
    conn.execute("INSERT INTO avito_message (chat_row, message_id, at, ts, direction, kind, text) VALUES (?, ?, ?, ?, ?, 'text', ?)",
                 (row, "%s-%d" % (direction, ts), when, ts, direction, text))
    conn.commit()


def test_a_new_automation_is_off_and_does_nothing(env):
    conn, _row, card = env
    aid = make(conn, {"kind": "enter", "stages": [stage(conn, "talk")]}, [{"kind": "tag_add", "tag": "Т"}])
    assert tiktak.get(conn, aid)["enabled"] is False
    orders.move_card(conn, card, stage(conn, "talk"), LATER, "worker2")
    assert tiktak.run(conn, LATER) == {"done": 0, "partial": 0, "error": 0, "skipped": 0}
    assert tags(conn, card) == [] and logs(conn) == []


def test_enter_fires_once_only_for_what_happened_after_it_was_switched_on(env):
    conn, _row, card = env
    talk = stage(conn, "talk")
    orders.move_card(conn, card, talk, T0, "worker2")                    # before it was on: never acted on
    aid = make(conn, {"kind": "enter", "stages": [talk, stage(conn, "wait")]}, [{"kind": "tag_add", "tag": "Звонок"},
                                                                                {"kind": "task", "task_kind": "callback", "title": "Позвонить {client_name}",
                                                                                 "to": "responsible", "hours": 2}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    tiktak.run(conn, LATER)
    assert tags(conn, card) == []
    orders.move_card(conn, card, stage(conn, "new"), "2026-12-08T10:06:00", "worker2")
    orders.move_card(conn, card, talk, "2026-12-08T10:07:00", "worker2")
    assert tiktak.run(conn, "2026-12-08T10:08:00")["done"] == 1
    tiktak.run(conn, "2026-12-08T10:09:00")                               # a second run: still one firing
    assert tags(conn, card) == ["Звонок"]
    task = conn.execute("SELECT kind, title, due_at, assignee FROM callback_task WHERE order_id = ?", (card,)).fetchall()
    assert task == [("callback", "Позвонить Иван", "2026-12-08T12:08", tiktak._owner(conn))]   # worker2 is not of the office
    assert [s for s, _ in logs(conn)] == ["done"]
    assert any("Автодействие «Тест»" in e["text"] and e["kind"] == tiktak.EVENT for e in orders.list_events(conn, card))


def test_a_condition_not_met_is_written_once_as_skipped(env):
    conn, _row, card = env
    aid = make(conn, {"kind": "enter"}, [{"kind": "tag_add", "tag": "А"}], conds={"tag_has": "VIP", "mim": "no"})
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    orders.move_card(conn, card, stage(conn, "talk"), LATER, "worker2")
    tiktak.run(conn, LATER)
    tiktak.run(conn, "2026-12-08T10:06:00")
    assert [s for s, _ in logs(conn)] == ["skipped"] and "тег «VIP» есть" in logs(conn)[0][1]
    assert tags(conn, card) == []


def test_stale_after_n_hours_on_the_stage(env):
    conn, _row, card = env
    talk = stage(conn, "talk")
    aid = make(conn, {"kind": "stale", "stages": [talk], "hours": 3}, [{"kind": "tag_add", "tag": "Завис"}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    orders.move_card(conn, card, talk, "2026-12-08T10:30:00", "worker2")
    tiktak.run(conn, "2026-12-08T13:29:00")
    assert tags(conn, card) == []
    tiktak.run(conn, "2026-12-08T13:31:00")
    assert tags(conn, card) == ["Завис"]


def test_a_message_to_the_client_goes_as_an_auto_message_in_its_hours_and_a_failure_stops_nothing(env):
    conn, row, card = env
    template = tpl.add_template(conn, "Клиенту: спасибо", "client", "Спасибо, {client_name}! Заказ {order_label}.")
    aid = make(conn, {"kind": "enter", "stages": [stage(conn, "talk")]}, [{"kind": "message", "template": template}, {"kind": "tag_add", "tag": "Ок"}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    orders.move_card(conn, card, stage(conn, "talk"), "2026-12-08T21:00:00", "worker2")
    tiktak.run(conn, "2026-12-08T21:01:00")
    sent = conn.execute("SELECT kind, due_at, text, status FROM order_autosend WHERE order_id = ?", (card,)).fetchall()
    assert sent == [("tiktak", "2026-12-09T10:00", "Спасибо, Иван! Заказ %d." % card, "pending")]     # after 20:00: next morning 10:00
    assert tags(conn, card) == ["Ок"]
    # the same with no chat: the message is an error, the tag still goes on
    other = orders.create_card(conn, {"client_name": "Пётр", "client_phone": "+79990000002"}, T0, "worker2")
    orders.move_card(conn, other, stage(conn, "talk"), "2026-12-08T21:02:00", "worker2")
    assert tiktak.run(conn, "2026-12-08T21:03:00")["partial"] == 1
    assert tags(conn, other) == ["Ок"]
    assert "нет чата Авито" in logs(conn)[0][1]


def test_the_message_set_by_tiktak_has_its_kind_name(env):
    conn, _row, card = env
    order_autosend.add_system(conn, card, "2026-12-08T11:00", "Спасибо за покупку", T0, "Тик-Так «X»")
    orders.update_card(conn, card, {"tags": ""}, T0, "x")
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, "cancel"), card))
    conn.commit()
    item = order_autosend.of_order(conn, card)[0]
    assert order_autosend._why_not(conn, item) == "" and item["kind_name"] == order_autosend.SYSTEM_KINDS["tiktak"]


def test_client_wrote_and_no_answer(env):
    conn, row, card = env
    wrote = make(conn, {"kind": "client_msg"}, [{"kind": "tag_add", "tag": "Написал"}], name="Написал")
    silent = make(conn, {"kind": "no_answer", "hours": 72}, [{"kind": "tag_add", "tag": "Молчит"}], name="Молчит")
    tiktak.set_enabled(conn, wrote, True, ON, "owner")
    tiktak.set_enabled(conn, silent, True, ON, "owner")
    client_wrote(conn, row, "2026-12-08T10:10:00")
    client_wrote(conn, row, "2026-12-08T10:11:00", "и ещё")
    tiktak.run(conn, "2026-12-08T10:12:00")
    assert tags(conn, card) == ["Написал"] and len(logs(conn)) == 1          # two messages in one look: one firing
    client_wrote(conn, row, "2026-12-08T10:20:00", "Ждём ответа", direction="out")
    tiktak.run(conn, "2026-12-11T10:19:00")
    assert "Молчит" not in tags(conn, card)
    tiktak.run(conn, "2026-12-11T10:21:00")
    assert "Молчит" in tags(conn, card)


def test_field_change_and_payment(env):
    conn, _row, card = env
    field = custom_fields.save_field(conn, None, entity="order", name="Статус звонка", kind="list", options="Да\nНет", now=T0, author="owner")
    by_field = make(conn, {"kind": "field", "field": "cf:%d" % field, "value": "Да"}, [{"kind": "tag_add", "tag": "Дозвонились"}], name="Поле")
    by_point = make(conn, {"kind": "field", "field": "std:delivery_date"}, [{"kind": "tag_add", "tag": "Дата"}], name="Дата")
    paid = make(conn, {"kind": "payment"}, [{"kind": "tag_add", "tag": "Оплачено"}], name="Оплата")
    for aid in (by_field, by_point, paid):
        tiktak.set_enabled(conn, aid, True, ON, "owner")
    custom_fields.save_values(conn, "order", card, {field: "Нет"}, LATER, "worker2")
    tiktak.run(conn, LATER)
    assert tags(conn, card) == []                                          # not the value it waits for
    custom_fields.save_values(conn, "order", card, {field: "Да"}, "2026-12-08T10:06:00", "worker2")
    orders.update_card(conn, card, {"delivery_date": "2026-12-10"}, "2026-12-08T10:06:00", "worker2")
    orders.update_card(conn, card, {"prepay": 1, "prepay_amount": 1000}, "2026-12-08T10:06:00", "worker2")
    tiktak.run(conn, "2026-12-08T10:07:00")
    assert sorted(tags(conn, card)) == ["Дата", "Дозвонились", "Оплачено"]
    tiktak.run(conn, "2026-12-08T10:08:00")
    assert len([s for s, _ in logs(conn) if s == "done"]) == 3


def test_date_of_a_field_and_every_day(env):
    conn, _row, card = env
    orders.update_card(conn, card, {"reserve_until": "2026-12-10"}, T0, "worker2")
    by_date = make(conn, {"kind": "date", "field": "std:reserve_until", "days": -1, "time": "12:00"}, [{"kind": "tag_add", "tag": "Завтра"}], name="Дата")
    daily = make(conn, {"kind": "daily", "time": "09:30"}, [{"kind": "tag_add", "tag": "Утро"}], name="Утро", conds={"tag_has": "Завтра"})
    tiktak.set_enabled(conn, by_date, True, ON, "owner")
    tiktak.set_enabled(conn, daily, True, ON, "owner")
    tiktak.run(conn, "2026-12-09T11:59:00")
    assert tags(conn, card) == []
    tiktak.run(conn, "2026-12-09T12:00:30")
    assert tags(conn, card) == ["Завтра"]
    tiktak.run(conn, "2026-12-10T09:31:00")
    assert tags(conn, card) == ["Завтра", "Утро"]


def test_two_automations_moving_an_order_back_and_forth_are_stopped(env):
    conn, _row, card = env
    talk, wait = stage(conn, "talk"), stage(conn, "wait")
    a = make(conn, {"kind": "enter", "stages": [talk]}, [{"kind": "move", "stage": wait}], name="A", per_order=0, per_day=5000)
    b = make(conn, {"kind": "enter", "stages": [wait]}, [{"kind": "move", "stage": talk}], name="B", per_order=0, per_day=5000)
    tiktak.set_enabled(conn, a, True, ON, "owner")
    tiktak.set_enabled(conn, b, True, ON, "owner")
    orders.update_card(conn, card, {"wait_wish": "Зимние R16"}, ON, "worker2")
    orders.move_card(conn, card, talk, LATER, "worker2")
    start = datetime.fromisoformat(LATER)
    for minute in range(1, 40):
        tiktak.run(conn, (start + timedelta(minutes=minute, seconds=1)).isoformat(timespec="seconds"))
    fired = [s for s, _ in logs(conn) if s != "skipped"]
    assert len(fired) <= tiktak.LOOP_HOUR
    assert any("защита от петли" in r for _s, r in logs(conn))


def test_the_limit_per_order(env):
    conn, _row, card = env
    talk = stage(conn, "talk")
    aid = make(conn, {"kind": "enter", "stages": [talk]}, [{"kind": "tag_remove", "tag": "Нет"}, {"kind": "tag_add", "tag": "Т"}], per_order=1)
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    for back, enter, look in (("2026-12-08T10:10:00", "2026-12-08T10:10:30", "2026-12-08T10:15:00"),
                              ("2026-12-08T10:20:00", "2026-12-08T10:20:30", "2026-12-08T10:25:00")):
        orders.move_card(conn, card, stage(conn, "new"), back, "w")
        orders.move_card(conn, card, talk, enter, "w")
        tiktak.run(conn, look)
    assert [s for s, _ in logs(conn)] == ["skipped", "done"] and "лимит" in logs(conn)[0][1]


def test_check_on_an_order_writes_nothing(env):
    conn, _row, card = env
    template = tpl.add_template(conn, "Клиенту: проверка", "client", "Заказ {order_label} — {point}")
    aid = make(conn, {"kind": "enter"}, [{"kind": "message", "template": template}, {"kind": "tag_add", "tag": "Т"},
                                         {"kind": "move", "stage": stage(conn, "placed")}], conds={"chat": "yes"})
    before = [conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("order_event", "order_autosend", "tiktak_log", "callback_task")]
    out = tiktak.check_on_order(conn, aid, card, LATER)
    after = [conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("order_event", "order_autosend", "tiktak_log", "callback_task")]
    assert before == after and tags(conn, card) == []
    assert out["fits"] is True
    assert out["actions"][0]["status"] == "error" and "Точка" in out["actions"][0]["text"]      # the point lacks: said, not sent
    assert out["actions"][1] == {"status": "done", "text": "поставить тег «Т»"}
    assert out["actions"][2]["status"] == "error" and "не хватает" in out["actions"][2]["text"]


def test_refused_settings(env):
    conn, _row, _card = env
    with pytest.raises(tiktak.TikTakError):
        make(conn, {"kind": "enter"}, [])
    with pytest.raises(tiktak.TikTakError):
        make(conn, {"kind": "enter"}, [{"kind": "move", "stage": stage(conn, "return_agree")}])
    with pytest.raises(tiktak.TikTakError):
        make(conn, {"kind": "daily", "time": "25:00"}, [{"kind": "tag_add", "tag": "Т"}])
    with pytest.raises(tiktak.TikTakError):
        make(conn, {"kind": "enter"}, [{"kind": "tag_add", "tag": "Т"}] * (tiktak.MAX_ACTIONS + 1))


def test_presets_are_made_once_and_off(env):
    conn, _row, _card = env
    assert tiktak.ensure_presets(conn, T0) == 2
    assert tiktak.ensure_presets(conn, T0) == 0
    items = tiktak.listing(conn)
    assert [i["preset"] for i in items] == ["no_answer", "reserve_tomorrow"] and not any(i["enabled"] for i in items)
    assert any(t["name"] == tiktak.RESERVE_TEMPLATE[0] for t in tpl.list_templates(conn))


def test_nothing_on_switched_on_runs_changes_nothing(env):
    conn, _row, card = env
    orders.move_card(conn, card, stage(conn, "talk"), LATER, "worker2")
    counts = [conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("order_event", "order_task", "order_autosend", "callback_task")]
    assert tiktak.run(conn, LATER) == {"done": 0, "partial": 0, "error": 0, "skipped": 0}
    assert counts == [conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("order_event", "order_task", "order_autosend", "callback_task")]


def test_a_new_order_is_no_change_of_a_field(env):
    conn, _row, _card = env
    aid = make(conn, {"kind": "field", "field": "std:prepay"}, [{"kind": "tag_add", "tag": "Поле"}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    new = orders.create_card(conn, {"client_name": "Пётр", "client_phone": "+79990000003"}, LATER, "worker2")
    tiktak.run(conn, "2026-12-08T10:06:00")
    assert tags(conn, new) == [] and logs(conn) == []
    orders.update_card(conn, new, {"prepay": 1, "prepay_amount": 500}, "2026-12-08T10:07:00", "worker2")
    tiktak.run(conn, "2026-12-08T10:08:00")
    assert tags(conn, new) == ["Поле"]


def test_a_waiting_message_does_not_go_once_the_automation_is_off_or_the_order_closed(env):
    conn, _row, card = env
    template = tpl.add_template(conn, "Клиенту: вечер", "client", "Добрый вечер, {client_name}")
    aid = make(conn, {"kind": "enter", "stages": [stage(conn, "talk")]}, [{"kind": "message", "template": template}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    orders.move_card(conn, card, stage(conn, "talk"), "2026-12-08T21:00:00", "worker2")
    tiktak.run(conn, "2026-12-08T21:01:00")
    item = order_autosend.of_order(conn, card)[0]
    assert item["due_at"] == "2026-12-09T10:00" and order_autosend._why_not(conn, item) == ""
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, "cancel"), card))
    conn.commit()
    assert "закрыт" in order_autosend._why_not(conn, item)
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, "talk"), card))
    conn.commit()
    tiktak.set_enabled(conn, aid, False, "2026-12-08T22:00:00", "owner")
    assert "выключено" in order_autosend._why_not(conn, item)


def test_a_letter_to_the_supplier_goes_by_the_mail_of_the_run_and_its_refusal_stops_nothing(env):
    conn, _row, card = env
    sent = []
    aid = make(conn, {"kind": "enter", "stages": [stage(conn, "talk")]}, [{"kind": "supplier_mail", "mail": "order"}, {"kind": "tag_add", "tag": "Письмо"}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    orders.move_card(conn, card, stage(conn, "talk"), LATER, "worker2")
    tiktak.set_mail_hours(conn, 0, 24, ON, "owner")
    tiktak.run(conn, "2026-12-08T10:06:00", mail=lambda key, c: sent.append((key, c["id"])) or {})
    assert sent == [("order", card)] and tags(conn, card) == ["Письмо"]
    assert tiktak.describe_action(conn, {"kind": "supplier_mail", "mail": "order"}) == "письмо поставщику «Заявка на заказ»"


def test_a_message_to_a_person_of_the_office_goes_to_the_bell_and_telegram(env):
    conn, _row, card = env
    template = tpl.add_template(conn, "Менеджеру: проверить", "manager", "Проверьте заказ {order_label}, клиент {client_name}")
    aid = make(conn, {"kind": "enter", "stages": [stage(conn, "talk")]}, [{"kind": "staff_message", "template": template, "to": "responsible"}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    orders.move_card(conn, card, stage(conn, "talk"), LATER, "worker2")
    told = []
    tiktak.run(conn, "2026-12-08T10:06:00", telegram=lambda logins, text: told.append((logins, text)) or "Telegram: отправлено")
    owner = tiktak._owner(conn)
    assert told == [([owner], "Проверьте заказ %d, клиент Иван\nЗаказ №%d" % (card, card))]
    bell = conn.execute("SELECT detail FROM audit WHERE action = 'staff_note'").fetchall()
    assert len(bell) == 1 and "Проверьте заказ" in bell[0][0]
    assert logs(conn)[0][0] == "done"


def test_a_letter_to_the_supplier_waits_for_its_hours(env):
    conn, _row, card = env
    sent = []
    mail = lambda key, c: sent.append((key, c["id"])) or {}
    aid = make(conn, {"kind": "enter", "stages": [stage(conn, "talk")]}, [{"kind": "supplier_mail", "mail": "order"}, {"kind": "tag_add", "tag": "Т"}])
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    assert tiktak.mail_hours(conn) == (9, 20)
    orders.move_card(conn, card, stage(conn, "talk"), "2026-12-08T21:00:00", "worker2")
    tiktak.run(conn, "2026-12-08T21:01:00", mail=mail)
    assert sent == [] and tags(conn, card) == ["Т"] and "уйдёт 09.12.2026 09:00" in logs(conn)[0][1]
    tiktak.run(conn, "2026-12-09T08:59:00", mail=mail)
    assert sent == []
    tiktak.run(conn, "2026-12-09T09:00:10", mail=mail)
    tiktak.run(conn, "2026-12-09T09:01:10", mail=mail)
    assert sent == [("order", card)] and "отправлено" in logs(conn)[0][1].split("·")[-1]
    tiktak.set_mail_hours(conn, 8, 18, ON, "owner")
    assert tiktak.mail_hours(conn) == (8, 18) and tiktak.mail_due(conn, "2026-12-09T18:30:00") == "2026-12-10T08:00"
    with pytest.raises(tiktak.TikTakError):
        tiktak.set_mail_hours(conn, 20, 9, ON, "owner")


def test_a_waiting_letter_does_not_go_when_the_order_was_cancelled_or_too_late(env):
    conn, _row, card = env
    sent = []
    mail = lambda key, c: sent.append(c["id"]) or {}
    aid = make(conn, {"kind": "enter", "stages": [stage(conn, "talk")]}, [{"kind": "supplier_mail", "mail": "order"}], per_order=0)
    tiktak.set_enabled(conn, aid, True, ON, "owner")
    orders.move_card(conn, card, stage(conn, "talk"), "2026-12-08T21:00:00", "worker2")
    tiktak.run(conn, "2026-12-08T21:01:00", mail=mail)
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, "cancel"), card))
    conn.commit()
    tiktak.run(conn, "2026-12-09T09:00:10", mail=mail)
    assert sent == [] and conn.execute("SELECT status FROM tiktak_mail").fetchone()[0] == "cancelled"
    assert "заказ закрыт" in logs(conn)[0][1]
    # set again, the system did not run for two days: not sent, an error
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, "talk"), card))
    conn.execute("UPDATE tiktak_mail SET status = 'pending', due_at = '2026-12-09T09:00'")
    conn.commit()
    tiktak.run(conn, "2026-12-11T09:30:00", mail=mail)
    assert sent == [] and conn.execute("SELECT status FROM tiktak_mail").fetchone()[0] == "error"
    # one cut off while sending: an error, never sent again
    conn.execute("UPDATE tiktak_mail SET status = 'sending', done_at = '2026-12-11T09:00:00'")
    conn.commit()
    tiktak.run(conn, "2026-12-11T09:40:00", mail=mail)
    assert sent == [] and "прервалась" in conn.execute("SELECT result FROM tiktak_mail").fetchone()[0]
