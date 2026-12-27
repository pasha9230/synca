"""Two loose ends of the sign-in: an open page (an invitation, a new password) never draws the menu of a session that is over, and a
sign-in the base could not write whole is not given at all, the person is told to repeat."""
from __future__ import annotations

import sqlite3

import pytest

from tires_sync import users, users_admin
from tires_sync.panel import routes
from test_login_policy import PASSWORD, csrf_of, sign, world  # noqa: F401  (the panel with a clock of its own, «anna» and «boris»)

NOW = "2026-10-07T11:00:00"
MENU = 'id="sidebar"'


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def links(conn):
    invite = users.create_invite(conn, "viewer", None, "Вера", NOW, "owner")
    reset = users.create_login_reset(conn, "boris", NOW, "owner", "owner")
    return "/invite/" + invite, "/reset/" + reset


# ---- the open pages and a session that is over -----------------------------------------------------------------------------------------

def test_a_session_that_is_over_sees_no_menu_on_the_open_pages(world):
    app, conn, _clock = world
    anna, _page = sign(app, "anna")
    for url in links(conn):
        assert MENU in anna.get(url).get_data(as_text=True)              # signed in: the page is drawn inside the panel, as before
    mark = conn.execute("SELECT sid FROM panel_session WHERE login = 'anna'").fetchone()[0]
    users_admin.end_session(conn, mark, "2026-10-07T12:00:00", "owner")
    for url in links(conn) + ("/invite/нет-такой", "/reset/нет-такой"):
        page = anna.get(url)
        assert MENU not in page.get_data(as_text=True), url
        with anna.session_transaction() as session:
            assert "user" not in session                                 # the session is forgotten, not only hidden
    assert anna.get("/chats").status_code == 302


def test_a_person_without_a_sign_in_takes_the_invitation(world):
    app, conn, _clock = world
    invite, _reset = links(conn)
    client = app.test_client()
    page = client.get(invite)
    assert page.status_code == 200 and MENU not in page.get_data(as_text=True)
    done = client.post(invite, data={"csrf": csrf_of(client), "login": "vera", "password": PASSWORD, "password2": PASSWORD})
    assert done.status_code == 302 and done.headers["Location"].endswith("/login")
    _client, page = sign(app, "vera", client=client)
    assert page.status_code == 302 and client.get("/").status_code == 200
    assert client.get(invite).status_code == 404                         # one-time


def test_a_person_without_a_sign_in_sets_a_new_password(world):
    app, conn, _clock = world
    _invite, reset = links(conn)
    client = app.test_client()
    page = client.get(reset)
    assert page.status_code == 200 and MENU not in page.get_data(as_text=True)
    new = "новый-пароль-22"
    done = client.post(reset, data={"csrf": csrf_of(client), "login": "", "password": new, "password2": new})
    assert done.status_code == 302 and done.headers["Location"].endswith("/login")
    _client, page = sign(app, "boris", new, client=client)
    assert page.status_code == 302 and client.get("/").status_code == 200
    _client, page = sign(app, "boris", PASSWORD)
    assert page.status_code == 401                                       # the old password is no more


def test_a_wrong_link_is_still_refused_and_counted(world):
    app, _conn, _clock = world
    client = app.test_client()
    assert client.get("/invite/нет-такой").status_code == 404
    assert client.get("/reset/нет-такой").status_code == 404


# ---- a sign-in the base could not write --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, password", [("", "pw"), ("anna", PASSWORD)])
def test_a_sign_in_the_base_could_not_write_is_not_given(world, monkeypatch, name, password):
    app, conn, _clock = world

    def busy(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(users_admin, "signed_in", busy)
    client, page = sign(app, name, password)
    assert page.status_code == 503 and routes.BUSY in page.get_data(as_text=True)
    with client.session_transaction() as session:
        assert "user" not in session and "sid" not in session            # no session without a mark
    assert client.get("/").status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM panel_session").fetchone()[0] == 0
    monkeypatch.undo()
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    _client, page = sign(app, name, password, client=client)             # the person repeats: in, with the mark
    assert page.status_code == 302 and client.get("/").status_code == 200
    with client.session_transaction() as session:
        assert conn.execute("SELECT COUNT(*) FROM panel_session WHERE sid = ?", (session["sid"],)).fetchone()[0] == 1


def test_a_busy_base_keeps_the_sign_in_one_already_has(world, monkeypatch):
    app, _conn, _clock = world
    client, _page = sign(app, "anna")

    def busy(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(users_admin, "signed_in", busy)
    other = app.test_client()
    assert sign(app, "boris", client=other)[1].status_code == 503
    assert client.get("/chats").status_code == 200                       # another person's failure ends nobody's session
