"""The contacts of the bot «as in other bots» and «на шаг впереди» (the owner 2026-12-25: bot_contacts.py, bot_setup «contacts» / «ahead», both
off by default): the name of the profile, Telegram's request_contact (own / another's), the consent kept with its version, a known buyer, the
link button «Маршрут», the advice after the issue once. Synthetic data only; nothing leaves the test (fake transports)."""
from __future__ import annotations

from test_bot import NOW, add_points, load_of, ok_of, say, stage_of, world
from test_bot_scenario import datas, switch, texts
from tires_sync import bot, bot_max, bot_notify, bot_setup, bot_telegram


def to_phone(w, point, name="Иван Тестов", chat="555"):
    say(w, {"data": "buy:100", "name": name}, chat)
    _d, outs = say(w, {"data": "q:4", "name": name}, chat)
    _d, outs = say(w, {"data": "p:%d" % point, "name": name}, chat)
    return outs


# ---- off: as before ------------------------------------------------------------------------------------------------------------------

def test_off_the_name_is_asked_and_no_consent_is_kept(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    outs = to_phone(w, point)
    assert "Как к вам обращаться" in outs[0]["text"] and not any(o.get("consent") for o in outs)
    assert [o for o in outs if "Маршрут" in [b[0] for r in o.get("buttons") or [] for b in r]] == []
    _d, outs = say(w, {"data": "buy:100"})
    assert datas(outs)[:2] == ["q:2", "q:4"]


# ---- the contacts --------------------------------------------------------------------------------------------------------------------

def test_the_name_of_the_profile_the_own_contact_and_the_consent_kept_with_its_version(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    switch(w, contacts=True)
    outs = to_phone(w, point)
    assert outs[0]["text"] == bot_setup.DEFAULTS["contact_ask"] and outs[0]["ask_phone"] and outs[0]["consent"]
    keyboard = bot_telegram.markup(outs[0])["keyboard"]
    assert keyboard[0][0]["request_contact"] and keyboard[1][0]["text"] == "📄 Текст согласия"
    _d, shown = say(w, {"text": "📄 Текст согласия"})
    assert "Согласие на обработку персональных данных" in shown[0]["text"] and shown[0]["ask_phone"]
    _d, outs = say(w, {"phone": "+79000000001", "contact_own": True})
    assert "Проверьте заказ" in outs[0]["text"] and "Имя: Иван Тестов" in outs[0]["text"] and outs[0]["remove_kb"]
    assert "nm:edit" in datas(outs)
    row = conn.execute("SELECT version, how, phone, at FROM bot_consent").fetchone()
    assert tuple(row) == (1, "contact", "+79000000001", NOW)
    _d, outs = say(w, {"data": "nm:edit"})
    assert outs[0]["text"] == "Как к вам обращаться?"
    _d, outs = say(w, {"text": "Анна"})
    assert "Имя: Анна" in outs[0]["text"]
    _d, outs = say(w, {"data": ok_of(outs)})
    assert conn.execute("SELECT client_name FROM order_card").fetchone()[0] == "Анна"
    form = {"on_contacts": "1", "t_consent": "Новый текст согласия."}
    form.update({"zone_name_%d" % i: n for i, (n, _p) in enumerate(bot_setup.zones(conn))})
    form.update({"zone_price_%d" % i: str(p) for i, (_n, p) in enumerate(bot_setup.zones(conn))})
    bot_setup.save(conn, form, NOW, "owner")
    assert bot_setup.consent_version(conn) == 2


def test_no_name_in_the_profile_is_asked_and_a_typed_number_is_taken(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    switch(w, contacts=True)
    outs = to_phone(w, point, name="🚗🚗")
    assert outs[-1]["text"] == "Как к вам обращаться?"
    _d, outs = say(w, {"text": "Пётр", "name": "🚗🚗"})
    assert outs[0]["ask_phone"]
    _d, outs = say(w, {"text": "+7 900 000-00-02", "name": "🚗🚗"})
    assert "Имя: Пётр" in outs[0]["text"]
    assert conn.execute("SELECT how FROM bot_consent").fetchone()[0] == "typed"


def test_a_contact_of_another_person_is_asked_again(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    switch(w, contacts=True)
    to_phone(w, point)
    _d, outs = say(w, {"phone": "+79000000009", "contact_own": False})
    assert "номер другого человека" in outs[0]["text"] and datas(outs) == ["pc:y", "pc:n", "co:x"]
    assert not conn.execute("SELECT COUNT(*) FROM bot_consent").fetchone()[0]
    _d, outs = say(w, {"data": "pc:n"})
    assert outs[0]["ask_phone"]
    _d, outs = say(w, {"phone": "+79000000009", "contact_own": False})
    _d, outs = say(w, {"data": "pc:y"})
    assert "Проверьте заказ" in outs[0]["text"] and "+7 900 000-00-09" in outs[0]["text"]
    assert conn.execute("SELECT how FROM bot_consent").fetchone()[0] == "contact_other"


def test_the_telegram_contact_is_own_only_when_its_user_is_the_sender():
    def upd(user_id):
        contact = {"phone_number": "+79000000001"}
        if user_id is not None:
            contact["user_id"] = user_id
        return {"update_id": 1, "message": {"chat": {"id": 5, "type": "private"}, "from": {"id": 42, "first_name": "Иван"}, "contact": contact}}
    assert bot_telegram.event_of(upd(42))[1]["contact_own"] is True
    assert bot_telegram.event_of(upd(43))[1]["contact_own"] is False
    assert bot_telegram.event_of(upd(None))[1]["contact_own"] is False


def test_a_known_buyer_is_asked_only_to_confirm(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    switch(w, contacts=True)
    to_phone(w, point)
    _d, outs = say(w, {"phone": "+79000004567", "contact_own": True})
    say(w, {"data": ok_of(outs)})
    outs = to_phone(w, point)
    assert outs[-1]["text"] == "Имя: Иван Тестов, телефон …45-67. Всё верно?" and datas(outs)[-3:] == ["kc:y", "kc:n", "co:x"]
    _d, outs = say(w, {"data": "kc:y"})
    assert "Проверьте заказ" in outs[0]["text"]
    say(w, {"data": "co:x"})
    to_phone(w, point)
    _d, outs = say(w, {"data": "kc:n"})
    assert outs[0]["ask_phone"]


def test_delete_my_data_makes_a_task_and_answers_neutrally(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    switch(w, contacts=True)
    _d, outs = say(w, {"text": "Удалите мои данные, пожалуйста"})
    assert outs[0]["text"] == bot_setup.DEFAULTS["forget_done"]
    assert conn.execute("SELECT COUNT(*) FROM callback_task WHERE title LIKE '%удалить его данные%'").fetchone()[0] >= 1
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'bot_forget'").fetchone()[0] == 1


def test_max_keeps_the_way_of_before(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    switch(w, contacts=True)
    bot.handle(conn, "max", "77", {"data": "buy:100", "name": "Иван"}, NOW, load_of(conn))
    bot.handle(conn, "max", "77", {"data": "q:4", "name": "Иван"}, NOW, load_of(conn))
    _d, outs = bot.handle(conn, "max", "77", {"data": "p:%d" % point, "name": "Иван"}, NOW, load_of(conn))
    assert "Как к вам обращаться" in outs[0]["text"]


# ---- «на шаг впереди» ---------------------------------------------------------------------------------------------------------------

def test_ahead_the_set_the_mounting_four_first_and_the_route(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    switch(w, ahead=True)
    _d, outs = say(w, {"text": "205/55 R16 зима шипы"})
    assert "комплект 4 шт" in texts(outs) and "с монтажом" not in texts(outs)
    form = {"on_ahead": "1", "mount_16": "3600"}
    form.update({"zone_name_%d" % i: n for i, (n, _p) in enumerate(bot_setup.zones(conn))})
    form.update({"zone_price_%d" % i: str(p) for i, (_n, p) in enumerate(bot_setup.zones(conn))})
    bot_setup.save(conn, form, NOW, "owner")
    _d, outs = say(w, {"text": "205/55 R16 зима шипы"})
    assert "с монтажом" in texts(outs)
    _d, outs = say(w, {"data": "buy:100"})
    assert datas(outs)[:2] == ["q:4", "q:2"]
    outs = to_phone(w, point)
    route = [b for r in outs[0]["buttons"] for b in r if b[0] == "Маршрут"][0]
    assert route[1].startswith("https://yandex.ru/maps/?text=") and "9:00 до 20:00" in outs[0]["text"]
    assert bot_telegram.markup(outs[0])["inline_keyboard"][0][0] == {"text": "Маршрут", "url": route[1]}
    assert bot_max.attachments(outs[0])[0]["payload"]["buttons"][0][0]["type"] == "link"
    _d, outs = say(w, {"data": "nosize"})
    assert "на боковине" in outs[0]["text"]
    _d, outs = say(w, {"text": "не знаю размер"})
    assert "на боковине" in outs[0]["text"]


def test_ahead_after_confirm_ready_with_the_route_and_the_advice_once(tmp_path):
    w = world(tmp_path)
    conn = w["conn"]
    point, _o = add_points(conn)
    switch(w, ahead=True)
    outs = to_phone(w, point)
    _d, outs = say(w, {"text": "Иван"})
    _d, outs = say(w, {"phone": "+79000000001"})
    _d, outs = say(w, {"data": ok_of(outs)})
    assert bot_setup.DEFAULTS["accepted_tail"] in outs[0]["text"]
    got = []
    moments = iter(range(1, 60))
    at = lambda: "2026-10-23T12:%02d:00" % next(moments)                    # noqa: E731
    pick = lambda transport: (lambda chat, out: got.append(out))             # noqa: E731
    for order_id in [outs[0]["order_id"]]:
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "at_point"), order_id))
        conn.commit()
        bot_notify.tick(conn, at(), pick)
        assert "Монтаж сразу" in got[-1]["text"] and got[-1]["buttons"][0][0][0] == "Маршрут"
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "done"), order_id))
        conn.commit()
        bot_notify.tick(conn, at(), pick)
        assert "затяжку болтов" in got[-1]["text"]
    # a second order of the same dialog: no advice again
    say(w, {"data": "buy:100"})
    say(w, {"data": "q:4"})
    say(w, {"data": "p:%d" % point})
    _d, outs = say(w, {"data": "nm:keep"})
    _d, outs = say(w, {"data": ok_of(outs)})
    second = outs[0]["order_id"]
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage_of(conn, "done"), second))
    conn.commit()
    bot_notify.tick(conn, at(), pick)
    assert "затяжку болтов" not in got[-1]["text"] and "выдан" in got[-1]["text"]
    assert conn.execute("SELECT COUNT(*) FROM bot_tip").fetchone()[0] == 1
