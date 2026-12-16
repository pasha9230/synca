"""«Каналы продаж → Что выгружать → Сезоны → Своё» (2026-12-16; the owner: «на сайт добавлял летние шины, а не выгружаются»).

A season the general «Бренды и наценки» price but do not publish was shown ticked and nothing went: the channel could only narrow. Now
a season ticked in «Своё» (seasons_on) goes in that channel for the brands of the channel with a general % of the season — the site,
an Avito account, an added channel, the bot «как сайт» alike (one function: channels.narrowed). Nothing saved: everything as before."""
from __future__ import annotations

import re

from helpers import make_offer
from test_account_brands import NOW
from test_channels import PRICED, panel, site_world  # noqa: F401  (the fixture)
from tires_sync import channel_feed, channels, connections, filters, oth_stock, pricing, site_catalog, store
from tires_sync.models import Season
from tires_sync.settings_store import active_settings
from panel_helpers import post


def offers():
    return [make_offer(goods_id="1"),                                                                    # IKON winter: published
            make_offer(goods_id="2", season=Season.SUMMER),                                              # IKON summer: priced, not published
            make_offer(goods_id="3", brand_key="PIRELLI", brand_raw="Pirelli", season=Season.SUMMER),    # PIRELLI summer: no %
            make_offer(goods_id="4", brand_key="PIRELLI", brand_raw="Pirelli", diameter=18)]


def site_ids(conn, settings, **kw):
    return sorted(site_catalog.build(conn, offers(), settings, None, None, "2026-12-16", **kw))


def test_nothing_saved_the_settings_are_the_very_same_object(tmp_path, monkeypatch):
    conn, settings = site_world(tmp_path, monkeypatch)
    assert channels.narrowed(settings, channels.offs(conn, "site")) is settings
    assert channels.narrowed(settings, {"seasons_on": set()}) is settings
    assert connections.effective_settings(conn, 1, settings).enabled == settings.enabled
    assert site_ids(conn, settings) == ["1", "4"]


def test_summer_ticked_on_the_site_goes_to_the_site_only_at_the_general_price(tmp_path, monkeypatch):
    conn, settings = site_world(tmp_path, monkeypatch)
    channels.set_offs(conn, "site", {"seasons_on": {"winter", "summer", "all"}}, NOW, "owner")
    assert site_ids(conn, settings) == ["1", "2", "4"]                        # PIRELLI summer has no % of the season: stays off
    site = channels.site_settings(conn, settings)
    o = offers()[1]
    expected = pricing.position_price(o, settings.__class__(**{**settings.__dict__, "enabled": settings.enabled | {("IKON TYRES", Season.SUMMER)}}))
    assert pricing.position_price(o, site) == expected and expected
    for account_id in (1, 2):                                                 # the Avito accounts as before
        eff = connections.effective_settings(conn, account_id, settings)
        assert filters.exclusion_reason(o, eff) == "not_enabled"
    # the season switched off in the channel wins; a brand switched off in the channel is not added
    channels.set_offs(conn, "site", {"seasons": {"summer"}}, NOW, "owner")
    assert site_ids(conn, settings) == ["1", "4"]
    channels.set_offs(conn, "site", {"seasons": set(), "brands": {"IKON TYRES"}}, NOW, "owner")
    assert site_ids(conn, settings) == ["4"]


def test_an_avito_account_and_an_added_channel_add_the_season_too(tmp_path, monkeypatch):
    conn, settings = site_world(tmp_path, monkeypatch)
    channels.set_offs(conn, "avito:2", {"seasons_on": {"summer"}}, NOW, "owner")
    o = offers()[1]
    assert filters.exclusion_reason(o, connections.effective_settings(conn, 2, settings)) is None
    assert filters.exclusion_reason(o, connections.effective_settings(conn, 1, settings)) == "not_enabled"
    assert filters.exclusion_reason(o, connections.effective_settings(conn, 2, settings, account_brands=False)) == "not_enabled"
    cid = channels.add_extra(conn, "custom", "Дром", NOW, "owner")
    row = channels.get_extra(conn, cid)
    before = sorted(channel_feed.build(conn, row, settings, offers()))
    channels.set_offs(conn, channels.extra_key(cid), {"seasons_on": {"summer"}}, NOW, "owner")
    assert sorted(channel_feed.build(conn, row, settings, offers())) == sorted(before + ["2"])


def test_the_site_catalog_gives_the_added_summer_in_changes(tmp_path, monkeypatch):
    conn, settings = site_world(tmp_path, monkeypatch)
    site_catalog.refresh(conn, site_catalog.build(conn, offers(), settings, None, None, "2026-12-16"), "2026-12-16T10:00:00")
    rev = site_catalog.rev(conn)
    channels.set_offs(conn, "site", {"seasons_on": {"summer"}}, NOW, "owner")
    site_catalog.refresh(conn, site_catalog.build(conn, offers(), settings, None, None, "2026-12-16"), "2026-12-16T10:05:00")
    changed = site_catalog.page(conn, "", 100, since=rev)["items"]
    assert [t["id"] for t in changed] == ["2"] and changed[0]["season"] == "summer"


def summer_priced(conn):
    from tires_sync.settings_store import confirm_draft, create_draft
    confirm_draft(conn, create_draft(conn, {"pricing": PRICED}, NOW), NOW, "owner")


def test_the_page_saves_summer_for_the_site_and_says_what_goes(panel, monkeypatch):  # noqa: F811
    app, client, tok, conn = panel
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    summer_priced(conn)
    html = client.get("/settings/channels/site?tab=export").get_data(as_text=True)
    assert "data-season-info" in html and "в «Общих настройках» публикуется" in html
    form = dict(m_seasons="own", v_seasons=["winter", "summer", "all"])
    r = post(client, "/settings/channels/site/export", tok, do="preview", **form)
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', r.get_data(as_text=True)).group(1)
    r = post(client, "/settings/channels/site/export", tok, do="save", seen=seen, **form)
    assert r.status_code == 302
    assert channels.offs(conn, "site")["seasons_on"] == {"summer"} and channels.offs(conn, "site")["seasons"] == set()   # only what it adds
    html = client.get("/settings/channels/site?tab=export").get_data(as_text=True)
    assert 'name="m_seasons" value="own" checked' in html
    hist = client.get("/settings/channels/site?tab=history").get_data(as_text=True)
    assert "добавить в канал" in hist
    r = post(client, "/settings/channels/site/export", tok, do="preview", m_seasons="general")
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', r.get_data(as_text=True)).group(1)
    post(client, "/settings/channels/site/export", tok, do="save", seen=seen, ack="1", m_seasons="general")
    assert channels.offs(conn, "site")["seasons_on"] == set()
    assert store.get_state(conn, channels.SITE_MOVED_KEY)


def test_saving_another_block_never_adds_a_season_by_itself(panel, monkeypatch):  # noqa: F811
    """A channel already «Своё» in «Сезоны» (all-season off): a season published nowhere is shown without a tick, and saving the radii
    as the page shows them adds nothing (review 2026-12-16)."""
    app, client, tok, conn = panel
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    summer_priced(conn)
    channels.set_offs(conn, "site", {"seasons": {"all"}}, NOW, "owner")
    html = client.get("/settings/channels/site?tab=export").get_data(as_text=True)
    assert 'name="v_seasons" value="summer">' in html                        # no tick: nothing of summer goes now
    form = dict(m_seasons="own", v_seasons=["winter"], m_radii="own")
    r = post(client, "/settings/channels/site/export", tok, do="preview", **form)
    assert r.status_code == 200, (r.status_code, r.headers.get("Location"))
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', r.get_data(as_text=True)).group(1)
    post(client, "/settings/channels/site/export", tok, do="save", seen=seen, ack="1", **form)
    off = channels.offs(conn, "site")
    assert off["seasons_on"] == set() and off["seasons"] == {"all"} and off["radii"] == {"16"}


def test_a_season_published_for_some_brands_adds_the_others_only_by_its_own_tick(panel, monkeypatch):  # noqa: F811
    """Winter goes for IKON in the general ones; PIRELLI has a winter % but publishes summer only. Saving another block with winter
    ticked adds nothing; only «добавить в этот канал ещё: …» adds PIRELLI winter (review 2026-12-16)."""
    from tires_sync.settings_store import confirm_draft, create_draft
    app, client, tok, conn = panel
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    pr = {"IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28}, "PIRELLI|winter": {"pct_small": -5.85, "pct_large": -6.2},
          "PIRELLI|summer": {"pct_small": 1.0, "pct_large": 1.0}}
    confirm_draft(conn, create_draft(conn, {"pricing": pr, "enabled": [["IKON TYRES", "winter"], ["PIRELLI", "summer"]]}, NOW), NOW, "owner")
    channels.set_offs(conn, "site", {"seasons": {"all"}}, NOW, "owner")
    html = client.get("/settings/channels/site?tab=export").get_data(as_text=True)
    assert 'name="add_winter" value="1">' in html                             # its own tick, not ticked

    def save(**form):
        r = post(client, "/settings/channels/site/export", tok, do="preview", **form)
        seen = re.search(r'name="seen" value="([0-9a-f]+)"', r.get_data(as_text=True)).group(1)
        post(client, "/settings/channels/site/export", tok, do="save", seen=seen, ack="1", **form)

    save(m_seasons="own", v_seasons=["winter", "summer"], add_list_winter="1", m_radii="own")
    assert channels.offs(conn, "site")["seasons_on"] == set()
    save(m_seasons="own", v_seasons=["winter", "summer"], add_list_winter="1", add_winter="1", m_radii="own", v_radii=["16"])
    assert channels.offs(conn, "site")["seasons_on"] == {"winter"}
    assert 'name="add_winter" value="1" checked>' in client.get("/settings/channels/site?tab=export").get_data(as_text=True)
