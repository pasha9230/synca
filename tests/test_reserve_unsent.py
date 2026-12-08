"""The owner 2026-12-08 (a 402, an order stood «На точке» a week): «не отправилось сообщение — ничего
страшного, прописанные автошаги должны работать». A reminder of the end of the reservation that did not go (a 402, no chat, an error, the
template switched off) starts the wait all the same, from 12:30 of the last day; 8 hours later the order goes to «На ОТХ» as after one that
went, with «Позвонить клиенту». The task «напоминание не ушло» stays; the client who wrote lately, «Продлить», a date moved by hand and
NO_ANSWER_MAX stay as they were. `stuck` / orders-reserve-stuck list the orders that stood before (read only)."""
from __future__ import annotations

from test_order_reserve import card_at, chat_of
from test_reserve_noon import DAY, NEXT, Deliver, code, read_chats, ready, tick, told, wrote
from tires_sync import chats, message_texts, order_call, order_reserve as reserve, orders
from tires_sync.cli import main


class Refused402(Deliver):
    """chats.send_reply after Avito's 402: the send mark «retry» (the sync sends it again by itself) and ChatSendRetry."""

    def __call__(self, chat_row, text, token):
        self.conn.execute("INSERT INTO chat_send_log (token, chat_row, at, author, status) VALUES (?, ?, ?, 'система', 'retry')", (token, chat_row, self.at))
        raise chats.ChatSendRetry("Авито отказал (код 402: оплатите доступ к API мессенджера), система повторит сама.")


def events(conn, cid, part):
    return [e for e in orders.list_events(conn, cid) if part in e["text"]]


def told_402(tmp_path):
    conn, cid, chat, _deliver, vk = ready(tmp_path)
    deliver = Refused402(conn)
    tick(conn, DAY + "T12:30:00", deliver, vk)
    read_chats(conn, "2099-01-01T00:00:00")
    return conn, cid, chat, deliver, vk


def test_a_402_waits_from_12_30_and_moves_the_order_at_20_30_with_the_call(tmp_path):
    conn, cid, _chat, deliver, vk = told_402(tmp_path)
    assert events(conn, cid, "402") and events(conn, cid, "не ушло")                      # the responsible's task stays (2026-11-06)
    assert not reserve._no_answer_step(conn, orders.get_card(conn, cid), DAY + "T20:29:59")
    assert reserve._no_answer_step(conn, orders.get_card(conn, cid), DAY + "T20:30:00")
    card = orders.get_card(conn, cid)
    assert card["stage"]["code"] == "oth" and card["cancel_reason"] == reserve.NO_ANSWER_REASON
    [moved] = events(conn, cid, "заказ переведён на «На ОТХ»")
    assert moved["text"].startswith("Резерв закончился, напоминание клиенту не ушло")
    assert events(conn, cid, "Позвонить клиенту: ")
    tick(conn, NEXT + "T10:07:00", deliver, vk)
    assert len(events(conn, cid, "заказ переведён на «На ОТХ»")) == 1


def test_an_error_of_the_send_and_a_switched_off_template_move_it_too(tmp_path):
    conn, cid, _chat, deliver, vk = told(tmp_path, chats.ChatError("У аккаунта не заданы ключи Авито."))
    tick(conn, NEXT + "T09:07:00", deliver, vk)
    assert code(conn, cid) == "oth"
    (tmp_path / "b").mkdir()
    conn, cid, _chat, deliver, vk = ready(tmp_path / "b")
    message_texts.switch(conn, "reserve_client", False, "o", DAY + "T09:00:00")
    tick(conn, DAY + "T12:30:00", deliver, vk)
    read_chats(conn, "2099-01-01T00:00:00")
    assert deliver.sent == []
    tick(conn, NEXT + "T09:07:00", deliver, vk)
    assert code(conn, cid) == "oth"


def test_an_order_without_a_chat_moves_after_its_call_task(tmp_path):
    from test_order_reserve import db
    from test_reserve_noon import PointVk
    conn = db(tmp_path)
    cid = card_at(conn, "at_point", "2026-10-15T10:00:00", avito_chat="")
    deliver, vk = Deliver(conn), PointVk()
    tick(conn, DAY + "T12:30:00", deliver, vk)
    assert not reserve._no_answer_step(conn, orders.get_card(conn, cid), NEXT + "T09:07:00")   # no task «Позвонить, истекает…»: nothing planned
    assert order_call.expiring(conn, orders.get_card(conn, cid), DAY + "T12:30:00") is not None
    tick(conn, DAY + "T20:07:00", deliver, vk)
    assert code(conn, cid) == "at_point"
    tick(conn, DAY + "T20:37:00", deliver, vk)                                          # no chat to read: nothing to wait for but the time
    assert code(conn, cid) == "oth" and deliver.sent == []


def test_a_reminder_that_went_is_as_before(tmp_path):
    conn, cid, _chat, deliver, vk = told(tmp_path)
    assert len(deliver.sent) == 1
    tick(conn, DAY + "T20:07:00", deliver, vk)
    assert code(conn, cid) == "at_point"
    tick(conn, DAY + "T21:07:00", deliver, vk)
    [moved] = events(conn, cid, "заказ переведён на «На ОТХ»")
    assert moved["text"].startswith("За 8 часов после напоминания о сроке резерва клиент не написал")


def test_the_client_who_wrote_lately_is_still_the_responsibles(tmp_path):
    conn, cid, chat, deliver, vk = ready(tmp_path)
    wrote(conn, chat, DAY + "T09:00:00")                                                # in the last 3 days: no reminder, a task
    tick(conn, DAY + "T12:30:00", deliver, vk)
    read_chats(conn, "2099-01-01T00:00:00")
    assert events(conn, cid, "клиент писал в чат за последние 3 дня") and deliver.sent == []
    tick(conn, NEXT + "T09:07:00", deliver, vk)
    assert code(conn, cid) == "at_point"


def test_extend_after_a_402_moves_the_date_and_the_move_waits_for_the_new_last_day(tmp_path):
    conn, cid, chat, deliver, vk = told_402(tmp_path)
    wrote(conn, chat, DAY + "T14:00:00")                                                # «продлите, пожалуйста» within the 8 hours
    tick(conn, DAY + "T14:07:00", deliver, vk)
    assert orders.get_card(conn, cid)["reserve_until"] == "2026-10-20"
    assert not events(conn, cid, "Уточните")                                            # no question about an answer to a reminder that did not go
    tick(conn, NEXT + "T09:07:00", deliver, vk)
    assert code(conn, cid) == "at_point"
    tick(conn, "2026-10-20T20:37:00", deliver, vk)
    assert code(conn, cid) == "oth"


def test_a_date_moved_by_hand_and_an_old_one_move_nothing(tmp_path):
    conn, cid, _chat, deliver, vk = told_402(tmp_path)
    orders.update_card(conn, cid, {"reserve_until": "2026-10-25"}, DAY + "T15:00:00", "o")
    tick(conn, NEXT + "T09:07:00", deliver, vk)
    assert code(conn, cid) == "at_point"
    (tmp_path / "b").mkdir()
    conn, cid, _chat, deliver, vk = told_402(tmp_path / "b")
    tick(conn, "2026-10-21T09:07:00", deliver, vk)                                      # more than 48 hours after 12:30: NO_ANSWER_MAX
    assert code(conn, cid) == "at_point"


def test_stuck_lists_what_stood_and_writes_nothing(tmp_path, capsys):
    conn, cid, _chat, deliver, vk = told_402(tmp_path)
    moved = card_at(conn, "at_point", "2026-10-15T10:00:00")
    chat_of(conn, moved)
    read_chats(conn, "2099-01-01T00:00:00")
    assert reserve.stuck(conn, DAY + "T21:00:00") == []                                 # the reservation ends today: not yet
    before = conn.total_changes
    found = reserve.stuck(conn, "2026-10-21T09:07:00")                                # the 48 hours are over: the tick no longer moves them
    assert [r["id"] for r in found] == [cid, moved] and conn.total_changes == before
    assert "402" in found[0]["why"] and "[резерв:" not in found[0]["why"]
    assert found[1]["why"] == "напоминания клиенту не было" and found[1]["until"] == DAY
    tick(conn, NEXT + "T09:07:00", deliver, vk)                                         # the first one moved in time: no longer listed
    assert code(conn, cid) == "oth" and [r["id"] for r in reserve.stuck(conn, "2026-10-21T09:07:00")] == [moved]
    conn.close()
    assert main(["orders-reserve-stuck", "--db", str(tmp_path / "x.db"), "--now", "2026-10-21T09:07:00"]) == 0
    out = capsys.readouterr().out
    assert "без напоминания клиенту: 1" in out and "(панель №%d)" % moved in out and "резерв до %s" % DAY in out
    assert main(["orders-reserve-stuck", "--db", str(tmp_path / "no.db")]) == 2 and not (tmp_path / "no.db").exists()


# ---- the review of 2026-12-08 -----------------------------------------------------------------------------------------------------

def test_the_day_the_goods_came_starts_no_wait(tmp_path):
    """«Можно забирать» went that very day (the reservation ends the day the goods came): the client was just told to come, no move."""
    from test_order_reserve import _arrived_sent
    conn, cid, _chat, deliver, vk = ready(tmp_path)
    orders.update_card(conn, cid, {"reserve_until": DAY}, DAY + "T09:05:00", "o")
    _arrived_sent(conn, cid, DAY + "T09:01:00")
    tick(conn, DAY + "T12:30:00", deliver, vk)
    read_chats(conn, "2099-01-01T00:00:00")
    assert events(conn, cid, reserve.ARRIVED_TODAY) and deliver.sent == []
    tick(conn, NEXT + "T09:07:00", deliver, vk)
    assert code(conn, cid) == "at_point"


def test_a_switched_off_template_keeps_the_client_who_wrote_lately_with_the_responsible(tmp_path):
    conn, cid, chat, deliver, vk = ready(tmp_path)
    message_texts.switch(conn, "reserve_client", False, "o", DAY + "T09:00:00")
    wrote(conn, chat, DAY + "T09:00:00")
    tick(conn, DAY + "T12:30:00", deliver, vk)
    read_chats(conn, "2099-01-01T00:00:00")
    tick(conn, NEXT + "T09:07:00", deliver, vk)
    assert code(conn, cid) == "at_point"


def test_a_402_sent_again_later_that_day_counts_from_the_moment_it_went(tmp_path):
    conn, cid, chat, deliver, vk = told_402(tmp_path)
    conn.execute("UPDATE chat_send_log SET status = 'sent', at = ? WHERE token LIKE 'reserve-%'", (DAY + "T18:00:00",))   # chats.settle_sends
    conn.commit()
    tick(conn, DAY + "T21:07:00", deliver, vk)                                          # 8 hours after 12:30, not after 18:00
    assert code(conn, cid) == "at_point"
    tick(conn, NEXT + "T02:07:00", deliver, vk)
    assert code(conn, cid) == "oth"
    [moved] = events(conn, cid, "заказ переведён на «На ОТХ»")
    assert moved["text"].startswith("За 8 часов после напоминания")
