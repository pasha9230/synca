"""«Вопросы точек и бота» removed (the owner 2026-12-25): no section, no counters; an old link opens «Журнал»; the failures go to the order's
feed or «Журнал», never a new line of manager_message; the lines still waiting are closed once. The events of an order (arrived, given,
refused, given in part) are copied to the point's VK by the bot, once, switchable in «Подключения → ВК». Fakes only."""
from __future__ import annotations

import json

import pytest

from panel_helpers import post
from test_mypoint import manager, press
from test_vk_commands import _stage, ready, to_points
from tires_sync import chats, order_manager, order_vk_copy, orders, store, users


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def copies(app):
    return [text for _peer, text in to_points(app) if ": выдан клиенту." in text or ": приехал на точку." in text
            or ": отказ клиента" in text or ": выдан частично" in text]


def test_the_old_address_opens_the_journal_and_the_menu_has_no_item(tmp_path):
    app, client, tok, conn, pid, card = ready(tmp_path)
    r = client.get("/orders/inbox")
    assert r.status_code == 302 and r.headers["Location"].endswith("/history")
    for page in ("/", "/orders", "/orders/inbox/answers"):
        html = client.get(page).get_data(as_text=True)
        assert 'href="/orders/inbox"' not in html and "Вопросы точек" not in html, page
    assert client.get("/orders/inbox/answers").status_code == 200                 # the bot's auto answers stay


def test_a_failed_send_without_an_order_is_a_note_of_the_journal_not_a_line(tmp_path):
    conn = store.connect(tmp_path / "s.db")
    chats._alert_not_sent(conn, {"id": 7, "order_id": None}, "tok-1", "2026-12-25T12:00:00", "Авито не принял сообщение (код 402).", "текст")
    chats._alert_not_sent(conn, {"id": 8, "order_id": 5}, "tok-2", "2026-12-25T12:00:00", "Авито не принял сообщение (код 402).", "текст")
    assert conn.execute("SELECT COUNT(*) FROM manager_message").fetchone()[0] == 0
    [(action, detail)] = conn.execute("SELECT action, detail FROM audit WHERE author = 'system'").fetchall()
    assert action == "alert" and json.loads(detail)["text"].startswith("Чат Ч-7: клиенту не отправлено — Авито не принял")


def test_a_disputed_command_goes_to_the_orders_feed_and_the_bot_still_answers(tmp_path):
    app, client, tok, conn, pid, card = ready(tmp_path)
    from test_vk_commands import hook
    hook(app, conn, "выдал")                                                          # no number: disputed
    assert conn.execute("SELECT COUNT(*) FROM manager_message WHERE status = 'new'").fetchone()[0] == 0
    assert to_points(app) and to_points(app)[-1][1].startswith("(бот) ")
    notes = [json.loads(d)["text"] for (d,) in conn.execute("SELECT detail FROM audit WHERE action = 'notice'")]
    assert any("Спорная команда точки" in n for n in notes)


def test_a_disputed_command_waits_in_the_journal_with_its_buttons_and_closes_with_nothing_sent(tmp_path):
    """The function of «Входящие» kept (2026-12-25): «Журнал» → «Спорные команды точек» — «Выполнить» (test_vk_commands) or «Закрыть»."""
    app, client, tok, conn, pid, card = ready(tmp_path)
    from test_vk_commands import hook
    hook(app, conn, "приехал")                                                       # no number: disputed
    [item] = order_manager.list_disputes(conn)
    assert item["status"] == "dispute" and order_manager.new_count(conn) == 0       # no counter anywhere
    page = client.get("/history").get_data(as_text=True)
    assert 'id="disputes"' in page and "/orders/disputes/%d/dismiss" % item["id"] in page and "«приехал»" in page
    said = len(to_points(app))
    post(client, "/orders/disputes/%d/dismiss" % item["id"], tok)
    assert order_manager.list_disputes(conn) == [] and len(to_points(app)) == said
    assert orders.get_card(conn, card)["stage"]["code"] == "moving"
    assert 'id="disputes"' not in client.get("/history").get_data(as_text=True)


def test_the_waiting_lines_are_closed_once_with_their_texts_kept(tmp_path):
    path = tmp_path / "s.db"
    conn = store.connect(path)
    conn.execute("INSERT INTO manager_message (message_id, at, point_id, sender, text, status) VALUES ('m1', '2026-12-01T10:00:00', NULL, "
                 "'система', 'Заказ №1: клиенту не отправлено', 'new')")
    conn.execute("INSERT INTO manager_message (message_id, at, point_id, sender, text, status, answer) VALUES ('m2', '2026-12-01T10:00:00', NULL, "
                 "'555', 'вопрос', 'answered', 'ответ')")
    conn.commit()
    conn.close()
    conn = store.connect(path)
    rows = dict((r[0], r[1:]) for r in conn.execute("SELECT message_id, status, text, answer, answered_at FROM manager_message"))
    assert rows["m1"][:2] == ("ignored", "Заказ №1: клиенту не отправлено") and rows["m1"][3]
    assert rows["m2"][:3] == ("answered", "вопрос", "ответ")
    assert order_manager.new_count(conn) == 0


def test_the_issue_is_copied_to_the_points_vk_once(tmp_path):
    app, client, tok, conn, pid, card = ready(tmp_path)
    orders.move_card(conn, card, _stage(conn, "at_point"), "2026-10-13T12:00:00", "o")      # outside the panel: it waits for the minute
    assert conn.execute("SELECT status FROM order_vk_copy WHERE event = 'at_point'").fetchone() == ("pending",)
    mine = manager(app, conn, pid)
    again, _page = press(mine, card, "issued")
    assert orders.get_card(conn, card)["stage"]["code"] == "done"
    [text] = copies(app)
    assert text.startswith("(бот) Заказ №5000100: выдан клиенту. ") and "gamma" in text
    post(mine, "/my-point/%d/issued" % card, "tok", token=again, confirm="yes")             # a second press: nothing new
    assert len(copies(app)) == 1
    assert conn.execute("SELECT COUNT(*) FROM order_vk_copy WHERE event = 'done'").fetchone()[0] == 1
    sent = []
    assert order_vk_copy.flush(conn, lambda peer, text, random_id=None: sent.append(text) or 1, "2026-10-13T12:05:00") == 1
    assert sent and ": приехал на точку." in sent[0]
    assert order_vk_copy.flush(conn, lambda *a, **k: sent.append("x"), "2026-10-13T12:06:00") == 0 and len(sent) == 1


def test_a_switched_off_event_is_not_copied_and_the_change_is_in_the_journal(tmp_path):
    app, client, tok, conn, pid, card = ready(tmp_path)
    r = post(client, "/connections/vk/copy", tok, at_point="on", refuse="on", partial="on")     # «выдан» off
    assert r.status_code == 302
    assert order_vk_copy.settings(conn) == {"at_point": True, "done": False, "refuse": True, "partial": True}
    assert "Заказ выдан клиенту — выключено" in order_vk_copy.history(conn)[0]["text"]
    assert "Копия событий заказа в ВК точки" in client.get("/connections/vk").get_data(as_text=True)
    orders.move_card(conn, card, _stage(conn, "at_point"), "2026-10-13T12:00:00", "o")
    press(manager(app, conn, pid), card, "issued")
    assert orders.get_card(conn, card)["stage"]["code"] == "done" and copies(app) == []
    assert conn.execute("SELECT COUNT(*) FROM order_vk_copy WHERE event = 'done'").fetchone()[0] == 0


def test_a_failure_of_vk_never_breaks_the_issue(tmp_path):
    app, client, tok, conn, pid, card = ready(tmp_path)
    orders.move_card(conn, card, _stage(conn, "at_point"), "2026-10-13T12:00:00", "o")

    def down(*_a, **_k):
        raise OSError("timeout")
    app.config["VK_HTTP"] = down
    press(manager(app, conn, pid), card, "issued")
    assert orders.get_card(conn, card)["stage"]["code"] == "done"
    assert conn.execute("SELECT status FROM order_vk_copy WHERE event = 'done'").fetchone() == ("error",)
    grey = [e for e in orders.list_events(conn, card) if e["text"].startswith("Копия события в ВК точки не отправлена")]
    assert grey and grey[0]["level"] == "grey"


def test_a_command_the_point_wrote_in_vk_is_not_copied_back(tmp_path):
    app, client, tok, conn, pid, card = ready(tmp_path)
    from test_vk_commands import hook
    hook(app, conn, "выдал 5000100")
    assert orders.get_card(conn, card)["stage"]["code"] == "done" and copies(app) == []
