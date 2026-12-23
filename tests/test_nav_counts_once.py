"""The counters of the menu, of the phone's bar and of «Главная → Что сделать» are counted once per request (common.once, 2026-12-23):
the same numbers as before, each counting function called at most once on a page, and afresh on the next request (never kept between)."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, make_app
from test_km_section import TODAY, card_at, db, done, split
from tires_sync import b2b_clients, b2b_orders, chat_handover, delivery, km_queue, messenger, tasks, team_chat, users
from tires_sync.panel import routes_alerts

OTH_SPLIT = True                         # split() of «На ОТХ» (conftest), as test_km_section


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def spy(monkeypatch, module, name, value):
    """Replace module.name by a function giving `value`; the list of its calls."""
    calls = []

    def fake(*a, **k):
        calls.append(a)
        return value
    monkeypatch.setattr(module, name, fake)
    return calls


def test_each_counter_once_per_request_the_same_number_everywhere_and_fresh_next_time(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    c = app.test_client()
    login(c)
    from tires_sync import panel
    calls = {
        "chat_wait": spy(monkeypatch, panel, "_chat_wait_count", 3),
        "handovers": spy(monkeypatch, chat_handover, "counts", {"new": 2}),
        "b2b_new": spy(monkeypatch, b2b_orders, "fresh", [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}, {"id": 5}]),
        "b2b_requests": spy(monkeypatch, b2b_clients, "pending_count", 6),
        "tasks": spy(monkeypatch, tasks, "counter", {"count": 7, "late": 1}),
        "msgr": spy(monkeypatch, messenger, "office_counts", {"all": 8}),
        "team": spy(monkeypatch, team_chat, "unread_total", 9),
        "alerts": spy(monkeypatch, routes_alerts, "grouped", [{"level": "red"}, {"level": "yellow"}]),
        "delivery": spy(monkeypatch, delivery, "alerts", []),
    }
    html = c.get("/").get_data(as_text=True)
    cards = dict(re.findall(r'data-todo="(\w+)"><span class="todo-n">(\d+)</span>', html))
    assert cards["chats"] == "3" and cards["handovers"] == "2" and cards["b2b_new"] == "5" and cards["b2b_requests"] == "6"
    assert cards["tasks"] == "7" and cards["alerts"] == "1"                     # the menu's numbers and the cards: the same counting
    assert 'title="Новые B2B-заказы: ещё не обработаны">B2B 5</span>' in html and ">8</span>" in html
    assert {k: len(v) for k, v in calls.items()} == {k: 1 for k in calls}       # each once, for the menu, the bar and «Главная» together
    c.get("/")
    assert {k: len(v) for k, v in calls.items()} == {k: 2 for k in calls}       # the next request counts afresh: nothing kept between


def test_the_counter_of_km_is_the_length_of_the_queue(tmp_path):
    conn = db(tmp_path)
    one, shipped, no_number, blank = done(conn), done(conn, "shipped"), done(conn), done(conn)
    conn.execute("UPDATE order_card SET webmim_number = '' WHERE id = ?", (no_number,))
    conn.execute("UPDATE order_card SET webmim_number = '  ' WHERE id = ?", (blank,))
    marked = done(conn)
    conn.execute("UPDATE order_card SET codes_written_off_at = '2026-10-20' WHERE id = ?", (marked,))
    conn.commit()
    split(conn)                                                               # a record of «На ОТХ»: never in the queue
    card_at(conn, "placed", "2026-11-05T12:00:00")
    km_queue.skip(conn, [shipped], "шины свои", "2026-11-05T12:00:00", "owner")
    assert km_queue.count(conn) == len(km_queue.queue(conn, TODAY)) == 1
    km_queue.unskip(conn, shipped, "2026-11-05T12:00:00", "owner")
    assert km_queue.count(conn) == len(km_queue.queue(conn, TODAY)) == 2 and one
