from __future__ import annotations

import sqlite3
import os
from datetime import datetime

from tires_sync import connections, store
from panel_helpers import make_app

UTC_NOW = datetime(2026, 10, 21, 12, 0, 0)                  # 15:00 in Moscow


KEY = "health-test-key"
DETAILS = {"X-Health-Key": KEY}                              # the watchdog's header: the codes of what is wrong


def setup(tmp_path, cycle="2026-10-21T11:00:00", chats=True, synced="2026-10-21T14:50:00", now=UTC_NOW, key=KEY, **cfg):
    app = make_app(tmp_path, NOW=lambda: now, HEALTH_KEY=key, **cfg)
    conn = store.connect(app.config["DB_PATH"])
    account = connections.create_account(conn, "Основной", "2026-10-10T12:00:00", "owner")
    connections.set_modes(conn, account, chats, True, "2026-10-10T12:00:00", "owner")
    if cycle:
        store.save_run(conn, cycle, True, "sha", "{}", account)
    if synced is not None:
        conn.execute("INSERT INTO avito_chat (account_id, chat_id, synced_at) VALUES (?, 'c1', ?)", (account, synced))
    conn.commit()
    conn.close()
    return app.test_client()


def test_all_fresh_is_ok_without_login_and_without_a_cookie(tmp_path):
    r = setup(tmp_path).get("/health")
    assert (r.status_code, r.get_data(as_text=True)) == (200, "ok\n")
    assert r.mimetype == "text/plain" and r.headers["Cache-Control"] == "no-store" and "Set-Cookie" not in r.headers


def test_old_cycle_fails_with_its_code_only(tmp_path):
    r = setup(tmp_path, cycle="2026-10-21T09:59:00").get("/health", headers=DETAILS)
    assert (r.status_code, r.get_data(as_text=True)) == (503, "fail cycle\n")


def test_no_cycle_at_all_fails(tmp_path):
    assert setup(tmp_path, cycle=None).get("/health", headers=DETAILS).get_data(as_text=True) == "fail cycle\n"


def test_two_hours_is_still_fine(tmp_path):
    assert setup(tmp_path, cycle="2026-10-21T10:00:00").get("/health").status_code == 200


def test_chats_not_read_for_15_minutes_fail(tmp_path):
    r = setup(tmp_path, synced="2026-10-21T14:44:59").get("/health", headers=DETAILS)
    assert (r.status_code, r.get_data(as_text=True)) == (503, "fail chats\n")
    (tmp_path / "b").mkdir()
    assert setup(tmp_path / "b", synced="2026-10-21T14:45:00").get("/health").status_code == 200


def test_both_old_and_never_read_chats(tmp_path):
    assert setup(tmp_path, cycle="2026-10-20T00:00:00", synced=None).get("/health", headers=DETAILS).get_data(as_text=True) == "fail cycle chats\n"


def test_chats_are_not_checked_when_no_account_reads_them(tmp_path):
    assert setup(tmp_path, chats=False, synced=None).get("/health").status_code == 200


def test_live_feed_must_have_a_recent_public_file(tmp_path):
    client = setup(tmp_path)
    feed_root = tmp_path / "feed"
    client.application.config["FEED_ROOT"] = str(feed_root)
    conn = store.connect(client.application.config["DB_PATH"])
    account = connections.list_feed_accounts(conn)[0]
    connections.set_live(conn, account["id"], True, "2026-10-21T14:00:00", "owner")
    conn.close()
    assert client.get("/health", headers=DETAILS).get_data(as_text=True) == "fail feed\n"
    path = feed_root / account["feed_token"] / "avito_feed.xml"
    path.parent.mkdir(parents=True)
    path.write_text("<Ads/>")
    os.utime(path, (UTC_NOW.timestamp(), UTC_NOW.timestamp()))
    assert client.get("/health").status_code == 200
    stale = UTC_NOW.timestamp() - 3 * 3600 - 1
    os.utime(path, (stale, stale))
    assert client.get("/health", headers=DETAILS).get_data(as_text=True) == "fail feed\n"


def test_a_broken_base_is_fail_db_and_nothing_else(tmp_path, monkeypatch):
    client = setup(tmp_path)
    from tires_sync.panel import routes_health

    def broken(conn, now):
        raise sqlite3.OperationalError("database is locked /var/lib/tires-sync/state.db")

    monkeypatch.setattr(routes_health, "problems", broken)
    r = client.get("/health", headers=DETAILS)
    assert (r.status_code, r.get_data(as_text=True)) == (503, "fail db\n")


def test_head_works_for_the_watchdog(tmp_path):
    assert setup(tmp_path).head("/health").status_code == 200


def test_without_the_key_anybody_sees_only_fail(tmp_path):
    client = setup(tmp_path, cycle="2026-10-20T00:00:00", synced=None)
    for headers in ({}, {"X-Health-Key": "wrong"}, {"X-Health-Key": ""}, {"X-Health-Key": KEY + "x"}):
        r = client.get("/health", headers=headers)
        assert (r.status_code, r.get_data(as_text=True)) == (503, "fail\n")
    assert client.get("/health?key=" + KEY).get_data(as_text=True) == "fail\n"                 # never by the address line
    assert client.get("/health", headers=DETAILS).get_data(as_text=True) == "fail cycle chats\n"


def test_no_key_on_the_panel_gives_nobody_the_details(tmp_path):
    client = setup(tmp_path, cycle=None, key="")
    for headers in ({}, {"X-Health-Key": ""}, {"X-Health-Key": KEY}):
        assert client.get("/health", headers=headers).get_data(as_text=True) == "fail\n"
    (tmp_path / "b").mkdir()
    assert setup(tmp_path / "b", key="").get("/health").get_data(as_text=True) == "ok\n"


def test_the_details_are_not_given_by_a_local_address_behind_the_proxy(tmp_path):
    client = setup(tmp_path, cycle=None, TRUST_PROXY=1)                    # PANEL_TRUST_PROXY=1: nginx's X-Forwarded-For is the address
    r = client.get("/health", environ_base={"REMOTE_ADDR": "127.0.0.1"}, headers={"X-Forwarded-For": "127.0.0.1"})
    assert r.get_data(as_text=True) == "fail\n"


def test_the_key_comes_from_panel_env(tmp_path):
    from tires_sync.panel.__main__ import build_app
    env = {"PANEL_PASSWORD_HASH": "x", "PANEL_SECRET_KEY": "y"}
    assert build_app(env, str(tmp_path / "t.db"), "u.xml", "r.txt").config["HEALTH_KEY"] == ""
    assert build_app(dict(env, PANEL_HEALTH_KEY="k1"), str(tmp_path / "t.db"), "u.xml", "r.txt").config["HEALTH_KEY"] == "k1"
