"""The old rows of «Входы и сессии» go with a new sign-in (users_admin._prune): a sign-in that is alive is never thrown out by it, and a
session that was ended never comes back because its row is gone."""
from __future__ import annotations

import json
import time
from datetime import timedelta

import itsdangerous
import pytest

from tires_sync import login_policy, store, users, users_admin
from panel_helpers import login
from test_login_policy import PASSWORD, START, owner_in, sign, world  # noqa: F401  (the panel with a clock of its own, «anna» and «boris»)


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def sids(conn, login=None):
    rows = conn.execute("SELECT sid, login FROM panel_session ORDER BY started").fetchall()
    return [sid for sid, who in rows if login in (None, who)]


def stamp(clock):
    return clock[0].isoformat(timespec="seconds")


def term(conn, days):
    store.set_state(conn, login_policy.KEY, json.dumps({"days": days}))
    conn.commit()


def old_cookie(app, monkeypatch, data, days):
    """The cookie of the panel as it was signed `days` ago."""
    monkeypatch.setattr(itsdangerous.TimestampSigner, "get_timestamp", lambda self: int(time.time()) - days * 86400)
    value = app.session_interface.get_signing_serializer(app).dumps(data)
    monkeypatch.undo()
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    return value


# ---- a sign-in that is alive stays -----------------------------------------------------------------------------------------------------

def test_a_person_who_works_every_day_is_never_signed_out_by_the_cleaning(world):
    app, conn, clock = world
    anna, _page = sign(app, "anna")
    phone, _page = sign(app, "anna", address="203.0.113.9")              # her second device: the first is not her last open session
    mark = sids(conn, "anna")[0]
    for day in range(1, 201):
        clock[0] += timedelta(days=1)
        assert anna.get("/chats").status_code == 200, day
        clock[0] += timedelta(minutes=10)
        assert phone.get("/chats").status_code == 200, day
        if day % 20 == 0:
            sign(app, "boris")                                           # a sign-in of another person cleans
    assert mark in sids(conn)
    assert anna.get("/chats").status_code == 200


def test_one_fresh_time_of_the_four_keeps_the_row(world):
    _app, conn, _clock = world
    now, old, fresh = "2027-06-01T12:00:00", "2026-10-01T12:00:00", "2027-05-30T12:00:00"
    rows = {"all-old": (old, old, old, old), "all-old-open": (old, old, "", ""), "seen": (old, fresh, "", ""), "acted": (old, old, fresh, ""),
            "ended": (old, old, old, fresh), "last-open": (old, fresh, fresh, "")}
    for sid, (started, seen, acted, ended) in rows.items():
        conn.execute("INSERT INTO panel_session (sid, login, started, seen, acted, ended) VALUES (?, 'anna', ?, ?, ?, ?)", (sid, started, seen, acted, ended))
    conn.execute("UPDATE panel_session SET seen = '2027-05-31T12:00:00' WHERE sid = 'last-open'")
    users_admin._prune(conn, now)
    assert sorted(sids(conn)) == ["acted", "ended", "last-open", "seen"]


def test_the_longest_term_of_the_setting_keeps_a_quiet_sign_in_alive(world):
    app, conn, clock = world
    most = login_policy.FIELDS["days"][2]
    term(conn, most)
    anna, _page = sign(app, "anna")
    mark = sids(conn, "anna")[0]
    clock[0] += timedelta(days=most - 1)
    sign(app, "boris")
    assert mark in sids(conn)
    assert anna.get("/chats").status_code == 200                         # no action for 89 days of 90: still in


def test_a_row_is_kept_longer_than_any_cookie_of_the_panel_is_read():
    most = login_policy.FIELDS["days"][2]
    assert users_admin.SESSION_KEEP_DAYS > most + login_policy.GRACE_DAYS


# ---- a session that was ended stays ended ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["ended", "idle"])
def test_an_ended_session_does_not_come_back_while_its_cookie_can_be_read(world, how):
    app, conn, clock = world
    term(conn, login_policy.FIELDS["days"][2])                           # the longest life of a cookie: 90 + 30 days
    anna, _page = sign(app, "anna")
    mark = sids(conn, "anna")[0]
    if how == "ended":
        users_admin.end_session(conn, mark, stamp(clock), "owner")
    clock[0] += timedelta(days=login_policy.FIELDS["days"][2] + login_policy.GRACE_DAYS)     # the last day such a cookie is read
    sign(app, "boris")
    sign(app, "anna")                                                    # her own new sign-in: the old row is not her last open one
    assert mark in sids(conn)                                            # the row is still there: the mark is known as ended / idle
    answer = anna.get("/chats")
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/login")
    assert anna.get("/chats").status_code == 302                         # and again: nothing brought it back


def test_the_row_goes_only_when_the_cookie_is_not_read_any_more(world, monkeypatch):
    app, conn, clock = world
    term(conn, login_policy.FIELDS["days"][2])
    client, _page = sign(app, "anna")
    mark = sids(conn, "anna")[0]
    with client.session_transaction() as session:
        data = dict(session)
    data.pop("acted", None)                                              # the worst case: a cookie that does not say when the person acted
    users_admin.end_session(conn, mark, stamp(clock), "owner")
    clock[0] += timedelta(days=users_admin.SESSION_KEEP_DAYS + 1)
    sign(app, "boris")
    sign(app, "anna")
    assert mark not in sids(conn)                                        # the row is gone...
    thief = app.test_client()
    thief.set_cookie("session", old_cookie(app, monkeypatch, data, users_admin.SESSION_KEEP_DAYS))
    answer = thief.get("/chats")
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/login")       # ...and its cookie is too old to be read
    fresh = app.test_client()                                            # and were it signed today (below: how), a mark without
    fresh.set_cookie("session", old_cookie(app, monkeypatch, data, 0))   # its row opens nothing all the same
    answer = fresh.get("/chats")
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/login")


def test_an_ended_session_kept_fresh_by_the_open_pages_does_not_come_back(world):
    app, conn, clock = world
    term(conn, login_policy.FIELDS["days"][2])
    anna, _page = sign(app, "anna")                                      # the cookie of the answer to the sign-in: no «acted» in it yet
    mark = sids(conn, "anna")[0]
    users_admin.end_session(conn, mark, stamp(clock), "owner")
    for _ in range(5):                                                   # a page open to everybody and a form without its token sign the
        clock[0] += timedelta(days=25)                                   # cookie anew and never look at the session
        assert anna.get("/health").status_code in (200, 404, 503)
        assert anna.post("/chats", data={}).status_code == 400
    with anna.session_transaction() as session:
        assert session.get("sid") == mark                                # the cookie still carries the mark
    sign(app, "boris")
    assert mark not in sids(conn)                                        # 125 days: the row is cleaned
    answer = anna.get("/chats")
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/login")
    assert anna.get("/chats").status_code == 302


# ---- the sign-ins made before this change live on ---------------------------------------------------------------------------------------

def test_a_sign_in_of_before_the_marks_lives_on(world):
    app, conn, clock = world
    client = app.test_client()
    login(client)                                                        # no mark in the cookie and no row: as before 2026-12-17
    with client.session_transaction() as session:
        assert "sid" not in session
    assert client.get("/").status_code == 200
    clock[0] += timedelta(days=3)
    sign(app, "boris")                                                   # the first sign-in after the change: it cleans
    assert client.get("/").status_code == 200
    clock[0] += timedelta(days=3)
    assert client.get("/").status_code == 200


def test_a_sign_in_of_before_the_term_of_seven_days_lives_on(world):
    app, conn, clock = world
    client, _page = sign(app, "anna")
    conn.execute("DELETE FROM panel_session WHERE login = 'anna'")
    conn.execute("INSERT INTO panel_session (sid, login, started, seen) VALUES ('old', 'anna', '2026-10-01T12:00:00', '2026-10-07T12:00:00')")
    conn.commit()
    with client.session_transaction() as session:                        # the cookie and the row the code of 17–26.12 made: a mark, a row,
        session["sid"], session["seen"] = "old", "2026-10-07T12:00:00"   # no «acted» in either
        session.pop("acted", None)
    sign(app, "boris")
    assert "old" in sids(conn)
    assert client.get("/chats").status_code == 200
    clock[0] += timedelta(days=6)
    sign(app, "boris")
    assert client.get("/chats").status_code == 200                       # and the term of the setting counts from her last request


# ---- what goes and what stays ----------------------------------------------------------------------------------------------------------

def test_old_sessions_go_and_the_last_open_one_of_each_login_stays(world):
    app, conn, clock = world
    sign(app, "boris")
    clock[0] += timedelta(days=1)
    sign(app, "boris")
    first, last = sids(conn, "boris")
    sign(app, "anna")
    ended = sids(conn, "anna")[0]
    users_admin.end_session(conn, ended, stamp(clock), "owner")
    clock[0] += timedelta(days=users_admin.SESSION_KEEP_DAYS + 2)
    sign(app, "anna")
    left = sids(conn)
    assert first not in left and ended not in left
    assert last in left                                                  # «Последний раз в панели» of boris is read from it
    assert users_admin.last_seen(conn, stamp(clock))["boris"]["at"] == (START + timedelta(days=1)).isoformat(timespec="seconds")


def test_old_sign_ins_go_and_the_last_good_one_of_each_login_stays(world):
    app, conn, clock = world
    sign(app, "boris")
    sign(app, "boris", "не тот пароль")
    clock[0] += timedelta(days=10)
    sign(app, "boris")
    clock[0] += timedelta(days=users_admin.LOG_DAYS - 5)
    sign(app, "anna", "не тот пароль")
    sign(app, "anna")
    rows = conn.execute("SELECT login, ok, at FROM panel_login_log ORDER BY id").fetchall()
    assert rows == [("boris", 1, (START + timedelta(days=10)).isoformat(timespec="seconds")),      # younger than LOG_DAYS
                    ("anna", 0, stamp(clock)), ("anna", 1, stamp(clock))]
    clock[0] += timedelta(days=30)
    sign(app, "anna")
    assert [r[:2] for r in conn.execute("SELECT login, ok FROM panel_login_log ORDER BY id").fetchall()] == [
        ("boris", 1), ("anna", 0), ("anna", 1), ("anna", 1)]             # boris' last good sign-in stays for good
    assert "boris" in users_admin.last_seen(conn, stamp(clock))


def test_the_journal_of_actions_is_not_touched(world):
    app, conn, clock = world
    owner_in(app)
    store.write_audit(conn, stamp(clock), "owner", "session_ended", {"login": "anna"})
    conn.commit()
    clock[0] += timedelta(days=400)
    sign(app, "anna")
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'session_ended'").fetchone()[0] == 1
