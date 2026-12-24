"""«Каналы продаж» гибче (channels.py, channel_feed.py, routes_channels; the owner 2026-12-08): «+ Добавить канал» (an Avito account the way
«Подключения» add it, another site, an own channel with a link to its file), rename, switch off, remove only an empty new one; «Свои
бренды» of a channel — a brand the general settings do not carry, its own percent, in this channel only.

Before anything is added the feeds, their prices and the site's catalog are the very same; an own brand of one channel touches no other
channel and never the general settings; the general exclusion of a brand stays above it; only the owner changes, the partner looks."""
from __future__ import annotations

import re

import pytest

from helpers import make_offer
from panel_helpers import login, make_app, post
from test_account_brands import NOW, REF, TODAY, feed, prepared, two_brands
from tires_sync import channel_feed, channels, connections, cycle, filters, pricing, site_catalog, store, users
from tires_sync.models import Season
from tires_sync.settings_store import active_settings

NORD = make_offer(goods_id="900", brand_key="NORDMAN", brand_raw="Nordman", season=Season.WINTER, diameter=16, base_price=5000.0)


# --- own brands: one channel only ---------------------------------------------------------------------------------------------------

def test_an_own_brand_acts_in_its_channel_only(tmp_path):
    conn = prepared(tmp_path, accounts=2)
    general = active_settings(conn)
    before = {a: connections.effective_settings(conn, a, general) for a in (1, 2)}
    site_before = channels.site_settings(conn, general, [])
    assert filters.exclusion_reason(NORD, before[2]) == "not_enabled"
    channels.set_own(conn, "avito:2", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")
    eff2 = connections.effective_settings(conn, 2, general)
    assert filters.exclusion_reason(NORD, eff2) is None
    assert pricing.position_price(NORD, eff2) == 5600                       # 5000 × 1,12, up to 50
    assert connections.effective_settings(conn, 1, general) == before[1]     # another account: the same
    assert channels.site_settings(conn, general, []) == site_before          # the site: the same
    assert active_settings(conn) == general                                  # the general settings never see it
    assert connections.effective_settings(conn, 2, general, account_brands=False) == \
        connections.effective_settings(conn, 2, general, account_brands=False)
    assert filters.exclusion_reason(NORD, connections.effective_settings(conn, 2, general, account_brands=False)) == "not_enabled"
    channels.set_own(conn, "avito:2", {("NORDMAN", "winter"): (12.0, 14.0, False)}, NOW, "owner")       # switched off: gone
    assert filters.exclusion_reason(NORD, connections.effective_settings(conn, 2, general)) == "not_enabled"


def test_nothing_added_leaves_every_setting_the_very_same_object(tmp_path):
    conn = prepared(tmp_path, accounts=2)
    general = active_settings(conn)
    channels.set_own(conn, "avito:2", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")
    assert connections.effective_settings(conn, 1, general).pricing is general.pricing
    assert channels.with_own(general, {}) is general
    assert channels.site_settings(conn, general, []) is general


def test_the_general_exclusion_and_the_general_season_win(tmp_path):
    conn = prepared(tmp_path, accounts=1, excluded_brands=["NORDMAN"])
    channels.set_own(conn, "avito:1", {("NORDMAN", "winter"): (12.0, 14.0, True), ("PIRELLI", "winter"): (40.0, 40.0, True)}, NOW, "owner")
    general = active_settings(conn)
    eff = connections.effective_settings(conn, 1, general)
    assert filters.exclusion_reason(NORD, eff) == "brand_excluded"
    assert eff.pricing[("PIRELLI", Season.WINTER)] == general.pricing[("PIRELLI", Season.WINTER)]       # the general percent stays
    assert channels.own_waits(general, "PIRELLI", "winter") and channels.own_waits(general, "NORDMAN", "winter")
    assert "NORDMAN" not in channels.brand_candidates(conn, general, [NORD]) and "PIRELLI" not in channels.brand_candidates(conn, general, [NORD])


def test_the_feeds_are_ad_for_ad_the_same_until_a_brand_is_added(tmp_path):
    conn = prepared(tmp_path, accounts=2)
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    before = {a: feed(tmp_path, conn, a) for a in (1, 2)}
    channels.add_extra(conn, "custom", "Дром", NOW, "owner")
    channels.set_own(conn, "ch:1", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")
    channels.set_own(conn, "site", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    assert {a: feed(tmp_path, conn, a) for a in (1, 2)} == before


def test_the_own_percent_is_checked():
    with pytest.raises(ValueError):
        channels.check_pct(301)
    with pytest.raises(ValueError):
        channels.check_pct(float("nan"))
    assert channels.check_pct(-5) == -5


# --- added channels -----------------------------------------------------------------------------------------------------------------

def test_an_added_channel_builds_its_file_with_its_own_settings(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    general = active_settings(conn)
    row = channels.get_extra(conn, channels.add_extra(conn, "custom", "Маркет", NOW, "owner"))
    offers = [make_offer(goods_id="1"), make_offer(goods_id="2", brand_key="PIRELLI", brand_raw="Pirelli"), NORD]
    items = channel_feed.build(conn, row, general, offers)
    assert set(items) == {"1", "2"}
    assert items["1"][0]["offer"]["price"] == pricing.position_price(offers[0], general)             # as the general prices
    channels.set_offs(conn, "ch:1", {"brands": {"PIRELLI"}}, NOW, "owner")
    channels.set_own(conn, "ch:1", {("NORDMAN", "winter"): (10.0, 10.0, True)}, NOW, "owner")
    items = channel_feed.build(conn, row, general, offers)
    assert set(items) == {"1", "900"} and items["900"][0]["offer"]["price"] == 5500
    xml = channel_feed.to_xml(items, NOW).decode("utf-8")
    assert xml.count("<Ad>") == 2 and "<Price>5500</Price>" in xml and "base_price" not in xml and "5000" not in xml


def test_rename_switch_and_remove_only_an_empty_one(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    a = channels.add_extra(conn, "site", "Второй сайт", NOW, "owner")
    b = channels.add_extra(conn, "custom", "Пустой", NOW, "owner")
    channels.rename(conn, "ch:%d" % a, "Сайт 2", NOW, "owner")
    assert channels.name_of(conn, "ch:%d" % a) == "Сайт 2"
    with pytest.raises(ValueError):
        channels.rename(conn, "avito:1", "X", NOW, "owner")
    with pytest.raises(ValueError):
        channels.add_extra(conn, "custom", "  ", NOW, "owner")
    channels.set_marks(conn, "ch:%d" % a, {channels.ALL: 1.0}, "", "2026-10-14", NOW, "owner")
    with pytest.raises(ValueError):
        channels.delete_extra(conn, a, NOW, "owner")
    channels.set_extra_enabled(conn, a, False, NOW, "owner")
    assert not channels.get_extra(conn, a)["enabled"]
    channels.delete_extra(conn, b, NOW, "owner")
    assert channels.get_extra(conn, b) is None and [r["id"] for r in channels.list_extra(conn)] == [a]


# --- the pages ----------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    channel_feed._cache.clear()
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    return app, client, tok, conn


def _seen(html):
    return re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)


def test_add_channels_from_the_page(panel):
    app, client, tok, conn = panel
    html = client.get("/settings/channels").get_data(as_text=True)
    assert "+ Добавить канал" in html and 'value="avito"' in html and 'value="custom"' in html
    r = post(client, "/settings/channels/add", tok, kind="custom", name="Дром")
    assert r.status_code == 302 and r.headers["Location"].endswith("/settings/channels/ch-1?tab=feed")
    for tab in ("export", "prices", "brands", "feed", "history"):
        assert client.get("/settings/channels/ch-1?tab=%s" % tab).status_code == 200, tab
    page = client.get("/settings/channels/ch-1?tab=feed").get_data(as_text=True)
    token = channels.get_extra(conn, 1)["token"]
    assert "/channel-feed/%s.xml" % token in page and "Удалить канал" in page
    r = post(client, "/settings/channels/add", tok, kind="avito", name="Третий")              # the way «Подключения» add it
    assert r.status_code == 302 and r.headers["Location"].endswith("/connections/avito/2")
    assert connections.get_account(conn, 2)["name"] == "Третий" and not connections.get_account(conn, 2)["live"]
    html = client.get("/settings/channels").get_data(as_text=True)
    assert 'data-channel="ch-1"' in html and 'data-channel="avito-2"' in html and "Дром" in html
    assert client.get("/settings/channels/ch-9").status_code == 404


def test_the_link_gives_the_file_and_nothing_when_off(panel):
    app, client, tok, conn = panel
    post(client, "/settings/channels/add", tok, kind="custom", name="Дром")
    token = channels.get_extra(conn, 1)["token"]
    anon = app.test_client()
    r = anon.get("/channel-feed/%s.xml" % token)
    assert r.status_code == 200 and r.mimetype == "application/xml" and b"<Ads" in r.data and b"<Ad>" in r.data
    assert anon.get("/channel-feed/%s.xml" % ("0" * 32)).status_code == 404
    post(client, "/settings/channels/ch-1/switch", tok, on="0")
    assert anon.get("/channel-feed/%s.xml" % token).status_code == 404
    post(client, "/settings/channels/ch-1/rename", tok, name="Дром 2")
    assert channels.name_of(conn, "ch:1") == "Дром 2"
    assert post(client, "/settings/channels/ch-1/delete", tok).status_code == 302
    assert channels.get_extra(conn, 1) is None


def test_an_own_brand_from_the_page_goes_through_the_window(panel):
    app, client, tok, conn = panel
    page = client.get("/settings/channels/avito-1?tab=brands").get_data(as_text=True)
    assert "+ Добавить бренды" in page and "Своих брендов пока нет" in page and "Остальные бренды каталога поставщиков" in page
    options = re.findall(r'name="add" value="([^"]+)"', page)
    assert options and not {"IKON TYRES", "PIRELLI"} & set(options)          # the general brands are not offered
    key = options[0]
    form = {"add": key, "pick": key, "mass_new": "1", "mass|winter|small": "12", "mass|winter|large": "14"}
    html = post(client, "/settings/channels/avito-1/brands", tok, do="preview", **form).get_data(as_text=True)
    assert "data-was-will" in html and channels.own_rows(conn, "avito:1") == {}
    r = post(client, "/settings/channels/avito-1/brands", tok, do="save", seen=_seen(html), **form)
    assert r.status_code == 302
    rows = channels.own_rows(conn, "avito:1")
    assert rows == {(key, "winter"): (12.0, 14.0, True)} and channels.own_rows(conn, "site") == {}
    page = client.get("/settings/channels/avito-1?tab=brands").get_data(as_text=True)
    assert "Уже в этом канале" in page and 'name="o|%s|winter|small" value="12"' % key in page
    assert "Свой бренд" in client.get("/settings/channels/avito-1?tab=history").get_data(as_text=True)
    # the general brand typed: refused, nothing saved
    html = post(client, "/settings/channels/avito-1/brands", tok, do="preview", **{"on|" + key: "1", "o|%s|winter|small" % key: "12",
                "o|%s|winter|large" % key: "14", "new_brand": "pirelli"}).get_data(as_text=True)
    assert "уже есть в «Общих настройках»" in html
    # removed through the window: the rows go, the journal stays
    form = {"del|" + key: "1", "o|%s|winter|small" % key: "12", "o|%s|winter|large" % key: "14"}
    html = post(client, "/settings/channels/avito-1/brands", tok, do="preview", **form).get_data(as_text=True)
    r = post(client, "/settings/channels/avito-1/brands", tok, do="save", seen=_seen(html), ack="1", **form)
    assert r.status_code == 302 and channels.own_rows(conn, "avito:1") == {}


def _seen_brands(conn, *names):
    for n in names:
        conn.execute("INSERT OR IGNORE INTO seen_brand (brand_key, first_run) VALUES (?, 1)", (n,))
    conn.commit()


def _save(client, tok, url, form):
    html = post(client, url, tok, do="preview", **form).get_data(as_text=True)
    assert "data-was-will" in html, html[:3000]
    r = post(client, url, tok, do="save", seen=_seen(html), **form)
    assert r.status_code == 302
    return html


def test_many_brands_at_once_without_numbers_go_nowhere_until_priced(panel):
    app, client, tok, conn = panel
    _seen_brands(conn, "NORDMAN", "KUMHO", "HANKOOK")
    general = active_settings(conn)
    before = connections.effective_settings(conn, 1, general)
    url = "/settings/channels/avito-1/brands"
    html = _save(client, tok, url, {"add": ["NORDMAN", "KUMHO"], "new_brand": "hankook"})
    assert "не будут выгружаться" in html
    assert channels.pending(conn, "avito:1") == {"NORDMAN", "KUMHO", "HANKOOK"} and channels.own_rows(conn, "avito:1") == {}
    assert connections.effective_settings(conn, 1, general) == before          # nothing goes without a percent: the feed as before
    page = client.get("/settings/channels/avito-1?tab=brands").get_data(as_text=True)
    assert page.count("data-need-badge") == 3 and "нужна наценка: 3" in page
    assert "добавлен без наценки" in client.get("/settings/channels/avito-1?tab=history").get_data(as_text=True)
    # «Задать наценку выбранным»: the same numbers on two of them; the third still waits
    _save(client, tok, url, {"row": ["NORDMAN", "KUMHO", "HANKOOK"], "pick": ["NORDMAN", "KUMHO"],
                                       "mass|winter|small": "12", "mass|winter|large": "14"})
    assert channels.own_rows(conn, "avito:1") == {("NORDMAN", "winter"): (12.0, 14.0, True), ("KUMHO", "winter"): (12.0, 14.0, True)}
    assert channels.pending(conn, "avito:1") == {"HANKOOK"}
    eff = connections.effective_settings(conn, 1, general)
    assert filters.exclusion_reason(NORD, eff) is None and pricing.position_price(NORD, eff) == 5600
    # nothing changed: «Изменений нет», nothing written, the feed's settings the same
    now_eff = connections.effective_settings(conn, 1, general)
    form = {"on|NORDMAN": "1", "on|KUMHO": "1", "o|NORDMAN|winter|small": "12", "o|NORDMAN|winter|large": "14",
            "o|KUMHO|winter|small": "12", "o|KUMHO|winter|large": "14"}
    r = post(client, url, tok, do="preview", **form)
    assert r.status_code == 302 and connections.effective_settings(conn, 1, general) == now_eff
    assert channels.pending(conn, "avito:1") == {"HANKOOK"}
    # every season cleared: the brand waits for a percent again (not refused, not removed)
    _save(client, tok, url, {"on|KUMHO": "1", "o|KUMHO|winter|small": "12", "o|KUMHO|winter|large": "14"})
    assert channels.pending(conn, "avito:1") == {"HANKOOK", "NORDMAN"}
    assert filters.exclusion_reason(NORD, connections.effective_settings(conn, 1, general)) == "not_enabled"


def test_brands_of_other_channels_are_copied_with_their_percent(panel):
    app, client, tok, conn = panel
    _seen_brands(conn, "NORDMAN", "KUMHO")
    channels.set_own(conn, "site", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")
    channels.set_pending(conn, "site", {"KUMHO"}, NOW, "owner")
    conn.commit()
    page = client.get("/settings/channels/avito-1?tab=brands").get_data(as_text=True)
    assert "Есть в канале «" in page and 'value="site|NORDMAN"' in page and "Зима 12 / 14 %" in page
    rest = re.search(r"Остальные бренды каталога поставщиков(.*)", page, re.S).group(1)
    assert 'value="NORDMAN"' not in rest                                   # shown once: in the block of its channel
    _save(client, tok, "/settings/channels/avito-1/brands", {"copy_all": "site"})
    assert channels.own_rows(conn, "avito:1") == {("NORDMAN", "winter"): (12.0, 14.0, True)}
    assert channels.pending(conn, "avito:1") == {"KUMHO"}
    assert channels.own_rows(conn, "site") == {("NORDMAN", "winter"): (12.0, 14.0, True)}       # the source untouched
    # typed by hand, a brand of another channel comes with that channel's percent too (as ticked in its block)
    channels.set_own(conn, "avito:1", {}, NOW, "owner")
    channels.set_pending(conn, "avito:1", set(), NOW, "owner")
    conn.commit()
    _save(client, tok, "/settings/channels/avito-1/brands", {"new_brand": "nordman"})
    assert channels.own_rows(conn, "avito:1") == {("NORDMAN", "winter"): (12.0, 14.0, True)}


def test_a_typed_name_is_matched_loosely_and_near_names_are_offered(panel):
    from tires_sync.panel import channel_brands_tab as t
    names = {"KUMHO": "KUMHO", "S2:KUMHO": "KUMHO (Второй)", "NORDMAN": "NORDMAN", "GOOD YEAR": "GOOD YEAR"}
    assert set(t.resolve(" kumho ", names)) == {"KUMHO", "S2:KUMHO"}
    assert t.resolve("Кумхо", names) == ["KUMHO", "S2:KUMHO"] or set(t.resolve("Кумхо", names)) == {"KUMHO", "S2:KUMHO"}
    assert t.resolve("good-year", names) == ["GOOD YEAR"] and t.resolve("goodyear", names) == ["GOOD YEAR"]
    assert t.resolve("nordmen", names) == [] and "NORDMAN" in t.similar("nordmen", names)
    assert t.split_names("a, b;c\nd") == ["a", "b", "c", "d"]
    app, client, tok, conn = panel
    _seen_brands(conn, "NORDMAN")
    html = post(client, "/settings/channels/avito-1/brands", tok, do="preview", new_brand="nordmen").get_data(as_text=True)
    assert "Не найдено" in html and "похожие: NORDMAN" in html and channels.pending(conn, "avito:1") == set()
    html = post(client, "/settings/channels/avito-1/brands", tok, do="preview", new_brand="Nord-man").get_data(as_text=True)
    assert "data-was-will" in html and "новый, не сохранён" in html


def test_the_partner_looks_and_cannot_add(panel):
    app, client, tok, conn = panel
    users.add_user(conn, "zaman", "pw-pw-pw-pw", NOW, role="partner", display_name="Заман")
    zaman = app.test_client()
    with zaman.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zaman", store.get_session_epoch(conn, "zaman"), "tok"
    html = zaman.get("/settings/channels").get_data(as_text=True)
    assert "+ Добавить канал" not in html
    assert post(zaman, "/settings/channels/add", "tok", kind="custom", name="X").status_code in (302, 403)
    assert channels.list_extra(conn) == []
    page = zaman.get("/settings/channels/avito-1?tab=brands")
    assert page.status_code == 200 and "ro-form" in page.get_data(as_text=True)
    assert post(zaman, "/settings/channels/avito-1/brands", "tok", do="save", new_brand="X").status_code in (302, 403)
    assert channels.own_rows(conn, "avito:1") == {}


def test_a_refused_form_keeps_the_edits_and_the_file_drops_control_characters(panel):
    app, client, tok, conn = panel
    channels.set_own(conn, "avito:1", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")
    html = post(client, "/settings/channels/avito-1/brands", tok, do="preview", **{
        "on|NORDMAN": "1", "o|NORDMAN|winter|small": "17", "o|NORDMAN|winter|large": "", }).get_data(as_text=True)
    assert "укажите наценку и до R17, и от R18" in html and 'name="o|NORDMAN|winter|small" value="17"' in html
    assert channels.own_rows(conn, "avito:1") == {("NORDMAN", "winter"): (12.0, 14.0, True)}
    tire = {"id": "1", "title": "A\x01B", "brand": "X", "model": "M\x0b", "width": 205, "profile": 55, "diameter": 16, "season": "winter",
            "studded": False, "images": [], "offer": {"price": 100, "totalQty": 4}}
    xml = channel_feed.to_xml({"1": (tire, {})}, NOW).decode("utf-8")
    assert "<Title>AB</Title>" in xml and "\x01" not in xml and "\x0b" not in xml


def test_a_brand_with_every_season_cleared_is_not_ticked_for_removal(panel):
    # 2026-12-24: every season cleared — the brand stays with «нужна наценка» (goes nowhere), never ticked «убрать»
    app, client, tok, conn = panel
    channels.set_own(conn, "avito:1", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")
    html = post(client, "/settings/channels/avito-1/brands", tok, do="preview", **{"on|NORDMAN": "1"}).get_data(as_text=True)
    assert "data-was-will" in html and 'name="del|NORDMAN" value="1" checked' not in html and "data-need-badge" in html


@pytest.mark.parametrize("total,shown", [(0, 0), (3, 0), (4, 4), (8, 4), (9, 8), (30, 8), (31, 12), (49, 16), (63, 20), (500, 20)])
def test_the_file_shows_the_stock_in_steps_as_avito(total, shown):
    tire = {"id": "1", "title": "T", "brand": "X", "model": "M", "width": 205, "profile": 55, "diameter": 16, "season": "winter",
            "studded": False, "images": [], "offer": {"price": 100, "totalQty": total}}
    assert channel_feed.quantity(total) == shown
    assert "<Quantity>%d</Quantity>" % shown in channel_feed.to_xml({"1": (tire, {})}, NOW).decode("utf-8")
