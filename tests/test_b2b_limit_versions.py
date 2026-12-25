"""«Лимит долга» B2B by the levels with «Действует с» (the owner 2026-12-25: «любой параметр — с „Действует с“, историей и отменой»):
versions of the limits with an author and a time, the history «было → стало», «Отменить» the last version not in force yet; the limits saved
before are the first version «действует всегда» — the same sums; the client's limit on a day = the version of that day; the history of the
limit set by hand; the journal of a hand change of a level writes the level as written."""
from __future__ import annotations

import json

import pytest

from panel_helpers import login, post
from test_shop import make_shop, page
from test_b2b_clients import as_user
from test_b2b_program import FORM_ON, NOW, switch_on
from tires_sync import b2b_money as money, b2b_program as bp, store, users

TODAY = NOW[:10]
FUTURE = "2030-01-01"
FORM = {"on": "1", "limit_start": "120000", "limit_partner": "200000", "limit_key": "300000", "limit_flagman": "450000", "since": "2026-12-01"}


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def test_the_saved_limits_are_the_first_version_and_stay(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    store.set_state(conn, money.SETTINGS_KEY, json.dumps({"on": True, "limits": {"start": 100000, "partner": 150000, "key": 300000,
                                                                                  "flagman": 450000}}))
    conn.commit()
    expected = {"start": 100000, "partner": 150000, "key": 300000, "flagman": 450000}
    assert money.settings(conn)["limits"] == expected and money.settings(conn, "2001-01-01")["limits"] == expected
    assert money.settings(conn)["on"] is True
    vs = money.limit_versions(conn)
    assert len(vs) == 1 and vs[0]["from"] == "" and vs[0]["by"] == money.SEED_BY
    assert money.save_settings(conn, dict(FORM, limit_start="100000", limit_partner="170000", limits_from=FUTURE), NOW, "owner", today=TODAY)
    assert money.settings(conn, TODAY)["limits"] == expected                       # a planned version changes nothing now
    assert money.settings(conn, FUTURE)["limits"]["partner"] == 170000
    assert money.limit_versions(conn)[0]["limits"] == expected


def test_the_client_limit_follows_the_version_of_the_day(tmp_path, monkeypatch):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert money.limit_of(conn, "buyer", NOW[:7])["sum"] == 120000                # «Старт» by default
    money.save_settings(conn, dict(FORM, limit_start="130000", limits_from="2027-01-10"), NOW, "owner", today=TODAY)
    monkeypatch.setattr(bp, "_today", lambda: "2027-01-09")
    assert money.limit_of(conn, "buyer", "2027-01")["sum"] == 120000
    monkeypatch.setattr(bp, "_today", lambda: "2027-01-10")
    assert money.limit_of(conn, "buyer", "2027-01")["sum"] == 130000


def test_the_switch_and_the_since_act_at_once_without_a_version(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert money.save_settings(conn, dict(FORM, on=""), NOW, "owner", today=TODAY)
    assert store.get_state(conn, money.LIMITS_KEY) is None and not money.settings(conn)["on"]


def test_the_day_is_checked(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    with pytest.raises(money.MoneyError, match="не раньше сегодняшнего"):
        money.save_settings(conn, dict(FORM, limit_key="310000", limits_from="2026-12-01"), NOW, "owner", today=TODAY)
    assert money.save_settings(conn, dict(FORM, limit_key="310000", limits_from=FUTURE), NOW, "owner", today=TODAY)
    with pytest.raises(money.MoneyError, match="уже запланированы"):
        money.save_settings(conn, dict(FORM, limit_key="320000", limits_from="2029-01-01"), NOW, "owner", today=TODAY)


def test_undo_the_last_version_and_the_history(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert money.limits_undoable(conn, TODAY) is None
    money.save_settings(conn, dict(FORM, limit_key="310000", limits_from=TODAY), NOW, "owner", today=TODAY)
    money.save_settings(conn, dict(FORM, limit_key="310000", limit_flagman="500000", limits_from=FUTURE), NOW, "owner", today=TODAY)
    h = money.limits_history(conn, TODAY)
    assert [r["state"] for r in h["rows"]] == ["future", "current", "old"] and h["planned"]
    assert h["rows"][0]["changes"] == ["«Флагман»: 450 000 → 500 000 ₽"] and h["rows"][0]["can_undo"]
    assert h["rows"][1]["changes"] == ["«Ключевой»: 300 000 → 310 000 ₽"]
    with pytest.raises(money.MoneyError, match="только последнюю"):
        money.undo_limits(conn, 2, NOW, "owner", today=TODAY)
    money.undo_limits(conn, 3, NOW, "owner", today=TODAY)
    assert money.settings(conn, FUTURE)["limits"]["flagman"] == 450000
    money.undo_limits(conn, 2, NOW, "owner", today=TODAY)                          # in force from today: still undoable today
    assert money.settings(conn, TODAY)["limits"]["key"] == 300000 and money.limits_undoable(conn, TODAY) is None
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_credit_limits_undo'").fetchone()[0] == 2


def test_the_limits_of_the_programs_form_take_its_day(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    form = {k: v for k, v in FORM_ON.items() if k != "hand_bonus"}
    typed = money.level_limits_typed(dict(form, limit_partner="210000"), ["start", "partner", "key", "flagman", "new"])
    assert money.save_level_limits(conn, typed, set(), NOW, "owner", form=dict(form, valid_from=FUTURE), today=TODAY)
    assert money.settings(conn, TODAY)["limits"]["partner"] == 200000 and money.settings(conn, FUTURE)["limits"]["partner"] == 210000


def test_the_history_of_the_limit_by_hand(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    money.set_limit(conn, "buyer", "50000", NOW, "owner")
    money.set_limit(conn, "buyer", "", "2026-12-08T10:00:00", "owner")
    assert [(h["was"], h["now"]) for h in money.manual_history(conn, "buyer")] == [(50000, None), (None, 50000)]
    owner = app.test_client()
    login(owner)
    html = page(owner, "/b2b/c/buyer/money")
    assert "История ручного лимита" in html and "data-manual-history" in html


def test_a_hand_change_of_a_removed_level_journals_the_level_as_written(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    conn.execute("UPDATE b2b_program_month SET tier = 'zz' WHERE login = 'buyer'")
    conn.commit()
    bp.set_tier(conn, "buyer", "key", "тест", NOW[:7], NOW, "owner")
    d = json.loads(conn.execute("SELECT detail FROM audit WHERE action = 'b2b_program_tier' ORDER BY id DESC").fetchone()[0])
    assert d["was"] == "zz" and d["now"] == "key"


def test_the_pages_show_the_history_and_undo(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    html = page(owner, "/b2b/settings")
    assert 'name="limits_from"' in html and "История лимитов долга" in html
    today = bp._today()
    assert post(owner, "/b2b/credit", tok, **dict(FORM, limit_key="333000", limits_from=today)).status_code == 302
    assert money.settings(conn, today)["limits"]["key"] == 333000
    html = page(owner, "/b2b/settings")
    assert "/b2b/credit/version/2/undo" in html and "data-limits-undo" in html
    users.add_user(conn, "who", "длинный-пароль-1", NOW, role="partner")
    assert as_user(app, conn, "who").post("/b2b/credit/version/2/undo", data={"csrf": "tok"}).status_code == 403
    assert post(owner, "/b2b/credit/version/2/undo", tok).status_code == 302
    assert money.settings(conn, today)["limits"]["key"] == 300000


def test_the_switch_of_the_modules_works_with_a_planned_version(tmp_path):
    from tires_sync.panel import modules_hub
    app, buyer, conn, _ = make_shop(tmp_path)
    assert money.save_settings(conn, dict(FORM, limit_start="130000", limits_from=FUTURE), NOW, "owner", today=TODAY)
    vs = json.dumps(money.limit_versions(conn))
    with app.test_request_context():
        assert "Лимит долга" in modules_hub.switch(conn, "b2b_credit", False, NOW, NOW, "owner")
        assert not money.settings(conn)["on"]
        modules_hub.switch(conn, "b2b_credit", True, NOW, NOW, "owner")
    assert money.settings(conn)["on"] and json.dumps(money.limit_versions(conn)) == vs   # the versions are not touched


def test_the_undo_journal_names_a_new_level(tmp_path):
    from tires_sync.panel import texts
    app, buyer, conn, _ = make_shop(tmp_path)
    form = {k: v for k, v in FORM_ON.items() if k != "hand_bonus"}
    bp.save_settings(conn, dict(form, name_new="Серебро", from_new="25", orders_new="7", pct_new="3.5", limit_new="250000",
                                valid_from=FUTURE), NOW, "owner", today=TODAY)
    new = [c for c in bp.codes(bp.latest(conn)) if c.startswith("t")][0]
    assert money.save_settings(conn, dict(FORM, **{"limit_" + new: "260000", "limits_from": FUTURE}), NOW, "owner", today=TODAY)
    money.undo_limits(conn, money.latest_limits(conn)["id"], NOW, "owner", TODAY)
    at, author, action, detail = conn.execute("SELECT at, author, action, detail FROM audit WHERE action = 'b2b_credit_limits_undo'").fetchone()
    assert "Серебро" in texts.audit_text({"action": action, "author": author, "detail": json.loads(detail)})


def test_the_undo_of_levels_undoes_the_limits_saved_with_them(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    client = app.test_client()
    tok = login(client)
    form = {k: v for k, v in FORM_ON.items() if k != "hand_bonus"}
    post(client, "/b2b/programs", tok, **dict(form, limit_start="120000", limit_partner="210000", limit_key="300000", limit_flagman="450000",
                                              valid_from=FUTURE))
    lv = bp.latest(conn)
    assert money.settings(conn, FUTURE)["limits"]["partner"] == 210000 and money.latest_limits(conn).get("levels_id") == lv["id"]
    assert "Вместе отменятся лимиты" in page(client, "/b2b/programs")
    post(client, "/b2b/programs/version/%s/undo" % lv["id"], tok)
    assert bp.latest(conn)["id"] != lv["id"] and money.settings(conn, FUTURE)["limits"]["partner"] == 200000
