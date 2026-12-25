"""«Публиковать» of discs (the owner 2026-12-25): the ticks of «Общие настройки → Диски» are saved by one «Сохранить» for the whole table
(a row's own button lost the ticks of the other rows) and act in every channel — Avito, the site, the client's panel, an added channel."""
from __future__ import annotations

import json
import re

from panel_helpers import login
from test_channel_sections import NOW, _app, disc, switch, write_unload
from tires_sync import channels, connections, staging, wheel_channel
from tires_sync.fetcher import wheel_snapshot_path
from tires_sync.settings_store import active_settings, confirm_draft, create_draft


def _form(html):
    """The fields of the discs' table as a browser sends them: every input, a checkbox only when checked."""
    part = html[html.index("data-wheel-pricing"):]
    part = part[:part.index("</form>")]
    data = {}
    for tag in re.findall(r"<input[^>]*>", part):
        name = re.search(r'name="([^"]+)"', tag)
        if not name:
            continue
        if 'type="checkbox"' in tag and " checked" not in tag:
            continue
        value = re.search(r'value="([^"]*)"', tag)
        data.setdefault(name.group(1), []).append(value.group(1) if value else "")
    return part, data


def _apply(conn):
    confirm_draft(conn, staging.summary(conn)["draft_id"], NOW, "owner")
    conn.commit()


def _setup(tmp_path, rows):
    app, conn = _app(tmp_path)
    territory = connections.supplier_territory(conn, 1, active_settings(conn))
    write_unload(wheel_snapshot_path(app.config["UNLOAD_PATH"]), [disc(gid, territory, brand=b) for gid, b in rows])
    client = app.test_client()
    return app, conn, client, login(client)


def test_one_save_keeps_every_brand_and_the_page_shows_it_again(tmp_path):
    app, conn, client, tok = _setup(tmp_path, [("1", "Brand"), ("2", "Other"), ("3", "Third")])
    part, data = _form(client.get("/settings/channels/general").get_data(as_text=True))
    assert part.count("Сохранить") == 1 and "В черновик" not in part                  # one button for the whole table
    for key in ("BRAND", "OTHER", "THIRD"):
        data["small|" + key], data["large|" + key] = ["10"], ["15"]
    data["enabled|BRAND"] = data["enabled|THIRD"] = ["1"]                              # ticked in two rows, saved at once
    data["csrf"] = [tok]
    assert client.post("/settings/pricing", data=data).status_code == 302
    _apply(conn)
    from tires_sync.settings_store import get_active
    rules = get_active(conn)[1]["wheel_pricing"]
    assert {k: v["enabled"] for k, v in rules.items()} == {"BRAND": True, "OTHER": False, "THIRD": True}
    part, again = _form(client.get("/settings/channels/general").get_data(as_text=True))     # opened again: all in place
    assert again.get("enabled|BRAND") == ["1"] and again.get("enabled|THIRD") == ["1"] and "enabled|OTHER" not in again
    assert again["small|OTHER"] == ["10.0"] or again["small|OTHER"] == ["10"]
    # the same form again: nothing changed, nothing put in the draft
    again["csrf"] = [tok]
    client.post("/settings/pricing", data=again)
    assert staging.summary(conn)["draft_id"] is None


def test_an_empty_row_is_skipped_a_ticked_one_needs_its_markup(tmp_path):
    app, conn, client, tok = _setup(tmp_path, [("1", "Brand"), ("2", "Other")])
    part, data = _form(client.get("/settings/channels/general").get_data(as_text=True))
    data.update({"csrf": [tok], "small|BRAND": ["10"], "large|BRAND": ["15"]})       # «Other» left empty: not saved, no error
    client.post("/settings/pricing", data=data)
    assert set(staging.effective_raw(conn)["wheel_pricing"]) == {"BRAND"}
    data.update({"enabled|OTHER": ["1"], "rev": [staging.rev(staging.summary(conn)["changes"])]})
    page = client.post("/settings/pricing", data=data, follow_redirects=True).get_data(as_text=True)
    assert "укажите наценку" in page and set(staging.effective_raw(conn)["wheel_pricing"]) == {"BRAND"}


def test_a_brand_set_before_stays_on_the_page_when_the_unload_has_none(tmp_path):
    app, conn, client, tok = _setup(tmp_path, [("1", "Brand")])
    draft = create_draft(conn, {"wheel_pricing": {"GONE": {"pct_small": 5, "pct_large": 6, "enabled": True}}}, NOW)
    confirm_draft(conn, draft, NOW, "owner")
    conn.commit()
    part, data = _form(client.get("/settings/channels/general").get_data(as_text=True))
    assert data.get("enabled|GONE") == ["1"] and "нет в выгрузке сейчас" in part


def test_publish_acts_in_the_site_and_an_added_channel_as_in_the_avito_feed(tmp_path):
    app, conn, client, tok = _setup(tmp_path, [("1", "Brand"), ("2", "Brand"), ("3", "Other"), ("4", "Other")])
    rules = {"BRAND": {"pct_small": 10, "pct_large": 15, "enabled": True}, "OTHER": {"pct_small": 10, "pct_large": 15, "enabled": False}}
    draft = create_draft(conn, {"wheel_pricing": rules, "overrides": {"1:w-2": "off", "1:w-3": "on"}}, NOW)
    confirm_draft(conn, draft, NOW, "owner")
    conn.commit()
    path = app.config["UNLOAD_PATH"]
    for ch in (channels.SITE, "ch:1", "avito:2"):
        switch(conn, ch)
        got = sorted(d.goods_id for d, _p in wheel_channel.for_channel(conn, ch, path, 1))
        assert got == ["1", "3"], ch                  # the brand ticked, minus «− снять с фида»; an unticked brand only by «+ в фид»
    page = client.get("/api/site/v1/wheels")          # the site's own key: refused without it, as before
    assert page.status_code in (401, 403)
    assert json.dumps(wheel_channel.as_json(*wheel_channel.for_channel(conn, channels.SITE, path, 1)[0]))
