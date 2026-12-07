"""The owner's login of the alerts (2026-12-05): with no setting, «owner» named nobody when the administrator is a panel user with a login of
their own — the tasks «Взять клиента» of a client a point handed over went to no one. Now the active user of the role «owner» answers; the
setting, when it names an active user, still wins; the open tasks left on «owner» are given to them once."""
from __future__ import annotations

import pytest

from test_chat_handover import give, open_tasks
from test_point_rights import bind, world
from test_roles import person
from tires_sync import chat_handover, connections, order_alerts, order_notify, store, tasks, users

NOW = "2026-12-05T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def told(monkeypatch):
    sent = []
    monkeypatch.setattr(order_notify, "tell_people", lambda conn, box, logins, text, **kw: sent.append((list(logins), text)) or "ok")
    return sent


@pytest.fixture
def w(tmp_path, told):
    w = world(tmp_path)
    bind(w)
    w["manager"], _ = person(w["app"], "point", w["rust"])
    w["boss"], _ = person(w["app"], "owner", login_="boss")        # the administrator: a panel user of the role «owner», not «owner»
    w["told"] = told
    return w


def test_the_login_is_the_setting_else_the_active_owner_by_role_else_owner(tmp_path):
    conn = store.connect(str(tmp_path / "s.db"))
    assert order_notify.get_owner_login(conn) == "owner"                                    # nobody: as before
    users.add_user(conn, "zed", "password123", NOW, role="owner")
    users.add_user(conn, "adam", "password123", NOW, role="owner")
    users.add_user(conn, "carol", "password123", NOW, role="partner")
    assert order_notify.get_owner_login(conn) == "adam"                                     # the first by login
    users.set_active(conn, "adam", False, NOW, "t")
    assert order_notify.get_owner_login(conn) == "zed"                                      # switched off: never
    order_notify.set_owner_login(conn, "carol", NOW, "t")
    assert order_notify.get_owner_login(conn) == "carol"                                    # the setting names an active user: it wins
    order_notify.set_owner_login(conn, "ghost", NOW, "t")
    assert order_notify.get_owner_login(conn) == "zed"                                      # a login nobody has: the role
    order_notify.set_owner_login(conn, "", NOW, "t")
    assert order_notify.get_owner_login(conn) == "zed"


def test_the_alerts_chat_stays_the_written_owners_and_a_found_owner_keeps_their_own(tmp_path):
    conn = store.connect(str(tmp_path / "s.db"))
    connections.set_config(conn, "telegram", 0, {"chat_id": "111"}, NOW, "t")
    users.add_user(conn, "boss", "password123", NOW, role="owner")
    assert order_notify.get_owner_login(conn) == "boss" and order_notify.owner_logins(conn) == {"boss", "owner"}
    assert order_notify.route(conn, {"id": 1, "responsible": "owner", "to_staff": True}) == {"channel": "telegram", "to": "111", "why": "owner"}
    assert order_notify.route(conn, {"id": 1, "responsible": "boss", "to_staff": True})["channel"] == "owner"      # no chat of his own: the
    order_notify.set_user_chat(conn, "boss", "222", NOW, "t")                                                         # notifier, as before
    assert order_notify.route(conn, {"id": 1, "responsible": "boss", "to_staff": True}) == {"channel": "telegram", "to": "222", "why": "boss"}
    assert order_notify.owner_others(conn, ["owner", "boss", "x"]) == ["boss", "x"]


def test_a_handover_without_the_setting_goes_to_the_administrator_and_is_seen(w):
    conn, chat = w["conn"], w["petr"]["id"]
    assert give(w).status_code == 302
    assert [t["assignee"] for t in open_tasks(conn, chat)] == ["boss"]
    [(to, text)] = w["told"]                                     # the owner 2026-12-07: a handover goes to Telegram while only the
    assert to == ["boss"] and "Ч-%d" % chat in text              # critical go there too (telegram_news), and the bell row below
    assert "/chats/%d" % chat in w["boss"].get("/tasks?tab=mine").get_data(as_text=True)          # in his «Задачи»
    for client in ("boss", "owner"):                                                             # the shared password sees it too
        listing = w[client].get("/chats").get_data(as_text=True)
        assert "Переданы с точек: 1" in listing and 'href="/chats/%d"' % chat in listing
    other = w["boss"].get("/chats?acc=%d" % w["main"]).get_data(as_text=True)                   # another account in the filter
    assert "Переданы с точек: 1" in other
    assert "Переданы с точек" not in w["manager"].get("/chats").get_data(as_text=True)           # never the point's
    assert "/chats/%d" % chat in w["owner"].get("/tasks?tab=mine").get_data(as_text=True)          # the shared password: the owner's tasks
    rows = [r for r in order_alerts.page_rows(conn, "boss", NOW) if r["kind"] == "chat_handover"]
    assert [r["chat_row"] for r in rows] == [chat] and rows[0]["href"] == "/chats/%d" % chat
    assert "Точка передала клиента" in w["boss"].get("/alerts").get_data(as_text=True)
    assert not [r for r in order_alerts.page_rows(conn, users.normalize("point1"), NOW) if r["kind"] == "chat_handover"]
    assert w["boss"].post("/chats/%d/take" % chat, data={"csrf": "tok"}).status_code == 302
    assert chat_handover.open_of(conn) == {}
    assert not [r for r in order_alerts.page_rows(conn, "boss", NOW) if r["kind"] == "chat_handover"]
    assert "Переданы с точек" not in w["boss"].get("/chats").get_data(as_text=True)


def test_the_setting_naming_an_active_user_still_decides(w):
    conn, chat = w["conn"], w["petr"]["id"]
    person(w["app"], "owner", login_="ann")
    order_notify.set_owner_login(conn, "boss", NOW, "t")
    give(w)
    assert [t["assignee"] for t in open_tasks(conn, chat)] == ["boss", "ann"]          # the setting first; every office user (2026-12-05)


def _task(conn, assignee, done=False, cancelled=False):
    task_id = tasks.add(conn, kind="other", title="Взять клиента", due_at=NOW[:16], note="", now=NOW, author="t", assignee=assignee)
    if done or cancelled:
        tasks.close(conn, task_id, "done" if done else "cancel", NOW, "t")
    return task_id


def test_the_start_gives_the_open_tasks_of_owner_to_the_administrator_once(tmp_path):
    path = str(tmp_path / "s.db")
    conn = store.connect(path)
    open_id, done_id, cancelled_id = _task(conn, "owner"), _task(conn, "owner", done=True), _task(conn, "owner", cancelled=True)
    store.connect(path)                                                                   # nobody of the role: nothing moves
    assert tasks.get(conn, open_id)["assignee"] == "owner"
    users.add_user(conn, "boss", "password123", NOW, role="owner")
    store.connect(path)
    assert tasks.get(conn, open_id)["assignee"] == "boss"
    assert tasks.get(conn, done_id)["assignee"] == tasks.get(conn, cancelled_id)["assignee"] == "owner"    # the closed ones stay
    audit = conn.execute("SELECT detail FROM audit WHERE action = 'tasks_owner_reassigned'").fetchall()
    assert len(audit) == 1 and '"to": "boss"' in audit[0][0] and str(open_id) in audit[0][0]
    store.connect(path)                                                                   # again: nothing more
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'tasks_owner_reassigned'").fetchone()[0] == 1



def test_every_operator_gets_the_task_and_the_first_take_wins(w):
    conn, chat = w["conn"], w["petr"]["id"]
    conn.execute("UPDATE panel_user_role SET display_name = 'Борис' WHERE login = 'boss'")
    conn.commit()
    operator, _ = person(w["app"], "chats", login_="oper")
    give(w)
    assert sorted(t["assignee"] for t in open_tasks(conn, chat)) == ["boss", "oper"]
    assert "Переданы с точек: 1" in operator.get("/chats").get_data(as_text=True)
    assert w["boss"].post("/chats/%d/take" % chat, data={"csrf": "tok"}).status_code == 302
    answer = operator.post("/chats/%d/take" % chat, data={"csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
    assert "уже взял Борис" in answer and open_tasks(conn, chat) == []
