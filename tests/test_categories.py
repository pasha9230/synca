"""«Каналы продаж → Категории товаров» (the owner 2026-12-17, макет 3; categories.py): category × supplier and category × channel. Nothing
saved: every channel, the feed, the client's panel and the discs exactly as before."""
from __future__ import annotations

import re

from helpers import make_offer
from panel_helpers import login, make_app
from test_account_brands import NOW, REF, TODAY, feed, prepared, two_brands
from tires_sync import categories, channels, connections, cycle, filters, store
from tires_sync.settings_store import active_settings

PASSENGER = make_offer(goods_id="1")
TRUCK = make_offer(goods_id="2", car_type="C")
SECOND = make_offer(goods_id="s2-3")


def test_nothing_saved_changes_nothing(tmp_path):
    conn = prepared(tmp_path)
    general = active_settings(conn)
    assert categories.supplier_tokens(conn) == set()
    assert channels.narrowed(general, channels.offs(conn, "avito:1")) is general            # the very same settings object
    assert channels.b2b_terms(conn) == channels.B2BTerms()
    assert channels.site_settings(conn, general) == channels.narrowed(general, channels.offs(conn, channels.SITE))
    assert categories.wheels_on(conn, 1) and not categories.wheels_on(conn, 2)               # discs: the main account, as before
    for c in categories.CATEGORIES:
        assert categories.supplier_on(conn, c, 1)
        assert categories.channel_cell(channels.offs(conn, "avito:1"), "avito:1", c) is True
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    assert feed(tmp_path, conn, 1).count("<Id>") == 6


def test_a_category_off_at_the_supplier_goes_nowhere_but_oth_stays(tmp_path):
    conn = prepared(tmp_path)
    categories.save(conn, {("passenger", 2): False}, {}, NOW, "owner")
    assert categories.supplier_tokens(conn) == {"passenger|2"}
    for channel in ("avito:1", channels.SITE, channels.B2B):
        marks = channels.tokens(channels.offs(conn, channel))
        assert channels.section_blocked(SECOND, marks) and not channels.section_blocked(PASSENGER, marks)
        assert not channels.section_blocked(SECOND, marks, on_oth=True)                      # our own tyres «На ОТХ» stay
    assert channels.b2b_terms(conn).hides(SECOND) and not channels.b2b_terms(conn).hides(PASSENGER)
    categories.save(conn, {("passenger", 1): False}, {}, NOW, "owner")
    for account in (1, 2):
        eff = connections.effective_settings(conn, account, active_settings(conn))
        assert filters.exclusion_reason(PASSENGER, eff) == "channel_excluded" and filters.exclusion_reason(TRUCK, eff) is None
        assert filters.exclusion_reason(PASSENGER, eff, on_oth=True) is None
    lines = [r[0] for r in conn.execute("SELECT detail FROM audit WHERE action = 'product_category'")]
    assert len(lines) == 2


def test_channel_cells_keep_the_switch_shiny_and_oth(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    off = channels.offs(conn, "avito:1")
    one = categories.applied(off, "avito:1", {"truck": False})
    assert one["sections"] == {"truck"}
    both = categories.applied(one, "avito:1", {"passenger": False})
    assert both["sections"] == {"tires"}                                    # every tyre off = the channel's switch «Шины», as before
    back = categories.applied(both, "avito:1", {"passenger": True})
    assert back["sections"] == {"truck"}
    marks = channels.tokens(one)
    assert channels.section_blocked(TRUCK, marks, on_oth=True) and not channels.section_blocked(PASSENGER, marks)
    eff = channels.narrowed(active_settings(conn), one)
    assert filters.exclusion_reason(TRUCK, eff, on_oth=True) == "channel_excluded"
    categories.save(conn, {}, {"avito:1": (off, one)}, NOW, "owner")
    assert channels.offs(conn, "avito:1")["sections"] == {"truck"}
    wheels = categories.applied(channels.offs(conn, "avito:1"), "avito:1", {"wheels": False})
    categories.save(conn, {}, {"avito:1": (channels.offs(conn, "avito:1"), wheels)}, NOW, "owner")
    assert not categories.wheels_on(conn, 1)
    assert categories.applied(channels.offs(conn, channels.SITE), channels.SITE, {"wheels": True})["sections"] == set()   # the site: no discs


def test_the_page_shows_both_tables_and_saves_through_was_will(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    html = client.get("/settings/categories").get_data(as_text=True)
    assert "Шаг 1. Что берём у поставщиков" in html and "Шаг 2. Куда продаём" in html and "Легковые шины" in html and "Диски" in html
    cells = re.findall(r'name="cell" value="([^"]+)"', html)
    assert "s|passenger|1" in cells and "c|truck|avito-1" in cells and "c|wheels|avito-1" in cells and "c|wheels|site" in cells
    assert "c|wheels|site" not in re.findall(r'name="on" value="([^"]+)" checked', html)               # the site: discs off by default
    ticked = [c for c in cells if c not in ("c|truck|site", "c|wheels|site")]
    data = {"csrf": tok, "cell": cells, "on": ticked, "do": "preview"}
    page = client.post("/settings/categories", data=data).get_data(as_text=True)
    assert "Проверьте перед сохранением" in page
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', page).group(1)
    assert channels.offs(conn, channels.SITE)["sections"] == set()                                    # the preview saved nothing
    client.post("/settings/categories", data=dict(data, do="save", seen=seen, ack="1"))
    assert channels.offs(conn, channels.SITE)["sections"] == {"truck"}
    history = client.get("/history").get_data(as_text=True)
    assert "Категории товаров" in history
    same = client.post("/settings/categories", data=dict(data, do="preview"), follow_redirects=True).get_data(as_text=True)
    assert "Изменений нет" in same


def test_a_site_category_keeps_the_choice_of_pr_198_and_resets_the_caches(tmp_path, monkeypatch):
    import json
    from test_channels import built, site_world
    from tires_sync import channel_feed
    conn, settings = site_world(tmp_path, monkeypatch)
    store.set_state(conn, "site_catalog_filter", json.dumps({"mode": "own", "brands": ["IKON TYRES"], "seasons": ["winter"],
                                                              "studs": ["plain", "studded"], "radii": [16, 18], "car_types": [""],
                                                              "suppliers": [1]}))
    assert sorted(built(conn, settings)) == ["1"]
    version = channel_feed.store_version(conn)
    old = channels.offs(conn, channels.SITE)
    categories.save(conn, {}, {channels.SITE: (old, categories.applied(old, channels.SITE, {"truck": False}))}, NOW, "owner")
    assert sorted(built(conn, settings)) == ["1"]                              # the choice of before still acts
    assert channel_feed.store_version(conn) != version                         # the bot and the files of the channels rebuild at once


def test_a_change_after_the_check_is_said_in_the_window_and_nothing_is_written(tmp_path):
    """«Проверить» → a box changed in the open window → «Сохранить»: the window comes back with the warning (common.changed_after_check,
    the same as «Каналы продаж → канал»), nothing saved; checked again — saved."""
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    html = client.get("/settings/categories").get_data(as_text=True)
    cells = re.findall(r'name="cell" value="([^"]+)"', html)
    on = re.findall(r'name="on" value="([^"]+)" checked', html)
    data = {"csrf": tok, "cell": cells, "on": [c for c in on if c != "c|truck|site"], "do": "preview"}
    page = client.post("/settings/categories", data=data).get_data(as_text=True)
    assert "data-reseen" not in page
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', page).group(1)
    changed = dict(data, on=[c for c in data["on"] if c != "c|truck|avito-1"], do="save", seen=seen, ack="1")
    r = client.post("/settings/categories", data=changed)
    again = r.get_data(as_text=True)
    assert r.status_code == 200 and "Вы изменили данные после проверки" in again
    assert again.index("data-reseen") > again.index('id="was-will"')
    assert channels.offs(conn, channels.SITE)["sections"] == set() and channels.offs(conn, "avito:1")["sections"] == set()
    seen2 = re.search(r'name="seen" value="([0-9a-f]+)"', again).group(1)
    assert client.post("/settings/categories", data=dict(changed, seen=seen2)).status_code == 302
    assert channels.offs(conn, channels.SITE)["sections"] == {"truck"} and "truck" in channels.offs(conn, "avito:1")["sections"]
