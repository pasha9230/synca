"""The bot's messages are not lost on a restart (bot_inbox.py, 2026-12-26): the webhook keeps the update before «200», the thread answers
it and marks it done only after; a thread that never ran (a restart right after «200»), died in the middle or failed — the panel's timer
(routes_bot.redeliver) answers once; a repeat of the messenger is never answered twice; older than REDELIVER_MINUTES — skipped, in the
journal and the bell. Max the same. Synthetic data only; nothing leaves the test (the transports are fakes)."""
from __future__ import annotations

import json
from datetime import datetime

from test_bot import setup, turn_on, update, world  # noqa: F401 — the fixture of the bot's tests
from test_bot import hook as tg_hook
from test_bot_max import Fake as MaxFake, message
from test_bot_max import hook as max_hook, turn_on as max_on
from tires_sync import bot_inbox, bot_telegram, critical


def answers(fake):
    return len(fake.named("sendMessage")) + len(fake.named("sendPhoto"))


def at(w, minute, second=0):
    w["app"].config["NOW"] = lambda: datetime(2026, 10, 23, 9, minute, second)      # UTC; the panel's Moscow clock is +3 h


def redeliver(w):
    return w["app"].extensions["bot_redeliver"]()


def state(w, transport, uid):
    return w["conn"].execute("SELECT state, body FROM bot_inbox WHERE transport = ? AND update_id = ?", (transport, uid)).fetchone()


def test_a_restart_right_after_the_ok_the_timer_answers_once(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    w["app"].config["BOT_HOOK_RUN"] = lambda work: None                               # the panel restarted: the thread never ran
    w["fake"].calls.clear()
    assert tg_hook(w, secret, update(10, "зима 205/55 R16")).status_code == 200
    assert answers(w["fake"]) == 0 and state(w, "tg", "10")[0] == "new"
    assert redeliver(w) == 0                                                          # within the grace: still its thread's
    at(w, 1)
    assert redeliver(w) == 1 and answers(w["fake"]) == 1
    assert state(w, "tg", "10") == ("done", "")                                       # the text is not kept once answered
    at(w, 2)
    assert redeliver(w) == 0 and answers(w["fake"]) == 1                              # once
    assert tg_hook(w, secret, update(10, "зима 205/55 R16")).status_code == 200      # Telegram repeats it: nothing
    assert redeliver(w) == 0 and answers(w["fake"]) == 1
    acts = [r[0] for r in w["conn"].execute("SELECT action FROM audit")]
    assert "bot_redelivered" in acts


def test_a_thread_dead_in_the_middle_waits_for_the_stale_time_then_once(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    w["app"].config["BOT_HOOK_RUN"] = lambda work: None
    w["fake"].calls.clear()
    tg_hook(w, secret, update(20, "зима 205/55 R16"))
    assert bot_inbox.claim(w["conn"], "tg", "20", "2026-10-23T12:00:05") is not None   # taken by a thread that then died
    assert bot_inbox.claim(w["conn"], "tg", "20", "2026-10-23T12:00:06") is None        # a second taker gets nothing
    at(w, 1)
    assert redeliver(w) == 0                                                          # «busy» for minutes: maybe still at work
    at(w, 9)
    assert redeliver(w) == 0
    at(w, 11)
    assert redeliver(w) == 1 and answers(w["fake"]) == 1
    at(w, 12)
    assert redeliver(w) == 0 and answers(w["fake"]) == 1


def test_a_failed_answer_is_tried_again_by_the_timer(tmp_path, monkeypatch):
    w = world(tmp_path)
    secret = turn_on(w)
    real = bot_telegram.take
    failing = {"left": 1}

    def take(*args, **kwargs):
        if failing["left"]:
            failing["left"] -= 1
            raise RuntimeError("the database was busy")
        return real(*args, **kwargs)
    monkeypatch.setattr(bot_telegram, "take", take)
    w["fake"].calls.clear()
    assert tg_hook(w, secret, update(30, "зима 205/55 R16")).status_code == 200
    assert answers(w["fake"]) == 0 and state(w, "tg", "30")[0] == "new"
    at(w, 1)
    assert redeliver(w) == 1 and answers(w["fake"]) == 1


class Killed(BaseException):
    """The panel killed (a restart): no «except Exception» sees it."""


def killing(w, name, nth):
    """The Telegram of the test, killed at the nth call of `name` (before Telegram gets it)."""
    real, seen = w["fake"], {"n": 0}

    def call(method, url, headers, body):
        if url.rsplit("/", 1)[1] == name:
            seen["n"] += 1
            if seen["n"] == nth:
                raise Killed()
        return real(method, url, headers, body)
    return call


def run_killed(work):
    try:
        work()
    except Killed:
        pass


def test_a_restart_in_the_middle_of_the_sending_sends_only_the_rest(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    tg_hook(w, secret, update(60, "зима 205/55 R16"))
    w["fake"].calls.clear()
    w["app"].config["BOT_HTTP"] = killing(w, "sendPhoto", 2)                        # killed before the second card
    w["app"].config["BOT_HOOK_RUN"] = run_killed
    tg_hook(w, secret, update(61, data="st:any"))
    assert len(w["fake"].named("sendPhoto")) == 1 and state(w, "tg", "61")[0] == "sending"
    w["app"].config["BOT_HTTP"] = w["fake"]
    at(w, 11)
    assert redeliver(w) == 1
    photos = w["fake"].named("sendPhoto")
    assert len(photos) == 2 and photos[0] != photos[1]                                  # the second card only: none twice
    at(w, 12)
    assert redeliver(w) == 0 and len(w["fake"].named("sendPhoto")) == 2


def test_a_restart_after_the_order_never_makes_a_second_one(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    fake = w["fake"]
    for n, kw in ((10, {"text": "зима 205/55 R16"}), (11, {"data": "st:any"}), (12, {"data": "buy:100"}), (13, {"data": "q:4"}),
                  (14, {"text": "Пётр"}), (15, {"contact": "+79000000003"})):
        tg_hook(w, secret, update(n, **kw))
    ok = [b["callback_data"] for row in fake.named("sendMessage")[-1]["reply_markup"]["inline_keyboard"] for b in row][0]
    fake.calls.clear()
    w["app"].config["BOT_HTTP"] = killing(w, "sendMessage", 1)                      # the order made, killed at its first answer
    w["app"].config["BOT_HOOK_RUN"] = run_killed
    tg_hook(w, secret, update(16, data=ok))
    orders_made = "SELECT COUNT(*) FROM order_card WHERE source = 'bot'"
    assert w["conn"].execute(orders_made).fetchone()[0] == 1 and not fake.named("sendMessage")
    w["app"].config["BOT_HTTP"] = fake
    at(w, 11)
    assert redeliver(w) == 1
    first = list(fake.named("sendMessage"))
    assert first and w["conn"].execute(orders_made).fetchone()[0] == 1               # answered, the order is still one
    at(w, 12)
    assert redeliver(w) == 0 and fake.named("sendMessage") == first                    # never twice
    w["app"].config["BOT_HOOK_RUN"] = lambda work: work()
    tg_hook(w, secret, update(16, data=ok))                                              # Telegram repeats the press
    assert fake.named("sendMessage") == first and w["conn"].execute(orders_made).fetchone()[0] == 1


def test_the_first_start_after_the_deploy_sends_nothing_old(tmp_path):
    """The first start after the deploy: what came before the table (bot_seen, the journal of the dialogs) is never sent; a kept row older
    than the time is only marked."""
    w = world(tmp_path)
    secret = turn_on(w)
    tg_hook(w, secret, update(70, "зима 205/55 R16"))
    conn = w["conn"]
    conn.execute("DELETE FROM bot_inbox")                                                # as before the deploy: only bot_seen and the journal
    conn.execute("INSERT OR IGNORE INTO bot_seen (transport, update_id, at) VALUES ('tg', '69', '2026-10-23T11:50:00')")
    conn.execute("INSERT INTO bot_inbox (transport, update_id, at, body) VALUES ('tg', '68', '2026-10-23T11:00:00', ?)",
                 (json.dumps(update(68, "лето 225/45 R17")),))                            # kept, but an hour old
    conn.commit()
    w["fake"].calls.clear()
    at(w, 1)
    assert redeliver(w) == 0 and answers(w["fake"]) == 0
    assert state(w, "tg", "68") == ("skipped", "")
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'bot_lost'").fetchone()[0] == 1
    at(w, 2)
    assert redeliver(w) == 0 and answers(w["fake"]) == 0


def test_a_repeat_of_the_webhook_gives_one_answer(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    w["fake"].calls.clear()
    tg_hook(w, secret, update(40, "зима 205/55 R16"))
    tg_hook(w, secret, update(40, "зима 205/55 R16"))
    assert answers(w["fake"]) == 1
    w["app"].config["BOT_HOOK_RUN"] = lambda work: None                               # repeats while the first is still unanswered
    tg_hook(w, secret, update(41, "лето 225/45 R17"))
    tg_hook(w, secret, update(41, "лето 225/45 R17"))
    assert w["conn"].execute("SELECT COUNT(*) FROM bot_inbox WHERE update_id = '41'").fetchone()[0] == 1
    at(w, 1)
    assert redeliver(w) == 1 and answers(w["fake"]) == 2


def test_an_old_message_is_skipped_into_the_journal_and_the_bell(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    tg_hook(w, secret, update(50, "зима 205/55 R16"))                                 # the dialog exists
    w["app"].config["BOT_HOOK_RUN"] = lambda work: None
    w["fake"].calls.clear()
    tg_hook(w, secret, update(51, "а есть 195/65 R15?"))
    at(w, 16)
    assert redeliver(w) == 0 and answers(w["fake"]) == 0                              # too late to answer: a person does
    assert state(w, "tg", "51") == ("skipped", "")
    rows = [(r[0], json.loads(r[1])) for r in w["conn"].execute("SELECT action, detail FROM audit WHERE action IN ('bot_lost', ?)",
                                                                  (critical.NOTE,))]
    lost = [d for a, d in rows if a == "bot_lost"]
    assert len(lost) == 1 and lost[0]["count"] == 1 and lost[0]["dialogs"]
    bell = [d for a, d in rows if a == critical.NOTE]
    assert bell and "без ответа" in bell[0]["text"] and "Чаты → Бот" in bell[0]["text"]
    texts = [r[0] for r in w["conn"].execute("SELECT text FROM bot_message WHERE dialog_id = ?", (lost[0]["dialogs"][0],))]
    assert "а есть 195/65 R15?" in texts
    at(w, 17)
    redeliver(w)
    assert w["conn"].execute("SELECT COUNT(*) FROM audit WHERE action = 'bot_lost'").fetchone()[0] == 1   # once


def test_max_is_kept_and_redelivered_the_same(tmp_path):
    w = world(tmp_path)
    fake = MaxFake()
    w["app"].config["BOT_HTTP"] = fake
    w["fake"] = fake
    secret = max_on(w)
    w["app"].config["BOT_HOOK_RUN"] = lambda work: None
    fake.calls.clear()
    assert max_hook(w, secret, message("m1", "зима 205/55 R16")).status_code == 200
    assert max_hook(w, secret, message("m1", "зима 205/55 R16")).status_code == 200    # a repeat
    assert not fake.to("/messages?user_id=42")
    at(w, 1)
    assert redeliver(w) == 1
    sent = len(fake.to("/messages?user_id=42"))
    assert sent >= 1
    at(w, 2)
    assert redeliver(w) == 0 and len(fake.to("/messages?user_id=42")) == sent
    w["app"].config["BOT_HOOK_RUN"] = lambda work: work()
    max_hook(w, secret, message("m2", "лето 225/45 R17"))                              # the normal way still answers at once
    assert len(fake.to("/messages?user_id=42")) > sent


def test_a_slow_sending_is_never_taken_by_another_worker(tmp_path):
    """Telegram slow (up to 30 s a call), several answers: the row is touched before each send, the timer of another worker (no common
    lock between the processes) never takes it as dead — no answer twice."""
    from tires_sync import store
    w = world(tmp_path)
    secret = turn_on(w)
    tg_hook(w, secret, update(80, "зима 205/55 R16"))
    real, clock, other = w["fake"], {"minute": 0}, []

    def slow(method, url, headers, body):
        if url.rsplit("/", 1)[1] == "sendPhoto":
            clock["minute"] += 8                                                         # each card: 8 minutes of a dead slow Telegram
            at(w, clock["minute"])
            c = store.open_db(w["app"].config["DB_PATH"])                                # another worker of the panel
            try:
                other.append(bot_inbox.claim(c, "tg", "81", "2026-10-23T12:%02d:00" % clock["minute"]))
            finally:
                c.close()
        return real(method, url, headers, body)
    w["app"].config["BOT_HTTP"] = slow
    real.calls.clear()
    tg_hook(w, secret, update(81, data="st:any"))
    assert len(real.named("sendPhoto")) == 2 and other == [None, None]
    assert state(w, "tg", "81") == ("done", "")


def test_the_switch_of_versions_an_update_the_old_code_took_is_not_answered_again(tmp_path):
    w = world(tmp_path)
    secret = turn_on(w)
    w["conn"].execute("INSERT INTO bot_seen (transport, update_id, at) VALUES ('tg', '90', '2026-10-23T11:59:00')")   # the old worker took it
    w["conn"].commit()
    w["fake"].calls.clear()
    tg_hook(w, secret, update(90, "зима 205/55 R16"))                                   # Telegram repeats it to the new code
    assert answers(w["fake"]) == 0
    tg_hook(w, secret, update(91, "зима 205/55 R16"))                                   # a new one: answered, marked for the old code too
    assert answers(w["fake"]) == 1
    assert w["conn"].execute("SELECT 1 FROM bot_seen WHERE transport = 'tg' AND update_id = '91'").fetchone()


def test_a_question_answered_again_goes_to_the_manager_once(tmp_path):
    from tires_sync import bot, bot_ask
    w = world(tmp_path)
    conn = w["conn"]
    d = bot.dialog(conn, "tg", "777", "Пётр", "", "2026-10-23T12:00:00")
    first = bot_ask.queue(conn, d, "Есть скидка?", "2026-10-23T12:00:00")
    assert bot_ask.queue(conn, d, "Есть  скидка?", "2026-10-23T12:11:00") == first     # the same message once more (a restart)
    assert conn.execute("SELECT COUNT(*) FROM bot_ask").fetchone()[0] == 1
    assert bot_ask.queue(conn, d, "Есть скидка?", "2026-10-23T12:30:00") != first       # asked again later: a new question
