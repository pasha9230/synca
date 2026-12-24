"""«Настройки → История → Состояние системы» (the owner 2026-12-24): the checks of /health line by line with the reason and the time, the
background exchanges the panel already records, the journal of failures and recoveries (the turns of the checks are written once); the
owner and the partner only; a red card on «Главная → Что сделать»; found by Ctrl+K."""
from __future__ import annotations

import calendar
import json
from datetime import datetime

import pytest

from panel_helpers import login, make_app
from tires_sync import connections, store, users

UTC_NOW = datetime(2026, 10, 21, 12, 0, 0)                  # 15:00 in Moscow
EPOCH = calendar.timegm(UTC_NOW.timetuple())


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def world(tmp_path, cycle="2026-10-21T11:00:00", synced="2026-10-21T14:50:00"):
    clock = {"now": UTC_NOW}
    app = make_app(tmp_path, NOW=lambda: clock["now"])
    conn = store.connect(app.config["DB_PATH"])
    account = connections.create_account(conn, "Основной", "2026-10-10T12:00:00", "owner")
    connections.set_modes(conn, account, True, True, "2026-10-10T12:00:00", "owner")
    if cycle:
        store.save_run(conn, cycle, True, "sha", "{}", account)
    conn.execute("INSERT INTO avito_chat (account_id, chat_id, synced_at) VALUES (?, 'c1', ?)", (account, synced))
    # an outside service in a pause, a failing order of the Google table, a failed event of the site: data of every kind
    store.set_state(conn, "service_health:avito", json.dumps({"fails": 6, "series_at": 1.0, "open_until": EPOCH + 600,
                                                              "trial_at": 0.0, "alerted": True, "last_error": "HTTP 502",
                                                              "last_error_at": EPOCH - 60}))
    conn.execute("INSERT INTO site_outbox (event_id, type, body, created_at, next_at, status, last_error, done_at) "
                 "VALUES ('e1', 'order', '{}', '2026-10-21T10:00:00', '2026-10-21T10:00:00', 'failed', 'HTTP 500 от сайта', '2026-10-21T11:00:00')")
    store.write_audit(conn, "2026-10-21T09:00:00", "system", "alert", {"text": "Tires Sync: выгрузка поставщика не скачалась"})
    store.write_audit(conn, "2026-10-01T09:00:00", "system", "alert", {"text": "старый сбой месяц назад"})
    conn.commit()
    conn.close()
    c = app.test_client()
    login(c)
    return app, c, clock


def as_role(app, name, role):
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, name, "длинный-пароль-1", "2026-10-01T10:00:00", role=role)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = name, store.get_session_epoch(conn, name), "tok"
    conn.close()
    return c


def journal_rows(app, action):
    conn = store.connect(app.config["DB_PATH"])
    rows = conn.execute("SELECT detail FROM audit WHERE action = ? ORDER BY id", (action,)).fetchall()
    conn.close()
    return [json.loads(r[0]) for r in rows]


def test_all_fine_now_and_the_exchanges_and_the_journal_on_real_data(tmp_path):
    app, c, _ = world(tmp_path)
    r = c.get("/history/system")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Сбоев: 1" in html and "Состояние системы" in html             # the paused Avito: as the home card
    assert "Часовой цикл обновления" in html and "последний раз 21.10 14:00 МСК" in html              # 11:00 UTC = 14:00 МСК
    assert "Чаты Авито читаются" in html and "последний раз 21.10 14:50 МСК" in html                  # synced_at is Moscow time already
    assert "пауза до" in html and "HTTP 502" in html                                                   # the outside service in a pause
    assert "HTTP 500 от сайта" in html and "Передача на сайт" in html
    assert "Google-таблица заказов" in html and "не подключена" in html
    assert "выгрузка поставщика не скачалась" in html and "старый сбой месяц назад" not in html      # 7 days only
    assert "&lt;built-in method" not in html and "<built-in method" not in html


def test_a_failure_is_shown_with_its_reason_and_since_when_and_written_once(tmp_path):
    app, c, clock = world(tmp_path, cycle="2026-10-21T09:00:00")                                       # 3 hours ago: over the 2 hours
    html = c.get("/history/system").get_data(as_text=True)
    assert "Сбоев: 2" in html and "сбой с 21.10 14:00 МСК" in html and "последний раз 21.10 12:00" in html
    c.get("/history/system")
    assert c.get("/health").status_code == 503
    fails = journal_rows(app, "health_fail")
    assert len(fails) == 1 and fails[0]["check"] == "cycle" and "Часовой цикл" in fails[0]["text"]  # once, whoever saw it first
    assert "Часовой цикл обновления: цены, остатки и фиды пересчитываются — сбой" in c.get("/history/system?f=fail").get_data(as_text=True)
    conn = store.connect(app.config["DB_PATH"])
    store.save_run(conn, "2026-10-21T11:30:00", True, "sha", "{}", 1)
    conn.close()
    assert c.get("/health").status_code == 200                                                         # the watchdog's look writes the turn
    oks = journal_rows(app, "health_ok")
    assert len(oks) == 1 and oks[0]["check"] == "cycle" and "снова работает" in oks[0]["text"]
    html = c.get("/history/system").get_data(as_text=True)
    assert "Сбоев: 1" in html and "Восстановлено" in html and len(journal_rows(app, "health_ok")) == 1


def test_the_watchdog_answer_is_unchanged(tmp_path):
    app, c, _ = world(tmp_path, synced="2026-10-21T14:00:00")
    anonymous = app.test_client()
    r = anonymous.get("/health")
    assert (r.status_code, r.get_data(as_text=True)) == (503, "fail\n")


def test_the_owner_and_the_partner_only(tmp_path):
    app, c, _ = world(tmp_path)
    assert as_role(app, "partner1", "partner").get("/history/system").status_code == 200
    for name, role in (("viewer1", "viewer"), ("chats1", "chats")):
        r = as_role(app, name, role).get("/history/system")
        assert r.status_code in (302, 403), role
    assert app.test_client().get("/history/system").status_code == 302                                # no login: to the sign-in


def test_a_red_card_on_the_home_page_and_the_search(tmp_path):
    app, c, _ = world(tmp_path, cycle="2026-10-21T09:00:00")
    html = c.get("/").get_data(as_text=True)
    assert 'data-todo="system"' in html and "/history/system" in html
    for word in ("состояние", "сбой", "журнал", "логи"):
        found = c.get("/search.json?q=" + word).get_data(as_text=True)
        assert "/history/system" in found, word
    (tmp_path / "fine").mkdir()
    app2, c2, _ = world(tmp_path / "fine")
    conn = store.connect(app2.config["DB_PATH"])
    store.set_state(conn, "service_health:avito", "{}")                                                # no service in a pause
    conn.close()
    assert 'data-todo="system"' not in c2.get("/").get_data(as_text=True)
