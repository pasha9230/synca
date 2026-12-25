"""«Отправлять / Выключено» of every text of «Шаблоны сообщений» (ТЗ 108, the owner 2026-12-04): a text switched off goes to nobody — no VK,
no Avito, no responsible, no task with its text — in every place it is sent; switched on (the default) everything is as before. The work of
the order (stages, marks, the point's answers) is not touched. Fakes only: nothing leaves the tests, the data is made up."""
from __future__ import annotations

from datetime import datetime

import pytest

from panel_helpers import login, make_app, post
from tires_sync import message_texts as mt, orders, store, users
from tires_sync.panel import texts

NOW = "2026-10-12T12:00:00"
COVERED = {"placed_client", "placed_manager", "intercity_placed", "intercity_shipped", "arrived", "reserve_client", "autosend_ask",
           "autosend_deal", "oth_point", "oth_ask", mt.WAIT_FOUND, mt.WAIT_ANALOG, mt.RESERVE_CLARIFY, mt.REVIEW_ASK, mt.RESERVE_ASK,
           mt.ASK_NUMBER, mt.MOVED_NOTE, mt.CALL_CLIENT, mt.AGREE_DUE, mt.HANDOVER_REMIND, mt.RETURN_STATUS, mt.RETURN_ASK, mt.RETURN_AGREED,
           mt.UNAGREED, mt.UNTOLD_POINT,
           mt.BOT_ACCEPTED, mt.BOT_PLACED, mt.BOT_ARRIVED, mt.BOT_DONE, mt.BOT_CANCELLED}   # each is switched off by a test below (off() refuses any other);
#                                                    the bot's four: tests/test_bot.py (test_the_bots_texts_switched_off_never_go);
#                                                    «заказ отменён» (off by default): tests/test_bot_scenario.py (test_the_cancel_is_told_once_only_when_switched_on)


def off(conn, *keys):
    for key in keys:
        assert key in COVERED
        assert mt.switch(conn, key, False, "owner", NOW)


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture(autouse=True)
def _vk_question_on(monkeypatch):
    from tires_sync import order_reserve
    monkeypatch.setattr(order_reserve, "VK_ASK_OFF", False)         # the question's own rules tested as when on (test_message_texts.py)


# ---- the switch ------------------------------------------------------------------------------------------------------------------------

def test_every_text_is_on_by_default_and_the_switch_is_kept_and_journaled(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    # every text is on, except the new ones off until switched on (the owner 2026-12-20: «Клиенту в бот: заказ отменён», 2026-12-25)
    assert all(mt.enabled(conn, t["key"]) != (t["key"] in mt.DEFAULT_OFF) for t in mt.TEXTS)
    assert all(t["enabled"] != (t["key"] in mt.DEFAULT_OFF) for t in mt.listing(conn))
    assert mt.switch(conn, mt.RESERVE_ASK, False, "owner", NOW) and not mt.enabled(conn, mt.RESERVE_ASK)
    assert not mt.switch(conn, mt.RESERVE_ASK, False, "owner", NOW)                     # already off: nothing more
    assert not mt.enabled_name(conn, mt.BY_KEY[mt.RESERVE_ASK]["name"]) and mt.enabled_name(conn, "Свой шаблон")
    assert [t["enabled"] for t in mt.listing(conn) if t["key"] == mt.RESERVE_ASK] == [False]
    assert mt.switch(conn, mt.RESERVE_ASK, True, "partner", NOW) and mt.enabled(conn, mt.RESERVE_ASK)
    said = [(e["author"], texts.audit_text(e)) for e in store.list_audit(conn, 10) if e["action"] == mt.SWITCHED]
    name = mt.BY_KEY[mt.RESERVE_ASK]["name"]
    assert said == [("partner", "Сообщение «%s»: отправка включена" % name), ("owner", "Сообщение «%s»: выключено (никому не отправляется)" % name)]
    with pytest.raises(orders.OrderError):
        mt.switch(conn, "nope", False, "owner", NOW)


def _as(app, conn, role):
    users.add_user(conn, role + "1", "длинный-пароль-1", NOW, role=role,
                   point_id=conn.execute("INSERT INTO point (name) VALUES ('Т')").lastrowid if role == "point" else None)
    conn.commit()
    other = app.test_client()
    with other.session_transaction() as session:
        session.update(user=role + "1", epoch=store.get_session_epoch(conn, role + "1"), csrf="tok")
    return other


def test_the_page_switches_by_one_click_and_only_the_owner_and_the_partner_may(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 10, 12, 9, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    page = client.get("/orders/templates").get_data(as_text=True)
    assert "Выключенное сообщение не отправляется никому; остальная работа заказа не меняется." in page
    for t in mt.TEXTS:
        assert 'id="sw-%s"' % t["key"] in page, t["key"]
        assert ('form="sw-%s" checked' % t["key"] in page) != (t["key"] in mt.DEFAULT_OFF), t["key"]
    r = client.post("/orders/templates/text/switch", data={"csrf": tok, "key": mt.RETURN_ASK}, headers={"X-Requested-With": "fetch"})
    assert r.get_json() == {"ok": True, "key": mt.RETURN_ASK, "on": False} and not mt.enabled(conn, mt.RETURN_ASK)
    page = client.get("/orders/templates").get_data(as_text=True)
    block = page[page.index('id="t-%s"' % mt.RETURN_ASK):].split("</form>")[0]
    assert "data-off-badge>Выключено" in block and 'form="sw-%s" checked' % mt.RETURN_ASK not in block
    assert post(client, "/orders/templates/text/switch", tok, key=mt.RETURN_ASK, on="1").status_code == 302     # without the script
    assert mt.enabled(conn, mt.RETURN_ASK)
    r = client.post("/orders/templates/text/switch", data={"csrf": tok, "key": "nope"}, headers={"X-Requested-With": "fetch"})
    assert r.status_code == 400 and r.get_json()["ok"] is False
    for role in ("viewer", "point", "chats"):
        other = _as(app, conn, role)
        assert other.post("/orders/templates/text/switch", data={"csrf": "tok", "key": mt.RETURN_ASK}).status_code in (302, 403), role
        assert mt.enabled(conn, mt.RETURN_ASK), role
    partner = _as(app, conn, "partner")
    assert partner.post("/orders/templates/text/switch", data={"csrf": "tok", "key": mt.RETURN_ASK},
                        headers={"X-Requested-With": "fetch"}).get_json()["ok"]
    assert not mt.enabled(conn, mt.RETURN_ASK)
    said = [(e["author"], texts.audit_text(e)) for e in store.list_audit(conn, 10) if e["action"] == mt.SWITCHED]
    assert [a for a, _t in said] == ["partner1", "owner", "owner"]


# ---- the reservation: the point's question, the WebMIM number, the client's reminder, «Уточните», «Позвонить клиенту» ------------------

def test_the_question_to_the_point_and_the_number_request_go_to_nobody_when_off(tmp_path):
    from test_reserve_ask_point import at
    from test_reserve_no_number import asks, ready
    conn, cid, _chat, deliver, vk, notify = ready(tmp_path)
    off(conn, mt.RESERVE_ASK, mt.ASK_NUMBER)
    from tires_sync import order_reserve as reserve
    reserve.check(conn, at(10), notify, deliver, vk)
    assert vk.sent == [] and asks(notify) == []


def test_the_question_to_the_point_and_the_number_request_go_when_on(tmp_path):
    from test_reserve_ask_point import at
    from test_reserve_no_number import asks, ready
    from tires_sync import order_reserve as reserve
    conn, cid, _chat, deliver, vk, notify = ready(tmp_path)
    reserve.check(conn, at(10), notify, deliver, vk)
    assert len(vk.sent) == 1 and len(asks(notify)) == 1


@pytest.mark.parametrize("on", [True, False])
def test_the_reminder_of_the_reservation(tmp_path, on):
    from test_reserve_noon import DAY, ready, tick
    conn, cid, chat, deliver, vk = ready(tmp_path)
    if not on:
        off(conn, "reserve_client")
    tick(conn, DAY + "T12:30:00", deliver, vk)
    assert len(deliver.sent) == (1 if on else 0)
    if not on:
        assert any(mt.OFF_RESULT in e["text"] for e in orders.list_events(conn, cid))
        assert conn.execute("SELECT COUNT(*) FROM manager_message").fetchone()[0] == 0


@pytest.mark.parametrize("on", [True, False])
def test_the_clarifying_question_and_the_call_after_the_move(tmp_path, on):
    from test_reserve_answers import run
    from test_reserve_date import said, told
    from test_reserve_noon import DAY, NEXT, code
    from tires_sync import order_reserve as reserve
    conn, cid, chat, deliver, notify = told(tmp_path)
    if not on:
        off(conn, mt.RESERVE_CLARIFY, mt.CALL_CLIENT, mt.MOVED_NOTE)
    said(conn, chat, DAY + "T13:00:00", "не забрал")
    run(conn, DAY + "T13:01:00", deliver, notify)
    asked = [t for _c, t, token in deliver.sent if token.startswith("reserve-clarify-")]
    assert len(asked) == (1 if on else 0)
    got = []
    reserve.check(conn, NEXT + "T09:07:00", lambda card, text: (got.append(text), "ok")[1], None, None)
    assert code(conn, cid) == "oth"                                                     # the move to «На ОТХ» is the same either way
    assert any(t.startswith("Позвонить клиенту") for t in got) == on
    assert not any("переведён на «На ОТХ»: клиент не ответил" in t for t in got)         # the note of the move never goes (2026-11-10)


# ---- «Можно забирать» and «клиенту не сообщили» ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("on", [True, False])
def test_arrived_goes_to_nobody_when_off_and_leaves_no_waiting_message(tmp_path, monkeypatch, on):
    from test_arrived_wait import deliver_by, waiting
    from test_stuck_sending import Sender
    from tires_sync import chat_deals, order_manager as mgr
    conn, chat_row, card = _arrived_env(tmp_path, monkeypatch)
    chat_deals.link_chat(conn, chat_row, card, NOW, "owner")
    if not on:
        off(conn, "arrived")
    sender = Sender()
    sent, note = mgr.tell_client_arrived(conn, card, deliver_by(conn, sender), NOW, "точка")
    assert sent == on and len(sender.sent) == (1 if on else 0)
    if not on:
        assert mt.OFF_RESULT in note and waiting(conn, card) == []
        assert conn.execute("SELECT COUNT(*) FROM manager_message").fetchone()[0] == 0


def _arrived_env(tmp_path, monkeypatch):
    from test_arrived_wait import NOW as T
    from test_chats_sync import FakeClient, chat, db, msg
    from tires_sync import chats, order_manager as mgr
    monkeypatch.setattr(mgr.templates, "render", lambda *a: ("Заказ 5000777 приехал, можно забирать", []))
    conn, account = db(tmp_path)
    orders.ensure_pipeline(conn, T)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", text="Здравствуйте")]], {"c1": [msg("m1", "Здравствуйте", read=1)]}), account, T)
    [row] = chats.list_chats(conn)
    card = orders.create_card(conn, dict(client_name="Татьяна", webmim_number="5000777"), T, "o")
    at_point = conn.execute("SELECT id FROM order_stage WHERE code = 'at_point'").fetchone()[0]
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (at_point, T, card))
    conn.commit()
    return conn, row["id"], card


@pytest.mark.parametrize("on", [True, False])
def test_the_untold_arrival_goes_to_the_point_only_when_on(tmp_path, monkeypatch, on):
    from test_arrived_alert import LATE
    from tires_sync import order_arrived, order_points
    conn, _chat_row, card = _arrived_env(tmp_path, monkeypatch)
    conn.execute("UPDATE order_card SET avito_chat = 'https://example.com/chat/1' WHERE id = ?", (card,))
    conn.commit()
    monkeypatch.setattr(order_points, "of_account", lambda c, order_id: {"id": 1})
    if not on:
        off(conn, mt.UNTOLD_POINT)
    point = []
    order_arrived.check(conn, LATE, lambda logins, text: None, lambda c, text: point.append(text))
    assert len(point) == (1 if on else 0)


def test_with_arrived_off_nobody_is_told_it_did_not_go(tmp_path, monkeypatch):
    from test_arrived_alert import LATE
    from tires_sync import order_arrived
    conn, _chat_row, card = _arrived_env(tmp_path, monkeypatch)
    assert order_arrived.untold(conn, LATE)
    off(conn, "arrived")
    assert order_arrived.untold(conn, LATE) == []


# ---- «На ОТХ» and the return -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("on", [True, False])
def test_the_return_alert_of_the_responsible(tmp_path, on):
    from test_oth_seventh_day import office, on_oth
    from test_order_reserve import card_at, db
    from tires_sync import order_oth
    conn = db(tmp_path)
    office(conn)
    cid = card_at(conn, "at_point", "2026-10-15T10:00:00")
    on_oth(conn, cid)
    if not on:
        off(conn, mt.AGREE_DUE)
    told = []
    order_oth.ask_seventh_day(conn, "2026-10-26T12:30:00", lambda card, text: told.append(text) if card["responsible"] else None)
    assert len(told) == (1 if on else 0)
    assert orders.get_card(conn, cid)["stage"]["code"] == orders.RETURN_AGREE           # the move of the seventh day either way


@pytest.mark.parametrize("which", ["on", "status", "ask", "both"])
def test_the_status_and_the_question_to_a_vk_point_each_by_its_switch(tmp_path, which):
    from test_oth_flow2 import _vk_order, calls
    from test_oth_seventh_day import asked_by_hand
    from tires_sync import order_oth
    app, conn, cid = _vk_order(tmp_path)
    keys = {"on": (), "status": (mt.RETURN_STATUS,), "ask": (mt.RETURN_ASK,), "both": (mt.RETURN_STATUS, mt.RETURN_ASK)}[which]
    off(conn, *keys)
    told = []
    asked_by_hand(conn, cid, notify=calls(told))
    sent = [t for who, t in told if who == ""]
    if which == "both":
        assert sent == []
    else:
        [text] = sent
        assert ("Согласование возврата" in text) == (mt.RETURN_STATUS not in keys)
        assert ("Ответьте «выдал" in text) == (mt.RETURN_ASK not in keys)
    assert order_oth.question_open(conn, orders.get_card(conn, cid))                     # the question stands: the answers are read as before


@pytest.mark.parametrize("on", [True, False])
def test_the_agreed_date_and_the_hand_over_reminder_to_the_point(tmp_path, on):
    from test_oth_flow2 import _asked_vk, calls
    from tires_sync import order_oth
    app, conn, cid = _asked_vk(tmp_path)
    if not on:
        off(conn, mt.RETURN_AGREED, mt.HANDOVER_REMIND)
    told = []
    order_oth.tell_agreed(conn, "2026-10-26T14:00:00", calls(told))
    assert len(told) == (1 if on else 0)
    reminded = []
    assert order_oth.remind_handover(conn, "2026-10-28T10:00:00", calls(reminded)) == (1 if on else 0)     # Wednesday, past the date
    assert len(reminded) == (1 if on else 0)


@pytest.mark.parametrize("on", [True, False])
def test_the_cancelled_return_is_told_to_the_point_only_when_on(tmp_path, monkeypatch, on):
    from panel_helpers import agree_return
    from test_oth_fixes import T, _quiet, card_at, panel, stage
    app, owner, tok, conn = panel(tmp_path)
    oth = card_at(conn, "oth", T)
    told = _quiet(monkeypatch)
    if not on:
        off(conn, mt.UNAGREED)
    orders.move_card(conn, oth, stage(conn, orders.RETURN_AGREE), T, "owner")
    agree_return(owner, oth, tok)
    post(owner, "/orders/%d/oth-unagree" % oth, tok)
    assert len(told) == (1 if on else 0)
    assert orders.get_card(conn, oth)["stage"]["code"] == orders.RETURN_AGREE            # the agreement is cancelled either way
    assert not __import__("tires_sync.order_oth", fromlist=["x"]).return_plan(conn, oth)


@pytest.mark.parametrize("on", [True, False])
def test_the_tyres_from_oth_are_told_to_the_point_only_when_on(tmp_path, monkeypatch, on):
    from test_oth_sale import T, card_at, new_order, panel, take
    from tires_sync import order_manager, order_notify
    app, owner, tok, conn = panel(tmp_path)
    card_at(conn, "oth", T)
    cid = new_order(conn, qty=2)
    take(conn, cid)
    if not on:
        off(conn, "oth_point")
    told_point = []
    monkeypatch.setattr(order_manager, "tell_client_arrived", lambda c, card_id, deliver, now, who, body=None: (True, "Клиенту отправлено."))
    monkeypatch.setattr(order_notify, "tell_point", lambda c, box, card, text, now, **kw: (told_point.append(text), "показано точке")[1])
    post(owner, "/orders/%d/oth-at-point" % cid, tok)
    assert len(told_point) == (1 if on else 0)
    assert orders.get_card(conn, cid)["stage"]["code"] == "at_point"


@pytest.mark.parametrize("on", [True, False])
def test_the_seventh_day_question_rings_on_the_workplace_only_when_on(tmp_path, monkeypatch, on):
    from test_oth_seventh_day import asked_on_page
    from tires_sync.panel import routes_mypoint
    monkeypatch.setattr(routes_mypoint, "local_iso", lambda: "2026-10-26T13:00:00")
    app, conn, pid, here, mine = asked_on_page(tmp_path)
    if not on:
        off(conn, "oth_ask")
    keys = [i["key"] for i in mine.get("/my-point/feed").get_json()["items"]]
    assert any(k.startswith("oth-question-%d-" % here) for k in keys) == on
    page = mine.get("/my-point?tab=agree").get_data(as_text=True)
    assert "/my-point/%d/oth_here" % here in page                                        # the point still answers on the page


# ---- the waitlist ----------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("on", [True, False])
def test_the_waitlist_offer_of_the_tyres_themselves(tmp_path, on):
    from test_order_wait_auto import run, tasks, tire, waiting
    from test_stuck_sending import Sender
    from tires_sync import order_wait
    environment = _wait_env(tmp_path)
    conn, _row = environment
    card, sender = waiting(environment), Sender()
    if not on:
        off(conn, mt.WAIT_FOUND)
    run(conn, sender, [tire()])
    run(conn, sender, [tire()])                                                          # the next check: nothing more either way
    assert len(sender.sent) == (1 if on else 0)
    assert tasks(conn, card) == []                                                       # on: it went; off: no task with its text either
    shown = orders.get_card(conn, card)
    assert order_wait.TAG_EXACT in shown["tags"] and shown["stage"]["code"] == "wait"     # the tag «Появилось» and the stage as when on
    assert sum(order_wait.OFF_EXACT in e["text"] for e in orders.list_events(conn, card)) == (0 if on else 1)


@pytest.mark.parametrize("on", [True, False])
def test_the_waitlist_offer_of_an_analog(tmp_path, on):
    from test_order_wait_auto import WANT, run, tasks, tire, waiting
    from test_stuck_sending import Sender
    from tires_sync import order_wait
    environment = _wait_env(tmp_path)
    conn, _row = environment
    card, sender = waiting(environment, dict(WANT, any_brand="1")), Sender()
    if not on:
        off(conn, mt.WAIT_ANALOG)
    run(conn, sender, [tire(brand_key="KUMHO", code="K1")])
    run(conn, sender, [tire(brand_key="KUMHO", code="K1")])
    assert sender.sent == [] and (tasks(conn, card) != []) == on
    assert order_wait.TAG_ANALOG in orders.get_card(conn, card)["tags"]                  # «Есть аналоги» either way


def test_the_waitlist_off_still_holds_the_tyres_for_the_order_that_waits_longest(tmp_path):
    """Stock for one order: the first, found while the text is off, holds the tires — the second is queued behind it as when the first was
    told; switched on again, the first is offered at the next check (the tires were held for it)."""
    from test_order_wait_auto import NOW as T, WANT, run, tasks, tire, waiting
    from test_stuck_sending import Sender
    from tires_sync import order_wait
    environment = _wait_env(tmp_path)
    conn, _row = environment
    first = waiting(environment)
    second = orders.create_card(conn, {"client_name": "Пётр"}, T, "worker2")
    order_wait.add_want(conn, second, WANT, T, "worker2")
    orders.move_card(conn, second, next(x["id"] for x in orders.list_stages(conn) if x["code"] == "wait"), T, "worker2")
    off(conn, mt.WAIT_FOUND)
    sender = Sender()
    run(conn, sender, [tire()])
    run(conn, sender, [tire()])
    assert sender.sent == [] and tasks(conn, first) == [] and tasks(conn, second) == []
    assert order_wait.TAG_EXACT in orders.get_card(conn, first)["tags"]
    assert any(order_wait.QUEUED_OFF % first in e["text"] for e in orders.list_events(conn, second))    # held for the first
    assert mt.switch(conn, mt.WAIT_FOUND, True, "owner", NOW)
    run(conn, sender, [tire()])
    assert len(sender.sent) == 1 and sender.sent[0]                                      # on again: the first is offered, one message


def test_the_waitlist_off_without_a_chat_makes_no_call_task(tmp_path):
    from test_order_wait_auto import run, tasks, tire, waiting
    from test_stuck_sending import Sender
    from tires_sync import order_wait
    environment = _wait_env(tmp_path)
    conn, _row = environment
    card, sender = waiting(environment, with_chat=False), Sender()
    off(conn, mt.WAIT_FOUND)
    run(conn, sender, [tire()])
    assert tasks(conn, card) == [] and sender.sent == []                                 # no «позвоните клиенту»: it is this text's
    assert order_wait.TAG_EXACT in orders.get_card(conn, card)["tags"]


def _wait_env(tmp_path):
    from test_chats_sync import FakeClient, chat, db, msg
    from test_order_wait_auto import NOW as T
    from tires_sync import chats, order_wait
    conn, account = db(tmp_path)
    orders.ensure_pipeline(conn, T)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    store.set_state(conn, order_wait.AUTO_KEY, "1")
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", text="Здравствуйте")]], {"c1": [msg("m1", "Здравствуйте", read=1)]}), account, T)
    return conn, chats.list_chats(conn)[0]["id"]


# ---- the review --------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("auto_on", [True, False])
def test_the_review_request_goes_nowhere_and_makes_no_task_when_off(tmp_path, auto_on):
    from test_review_ask import ask_tasks, done_order, run
    from tires_sync import review_ask
    conn, _account = _review_env(tmp_path)
    if auto_on:
        store.set_state(conn, review_ask.AUTO_KEY, "1")
    card = done_order(conn)
    off(conn, mt.REVIEW_ASK)
    made, sender = run(conn, "2026-12-01T12:30:00")
    assert sender.sent == [] and ask_tasks(conn, card) == [] and made["sent"] == made["task"] == 0
    made = review_ask.ask(conn, [card], lambda *a: None, "2026-12-01T12:30:00", "owner")
    assert made["sent"] == 0 and made["skipped"] == 1
    mt.switch(conn, mt.REVIEW_ASK, True, "owner", NOW)
    made, sender = run(conn, "2026-12-01T12:31:00")
    assert made["sent" if auto_on else "task"] == 1                                      # on again: as before


def _review_env(tmp_path):
    from test_chats_sync import FakeClient, chat, db, msg
    from test_review_ask import ON
    from tires_sync import avito_reviews as reviews, chats
    conn, account = db(tmp_path)
    orders.ensure_pipeline(conn, ON)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", item=111), chat("c2", item=222)]],
                                        {"c1": [msg("m1", "Здравствуйте", read=1)], "c2": [msg("m2", "Добрый день", read=1)]}), account, ON)
    reviews.set_account_flags(conn, account, True, False, True, ON, "owner")
    return conn, account


def test_a_pending_review_task_is_not_sent_by_hand_when_off(tmp_path):
    from test_review_ask import ask_tasks, done_order, run
    from tires_sync import order_engine as engine
    conn, _account = _review_env(tmp_path)
    card = done_order(conn)
    run(conn, "2026-12-01T12:30:00")
    [task] = ask_tasks(conn, card)
    off(conn, mt.REVIEW_ASK)
    with pytest.raises(orders.OrderError, match="выключено"):
        engine.send_task(conn, task["id"], task["body"], lambda *a: None, "2026-12-01T12:40:00", "owner")


# ---- «Оформить в WebMIM», another city ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("on", [True, False])
def test_placed_to_the_client_and_the_point(tmp_path, on):
    from test_order_messages import FakeVk, with_vk
    from test_order_placed import Deliver, ready
    from test_webmim_create import FakeWebmim, db, place
    from tires_sync import order_placed
    conn = db(tmp_path)
    mine = with_vk(conn, ready(conn))
    place(conn, mine, FakeWebmim())
    if not on:
        off(conn, "placed_client", "placed_manager")
    deliver, vk = Deliver(), FakeVk()
    lines = order_placed.on_placed(conn, mine, "1001", "2026-10-23T12:05:00", "owner", deliver, vk)
    assert (len(deliver.sent), len(vk.sent)) == ((1, 1) if on else (0, 0))
    if not on:
        assert all(mt.OFF_RESULT in line for line in lines)
        assert [t for t in __import__("tires_sync.order_engine", fromlist=["x"]).list_tasks(conn, mine) if t["kind"] == "message"] == []


def test_a_rule_message_of_a_text_switched_off_is_skipped_and_never_sent(tmp_path):
    from test_order_placed import ready, rule_tasks, stage_rule
    from test_webmim_create import db
    from tires_sync import order_engine as engine
    conn = db(tmp_path)
    mine = ready(conn)
    placed_stage = stage_rule(conn)
    orders.update_card(conn, mine, {"webmim_number": "5000300"}, NOW, "owner")
    off(conn, "placed_client")
    orders.move_card(conn, mine, placed_stage, "2026-10-23T12:30:00", "owner")
    [made] = rule_tasks(conn, mine)
    assert made["status"] == "skipped" and made["result"] == mt.OFF_RESULT
    with pytest.raises(orders.OrderError):
        engine.send_task(conn, made["id"], "x", lambda *a: None, "2026-10-23T12:31:00", "owner")


@pytest.mark.parametrize("on", [True, False])
def test_another_city_placed_and_shipped(tmp_path, monkeypatch, on):
    from test_intercity import city
    from test_order_placed import Deliver, ready
    from test_vk_commands import SENT, hook, ready as vk_ready, to_client
    from test_webmim_create import FakeWebmim, db, place
    from tires_sync import order_notify, order_placed
    conn = db(tmp_path)
    mine = ready(conn)
    city(conn, mine)
    place(conn, mine, FakeWebmim())
    if not on:
        off(conn, "intercity_placed")
    deliver = Deliver()
    order_placed.tell_client(conn, mine, "1001", NOW, "owner", deliver)
    assert len(deliver.sent) == (1 if on else 0)
    monkeypatch.setattr(order_notify, "tell_people", lambda *a, **k: "ok")
    (tmp_path / "b").mkdir()
    app, _client, _tok, conn2, _pid, card = vk_ready(tmp_path / "b", SENT, SENT)
    if not on:
        off(conn2, "intercity_shipped")
    city(conn2, card)
    hook(app, conn2, "передал курьеру 5000100")
    assert len(to_client(app)) == (1 if on else 0)
    assert orders.get_card(conn2, card)["stage"]["code"] == "done"                     # the move is the same either way


# ---- the auto messages of the manager ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["ask", "deal"])
@pytest.mark.parametrize("on", [True, False])
def test_an_auto_message_of_a_kind_switched_off_is_cancelled(tmp_path, kind, on):
    from test_order_autosend import AT, DUE, SET, deliver_by, env as _e  # noqa: F401
    from test_stuck_sending import Sender
    from tires_sync import order_autosend as auto
    conn, _row, card = _autosend_env(tmp_path)
    auto.add(conn, card, kind, DUE, "Добрый день, как договаривались", SET, "worker2")
    if not on:
        off(conn, "autosend_" + kind)
    sender = Sender()
    made = auto.run(conn, AT, deliver_by(conn, sender, AT))
    assert sender.sent == (["Добрый день, как договаривались"] if on else [])
    assert made["cancelled"] == (0 if on else 1)


def _autosend_env(tmp_path):
    from test_chats_sync import FakeClient, chat, db, msg
    from test_order_autosend import SET
    from tires_sync import chats
    conn, account = db(tmp_path)
    orders.ensure_pipeline(conn, SET)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", text="Здравствуйте")]], {"c1": [msg("m1", "Здравствуйте", read=1)]}), account, SET)
    row = chats.list_chats(conn)[0]["id"]
    card = orders.create_card(conn, {"client_name": "Иван"}, SET, "worker2")
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (card, row))
    conn.commit()
    return conn, row, card


# ---- every text --------------------------------------------------------------------------------------------------------------------------

def test_every_text_has_its_off_test():
    """A new text of «Шаблоны сообщений» needs its test here: COVERED lists the keys the tests above switch off."""
    assert COVERED == set(mt.BY_KEY)
