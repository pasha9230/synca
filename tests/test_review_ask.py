"""«Попросить отзыв» (review_ask; the owner 2026-12-01): an order in «Выполнено» with an Avito chat is asked for a review N hours later, inside
the window, once per chain; only for an account whose «Просить отзыв» is on; by itself only with «Автозапрос отзывов», else a message task
of the manager; never after a review, never over the archive. A fake Avito only."""
from __future__ import annotations

import pytest

from test_avito_reviews import FakeRatings, raw
from test_chats_sync import FakeClient, chat, db, msg
from test_stuck_sending import Sender
from tires_sync import avito_reviews as reviews, chats, message_texts as mt, order_chain, order_engine as engine, orders, review_ask, store

ON = "2026-12-01T08:00:00"                           # «Просить отзыв» of the account turned on
DONE = "2026-12-01T10:00:00"                          # the order entered «Выполнено»
TEXT = "Здравствуйте! Спасибо за покупку (%d). Если всё понравилось, будем благодарны за отзыв на Авито."


@pytest.fixture
def env(tmp_path):
    conn, account = db(tmp_path)
    orders.ensure_pipeline(conn, ON)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", item=111), chat("c2", item=222)]],
                                        {"c1": [msg("m1", "Здравствуйте", read=1)], "c2": [msg("m2", "Добрый день", read=1)]}), account, ON)
    reviews.set_account_flags(conn, account, True, False, True, ON, "owner")
    return conn, account


def done_order(conn, chat_id="c1", entered=DONE):
    card = orders.create_card(conn, {"client_name": "Татьяна"}, entered, "w")
    stage = next(s["id"] for s in orders.list_stages(conn) if s["code"] == "done")
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage, entered, card))
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE chat_id = ?", (card, chat_id))
    conn.commit()
    return card


def run(conn, now, sender=None):
    sender = sender or Sender()
    made = review_ask.tick(conn, now, lambda row, text, token: chats.send_reply(conn, sender, row, text, token, now, "система"))
    return made, sender


def auto(conn):
    store.set_state(conn, review_ask.AUTO_KEY, "1")


def journal(conn, card):
    return [e["text"] for e in orders.list_events(conn, card) if e["author"] == review_ask.AUTHOR]


def ask_tasks(conn, card):
    return [t for t in engine.list_tasks(conn, card) if t["rule_id"] == engine.REVIEW_RULE]


def test_the_default_text_is_neutral_and_in_the_message_templates(env):
    conn, _account = env
    item = mt.entry(mt.REVIEW_ASK)
    assert item["to"] == "client" and "{order_label}" in item["default"] and "order_label" in item["variables"]
    assert mt.body(conn, mt.REVIEW_ASK) == item["default"]


def test_nothing_before_n_hours_then_the_switch_off_gives_the_manager_a_task(env):
    conn, _account = env
    card = done_order(conn)
    made, sender = run(conn, "2026-12-01T11:59:00")
    assert sender.sent == [] and ask_tasks(conn, card) == []
    made, sender = run(conn, "2026-12-01T12:00:00")
    assert made["task"] == 1 and sender.sent == []
    task = ask_tasks(conn, card)[0]
    assert task["kind"] == "message" and task["status"] == "pending" and task["body"] == TEXT % card
    assert engine.audience(conn, task) == "client"
    assert any("Задача создана" in t for t in journal(conn, card))
    run(conn, "2026-12-01T13:00:00")
    assert len(ask_tasks(conn, card)) == 1                             # once


def test_the_switch_on_sends_once_and_the_journal_has_it(env):
    conn, _account = env
    auto(conn)
    card = done_order(conn)
    made, sender = run(conn, "2026-12-01T12:30:00")
    assert made["sent"] == 1 and sender.sent == [TEXT % card] and ask_tasks(conn, card) == []
    assert journal(conn, card) == [review_ask.SENT + TEXT % card]
    _made, again = run(conn, "2026-12-01T14:00:00")
    assert again.sent == []


def test_the_hours_are_a_setting(env):
    conn, _account = env
    auto(conn)
    review_ask.set_settings(conn, 5, 10, 20, ON, "owner")
    done_order(conn)
    assert run(conn, "2026-12-01T14:59:00")[1].sent == []
    assert len(run(conn, "2026-12-01T15:00:00")[1].sent) == 1


def test_outside_the_window_it_waits_for_its_start(env):
    conn, _account = env
    auto(conn)
    card = done_order(conn, entered="2026-12-01T19:00:00")
    assert run(conn, "2026-12-01T21:00:00")[1].sent == [] and journal(conn, card) == []
    assert run(conn, "2026-12-02T09:59:00")[1].sent == []
    assert run(conn, "2026-12-02T10:00:00")[1].sent == [TEXT % card]


def test_an_account_that_does_not_ask_gets_neither_a_message_nor_a_task(env):
    conn, account = env
    reviews.set_account_flags(conn, account, False, False, False, ON, "owner")
    card = done_order(conn)
    made, sender = run(conn, "2026-12-01T13:00:00")
    assert sender.sent == [] and ask_tasks(conn, card) == [] and journal(conn, card) == []
    auto(conn)
    assert run(conn, "2026-12-01T13:00:00")[1].sent == []


def test_an_order_done_before_the_switch_or_long_ago_is_not_asked(env):
    conn, _account = env
    auto(conn)
    early = done_order(conn, entered="2026-12-01T07:00:00")
    assert run(conn, "2026-12-01T12:00:00")[1].sent == [] and journal(conn, early) == []
    reviews.set_account_flags(conn, 1, True, False, False, ON, "owner")
    reviews.set_account_flags(conn, 1, True, False, True, "2026-11-01T00:00:00", "owner")
    old = done_order(conn, "c2", entered="2026-11-20T10:00:00")
    assert run(conn, "2026-12-01T12:00:00")[1].sent == [TEXT % early]      # the switch moved back: the early one is due, the old one not
    assert journal(conn, old) == []


def test_a_review_left_already_is_not_asked_for(env):
    conn, account = env
    auto(conn)
    card = done_order(conn)
    reviews.sync_account(conn, FakeRatings([raw(1, name="Татьяна", item=111)]), account, DONE)
    made, sender = run(conn, "2026-12-01T12:00:00")
    assert sender.sent == [] and made["skipped"] == 1
    assert journal(conn, card) == ["Просьба об отзыве не отправлена: клиент уже оставил отзыв"]


def test_a_review_tied_by_hand_to_the_chain_counts_too(env):
    conn, account = env
    auto(conn)
    first = done_order(conn, "c2")
    reviews.sync_account(conn, FakeRatings([raw(1, name="Другое имя", item=999)]), account, DONE)
    reviews.link(conn, reviews.list_reviews(conn, account)[0]["id"], first, DONE, "owner")
    assert run(conn, "2026-12-01T12:00:00")[1].sent == []
    assert "клиент уже оставил отзыв" in journal(conn, first)[0]


def test_one_request_per_chain(env):
    conn, _account = env
    auto(conn)
    first = done_order(conn, "c1")
    assert len(run(conn, "2026-12-01T12:00:00")[1].sent) == 1
    second = done_order(conn, "c2", entered="2026-12-01T12:00:00")
    order_chain.link(conn, first, second, "2026-12-01T12:00:00", "w")
    made, sender = run(conn, "2026-12-01T15:00:00")
    assert sender.sent == [] and made["skipped"] == 1
    assert "уже просили по заказу №%d" % first in journal(conn, second)[0]


def test_an_order_that_left_done_is_not_asked_and_its_task_is_closed(env):
    conn, _account = env
    card = done_order(conn)
    cancel = next(s["id"] for s in orders.list_stages(conn) if s["code"] == "cancel")
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (cancel, "2026-12-01T11:00:00", card))
    conn.commit()
    assert run(conn, "2026-12-01T13:00:00")[1].sent == [] and ask_tasks(conn, card) == []
    other = done_order(conn, "c2")
    run(conn, "2026-12-01T13:00:00")
    assert ask_tasks(conn, other)[0]["status"] == "pending"
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (cancel, "2026-12-01T14:00:00", other))
    conn.commit()
    made, _sender = run(conn, "2026-12-01T14:01:00")
    assert made["closed"] == 1 and ask_tasks(conn, other)[0]["status"] == "skipped"
    assert "ушёл из «Выполнено»" in journal(conn, other)[0]


def test_a_client_waiting_for_an_answer_is_not_interrupted(env):
    conn, account = env
    auto(conn)
    card = done_order(conn)
    chats.sync_account(conn, FakeClient([[chat("c1", item=111, updated=1796120000, text="А когда?")]],
                                        {"c1": [msg("m3", "А когда?", created=1796120000)]}), account, "2026-12-01T12:00:00")
    assert run(conn, "2026-12-01T12:30:00")[1].sent == [] and journal(conn, card) == []


def test_the_settings_are_checked(env):
    conn, _account = env
    assert review_ask.settings(conn) == {"hours": 2, "start": 10, "end": 20}
    for bad in ((-1, 10, 20), (2, 20, 10), (2, 10, 25), ("x", 10, 20), (2, 6, 20), (2, 10, 23), (2, 0, 24)):
        with pytest.raises(reviews.ReviewError):
            review_ask.set_settings(conn, *bad, ON, "owner")


def test_a_stage_of_the_role_done_of_another_funnel_and_name_counts_as_done(env):
    conn, _account = env
    auto(conn)
    pipeline = orders.create_pipeline(conn, "Опт", ON, names={"done": "Продано"})
    stage = next(s for s in orders.list_stages(conn, pipeline) if s["role"] == "done")
    assert stage["name"] == "Продано"
    card = orders.create_card(conn, {"client_name": "Татьяна"}, DONE, "w")
    conn.execute("UPDATE order_card SET pipeline_id = ?, stage_id = ?, entered_at = ? WHERE id = ?", (pipeline, stage["id"], DONE, card))
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE chat_id = 'c1'", (card,))
    conn.commit()
    assert run(conn, "2026-12-01T12:00:00")[1].sent == [TEXT % card]


def test_asking_without_the_load_of_reviews_asks_nobody(env):
    conn, account = env
    auto(conn)
    reviews.set_account_flags(conn, account, False, False, True, ON, "owner")
    assert reviews.ask_accounts(conn) == {}
    card = done_order(conn)
    made, sender = run(conn, "2026-12-01T13:00:00")
    assert sender.sent == [] and ask_tasks(conn, card) == [] and journal(conn, card) == []


class Refused(Sender):
    def send_message(self, user_id, chat_id, text):
        raise chats.AvitoError(400, None, "bad request")


def test_a_failed_send_becomes_the_managers_task_once(env):
    conn, _account = env
    auto(conn)
    card = done_order(conn)
    made, sender = run(conn, "2026-12-01T12:00:00", Refused())
    assert made["failed"] == 1 and made["sent"] == 0
    task = ask_tasks(conn, card)[0]
    assert task["status"] == "pending" and task["body"] == TEXT % card
    assert conn.execute("SELECT status FROM review_ask WHERE order_id = ?", (card,)).fetchone()[0] == "task"
    assert any("не отправлена" in t for t in journal(conn, card))
    made, again = run(conn, "2026-12-01T13:00:00", Refused())
    assert made["failed"] == 0 and len(ask_tasks(conn, card)) == 1
