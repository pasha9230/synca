"""«B2B → Программы»: the levels edited in the panel (the owner 2026-12-25, «админ-панель — всему голова»): add / change / remove a level,
its thresholds and its discount, «Действует с» (versions with an author and a time), the history «было → стало», «Отменить» the last version
not in force yet (or in force from today); the value saved before is the first version «действует всегда» — the prices and the levels as
before byte for byte; a level a client has is never removed; the limit of debt shows every level, a new one takes the limit below."""
from __future__ import annotations

import json

import pytest

from panel_helpers import login, post
from test_shop import make_shop, page, prices
from test_b2b_clients import as_user
from test_b2b_program import FORM_ON, NOW, sell, shop_order, switch_on
from tires_sync import b2b_money as money, b2b_program as bp, store, users
from tires_sync.panel import shop_photos

TODAY = NOW[:10]
FUTURE = "2030-01-01"                     # far ahead of the real clock: «settings(conn)» without a day reads the real today
FORM_DEF = dict(name_start="Старт", name_partner="Партнёр", name_key="Ключевой", name_flagman="Флагман", from_partner="20", from_key="36",
                from_flagman="72", orders_partner="5", orders_key="10", orders_flagman="20", pct_start="1.5", pct_partner="3", pct_key="4",
                pct_flagman="5", first="start", guard_pct="3")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def save(conn, valid_from=TODAY, today=TODAY, **changes):
    form = dict(FORM_DEF, on="1" if bp.enabled(conn) else "", **changes)
    if valid_from is not None:
        form["valid_from"] = valid_from
    return bp.save_settings(conn, form, NOW, "owner", today=today)


def tiers(conn, day=TODAY):
    return [(t["code"], t["name"], t["orders"], t["from"], t["pct"]) for t in bp.settings(conn, day)["tiers"]]


# ---- «до = после» ------------------------------------------------------------------------------------------------------------------

def test_the_saved_value_is_the_first_version_and_the_prices_stay_byte_for_byte(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    old = {"on": True, "tiers": [{"code": "start", "name": "Старт", "from": 0, "orders": 0, "pct": 2.0},
                                 {"code": "partner", "name": "П", "from": 12, "orders": 5, "pct": 3.0},
                                 {"code": "key", "name": "Ключевой", "from": 36, "orders": 10, "pct": 4.0},
                                 {"code": "flagman", "name": "Флагман", "from": 72, "orders": 20, "pct": 5.0}],
           "first": "partner", "guard_pct": 3.0, "hand_bonus": ""}
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (bp.SETTINGS_KEY, json.dumps(old)))
    conn.commit()
    bp.set_models(conn, "buyer", {"sells": "1"}, NOW, "owner")
    page(buyer)
    shop_photos.drain()                                                 # the photos are fetched after the first page: then it stays
    before_settings = bp.settings(conn)
    assert before_settings == {"on": True, "first": "partner", "guard_pct": 3.0, "hand_bonus": "", "tiers": old["tiers"]}   # fixed figures
    p = bp.pricer(conn, "buyer", TODAY)
    assert (p.pct, p.guard_pct, p.tier) == (3.0, 3.0, "partner")
    assert before_settings == bp._legacy(old) and before_settings["first"] == "partner"
    before = page(buyer)
    before_prices = sorted(prices(before))
    assert before_prices
    vs = bp.versions(conn)
    assert len(vs) == 1 and vs[0]["from"] == "" and vs[0]["by"] == bp.SEED_BY
    # a planned version changes nothing now: the page, the prices, the level, the settings
    assert bp.save_settings(conn, dict(bp._form_of(vs[0]), on="1", pct_partner="9", valid_from=FUTURE), NOW, "owner", today=TODAY)
    assert bp.settings(conn) == before_settings and page(buyer) == before and sorted(prices(page(buyer))) == before_prices
    assert len(bp.versions(conn)) == 2 and bp.versions(conn)[0]["tiers"] == old["tiers"]      # the old value is kept as version 1
    assert bp.settings(conn, FUTURE)["tiers"][1]["pct"] == 9.0
    assert json.loads(store.get_state(conn, bp.SETTINGS_KEY))["tiers"] == old["tiers"]         # the old key is not rewritten


def test_an_old_value_of_three_levels_without_orders_reads_as_before(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    old = {"on": False, "tiers": [{"code": "start", "name": "Старт", "from": 0, "pct": 2.0}, {"code": "partner", "name": "П", "from": 12, "pct": 3.0},
                                  {"code": "key", "name": "К", "from": 80, "pct": 4.0}], "first": "partner", "guard_pct": 2.5, "hand_bonus": ""}
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (bp.SETTINGS_KEY, json.dumps(old)))
    conn.commit()
    expected = {"on": False, "first": "partner", "guard_pct": 2.5, "hand_bonus": "",
                "tiers": [{"code": "start", "name": "Старт", "from": 0, "orders": 0, "pct": 2.0},
                          {"code": "partner", "name": "П", "from": 12, "orders": 5, "pct": 3.0},
                          {"code": "key", "name": "К", "from": 80, "orders": 10, "pct": 4.0},
                          {"code": "flagman", "name": "Флагман", "from": 81, "orders": 20, "pct": 5.0}]}
    assert bp.settings(conn) == expected and bp.settings(conn, "2001-01-01") == expected
    assert bp.versions(conn)[0]["tiers"] == expected["tiers"] and bp.versions(conn)[0]["from"] == ""
    assert save(conn, valid_from=FUTURE, pct_key="4.2")                  # the first save keeps the old value as version 1
    assert bp.settings(conn, TODAY) == dict(expected, on=False) and bp.versions(conn)[0]["tiers"] == expected["tiers"]


def test_the_switch_alone_makes_no_version(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert bp.set_on(conn, True, NOW, "owner") and bp.enabled(conn)
    assert store.get_state(conn, bp.VERSIONS_KEY) is None and bp.settings(conn)["tiers"] == bp.DEFAULTS["tiers"]
    assert bp.set_on(conn, False, NOW, "owner") and not bp.enabled(conn)
    assert not bp.set_on(conn, False, NOW, "owner")


# ---- add, change, remove -------------------------------------------------------------------------------------------------------------

def test_a_level_is_added_in_the_order_of_its_thresholds(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert save(conn, name_new="Серебро", orders_new="7", from_new="28", pct_new="3.5")
    assert [c for c, *_ in tiers(conn)] == ["start", "partner", "t5", "key", "flagman"]
    assert ("t5", "Серебро", 7, 28, 3.5) in tiers(conn)
    s = bp.settings(conn, TODAY)
    assert bp.tier_by_count(s, 30) == "t5" and bp.tier_by_count(s, 0, 8) == "t5" and bp.tier_by_count(s, 36) == "key"
    assert bp.step(s, "flagman", 30) == "key" and bp.step(s, "key", 0) == "t5"           # down one step of the new list
    assert save(conn, name_t5="Серебро", orders_t5="7", from_t5="28", pct_t5="3.5", name_new="Платина", orders_new="40", from_new="150", pct_new="6")
    assert tiers(conn)[-1][:2] == ("t6", "Платина")
    keep = dict(name_t5="Серебро", orders_t5="7", from_t5="28", pct_t5="3.5", name_t6="Платина", orders_t6="40", from_t6="150", pct_t6="6")
    with pytest.raises(bp.ProgramError, match="должны расти"):
        save(conn, name_new="Ещё", orders_new="3", from_new="30", pct_new="1", **keep)              # 30 shins but 3 orders < 5 of «Партнёр»
    with pytest.raises(bp.ProgramError, match="название"):
        save(conn, from_new="30", **keep)


def test_a_level_is_changed_and_removed_but_never_the_lowest(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert save(conn, drop_flagman="1", name_key="Золото", pct_key="4.5")
    assert tiers(conn) == [("start", "Старт", 0, 0, 1.5), ("partner", "Партнёр", 5, 20, 3.0), ("key", "Золото", 10, 36, 4.5)]
    with pytest.raises(bp.ProgramError, match="Нижний уровень"):
        save(conn, drop_start="1")
    with pytest.raises(bp.ProgramError, match="первого месяца"):
        save(conn, drop_partner="1", first="partner")
    assert save(conn, name_new="Новый", orders_new="30", from_new="100", pct_new="5")
    assert tiers(conn)[-1][0] == "t5"                                                    # «flagman» is never given again


def test_a_level_a_client_has_is_not_removed(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    bp.set_tier(conn, "buyer", "flagman", "тест", NOW[:7], NOW, "owner")
    with pytest.raises(bp.ProgramError, match="сначала смените уровень у клиентов") as err:
        save(conn, drop_flagman="1")
    assert "«Флагман» — " in str(err.value)
    bp.set_tier(conn, "buyer", "start", "тест", NOW[:7], NOW, "owner")
    bp.set_pin(conn, "buyer", "key", "договор", NOW[:7], NOW, "owner")
    with pytest.raises(bp.ProgramError, match="сначала смените"):
        save(conn, drop_key="1")
    assert save(conn, drop_flagman="1")


def test_the_history_of_a_client_names_a_removed_level(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    save(conn, name_new="Серебро", orders_new="7", from_new="28", pct_new="3.5")
    conn.execute("INSERT INTO b2b_program_month (login, month, kind, tier, count, source, reason, at, author) "
                 "VALUES ('buyer', '2026-10', 'bought', 't5', 30, 'manual', 'x', ?, 'owner')", (NOW,))
    conn.commit()
    save(conn, drop_t5="1")
    assert "t5" not in [c for c, *_ in tiers(conn)]
    assert [h["name"] for h in bp.history(conn, "buyer") if h["month"] == "2026-10"] == ["Серебро"]
    assert bp.tier_name(conn, "zz") == "zz"


# ---- «Действует с», the recount and the price -----------------------------------------------------------------------------------

def test_a_version_acts_from_its_day_the_recount_takes_the_version_of_the_1st(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)                                                       # FORM_ON: partner from 12 tyres, first month «Партнёр»
    sell(conn, shop_order(conn), 15, "2026-12-21")                        # December: 15 tyres
    assert bp.tier_of(conn, "buyer", "2027-01")["code"] == "partner"
    form = dict(FORM_ON, from_partner="20", from_key="30", pct_key="4", valid_from="2027-01-01")
    assert bp.save_settings(conn, form, NOW, "owner", today=TODAY)
    assert bp.settings(conn, "2026-12-31")["tiers"][1]["from"] == 12 and bp.settings(conn, "2027-01-01")["tiers"][1]["from"] == 20
    assert bp.tier_of(conn, "buyer", "2026-12")["code"] == "partner"       # December is not touched
    assert bp.tier_of(conn, "buyer", "2027-01")["code"] == "start"         # by the version of 01.01: 15 < 20, one step down


def test_the_recount_of_a_month_uses_the_version_of_its_first_day(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    sell(conn, shop_order(conn), 40, "2026-12-21")                        # December: 40 tyres → «Ключевой» (from 36)
    assert bp.tier_of(conn, "buyer", "2027-01")["code"] == "key"
    assert bp.save_settings(conn, dict(FORM_ON, from_key="50", from_flagman="72", valid_from="2027-01-01"), NOW, "owner", today=TODAY)
    assert bp.tier_of(conn, "buyer", "2027-01")["code"] == "partner"      # by the version of 01.01: 40 < 50
    assert bp.save_settings(conn, dict(FORM_ON, from_key="50", valid_from="2027-01-02"), NOW, "owner", today=TODAY) is False  # same values


def test_the_day_is_checked(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    with pytest.raises(bp.ProgramError, match="не раньше сегодняшнего"):
        save(conn, valid_from="2026-12-01", pct_key="4.2")
    with pytest.raises(bp.ProgramError, match="укажите дату"):
        save(conn, valid_from="", pct_key="4.2")
    assert save(conn, valid_from=FUTURE, pct_key="4.2")
    with pytest.raises(bp.ProgramError, match="Уже запланирована"):
        save(conn, valid_from="2029-12-31", pct_key="4.4")
    assert bp.settings(conn, TODAY)["tiers"][2]["pct"] == 4.0 and bp.settings(conn, FUTURE)["tiers"][2]["pct"] == 4.2


def test_the_price_takes_the_version_of_today(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    p_before = bp.pricer(conn, "buyer", TODAY)
    save(conn, valid_from=FUTURE, **dict({k: v for k, v in FORM_ON.items() if k not in ("on", "hand_bonus")}, pct_start="10", pct_partner="10"))
    p_now = bp.pricer(conn, "buyer", TODAY)
    assert (p_now.pct, p_now.guard_pct, p_now.tier) == (p_before.pct, p_before.guard_pct, p_before.tier) == (3.0, 3.0, "partner")
    assert bp.pricer(conn, "buyer", FUTURE).pct == 10.0                  # in 2030 (no purchases: «Старт») by the version of that day


# ---- the history and «Отменить» ------------------------------------------------------------------------------------------------------

def test_undo_the_last_version_not_in_force_yet(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert bp.undoable(conn, TODAY) is None                               # the one version: nothing to undo
    save(conn, valid_from=TODAY, pct_key="4.5")                           # in force today: still undoable today
    v2 = bp.undoable(conn, TODAY)
    assert v2 and v2["id"] == 2 and bp.undoable(conn, "2026-12-08") is None   # the next day it acted: only a new version
    save(conn, valid_from=FUTURE, drop_flagman="1", pct_key="4.5")
    hv = bp.history_view(conn, TODAY)
    assert [r["state"] for r in hv["rows"]] == ["future", "current", "old"] and hv["planned"]
    assert hv["rows"][0]["changes"] == ["удалён уровень «Флагман»"] and hv["rows"][0]["can_undo"]
    assert "скидка 4 → 4.5 %" in hv["rows"][1]["changes"][0]
    with pytest.raises(bp.ProgramError, match="только последнюю"):
        bp.undo_version(conn, 2, NOW, "owner", today=TODAY)
    bp.undo_version(conn, 3, NOW, "owner", today=TODAY)
    assert [c for c, *_ in tiers(conn, FUTURE)] == ["start", "partner", "key", "flagman"]
    assert bp.history_view(conn, TODAY)["rows"][0]["state"] == "undone"
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_program_settings_undo'").fetchone()[0] == 1
    bp.undo_version(conn, 2, NOW, "owner", today=TODAY)                    # now the last live one, from today
    assert bp.settings(conn, TODAY)["tiers"][2]["pct"] == 4.0 and bp.undoable(conn, TODAY) is None


def test_undo_never_takes_away_a_level_a_client_has(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    save(conn, **dict({k: v for k, v in FORM_ON.items() if k not in ("on", "hand_bonus")}, name_new="Серебро", orders_new="7",
                      from_new="28", pct_new="3.5"))
    bp.set_tier(conn, "buyer", "t5", "тест", NOW[:7], NOW, "owner")
    with pytest.raises(bp.ProgramError, match="сначала смените"):
        bp.undo_version(conn, bp.undoable(conn, TODAY)["id"], NOW, "owner", today=TODAY)


# ---- the limit of debt ----------------------------------------------------------------------------------------------------------------

def test_a_new_level_takes_the_limit_of_the_level_below_and_the_old_limits_stay(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    save(conn, name_new="Серебро", orders_new="7", from_new="28", pct_new="3.5")
    rows = {r["code"]: r for r in money.limit_rows(conn)}
    assert [r["code"] for r in money.limit_rows(conn)] == ["start", "partner", "t5", "key", "flagman"]
    assert rows["t5"]["sum"] == rows["partner"]["sum"] == 200000 and not rows["t5"]["own"] and rows["t5"]["from_name"] == "Партнёр"
    form = {"on": "", "limit_start": "120000", "limit_partner": "200000", "limit_t5": "", "limit_key": "300000", "limit_flagman": "450000"}
    assert not money.save_settings(conn, form, NOW, "owner")              # empty for the new one: nothing changed
    assert money.save_settings(conn, dict(form, limit_t5="250000"), NOW, "owner")
    assert money.settings(conn)["limits"] == {"start": 120000, "partner": 200000, "key": 300000, "flagman": 450000, "t5": 250000}
    with pytest.raises(money.MoneyError):
        money.save_settings(conn, dict(form, limit_partner=""), NOW, "owner")    # the first four keep a sum


# ---- the pages ----------------------------------------------------------------------------------------------------------------------

def test_the_owner_adds_a_level_on_the_page_and_undoes_it(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    html = page(owner, "/b2b/programs")
    assert "data-tier-new" in html and "История изменений уровней" in html and 'name="valid_from"' in html
    today = bp._today()
    assert post(owner, "/b2b/programs", tok, **dict(FORM_DEF, name_new="Серебро", orders_new="7", from_new="28", pct_new="3.5",
                                                    valid_from=today)).status_code == 302
    assert "t5" in bp.codes(bp.settings(conn, today))
    assert money.settings(conn)["limits"]["t5"] == 200000                 # the field empty: the limit of «Партнёр», written as its own
    assert post(owner, "/b2b/programs", tok, **dict(FORM_DEF, name_t5="Серебро", orders_t5="7", from_t5="28", pct_t5="3.5",
                                                    limit_t5="250000", limit_key="", valid_from=today)).status_code == 302
    assert money.settings(conn)["limits"]["t5"] == 250000 and money.settings(conn)["limits"]["key"] == 300000
    assert post(owner, "/b2b/programs", tok, **dict(FORM_DEF, name_t5="Серебро", orders_t5="7", from_t5="28", pct_t5="3.5",
                                                    limit_t5="abc", valid_from=today)).status_code == 302
    assert money.settings(conn)["limits"]["t5"] == 250000
    html = page(owner, "/b2b/programs")
    assert "добавлен уровень Серебро" in html and "data-levels-undo" in html and "/b2b/programs/version/2/undo" in html
    assert 'name="limit_t5" value="250000"' in html and "data-limit-new" in html
    settings_html = page(owner, "/b2b/settings")
    assert 'name="limit_t5" value="250000"' in settings_html
    assert post(owner, "/b2b/programs/version/2/undo", tok).status_code == 302
    assert "t5" not in bp.codes(bp.settings(conn, today))


def test_the_partner_cannot_undo(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    save(conn, valid_from=FUTURE, pct_key="4.5")
    users.add_user(conn, "who", "длинный-пароль-1", NOW, role="partner")
    other = as_user(app, conn, "who")
    assert other.post("/b2b/programs/version/2/undo", data={"csrf": "tok"}).status_code == 403
    assert bp.settings(conn, FUTURE)["tiers"][2]["pct"] == 4.5


# ---- review 2026-12-25: a level removed by a dated version, the order of the limits ---------------------------------------------------

def test_a_removed_level_acts_as_the_nearest_below_for_the_price_the_limit_and_the_step(tmp_path, monkeypatch):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)                                                       # FORM_ON: partner 12/5, key 36/10, flagman 72/20
    form = {k: v for k, v in FORM_ON.items() if k not in ("hand_bonus",)}
    assert bp.save_settings(conn, dict(form, drop_flagman="1", valid_from="2027-01-15"), NOW, "owner", today=TODAY)  # December: nobody has it
    sell(conn, shop_order(conn), 80, "2026-12-21")                        # then December: 80 tyres
    bp.recount(conn, "2027-01", "2027-01-01T00:05:00")                    # by the version of 01.01: «Флагман»
    assert bp.tier_of(conn, "buyer", "2027-01", bp.settings(conn, "2027-01-14"))["code"] == "flagman"
    mid = bp.tier_of(conn, "buyer", "2027-01", bp.settings(conn, "2027-01-15"))
    assert (mid["code"], mid["name"], mid["pct"], mid["written"]) == ("key", "Ключевой", 4.0, "flagman")
    assert bp.history(conn, "buyer")[0]["name"] == "Флагман"              # the client's history keeps what was written
    monkeypatch.setattr(bp, "_today", lambda: "2027-01-16")
    assert bp.pricer(conn, "buyer", "2027-01-16").pct == 4.0
    lim = money.limit_of(conn, "buyer", "2027-01")
    assert (lim["level"], lim["sum"]) == ("key", 300000)
    assert bp.tier_of(conn, "buyer", "2027-02")["code"] == "partner"      # January: nothing bought — one step down from «Ключевой»
    s = bp.settings(conn, "2027-01-15")
    assert bp.resolve(conn, s, "flagman") == "key" and bp.resolve(conn, bp.settings(conn, TODAY), "flagman") == "flagman"


def test_a_removed_level_in_the_middle_resolves_by_its_thresholds(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    save(conn, valid_from=FUTURE, drop_key="1")
    assert bp.resolve(conn, bp.settings(conn, FUTURE), "key") == "partner" and bp.resolve(conn, bp.settings(conn, FUTURE), "zz") == "start"


def test_the_levels_of_a_planned_version_go_by_their_thresholds_for_the_limit(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    save(conn, valid_from=FUTURE, name_new="Серебро", orders_new="7", from_new="25", pct_new="3.5")
    rows = money.limit_rows(conn)
    assert [r["code"] for r in rows] == ["start", "partner", "t5", "key", "flagman"]
    t5 = [r for r in rows if r["code"] == "t5"][0]
    assert (t5["sum"], t5["from_name"]) == (200000, "Партнёр")
    assert [t["code"] for t in bp.all_tiers(conn, TODAY)] == ["start", "partner", "t5", "key", "flagman"]
