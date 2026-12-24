"""«Разделы поставщика» in every channel (the owner 2026-12-24): «Диски» switched per channel (one flag with «Категории товаров»), the
channel's choice of disc brands and diameters, «было → станет»; nothing saved — every channel as before (the main Avito account keeps its
discs, the others none)."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime

from helpers import catalog_xml, commodity_xml
from panel_helpers import login, make_app
from test_cycle import NOW, REF, TODAY, prepared
from tires_sync import categories, channel_feed, channels, connections, cycle, store, wheel_channel
from tires_sync.catalog import parse_reference
from tires_sync.fetcher import wheel_snapshot_path
from tires_sync.settings_store import active_settings

RULES = {"BRAND": {"pct_small": 10, "pct_large": 15, "enabled": True}, "OTHER": {"pct_small": 10, "pct_large": 15, "enabled": True}}


def disc(gid, territory, brand="Brand", diameter="16", stock="8"):
    return ("<COMMODITY><NNOMMODIF>%s</NNOMMODIF><TERRITORY_RN>%s</TERRITORY_RN><SMODIFNAME>Disk %s</SMODIFNAME><SMARKA>%s</SMARKA>"
            "<SMODEL>M%s</SMODEL><SDIAMETR>%s</SDIAMETR><SWIDTH>6,5</SWIDTH><SHOLESQUANT>5</SHOLESQUANT><SPCD>114,3</SPCD>"
            "<SWHEELOFFSET>40</SWHEELOFFSET><SDIA>66,1</SDIA><STYPE>Лит.</STYPE><SPICTURE>https://example.test/%s.jpg</SPICTURE>"
            "<NPRICE_DELAYED>1000</NPRICE_DELAYED><NREST>%s</NREST></COMMODITY>") % (gid, territory, gid, brand, gid, diameter, gid, stock)


def write_unload(path, items):
    path.write_bytes(("<CATALOG>" + "".join(items) + "</CATALOG>").encode())
    path.with_name(path.name + ".meta.json").write_text(json.dumps({"fetched_at": datetime.utcnow().isoformat(timespec="seconds")}))


def switch(conn, channel, on=True, **blocks):
    old = channels.offs(conn, channel)
    new = categories.applied(old, channel, {"wheels": on})
    new.update({k: set(v) for k, v in blocks.items()})
    channels.set_offs(conn, channel, new, NOW, "owner")
    conn.commit()


def test_nothing_saved_keeps_every_channel_as_before(tmp_path):
    conn = prepared(tmp_path)
    connections.create_account(conn, "Основной", NOW, "owner")
    connections.create_account(conn, "Второй", NOW, "owner")
    assert categories.wheels_on(conn, 1) and not categories.wheels_on(conn, 2)       # the main account: discs as before; the rest: off
    for ch in ("avito:2", channels.SITE, channels.B2B, "ch:5"):
        assert categories.channel_cell(channels.offs(conn, ch), ch, "wheels") is False
    assert wheel_channel.passes(channels.offs(conn, "avito:1"), brand="Brand", diameter="16")


def test_a_second_account_carries_only_the_chosen_discs_and_the_main_one_is_unchanged(tmp_path):
    conn = prepared(tmp_path, wheel_pricing=RULES, wheel_accounts={"1": ["101"], "2": ["201"]})
    main = connections.create_account(conn, "Основной", NOW, "owner")
    other = connections.create_account(conn, "Второй", NOW, "owner")
    for acc, addr in ((main, "101"), (other, "201")):
        connections.save_addresses(conn, acc, "percent", None, [{"name": "Точка", "address_id": addr, "enabled": True, "share": 100,
                                                                "address_text": "Санкт-Петербург, Тестовая %s" % addr}],
                                   NOW, "owner", address_mode="text")
    store.set_state(conn, "public_base", "https://panel.example.test")
    path = tmp_path / "wheels.xml"
    write_unload(path, [disc("1", "T1"), disc("2", "T1", brand="Other"), disc("3", "T1", diameter="18")])

    def feeds():
        results = cycle.run_for_accounts(conn, catalog_xml(commodity_xml()), parse_reference(REF), TODAY, tmp_path / "feed", wheel_path=path)
        assert all(r.ok for r in results), [(r.account_id, r.error) for r in results]
        out = {}
        for acc in (main, other):
            token = connections.get_account(conn, acc)["feed_token"]
            out[acc] = (tmp_path / "feed" / token / "next" / "avito_feed.xml").read_bytes()
        return out

    def wheels(data):
        return sorted((a.findtext("RimBrand"), a.findtext("RimDiameter")) for a in ET.fromstring(data).findall("Ad")
                      if a.findtext("Id").startswith("wheel_"))

    before = feeds()
    assert len(wheels(before[main])) == 3 and wheels(before[other]) == []           # off by default in the second account
    switch(conn, "avito:2", wheel_brands={"OTHER"}, wheel_radii={"18"})
    after = feeds()
    assert wheels(after[other]) == [("Brand", "16")]                                 # only the chosen brand and diameter
    assert wheels(after[main]) == wheels(before[main])                               # the main account untouched
    ids = {a.findtext("Id") for a in ET.fromstring(after[other]).findall("Ad")} & {a.findtext("Id") for a in ET.fromstring(after[main]).findall("Ad")
                                                                                     if a.findtext("Id").startswith("wheel_")}
    assert not ids                                                                   # the ads of discs never share an Id between accounts


def _app(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Основной", NOW, "owner")
    connections.create_account(conn, "Второй", NOW, "owner")
    conn.commit()
    return app, conn


def test_an_empty_section_breaks_nothing(tmp_path):
    app, conn = _app(tmp_path)
    switch(conn, channels.SITE)
    assert wheel_channel.for_channel(conn, channels.SITE, app.config["UNLOAD_PATH"], 1) == []       # no unload of discs: nothing, no error
    assert wheel_channel.count(conn, channels.SITE, channels.offs(conn, channels.SITE), app.config["UNLOAD_PATH"]) is None
    client = app.test_client()
    login(client)
    for url in ("/settings/channels/site?tab=terms", "/settings/channels/avito-2?tab=terms", "/settings/categories",
                "/settings/channels/general"):
        assert client.get(url).status_code == 200, url


def test_the_channel_page_switches_discs_through_was_will_and_the_categories_page_shows_the_same_flag(tmp_path):
    app, conn = _app(tmp_path)
    territory = connections.supplier_territory(conn, 1, active_settings(conn))
    write_unload(wheel_snapshot_path(app.config["UNLOAD_PATH"]), [disc("1", territory), disc("2", territory, brand="Other")])
    conn.execute("UPDATE settings_version SET json = json_set(json, '$.wheel_pricing', json(?))", (json.dumps(RULES),))
    conn.commit()
    client = app.test_client()
    tok = login(client)
    html = client.get("/settings/channels/site?tab=terms").get_data(as_text=True)
    assert 'name="sec_on" value="wheels"' in html and 'name="sec_on" value="wheels" checked' not in html
    assert "пока только у основного" not in html
    keys = re.findall(r'name="t_key" value="([^"]+)"', html)
    on = re.findall(r'name="t_on" value="([^"]+)" checked', html)
    sec = re.findall(r'name="sec_key" value="([^"]+)"', html)
    sec_on = re.findall(r'name="sec_on" value="([^"]+)" checked', html) + ["wheels"]
    data = {"csrf": tok, "t_key": keys, "t_on": on, "sec_list": "1", "sec_key": sec, "sec_on": sec_on, "do": "preview"}
    page = client.post("/settings/channels/site/terms", data=data).get_data(as_text=True)
    assert "Диски, позиций" in page and "data-sec-preview" in page
    assert not categories.channel_cell(channels.offs(conn, channels.SITE), channels.SITE, "wheels")    # the preview saved nothing
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', page).group(1)
    client.post("/settings/channels/site/terms", data=dict(data, do="save", seen=seen, ack="1"))
    assert categories.channel_cell(channels.offs(conn, channels.SITE), channels.SITE, "wheels") is True
    cats = client.get("/settings/categories").get_data(as_text=True)
    assert 'name="on" value="c|wheels|site" checked' in cats                                          # one flag, two places
    page = client.get("/settings/channels/site?tab=terms").get_data(as_text=True)
    assert 'name="wb_on" value="OTHER" checked' in page and 'name="wr_on" value="16" checked' in page
    # the brand «Other» off: only «Brand» goes to the site; the other channels never get it
    data2 = dict(data, wb_key=["BRAND", "OTHER"], wb_on=["BRAND"], wr_key=["16"], wr_on=["16"],
                 sec_on=re.findall(r'name="sec_on" value="([^"]+)" checked', page))
    page2 = client.post("/settings/channels/site/terms", data=data2).get_data(as_text=True)
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', page2).group(1)
    client.post("/settings/channels/site/terms", data=dict(data2, do="save", seen=seen, ack="1"))
    assert channels.offs(conn, channels.SITE)["wheel_brands"] == {"OTHER"}
    found = wheel_channel.for_channel(conn, channels.SITE, app.config["UNLOAD_PATH"], 1)
    assert [d.brand for d, _p in found] == ["Brand"]
    assert wheel_channel.for_channel(conn, "ch:1", app.config["UNLOAD_PATH"], 1) == []
    assert wheel_channel.count(conn, "avito:2", channels.offs(conn, "avito:2"), app.config["UNLOAD_PATH"]) == 0


def test_a_section_without_a_markup_never_goes_and_says_so(tmp_path):
    app, conn = _app(tmp_path)
    territory = connections.supplier_territory(conn, 1, active_settings(conn))
    write_unload(wheel_snapshot_path(app.config["UNLOAD_PATH"]), [disc("1", territory, brand="Nomarkup")])
    switch(conn, channels.SITE)
    assert wheel_channel.for_channel(conn, channels.SITE, app.config["UNLOAD_PATH"], 1) == []
    client = app.test_client()
    login(client)
    html = client.get("/settings/channels/site?tab=terms").get_data(as_text=True)
    assert "Нужна наценка" in html and "Nomarkup" in html


def test_the_file_of_an_added_channel_is_the_same_until_discs_are_switched_on(tmp_path):
    app, conn = _app(tmp_path)
    territory = connections.supplier_territory(conn, 1, active_settings(conn))
    write_unload(wheel_snapshot_path(app.config["UNLOAD_PATH"]), [disc("1", territory), disc("2", territory, diameter="18")])
    conn.execute("UPDATE settings_version SET json = json_set(json, '$.wheel_pricing', json(?))", (json.dumps(RULES),))
    cid = channels.add_extra(conn, "site", "Другой сайт", NOW, "owner")
    conn.commit()
    row = channels.get_extra(conn, cid)
    key = channels.extra_key(cid)
    settings = active_settings(conn)

    def body(with_wheels):
        channel_feed._cache.clear()
        wheels = (lambda: wheel_channel.for_channel(conn, key, app.config["UNLOAD_PATH"], 1)) if with_wheels else None
        return channel_feed.cached(conn, row, settings, lambda: ([], None, {}), wheels)[0]

    plain = body(False)
    assert re.sub(rb'generated="[^"]+"', b"", body(True)) == re.sub(rb'generated="[^"]+"', b"", plain)   # off: byte for byte the same
    switch(conn, key, wheel_radii={"18"})
    got = body(True)
    assert b"<Id>w-1</Id>" in got and b"<Id>w-2</Id>" not in got and b"<GoodsType>\xd0\x94\xd0\xb8\xd1\x81\xd0\xba\xd0\xb8</GoodsType>" in got
    assert b"example.test" not in got                                                 # the supplier's picture links never go out


def test_another_accounts_disc_addresses_never_change_the_main_accounts_digest():
    from tires_sync.wheel_runtime import _config_digest, _legacy_config_digest
    base = {"wheel_pricing": RULES, "wheel_accounts": {"1": ["101"]}}
    more = dict(base, wheel_accounts={"1": ["101"], "2": ["201"]})
    assert _config_digest(base, 2, [], None, 1) == _config_digest(more, 2, [], None, 1) == _config_digest(base, 2, [])   # = before
    assert _legacy_config_digest(more, 2, None, 1) == _legacy_config_digest(base, 2)
    assert _config_digest(more, 2, [], None, 2) != _config_digest(base, 2, [], None, 2)
    assert _config_digest(base, 2, [], {"brands": ["OTHER"], "radii": []}, 1) != _config_digest(base, 2, [], None, 1)


def test_the_site_wheels_need_the_sites_key(tmp_path):
    app, _conn = _app(tmp_path)
    assert app.test_client().get("/api/site/v1/wheels").status_code in (401, 403)
