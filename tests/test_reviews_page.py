"""«Отзывы» by the mock-up (the owner 2026-12-03): the links «Верно» / «Не тот» one by one and many at once (a rejected order never comes
back as a guess, the order's journal has each change), the reviews of Yandex Maps typed in by a person (add, edit, delete, the mark of our
answer, the guess by the name and the day at the point), the lists «Не оставили» / «Запрошено» and the press «Попросить» (sent at once, or
put off to the window), the tabs, the filters, the pages and the rights. Avito is a fake; the names and numbers are made up."""
from __future__ import annotations

import pytest

from panel_helpers import login
from test_avito_reviews import FakeRatings, as_user, raw, setup
from test_chats_sync import FakeClient, chat, db, msg
from test_review_ask import ON, done_order
from test_stuck_sending import Sender
from tires_sync import avito_reviews as reviews, chats, order_points as points, orders, review_ask, store, yandex_reviews as yandex
from tires_sync.panel import routes_reviews

NOW = "2026-12-01T12:00:00"


def _events(conn, card):
    return [e["text"] for e in orders.list_events(conn, card)]


def _chat_order(conn, account, chat_id="c1", item=111, name="Татьяна"):
    orders.ensure_pipeline(conn, NOW)
    chats.sync_account(conn, FakeClient([[chat(chat_id, item=item)]], {chat_id: [msg("m-" + chat_id, "Здравствуйте", read=1)]}), account, NOW)
    card = orders.create_card(conn, {"client_name": name}, NOW, "w")
    conn.execute("UPDATE avito_chat SET order_id = ?, peer_name = ? WHERE chat_id = ?", (card, name, chat_id))
    conn.commit()
    return card


# ---- the links: «Верно» / «Не тот» ------------------------------------------------------------------------------------------------

def test_confirm_and_reject_many_at_once_and_a_rejected_order_is_never_guessed_again(tmp_path):
    conn, account = db(tmp_path)
    first = _chat_order(conn, account, "c1", 111, "Татьяна")
    second = _chat_order(conn, account, "c2", 222, "Пётр")
    reviews.sync_account(conn, FakeRatings([raw(1, item=111, name="Татьяна"), raw(2, item=222, name="Пётр")]), account, NOW)
    rows = {r["review_id"]: r["id"] for r in reviews.list_reviews(conn, account)}
    assert {reviews.get_review(conn, rows[k])["link_kind"] for k in (1, 2)} == {"possible"}
    assert reviews.set_links(conn, "avito", [rows[1], rows[2]], "confirm", NOW, "owner") == 2
    assert reviews.get_review(conn, rows[1])["link_kind"] == "manual" and reviews.get_review(conn, rows[2])["order_id"] == second
    assert any("подтверждена" in t for t in _events(conn, first))
    assert reviews.set_links(conn, "avito", [rows[1]], "confirm", NOW, "owner") == 0          # confirmed already: nothing to do
    assert reviews.set_links(conn, "avito", [rows[1], rows[2]], "reject", NOW, "owner") == 2
    shown = reviews.get_review(conn, rows[1])
    assert shown["order_id"] is None and shown["link_kind"] == "rejected"
    assert any("снята" in t for t in _events(conn, first)) and any("снята" in t for t in _events(conn, second))
    reviews.sync_account(conn, FakeRatings([raw(1, item=111, name="Татьяна")]), account, "2026-12-01T14:00:00")
    assert reviews.get_review(conn, rows[1])["order_id"] is None                              # «Не тот»: the guess does not come back
    reviews.link(conn, rows[1], first, NOW, "owner")                                          # a person's number wins over the rejection
    assert reviews.get_review(conn, rows[1])["link_kind"] == "manual" and reviews.get_review(conn, rows[1])["order_id"] == first
    with pytest.raises(reviews.ReviewError):
        reviews.set_links(conn, "avito", [rows[1]], "drop", NOW, "owner")


def test_the_page_confirms_the_ticked_ones_and_comes_back_to_the_same_filter(tmp_path):
    app, conn, http, account = setup(tmp_path)
    card = _chat_order(conn, account)
    reviews.set_account_flags(conn, account, True, False, False, NOW, "owner")
    reviews.sync_account(conn, FakeRatings([raw(1, item=111), raw(2, item=999, name="Анна")]), account, NOW)
    owner = app.test_client()
    login(owner)
    page = owner.get("/reviews?src=a%d&link=possible" % account).get_data(as_text=True)
    assert "Похоже:" in page and "заказ №%d" % card in page and "Анна" not in page             # the filter «предположена»
    row = next(r["id"] for r in reviews.list_reviews(conn, account) if r["review_id"] == 1)
    back = "/reviews?src=a%d&link=possible" % account
    answer = owner.post("/reviews/links", data={"csrf": "tok", "source": "avito", "action": "confirm", "ids": [str(row)], "back": back})
    assert answer.status_code == 302 and answer.headers["Location"].endswith(back + "#r-%d" % row)
    assert reviews.get_review(conn, row)["link_kind"] == "manual"
    evil = owner.post("/reviews/links", data={"csrf": "tok", "source": "avito", "action": "reject", "ids": [str(row)], "back": "https://example.com/"})
    assert evil.headers["Location"].endswith("/reviews#r-%d" % row)                           # «back» only inside «Отзывы»
    page = owner.get("/reviews?src=a%d&link=none" % account).get_data(as_text=True)
    assert "привязка снята" in page and "Анна" in page


# ---- Yandex Maps -------------------------------------------------------------------------------------------------------------------

def _point(conn, name="Точка Север"):
    return points.save_point(conn, {"name": name, "manager_name": "Менеджер", "channel": "panel"})


def _done_at_point(conn, point, name, day):
    card = orders.create_card(conn, {"client_name": name}, day + "T10:00:00", "w")
    stage = next(s["id"] for s in orders.list_stages(conn) if s["code"] == "done")
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ?, point_id = ? WHERE id = ?", (stage, day + "T10:00:00", point, card))
    conn.commit()
    return card


def test_yandex_reviews_are_typed_in_and_guessed_by_the_name_and_the_day_at_the_point(tmp_path):
    conn, _account = db(tmp_path)
    orders.ensure_pipeline(conn, NOW)
    north, south = _point(conn), _point(conn, "Точка Юг")
    card = _done_at_point(conn, north, "Алексей Васильев", "2026-11-28")
    _done_at_point(conn, south, "Алексей Васильев", "2026-11-28")                              # another point: not this review's
    _done_at_point(conn, north, "Алексей Петров", "2026-10-01")                                # long before: not this review's
    review = yandex.add(conn, {"point_id": north, "author": "Алексей В.", "score": "5", "day": "2026-11-30", "text": "Удобно забирать"}, NOW, "owner")
    got = yandex.get(conn, review)
    assert got["order_id"] == card and got["link_kind"] == "possible" and got["point_name"] == "Точка Север"
    assert reviews.set_links(conn, "yandex", [review], "reject", NOW, "owner") == 1
    yandex.relink_all(conn)
    assert yandex.get(conn, review)["order_id"] is None and yandex.get(conn, review)["link_kind"] == "rejected"
    assert any("Яндекс Картах" in t and "снята" in t for t in _events(conn, card))
    reviews.tie(conn, "yandex", review, card, NOW, "owner")
    assert yandex.get(conn, review)["link_kind"] == "manual"
    yandex.update(conn, review, {"point_id": north, "author": "Алексей В.", "score": "2", "day": "2026-11-30", "text": "Долго ждал"}, NOW, "owner")
    yandex.set_answer(conn, review, True, "Извините, разберёмся", NOW, "owner")
    got = yandex.get(conn, review)
    assert got["score"] == 2 and got["answered"] and got["answer_text"] == "Извините, разберёмся" and got["order_id"] == card
    stats = yandex.stats(conn, NOW)
    assert stats["all"]["total"] == 1 and stats["all"]["bad"] == 1 and stats["all"]["unanswered"] == 0
    assert [p["total"] for p in stats["points"]] == [1, 0]                                     # Север, Юг (by name)
    for wrong in ({"point_id": 999}, {"score": "6"}, {"day": "2030-01-01"}, {"url": "javascript:alert(1)"}):
        with pytest.raises(reviews.ReviewError):
            yandex.add(conn, dict({"point_id": north, "author": "А", "score": "5", "day": "2026-11-30"}, **wrong), NOW, "owner")
    yandex.delete(conn, review, NOW, "owner")
    assert yandex.find(conn) == ([], 0) and reviews.reviewed(conn, [card], None) is False
    assert "yandex_review" in [r[0] for r in conn.execute("SELECT action FROM audit")]


def test_the_yandex_tab_adds_edits_and_deletes(tmp_path, monkeypatch):
    monkeypatch.setattr(routes_reviews, "local_iso", lambda: NOW)
    app, conn, http, account = setup(tmp_path)
    orders.ensure_pipeline(conn, NOW)
    north = _point(conn)
    owner = app.test_client()
    login(owner)
    page = owner.get("/reviews?src=yandex").get_data(as_text=True)
    assert "Добавить отзыв" in page and "Отзывов с Яндекс Карт пока нет" in page and "/reviews/refresh" not in page
    owner.post("/reviews/yandex", data={"csrf": "tok", "point_id": str(north), "author": "Ольга", "score": "4", "day": "2026-11-30",
                                        "text": "Хорошая точка", "url": "https://example.com/r/1"})
    review = yandex.find(conn)[0][0]["id"]
    page = owner.get("/reviews?src=yandex").get_data(as_text=True)
    assert "Хорошая точка" in page and 'id="y-%d"' % review in page and "Точка Север" in page
    owner.post("/reviews/yandex/%d/answer" % review, data={"csrf": "tok", "answered": "1", "text": "Спасибо!"})
    assert "Ответили в Яндексе" in owner.get("/reviews?src=yandex").get_data(as_text=True)
    assert "Хорошая точка" not in owner.get("/reviews?src=yandex&view=noans").get_data(as_text=True)
    owner.post("/reviews/yandex/%d/delete" % review, data={"csrf": "tok"})
    assert yandex.find(conn) == ([], 0)


# ---- «Попросить отзыв» --------------------------------------------------------------------------------------------------------------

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


def _deliver(conn, sender, now):
    return lambda row, text, token: chats.send_reply(conn, sender, row, text, token, now, "система")


def test_a_press_sends_at_once_even_with_the_auto_request_off(env):
    conn, _account = env
    card = done_order(conn)
    assert [w["order_id"] for w in review_ask.not_asked(conn, "2026-12-01T12:00:00")] == [card]
    sender = Sender()
    made = review_ask.ask(conn, [card], _deliver(conn, sender, "2026-12-01T12:00:00"), "2026-12-01T12:00:00", "partner1")
    assert made["sent"] == 1 and len(sender.sent) == 1 and not review_ask.auto_on(conn)
    assert review_ask.not_asked(conn, "2026-12-01T12:05:00") == []
    asked = review_ask.requested(conn, "2026-12-03T12:00:00")
    assert asked[0]["how"] == "manual" and asked[0]["by"] == "partner1" and asked[0]["state"].startswith("ждём")
    assert review_ask.requested(conn, "2026-12-09T12:00:00")[0]["state"].startswith("нет отзыва")
    assert any("Просьба об отзыве отправлена" in t and "(вручную)" in t for t in _events(conn, card))
    again = review_ask.ask(conn, [card], _deliver(conn, sender, "2026-12-01T13:00:00"), "2026-12-01T13:00:00", "partner1")
    assert again["skipped"] == 1 and len(sender.sent) == 1                                     # once per chain
    made, _s = review_ask.tick(conn, "2026-12-01T14:00:00", _deliver(conn, Sender(), "2026-12-01T14:00:00")), None
    assert made["sent"] == 0 and made["task"] == 0                                             # the automatic does not ask it again


def test_outside_the_window_a_press_can_queue_it_to_the_start(env):
    conn, _account = env
    card = done_order(conn, entered="2026-12-01T19:00:00")
    sender = Sender()
    late = "2026-12-01T21:30:00"
    assert not review_ask.window_open(conn, late) and review_ask.next_window(conn, late) == "2026-12-02T10:00:00"
    made = review_ask.ask(conn, [card], _deliver(conn, sender, late), late, "owner", queue=True)
    assert made["queued"] == 1 and sender.sent == []
    assert review_ask.requested(conn, late)[0]["state"] == "в очереди до 02.12 10:00"
    assert review_ask.tick(conn, "2026-12-02T09:59:00", _deliver(conn, sender, "2026-12-02T09:59:00"))["queued"] == 0
    assert review_ask.tick(conn, "2026-12-02T10:00:00", _deliver(conn, sender, "2026-12-02T10:00:00"))["queued"] == 1
    assert len(sender.sent) == 1 and review_ask.requested(conn, "2026-12-02T10:01:00")[0]["how"] == "manual"


def test_send_now_outside_the_window_and_a_review_ends_the_wait(env):
    conn, account = env
    card = done_order(conn)
    sender = Sender()
    made = review_ask.ask(conn, [card], _deliver(conn, sender, "2026-12-01T22:30:00"), "2026-12-01T22:30:00", "owner", queue=False)
    assert made["sent"] == 1 and len(sender.sent) == 1
    reviews.sync_account(conn, FakeRatings([raw(7, item=111, name="Татьяна", score=5)]), account, "2026-12-02T12:00:00")
    got = review_ask.requested(conn, "2026-12-02T12:00:00")[0]
    assert got["state"] == "отзыв получен ★5" and got["href"].startswith("/reviews?src=a%d&r=" % account)


def test_a_failed_send_is_shown_and_the_order_may_be_asked_again(env):
    conn, _account = env
    card = done_order(conn)
    made = review_ask.ask(conn, [card], None, "2026-12-01T12:00:00", "owner")                  # no keys: it does not go
    assert made["failed"] == 1
    assert review_ask.requested(conn, "2026-12-01T12:00:00")[0]["state"].startswith("ошибка отправки")
    assert [w["order_id"] for w in review_ask.not_asked(conn, "2026-12-01T12:01:00")] == [card]


def test_at_most_fifty_per_press(env):
    conn, _account = env
    made = review_ask.ask(conn, list(range(100000, 100080)), None, "2026-12-01T12:00:00", "owner")
    assert sum(made.values()) == review_ask.MAX_MANUAL


def test_the_ask_tab_shows_the_window_with_the_text_and_queues_by_the_press(tmp_path, monkeypatch):
    app, conn, http, account = setup(tmp_path)
    orders.ensure_pipeline(conn, ON)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", item=111)]], {"c1": [msg("m1", "Здравствуйте", read=1)]}), account, ON)
    reviews.set_account_flags(conn, account, True, False, True, ON, "owner")
    card = done_order(conn)
    monkeypatch.setattr(routes_reviews, "local_iso", lambda: "2026-12-01T21:30:00")
    partner = as_user(app, conn, "partner1", "partner")
    page = partner.get("/reviews?tab=ask").get_data(as_text=True)
    assert "data-not-asked" in page and "/orders/%d" % card in page
    page = partner.get("/reviews?tab=ask&confirm=1&o=%d" % card).get_data(as_text=True)
    assert "data-ask-confirm" in page and "Попросить отзыв у 1 клиента" in page and "data-outside" in page and "В очередь до 10:00" in page
    assert "Спасибо за покупку" in page or "отзыв" in page
    answer = partner.post("/reviews/ask/send", data={"csrf": "tok", "o": [str(card)], "mode": "queue"})
    assert answer.status_code == 302 and http.writes() == []
    assert conn.execute("SELECT status, how, by_user FROM review_ask WHERE order_id = ?", (card,)).fetchone() == ("queued", "manual", "partner1")
    page = partner.get("/reviews?tab=ask&list=done").get_data(as_text=True)
    assert "в очереди до 02.12 10:00" in page and "вручную" in page


# ---- the page: tabs, filters, pages, rights ------------------------------------------------------------------------------------------

def test_the_tabs_the_filters_and_the_pages(tmp_path):
    app, conn, http, account = setup(tmp_path)
    reviews.set_account_flags(conn, account, True, True, False, NOW, "owner")
    items = [raw(i, score=(i % 5) + 1, text="Отзыв номер %d" % i, name="Клиент %d" % i, answer={"id": 5000 + i, "text": "ок"} if i % 4 == 0 else None)
             for i in range(1, 41)]
    reviews.sync_account(conn, FakeRatings(items), account, NOW)
    owner = app.test_client()
    login(owner)
    first = owner.get("/reviews").get_data(as_text=True)
    assert first.count('class="rv') and first.count("data-review=") == 30 and "стр. 1 из 2" in first
    second = owner.get("/reviews?src=a%d&page=2" % account).get_data(as_text=True)
    assert second.count("data-review=") == 10
    beyond = owner.get("/reviews?src=a%d&page=9" % account).get_data(as_text=True)
    assert beyond.count("data-review=") == 10                                                   # past the end: the last page
    bad = owner.get("/reviews?src=a%d&view=bad" % account).get_data(as_text=True)
    assert bad.count("data-review=") == 24                                                      # scores 1–3: 8 of each
    noans = owner.get("/reviews?src=a%d&view=noans" % account).get_data(as_text=True)
    assert noans.count("data-review=") == 30 and "Отзыв номер 4\n" not in noans
    found = owner.get("/reviews?src=a%d&q=%s" % (account, "клиент 17")).get_data(as_text=True)
    assert found.count("data-review=") == 1 and "Отзыв номер 17" in found
    for tab in ("ask", "settings", "templates"):
        assert owner.get("/reviews?tab=%s" % tab).status_code == 200
    settings = owner.get("/reviews?tab=settings").get_data(as_text=True)
    assert 'id="acc-%d"' % account in settings and "Шаблоны ответов" in settings and "data-ask-auto" in settings
    assert "data-ask-auto" not in as_user(app, conn, "partner1", "partner").get("/reviews?tab=settings").get_data(as_text=True)


@pytest.mark.parametrize("role", ["viewer", "chats", "point"])
def test_the_new_writes_are_closed_to_the_others(tmp_path, role):
    app, conn, http, account = setup(tmp_path)
    point_id = _point(conn, "Точка Ю") if role == "point" else None
    other = as_user(app, conn, "u" + role, role, point_id)
    for path in ("/reviews/links", "/reviews/yandex", "/reviews/yandex/1", "/reviews/yandex/1/delete", "/reviews/yandex/1/answer",
                 "/reviews/yandex/1/link", "/reviews/ask/send"):
        assert other.post(path, data={"csrf": "tok", "ids": "1", "o": "1", "action": "confirm"}).status_code == 403
    assert other.get("/reviews?src=yandex").status_code == 403 and other.get("/reviews?tab=ask").status_code == 403
    assert conn.execute("SELECT COUNT(*) FROM yandex_review").fetchone()[0] == 0 and http.calls == []


def test_the_migrations_only_add(tmp_path):
    conn = store.connect(str(tmp_path / "m.db"))
    columns = {r[1] for r in conn.execute("PRAGMA table_info(review_ask)")}
    assert {"how", "by_user", "due_at", "order_id", "status", "why"} <= columns
    assert conn.execute("SELECT COUNT(*) FROM yandex_review").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM review_link_reject").fetchone()[0] == 0


# ---- the review of PR #156: the queue, two windows, the switch of the account ------------------------------------------------------

def _queue(conn, card, by="owner"):
    late = "2026-12-01T21:30:00"
    assert review_ask.ask(conn, [card], None, late, by, queue=True)["queued"] == 1


@pytest.mark.parametrize("change", ["left", "review"])
def test_a_queued_request_does_not_go_when_it_is_no_longer_due(env, change):
    conn, account = env
    card = done_order(conn, entered="2026-12-01T19:00:00")
    _queue(conn, card)
    if change == "left":
        stage = next(s["id"] for s in orders.list_stages(conn) if s["code"] != "done")
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage, card))
        conn.commit()
    else:
        reviews.sync_account(conn, FakeRatings([raw(9, item=111, name="Татьяна")]), account, "2026-12-02T08:00:00")
    sender = Sender()
    made = review_ask.tick(conn, "2026-12-02T10:00:00", _deliver(conn, sender, "2026-12-02T10:00:00"))
    assert made["queued"] == 0 and sender.sent == []
    assert conn.execute("SELECT status FROM review_ask WHERE order_id = ?", (card,)).fetchone()[0] == "skipped"
    assert any("из очереди не отправлена" in t for t in _events(conn, card))


def test_a_press_and_the_queue_do_not_need_the_switch_of_the_account(env):
    """The owner 2026-12-15: «Просить» of the account and «Автозапрос» are of the automatic; a person asks any closed order with a chat."""
    conn, account = env
    card = done_order(conn)
    late = done_order(conn, "c2", entered="2026-12-01T19:00:00")
    reviews.set_account_flags(conn, account, False, False, False, ON, "owner")
    assert {w["order_id"] for w in review_ask.not_asked(conn)} == {card, late}
    assert review_ask.tick(conn, "2026-12-01T15:00:00", None)["task"] == 0                    # the automatic stays off
    sender = Sender()
    made = review_ask.ask(conn, [card], _deliver(conn, sender, "2026-12-01T12:00:00"), "2026-12-01T12:00:00", "owner")
    assert made["sent"] == 1 and len(sender.sent) == 1
    _queue(conn, late)
    assert review_ask.tick(conn, "2026-12-02T10:00:00", _deliver(conn, sender, "2026-12-02T10:00:00"))["queued"] == 1 and len(sender.sent) == 2


def _closed(conn, code="done", entered="2026-09-01T10:00:00", name="Клиент", chat_id=None, phone=""):
    card = orders.create_card(conn, {"client_name": name, "client_phone": phone}, entered, "w")
    stage = next(s["id"] for s in orders.list_stages(conn) if s["code"] == code)
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage, entered, card))
    if chat_id:
        conn.execute("UPDATE avito_chat SET order_id = ? WHERE chat_id = ?", (card, chat_id))
    conn.commit()
    return card


def test_not_left_shows_every_closed_order_of_the_whole_period(env):
    conn, account = env
    old = _closed(conn, "done", "2026-03-01T10:00:00", "Давний", "c1")                       # long ago: still shown
    shipped = _closed(conn, "shipped", "2026-11-20T10:00:00", "Иногородний", "c2")
    no_chat = _closed(conn, "done", "2026-11-25T10:00:00", "Без чата", phone="+79990000000")
    _closed(conn, "placed", "2026-11-25T10:00:00", "Открытый")                                 # not closed: not shown
    found = {w["order_id"]: w for w in review_ask.candidates(conn)}
    assert set(found) == {old, shipped, no_chat}
    assert found[old]["can"] and found[shipped]["can"] and found[old]["account_id"] == account
    assert not found[no_chat]["can"] and found[no_chat]["why"] == "нет чата Авито" and found[no_chat]["chat_row"] is None
    assert [w["order_id"] for w in review_ask.candidates(conn)] == [no_chat, shipped, old]          # newest first
    # a review tied to the chain: gone; a request: gone (it is in «Запрошено»); a chat asked by another order: shown, no press
    reviews.sync_account(conn, FakeRatings([raw(9, item=222, name="Иногородний")]), account, "2026-12-02T08:00:00")
    conn.execute("UPDATE avito_chat SET peer_name = 'Иногородний' WHERE chat_id = 'c2'")
    conn.commit()
    assert shipped not in {w["order_id"] for w in review_ask.candidates(conn)}
    assert review_ask.ask(conn, [old], _deliver(conn, Sender(), NOW), NOW, "owner")["sent"] == 1
    again = _closed(conn, "done", "2026-11-30T10:00:00", "Давний")
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE chat_id = 'c1'", (again,))
    conn.commit()
    found = {w["order_id"]: w for w in review_ask.candidates(conn)}
    assert old not in found and not found[again]["can"] and found[again]["why"].startswith("в этом чате уже просили")
    assert review_ask.ask(conn, [again], _deliver(conn, Sender(), NOW), NOW, "owner")["skipped"] == 1


def test_the_list_is_quick_on_a_big_base(env):
    import time
    conn, _account = env
    stage = next(s["id"] for s in orders.list_stages(conn) if s["code"] == "done")
    for i in range(4000):
        conn.execute("INSERT INTO order_card (stage_id, client_name, avito_chat, created_at, created_by, entered_at, updated_at) "
                     "VALUES (?,?,?,?,?,?,?)", (stage, "К%d" % i, "Ч-%d" % i if i % 3 == 0 else "", NOW, "w", "2026-%02d-10T10:00:00" % (i % 11 + 1), NOW))
    conn.commit()
    started = time.perf_counter()
    found = review_ask.candidates(conn)
    assert len(found) == 4000 and time.perf_counter() - started < 5


def test_the_ask_tab_has_the_accounts_the_period_the_pages_and_the_task_without_a_chat(tmp_path, monkeypatch):
    app, conn, http, account = setup(tmp_path)
    orders.ensure_pipeline(conn, ON)
    conn.execute("UPDATE account SET chats_enabled = 1, chats_send = 1 WHERE id = ?", (account,))
    conn.commit()
    chats.sync_account(conn, FakeClient([[chat("c1", item=111)]], {"c1": [msg("m1", "Здравствуйте", read=1)]}), account, ON)
    with_chat = _closed(conn, "done", "2026-11-10T10:00:00", "Чатный", "c1")
    stage = next(s["id"] for s in orders.list_stages(conn) if s["code"] == "done")
    for i in range(60):
        conn.execute("INSERT INTO order_card (stage_id, client_name, created_at, created_by, entered_at, updated_at) VALUES (?,?,?,?,?,?)",
                     (stage, "Звонок %d" % i, NOW, "w", "2026-06-%02dT10:00:00" % (i % 28 + 1), NOW))
    conn.commit()
    monkeypatch.setattr(routes_reviews, "local_iso", lambda: NOW)
    owner = app.test_client()
    login(owner)
    page = owner.get("/reviews?tab=ask").get_data(as_text=True)                               # the auto request is off: the list is full
    assert "data-ask-sources" in page and page.count('data-order=') == 50 and "стр. 1 из 2" in page and "61 заказ" in page
    mine = owner.get("/reviews?tab=ask&asrc=a%d" % account).get_data(as_text=True)
    assert mine.count('data-order=') == 1 and "/chats/" in mine and "/orders/%d" % with_chat in mine and "data-no-load" in mine
    none = owner.get("/reviews?tab=ask&asrc=nochat&page=2").get_data(as_text=True)
    assert none.count('data-order=') == 10 and "data-nochat" in none and "data-ask-task" in none and 'name="o"' not in none
    period = owner.get("/reviews?tab=ask&from=2026-11-01&to=2026-11-30").get_data(as_text=True)
    assert period.count('data-order=') == 1
    confirm = owner.get("/reviews?tab=ask&asrc=a%d&confirm=1&o=%d" % (account, with_chat)).get_data(as_text=True)
    assert "Попросить отзыв у 1 клиента" in confirm and 'name="back" value="/reviews?tab=ask&amp;asrc=a%d"' % account in confirm
    answer = owner.post("/reviews/ask/send", data={"csrf": "tok", "o": [str(with_chat)], "mode": "queue", "back": "/reviews?tab=ask&asrc=a%d" % account})
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/reviews?tab=ask&asrc=a%d" % account)


def test_two_windows_pressing_at_once_send_one_message(env):
    conn, _account = env
    card = done_order(conn)
    sender = Sender()
    chat_ = review_ask._chat(conn, conn.execute("SELECT id FROM avito_chat WHERE chat_id = 'c1'").fetchone()[0])
    chain = review_ask._chain_ids(conn, card)
    first = review_ask._send(conn, card, chain, chat_, _deliver(conn, sender, "2026-12-01T12:00:00"), "2026-12-01T12:00:00", "owner")
    # the second window checked the order before the first one wrote its row, and sends a moment later
    second = review_ask._send(conn, card, chain, chat_, _deliver(conn, sender, "2026-12-01T12:00:01"), "2026-12-01T12:00:01", "partner1")
    assert first == "sent" and second == "sent" and len(sender.sent) == 1


def test_the_queue_keeps_the_limit_waits_for_an_unread_client_and_a_failure_is_a_task(env):
    conn, _account = env
    first = done_order(conn, "c1", entered="2026-12-01T19:00:00")
    second = done_order(conn, "c2", entered="2026-12-01T19:00:00")
    _queue(conn, first)
    _queue(conn, second)
    sender = Sender()
    made = review_ask.tick(conn, "2026-12-02T10:00:00", _deliver(conn, sender, "2026-12-02T10:00:00"), max_sends=1)
    assert made["queued"] == 1 and len(sender.sent) == 1
    left = second if conn.execute("SELECT status FROM review_ask WHERE order_id = ?", (first,)).fetchone()[0] == "sent" else first
    real = chats._unread
    chats._unread = lambda c, row: True                               # the client wrote and waits for our answer
    try:
        assert review_ask.tick(conn, "2026-12-02T10:01:00", _deliver(conn, sender, "2026-12-02T10:01:00"))["queued"] == 0
    finally:
        chats._unread = real
    assert conn.execute("SELECT status FROM review_ask WHERE order_id = ?", (left,)).fetchone()[0] == "queued"

    def broken(row, text, token):
        raise chats.ChatError("Авито не принял")
    review_ask.tick(conn, "2026-12-02T10:02:00", broken)
    assert conn.execute("SELECT status, how FROM review_ask WHERE order_id = ?", (left,)).fetchone() == ("task", "task")
    assert [t for t in orders_tasks(conn, left)]


def orders_tasks(conn, card):
    from tires_sync import order_engine as engine
    return [t for t in engine.list_tasks(conn, card) if t["rule_id"] == engine.REVIEW_RULE]


def test_a_task_of_a_queued_request_of_a_shipped_order_stays(env):
    """The review of PR #293: «Отправлен в ТК» may be asked by a person; its task (a queued request that did not go) is not closed as «left»."""
    conn, _account = env
    card = _closed(conn, "shipped", "2026-12-01T19:00:00", "Иногородний", "c1")
    _queue(conn, card)

    def broken(row, text, token):
        raise chats.ChatError("Авито не принял")
    review_ask.tick(conn, "2026-12-02T10:00:00", broken)
    assert conn.execute("SELECT status FROM review_ask WHERE order_id = ?", (card,)).fetchone()[0] == "task"
    review_ask.tick(conn, "2026-12-02T10:01:00", broken)
    assert conn.execute("SELECT status FROM review_ask WHERE order_id = ?", (card,)).fetchone()[0] == "task"
    assert [t for t in orders_tasks(conn, card) if t["status"] == "pending"]
    assert card not in {w["order_id"] for w in review_ask.candidates(conn)}


def test_the_call_task_of_an_order_without_a_chat_is_one_while_open(tmp_path, monkeypatch):
    app, conn, http, account = setup(tmp_path)
    orders.ensure_pipeline(conn, ON)
    card = _closed(conn, "done", "2026-11-10T10:00:00", "Без чата", phone="+70000000001")
    monkeypatch.setattr(routes_reviews, "local_iso", lambda: NOW)
    owner = app.test_client()
    login(owner)
    page = owner.get("/reviews?tab=ask&asrc=nochat").get_data(as_text=True)
    assert "/reviews/ask/call/%d" % card in page and "data-call-set" not in page
    back = "/reviews?tab=ask&asrc=nochat"
    answer = owner.post("/reviews/ask/call/%d" % card, data={"csrf": "tok", "back": back})
    assert answer.status_code == 302 and answer.headers["Location"].endswith(back + "#ask-%d" % card)
    page = owner.get(back).get_data(as_text=True)
    assert "Задача поставлена 01.12" in page and "/reviews/ask/call/%d" % card not in page
    owner.post("/reviews/ask/call/%d" % card, data={"csrf": "tok", "back": back})           # a second press: no second task
    rows = conn.execute("SELECT id FROM callback_task WHERE order_id = ? AND title = ?", (card, review_ask.CALL_TITLE)).fetchall()
    assert len(rows) == 1
    conn.execute("UPDATE callback_task SET done_at = ? WHERE id = ?", (NOW, rows[0][0]))
    conn.commit()
    assert "/reviews/ask/call/%d" % card in owner.get(back).get_data(as_text=True)              # closed: may be set again
    viewer = as_user(app, conn, "uviewer", "viewer")
    assert viewer.post("/reviews/ask/call/%d" % card, data={"csrf": "tok"}).status_code == 403
