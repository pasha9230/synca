"""«Настройки → Каналы продаж» (channels.py, routes_channels; the owner 2026-12-07, plans/2026-12-07-channel-terms-plan.md).

The move is 1:1: the account's delta and its markups of brands become dated corrections «с самого начала», and the feed's prices, the
feed's ads and the catalog of the site are the same before and after. Then: blocks «Как общие» / «Своё» narrow a channel only (the
general exclusion above, «На ОТХ» stays), corrections per brand × season × size with «Действует с», cancel and history, the price of the
site (as general / as an Avito account / own), and the pages: every save through «было → станет», a big cut only with its own tick."""
from __future__ import annotations

import dataclasses
import json
import re
from datetime import timedelta

import pytest

from helpers import make_offer, make_settings
from panel_helpers import login, make_app, post
from test_account_brands import NOW, REF, TODAY, feed, prepared, two_brands
from tires_sync import channels, connections, cycle, filters, oth_stock, pricing, publishing, site_catalog, store, users
from tires_sync.models import Season
from tires_sync.settings_store import active_settings

PRICED = {"IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28}, "IKON TYRES|summer": {"pct_small": 2.0, "pct_large": 3.0},
          "PIRELLI|winter": {"pct_small": -5.85, "pct_large": -6.2}, "S2:PIRELLI|winter": {"pct_small": 1.0, "pct_large": 1.5}}


def old_effective_pricing(settings, delta, brand_delta):
    """connections.effective_settings of master before the channels (2026-12-07), its prices only, as it was written."""
    if not (delta or brand_delta):
        return settings.pricing

    def total(key):
        value = delta + brand_delta.get(connections._clean_brand(key[0]), 0.0)
        return round(max(-10.0, min(10.0, value)), 4)
    return {key: dataclasses.replace(rule, pct_small=rule.pct_small + total(key), pct_large=rule.pct_large + total(key))
            for key, rule in settings.pricing.items()}


def legacy(conn, account_id, delta=None, brands=None, off=()):
    """Write the old fields as the code of before kept them, and forget the move (it runs again at the next start)."""
    if delta is not None:
        conn.execute("UPDATE account SET price_delta = ? WHERE id = ?", (delta, account_id))
    if brands is not None:
        config = connections.get_config(conn, "avito", account_id)
        config["brand_delta"] = brands
        connections.set_config(conn, "avito", account_id, config, NOW, "owner")
    for key in off:
        conn.execute("INSERT INTO account_brand_off (account_id, brand_key) VALUES (?,?)", (account_id, key))
    conn.execute("DELETE FROM app_state WHERE key = ?", (channels.MOVED_KEY,))
    conn.execute("DELETE FROM channel_markup")
    conn.execute("DELETE FROM channel_off")
    conn.commit()


# --- the move: the feed, its prices and the site the same before and after ----------------------------------------------------------

@pytest.mark.parametrize("delta,brands", [(0.0, {}), (1.5, {}), (0.0, {"PIRELLI": -2.0}), (2.0, {"IKON TYRES": 9.5, "PIRELLI": -1.25}),
                                          (-7.0, {"PIRELLI": -6.0})])
def test_the_move_keeps_every_price_of_every_account(tmp_path, delta, brands):
    conn = prepared(tmp_path, accounts=2, pricing=PRICED)
    legacy(conn, 1, delta=delta, brands=brands)
    legacy(conn, 2, delta=-delta, brands={k: -v for k, v in brands.items()})
    general = active_settings(conn)
    expected = {1: old_effective_pricing(general, delta, brands), 2: old_effective_pricing(general, -delta, {k: -v for k, v in brands.items()})}
    store.connect(tmp_path / "t.db").close()                                  # the start of the new code: the move, once
    assert store.get_state(conn, channels.MOVED_KEY)
    offers = [make_offer(goods_id=str(i), brand_key=b, season=s, diameter=d, base_price=4321.0 + i)
              for i, (b, s, d) in enumerate([("IKON TYRES", Season.WINTER, 16), ("IKON TYRES", Season.WINTER, 19),
                                             ("IKON TYRES", Season.SUMMER, 17), ("PIRELLI", Season.WINTER, 18), ("S2:PIRELLI", Season.WINTER, 15)])]
    for account_id in (1, 2):
        eff = connections.effective_settings(conn, account_id, general)
        assert eff.pricing == expected[account_id]
        assert [pricing.position_price(o, eff) for o in offers] == \
            [pricing.position_price(o, dataclasses.replace(general, pricing=expected[account_id])) for o in offers]
    assert connections.get_account_pricing(conn, 1)["delta"] == delta and connections.get_brand_deltas(conn, 1) == {k: v for k, v in brands.items() if v}
    history = channels.history(conn, "avito:1", "2026-12-07")
    assert all(h["moved"] and h["author"] == "перенос" for h in history)
    store.connect(tmp_path / "t.db").close()                                  # once: a second start moves nothing again
    assert len(channels.history(conn, "avito:1", "2026-12-07")) == len(history)


def test_the_move_keeps_the_feed_of_every_account_ad_for_ad(tmp_path):
    conn = prepared(tmp_path, accounts=2, pricing={"IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28},
                                                   "PIRELLI|winter": {"pct_small": -5.85, "pct_large": -6.2}})
    connections.set_account_pricing(conn, 2, 1.5, None, NOW, "owner")
    connections.set_brand_deltas(conn, 2, {"PIRELLI": -2.0}, NOW, "owner")
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    before = {a: feed(tmp_path, conn, a) for a in (1, 2)}
    legacy(conn, 2, delta=1.5, brands={"PIRELLI": -2.0}, off=())                # the base as the code of before left it
    store.connect(tmp_path / "t.db").close()
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    assert {a: feed(tmp_path, conn, a) for a in (1, 2)} == before
    assert re.findall(r"<Price>(\d+)</Price>", before[1]) != re.findall(r"<Price>(\d+)</Price>", before[2])   # the corrections are on


def test_the_move_takes_the_tab_brands_of_before(tmp_path):
    conn = prepared(tmp_path, accounts=2)
    legacy(conn, 2, off=["PIRELLI"])
    store.connect(tmp_path / "t.db").close()
    assert channels.offs(conn, "avito:2")["brands"] == {"PIRELLI"}
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    assert feed(tmp_path, conn, 1).count("<Id>") == 6 and feed(tmp_path, conn, 2).count("<Id>") == 3


def test_nothing_set_leaves_the_settings_the_very_same_object(tmp_path):
    conn = prepared(tmp_path)
    general = active_settings(conn)
    eff = connections.effective_settings(conn, 1, general)
    assert eff.pricing is general.pricing and eff.excluded_brands == general.excluded_brands and eff.channel_off == frozenset()


# --- «Что выгружать» ------------------------------------------------------------------------------------------------------------------

def test_a_block_narrows_one_channel_only_and_oth_stays(tmp_path):
    conn = prepared(tmp_path, accounts=2)
    channels.set_offs(conn, "avito:2", {"radii": {"16"}}, NOW, "owner")
    eff = connections.effective_settings(conn, 2, active_settings(conn))
    assert filters.exclusion_reason(make_offer(diameter=16), eff) == "channel_excluded"
    assert filters.exclusion_reason(make_offer(diameter=16), eff, on_oth=True) is None          # at the point already
    assert filters.exclusion_reason(make_offer(diameter=17), eff) is None
    assert connections.effective_settings(conn, 2, active_settings(conn), account_brands=False).channel_off == frozenset()
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    assert feed(tmp_path, conn, 1).count("<Id>") == 6
    two = tmp_path / "feed" / connections.get_account(conn, 2)["feed_token"] / "next" / "avito_feed.xml"
    assert not two.exists() or two.read_text(encoding="utf-8").count("<Id>") == 0                  # all of them R16


@pytest.mark.parametrize("block,value,offer", [
    ("seasons", "winter", dict()), ("studs", "studded", dict(studded=True)), ("cars", "C", dict(car_type="C")),
    ("suppliers", "2", dict(goods_id="s2-1"))])
def test_every_block(block, value, offer):
    marks = channels.tokens({block: {value}})
    assert channels.blocked(make_offer(**offer), marks)
    assert not channels.blocked(make_offer(season=Season.SUMMER), channels.tokens({"seasons": {"winter"}}))
    assert not channels.blocked(make_offer(studded=False), channels.tokens({"studs": {"studded"}}))


def test_a_published_position_of_a_switched_off_season_goes_in_the_next_cycle_unguarded(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    cycle.run_for_accounts(conn, two_brands(4), REF, TODAY, tmp_path / "feed")
    publishing.publish_live_accounts(conn, tmp_path / "feed")
    channels.set_offs(conn, "avito:1", {"seasons": {"summer"}, "suppliers": {"2"}}, NOW, "owner")
    cycle.run_for_accounts(conn, two_brands(4), REF, TODAY + timedelta(days=1), tmp_path / "feed")
    assert feed(tmp_path, conn, 1).count("<Id>") == 8                         # winter, the first supplier: nothing goes
    from tires_sync.decide import SETTINGS_DRIVEN
    assert "channel_excluded" in SETTINGS_DRIVEN                              # the owner's own switch: not the mass-removal guard's


def test_set_offs_journals_and_the_brands_keep_their_journal(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    said = channels.set_offs(conn, "avito:1", {"brands": {"PIRELLI"}, "seasons": {"summer"}}, NOW, "boss")
    assert len(said) == 2
    assert conn.execute("SELECT detail FROM audit WHERE action = 'account_brands'").fetchone()
    detail = json.loads(conn.execute("SELECT detail FROM audit WHERE action = 'channel_export'").fetchone()[0])
    assert detail == {"channel": "avito:1", "block": "seasons", "off": ["summer"], "on": []}
    assert conn.execute("SELECT brand_key FROM account_brand_off").fetchall() == [("PIRELLI",)]     # kept for a rollback


# --- «Цены и наценки» -----------------------------------------------------------------------------------------------------------------

def test_cells_add_up_never_past_ten_points():
    marks = {channels.ALL: 1.0, ("PIRELLI", "*", "*"): 2.0, ("PIRELLI", "winter", "large"): 0.5}
    assert channels.delta_of(marks, "PIRELLI", "winter", "small") == 3.0
    assert channels.delta_of(marks, "S2:PIRELLI", "winter", "large") == 3.5
    assert channels.delta_of(marks, "IKON TYRES", "winter", "large") == 1.0
    assert channels.delta_of({channels.ALL: 8.0, ("X", "*", "*"): 9.0}, "X", "summer", "small") == 10.0
    s = make_settings(pricing={"IKON TYRES|winter": {"pct_small": 1.0, "pct_large": 1.0}, "PIRELLI|winter": {"pct_small": -5.0, "pct_large": -6.0}})
    p = channels.priced(s, marks).pricing[("PIRELLI", Season.WINTER)]
    assert (p.pct_small, p.pct_large) == (-2.0, -2.5)
    with pytest.raises(ValueError):
        channels.check_value(10.5)


def test_valid_from_cancel_and_history(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    channel = "avito:1"
    assert channels.set_marks(conn, channel, {("PIRELLI", "winter", "small"): 1.5}, "", "2026-12-07", NOW, "owner") == 1
    assert channels.set_marks(conn, channel, {("PIRELLI", "winter", "small"): 2.5}, "2026-12-10", "2026-12-07", NOW, "owner") == 1
    assert channels.marks_on(conn, channel, "2026-12-09") == {("PIRELLI", "winter", "small"): 1.5}
    assert channels.marks_on(conn, channel, "2026-12-10") == {("PIRELLI", "winter", "small"): 2.5}
    plan = channels.planned(conn, channel, "2026-12-07")
    assert len(plan) == 1
    hist = channels.history(conn, channel, "2026-12-07")
    assert [(h["was"], h["delta"], h["status"]) for h in hist] == [(1.5, 2.5, "planned"), (0.0, 1.5, "done")]
    channels.cancel(conn, plan[0]["id"], "2026-12-07", NOW, "owner")
    assert channels.marks_on(conn, channel, "2026-12-11") == {("PIRELLI", "winter", "small"): 1.5}
    with pytest.raises(ValueError):
        channels.cancel(conn, plan[0]["id"], "2026-12-07", NOW, "owner")
    assert channels.set_marks(conn, channel, {("PIRELLI", "winter", "small"): 1.5}, "", "2026-12-07", NOW, "owner") == 0   # unchanged


def test_the_old_forms_write_the_corrections_and_keep_the_old_fields(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    connections.set_account_pricing(conn, 1, 2.0, 5, NOW, "owner")
    connections.set_brand_deltas(conn, 1, {"Pirelli": -1.0}, NOW, "owner")
    assert channels.marks_on(conn, "avito:1") == {channels.ALL: 2.0, ("PIRELLI", "*", "*"): -1.0}
    assert conn.execute("SELECT price_delta, min_stock FROM account WHERE id = 1").fetchone() == (2.0, 5)
    assert connections.get_config(conn, "avito", 1)["brand_delta"] == {"PIRELLI": -1.0}
    connections.set_brand_deltas(conn, 1, {}, NOW, "owner")
    assert channels.marks_on(conn, "avito:1") == {channels.ALL: 2.0}


# --- the site -------------------------------------------------------------------------------------------------------------------------

def site_offers():
    return [make_offer(goods_id="1"), make_offer(goods_id="2", brand_key="PIRELLI", brand_raw="Pirelli", diameter=18),
            make_offer(goods_id="3", brand_key="PIRELLI", brand_raw="Pirelli", season=Season.SUMMER),
            make_offer(goods_id="4", diameter=14), make_offer(goods_id="5", car_type="LT"), make_offer(goods_id="s2-6")]


def old_site(conn, offers, settings):
    """site_catalog.build of master before the channels: the general exclusions and the general price."""
    out = {}
    for o in offers:
        if filters.exclusion_reason(o, settings, on_oth=False):
            continue
        price = pricing.position_price(o, settings)
        if price and price > 0 and o.stock >= 2:
            out[o.goods_id] = price
    return out


def site_world(tmp_path, monkeypatch):
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    conn = prepared(tmp_path, accounts=2, pricing=PRICED)
    return conn, active_settings(conn)


def built(conn, settings, **kw):
    return {g: t["offer"]["price"] for g, (t, _i) in site_catalog.build(conn, site_offers(), settings, None, None, "2026-12-07", **kw).items()}


def test_the_site_is_as_before_by_default_whatever_the_accounts_do(tmp_path, monkeypatch):
    conn, settings = site_world(tmp_path, monkeypatch)
    expected = old_site(conn, site_offers(), settings)
    assert built(conn, settings) == expected and expected
    connections.set_account_pricing(conn, 1, 3.0, None, NOW, "owner")
    channels.set_offs(conn, "avito:1", {"brands": {"PIRELLI"}}, NOW, "owner")
    assert built(conn, settings) == expected                                  # the accounts never move the site


def test_the_price_of_the_site_as_an_account_or_its_own(tmp_path, monkeypatch):
    conn, settings = site_world(tmp_path, monkeypatch)
    general = built(conn, settings)
    connections.set_account_pricing(conn, 2, 3.0, None, NOW, "owner")
    channels.set_site_price_mode(conn, "avito:2", NOW, "owner")
    as_two = built(conn, settings)
    assert set(as_two) == set(general) and all(as_two[g] > general[g] for g in general)
    channels.set_site_price_mode(conn, "own", NOW, "owner")
    assert built(conn, settings) == general                                   # no own corrections yet
    channels.set_marks(conn, "site", {("PIRELLI", "winter", "large"): -2.0}, "", channels.moscow_day(), NOW, "owner")
    own = built(conn, settings)
    assert own["2"] < general["2"] and own["1"] == general["1"]
    assert channels.site_price_mode(conn) == "own"
    channels.set_site_price_mode(conn, "avito:99", NOW, "owner")
    assert channels.site_price_mode(conn) == "general"                        # an account that is gone: as general


def test_the_site_blocks_and_the_choice_of_pr_198(tmp_path, monkeypatch):
    conn, settings = site_world(tmp_path, monkeypatch)
    general = built(conn, settings)
    store.set_state(conn, "site_catalog_filter", json.dumps({"mode": "own", "brands": ["IKON TYRES"], "seasons": ["winter"],
                                                              "studs": ["plain", "studded"], "radii": [16, 18], "car_types": [""],
                                                              "suppliers": [1]}))
    assert sorted(built(conn, settings)) == ["1"]                             # read as blocks until the site's blocks are saved
    channels.set_offs(conn, "site", {"seasons": {"summer"}}, NOW, "owner")
    assert sorted(built(conn, settings)) == sorted(g for g in general if g != "3")


# --- the pages ------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    connections.create_account(conn, "Второй", NOW, "owner")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    return app, client, tok, conn


def test_the_list_and_the_channel_pages_open(panel):
    app, client, tok, conn = panel
    html = client.get("/settings/channels").get_data(as_text=True)
    assert 'data-channel="avito-1"' in html and 'data-channel="site"' in html and "Чем отличаются каналы" in html
    for key in ("avito-1", "avito-2", "site"):
        for tab in ("export", "prices", "history"):
            r = client.get("/settings/channels/%s?tab=%s" % (key, tab))
            assert r.status_code == 200, (key, tab)
    page = client.get("/settings/channels/avito-1").get_data(as_text=True)       # «Бренды и условия» first since 2026-12-08
    assert 'name="t_on" value="PIRELLI" checked' in page
    assert 'name="m_seasons" value="general" checked' in client.get("/settings/channels/avito-1?tab=export").get_data(as_text=True)
    prices = client.get("/settings/channels/avito-1?tab=prices").get_data(as_text=True)
    assert 'class="table-x"' in prices and 'name="all"' in prices and 'type="date" name="valid_from"' in prices
    assert client.get("/settings/channels/avito-77").status_code == 404
    assert "Каналы продаж" in client.get("/settings/brands", follow_redirects=True).get_data(as_text=True)


def test_export_goes_through_the_window_and_saves_once(panel):
    app, client, tok, conn = panel
    form = dict(m_brands="own", v_brands=["IKON TYRES"])
    r = post(client, "/settings/channels/avito-1/export", tok, do="preview", **form)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "data-was-will" in html and "Не удалось посчитать" not in html
    assert channels.offs(conn, "avito:1")["brands"] == set()
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)
    r = post(client, "/settings/channels/avito-1/export", tok, do="save", seen="0000", **form)   # other boxes than the window's: asked again
    assert r.status_code == 200 and channels.offs(conn, "avito:1")["brands"] == set()
    r = post(client, "/settings/channels/avito-1/export", tok, do="save", seen=seen, **form)
    if r.status_code == 200:                                                  # a big cut: only with its own tick
        assert "Понимаю" in r.get_data(as_text=True) and channels.offs(conn, "avito:1")["brands"] == set()
        r = post(client, "/settings/channels/avito-1/export", tok, do="save", seen=seen, ack="1", **form)
    assert r.status_code == 302 and channels.offs(conn, "avito:1")["brands"] == {"PIRELLI"} and channels.offs(conn, "avito:2")["brands"] == set()
    r = post(client, "/settings/channels/avito-1/export", tok, do="preview", m_brands="general")
    assert "data-was-will" in r.get_data(as_text=True)


def test_prices_planned_and_cancelled_from_the_page(panel):
    app, client, tok, conn = panel
    from datetime import date
    store_day = channels.moscow_day()
    later = (date.fromisoformat(store_day) + timedelta(days=3)).isoformat()
    form = {"all": "1,5", "valid_from": later}
    r = post(client, "/settings/channels/avito-2/prices", tok, do="preview", **form)
    html = r.get_data(as_text=True)
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)
    r = post(client, "/settings/channels/avito-2/prices", tok, do="save", seen=seen, **form)
    assert r.status_code == 302
    assert channels.marks_on(conn, "avito:2") == {} and channels.marks_on(conn, "avito:2", later) == {channels.ALL: 1.5}
    page = client.get("/settings/channels/avito-2?tab=prices").get_data(as_text=True)
    row_id = channels.planned(conn, "avito:2", store_day)[0]["id"]
    assert "Запланировано" in page and "/plan/%d/cancel" % row_id in page
    assert post(client, "/settings/channels/avito-1/plan/%d/cancel" % row_id, tok).status_code == 404     # another channel's
    post(client, "/settings/channels/avito-2/plan/%d/cancel" % row_id, tok)
    assert channels.marks_on(conn, "avito:2", later) == {}
    r = post(client, "/settings/channels/avito-2/prices", tok, do="preview", all="12")
    assert "от −10 до +10" in r.get_data(as_text=True)
    hist = client.get("/settings/channels/avito-2?tab=history").get_data(as_text=True)
    assert "отменено" in hist


def test_the_site_price_mode_from_the_page(panel):
    app, client, tok, conn = panel
    r = post(client, "/settings/channels/site/prices", tok, do="preview", price_mode="avito:1")
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', r.get_data(as_text=True)).group(1)
    assert post(client, "/settings/channels/site/prices", tok, do="save", seen=seen, price_mode="avito:1").status_code == 302
    assert channels.site_price_mode(conn) == "avito:1"


def test_the_partner_looks_and_the_administrator_changes(panel):
    app, client, tok, conn = panel
    users.add_user(conn, "zaman", "pw-pw-pw-pw", NOW, role="partner", display_name="Заман")
    zaman = app.test_client()
    with zaman.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zaman", store.get_session_epoch(conn, "zaman"), "tok"
    page = zaman.get("/settings/channels/avito-1?tab=prices")
    assert page.status_code == 200 and "ro-form" in page.get_data(as_text=True)
    assert post(zaman, "/settings/channels/avito-1/prices", "tok", do="save", all="1").status_code in (302, 403)
    assert channels.marks_on(conn, "avito:1") == {}


def test_the_old_tabs_lead_to_the_channels(panel):
    app, client, tok, conn = panel
    assert client.get("/connections/site?tab=export").headers["Location"].endswith("/settings/channels/site")
    assert post(client, "/connections/accounts/1/brands/preview", tok, on=["IKON TYRES"]).headers["Location"].endswith("/settings/channels/avito-1")
    assert channels.offs(conn, "avito:1")["brands"] == set()
    page = client.get("/connections/avito/1").get_data(as_text=True)
    assert "/settings/channels/avito-1" in page and 'name="delta"' not in page


def test_not_counted_switching_off_still_needs_the_tick(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    from tires_sync import account_brands

    def broken(*a, **kw):
        raise RuntimeError("справочник не читается")
    monkeypatch.setattr(account_brands, "preview", broken)                    # «было → станет» cannot be counted
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    form = dict(m_brands="own", v_brands=["IKON TYRES"])
    html = post(client, "/settings/channels/avito-1/export", tok, do="preview", **form).get_data(as_text=True)
    assert "Не удалось посчитать" in html and 'name="ack"' in html
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)
    assert post(client, "/settings/channels/avito-1/export", tok, do="save", seen=seen, **form).status_code == 200
    assert channels.offs(conn, "avito:1")["brands"] == set()
    assert post(client, "/settings/channels/avito-1/export", tok, do="save", seen=seen, ack="1", **form).status_code == 302
    assert channels.offs(conn, "avito:1")["brands"] == {"PIRELLI"}


def test_the_journal_names_the_base_of_the_prices_in_words(tmp_path):
    """The review of #223: the general journal never shows «general → avito:2», but «как общие → <the account's name>»."""
    from tires_sync.panel import texts
    conn = store.connect(tmp_path / "j.db")
    acc = conn.execute("INSERT INTO account (name, feed_token, created) VALUES ('Шины Тест', 'tj', '2026-10-01')").lastrowid
    conn.commit()
    channels.set_b2b_base(conn, "avito:%d" % acc, NOW, "owner")
    channels.set_site_price_mode(conn, "own", NOW, "owner")
    rows = {a: json.loads(d) for a, d in conn.execute("SELECT action, detail FROM audit WHERE action IN ('b2b_price_base', 'site_price_mode')")}
    def text(action, detail):
        return texts.audit_text({"action": action, "detail": detail})
    assert text("b2b_price_base", rows["b2b_price_base"]) == "Основа цены панели клиента: как общие → Шины Тест"
    assert text("site_price_mode", rows["site_price_mode"]) == "Цена на сайте: как общие → своя наценка"
    old = {"channel": "b2b", "was": "general", "mode": "avito:2"}                  # a record written before: still in words
    assert text("b2b_price_base", old) == "Основа цены панели клиента: как общие → аккаунт Авито №2"
