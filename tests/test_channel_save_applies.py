"""«Каналы продаж → Сайт»: a save applies at once (the owner 2026-12-25: «включаю Лето, добавляю свои бренды — ничего не сохраняется и не
применяется»). The cycle of the feed stood (the supplier's stocktaking), and only the cycle rebuilt the catalog of the site.

Like a browser: the form of the page → «Проверить» → the second POST «Сохранить» with the fields of the RENDERED window → the page again →
GET /api/site/v1/catalog. Also: a field changed after «Проверить» is said in the window and nothing is written; «Задать наценку
выбранным … и добавляемым» reaches the rows not saved yet; the feed of the main Avito account stays byte for byte the same.
Synthetic data only."""
from __future__ import annotations

import json
import re
from datetime import date
from html.parser import HTMLParser

import pytest

from helpers import catalog_xml, commodity_xml, settings_dict
from panel_helpers import REF_TEXT, login, make_app
from tires_sync import channel_feed, channels, connections, cycle, oth_stock, site_api, store, users
from tires_sync.catalog import parse_reference
from tires_sync.settings_store import _dump

NOW = "2026-10-07T12:00:00"
PRICING = {"IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28}, "IKON TYRES|summer": {"pct_small": 2.0, "pct_large": 3.0},
           "PIRELLI|winter": {"pct_small": -5.85, "pct_large": -6.2}}
UNLOAD = catalog_xml(
    commodity_xml(NNOMMODIF="100"),                                                                    # IKON winter: on the site
    commodity_xml(NNOMMODIF="200", SSEASON="Летняя", SMODEL="Test Model 2"),                           # IKON summer: priced, not published
    commodity_xml(NNOMMODIF="300", SMARKA="Kumho", SMODIFNAME="KUMHO 205/55/16 T 94 KW", SMODEL="KW",  # not in the general settings
                  SMODIFNAME_ORIG="Kumho 205/55/16 T 94 KW", SMNFCODE="TS3"),
)


class Form(HTMLParser):
    """The fields a browser would send from the form whose action ends with `want`."""

    def __init__(self, want):
        super().__init__()
        self.want, self.inside, self.fields, self.buttons = want, False, [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.inside = (a.get("action") or "").endswith(self.want)
            return
        if not self.inside or "disabled" in a:
            return
        if tag == "input" and a.get("name"):
            kind = a.get("type", "text")
            if kind in ("checkbox", "radio"):
                self.fields.append([a["name"], a.get("value", "on"), "checked" in a])
            elif kind not in ("submit", "button"):
                self.fields.append([a["name"], a.get("value", ""), True])
        if tag == "button" and a.get("name"):
            self.buttons.append((a["name"], a.get("value", "")))

    def handle_endtag(self, tag):
        if tag == "form":
            self.inside = False


def form_of(html, want):
    f = Form(want)
    f.feed(html)
    return f


def submit(client, url, form, button, tick=(), untick=(), fill=None, choose=None):
    data = {}
    for name, value, on in form.fields:
        if choose and name in choose:                    # a radio group
            on = value == choose[name]
        if (name, value) in tick:
            on = True
        if (name, value) in untick:
            on = False
        if fill and name in fill:
            value = fill[name]
        if on:
            data.setdefault(name, []).append(value)
    assert button in form.buttons, (button, form.buttons)
    data.setdefault(button[0], []).append(button[1])
    return client.post(url, data=data)


def flashes(html):
    return [re.sub(r"<[^>]+>", "", t).strip() for t in re.findall(r'<div class="flash-text">(.*?)</div>', html, re.S)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    channel_feed._cache.clear()
    app = make_app(tmp_path)
    (tmp_path / "unload.xml").write_bytes(UNLOAD)
    (tmp_path / "unload.xml.meta.json").write_text(json.dumps({"fetched_at": "2026-10-04T08:55:00", "items": 3}))   # 3 days old
    conn = store.connect(app.config["DB_PATH"])
    conn.execute("UPDATE settings_version SET json = ? WHERE id = (SELECT version_id FROM settings_active)",
                 (_dump(settings_dict(pricing=PRICING)),))
    connections.create_account(conn, "Основной", NOW, "owner")
    conn.execute("INSERT OR IGNORE INTO seen_brand (brand_key, first_run) VALUES ('KUMHO', 1)")
    conn.commit()
    key = site_api.issue_key(conn)
    conn.commit()
    client = app.test_client()
    login(client)
    w = {"app": app, "conn": conn, "client": client, "key": key, "tmp": tmp_path}
    w["api"] = lambda path: app.test_client().get("/api/site/v1" + path, headers={"Authorization": "Bearer " + key})
    w["ids"] = lambda: sorted(i["id"] for i in w["api"]("/catalog?limit=500").get_json()["items"])
    from tires_sync.panel.data import load_merged, load_reference
    from tires_sync import site_catalog
    from tires_sync.settings_store import active_settings
    site_catalog.refresh_from(conn, load_merged(conn, active_settings(conn), app.config["UNLOAD_PATH"]),
                              active_settings(conn), load_reference(app.config["REFERENCE_PATH"]), "2026-10-07T15:00:00")
    return w


def test_summer_ticked_on_the_site_is_saved_and_on_the_site_at_once(world):
    client, conn = world["client"], world["conn"]
    assert world["ids"]() == ["100"]                                         # as the cycle left it: winter only
    url = "/settings/channels/site/export"
    page = client.get("/settings/channels/site?tab=export").get_data(as_text=True)
    html = submit(client, url, form_of(page, "/export"), ("do", "preview"), choose={"m_seasons": "own"},
                  tick={("v_seasons", "summer"), ("add_summer", "1")}).get_data(as_text=True)
    assert "data-was-will" in html and "data-reseen" not in html
    r = submit(client, url, form_of(html, "/export"), ("do", "save"))
    assert r.status_code == 302, flashes(r.get_data(as_text=True))
    said = " ".join(flashes(client.get(r.headers["Location"]).get_data(as_text=True)))
    assert "Сайт обновлён по выгрузке поставщика от 04.10.2026 11:55" in said and "ближайший цикл" not in said
    assert "summer" in channels.offs(conn, "site")["seasons_on"]
    again = client.get("/settings/channels/site?tab=export").get_data(as_text=True)    # after a reload: the value is there
    assert 'name="m_seasons" value="own" checked' in again
    assert world["ids"]() == ["100", "200"]                                  # the summer IKON on the site, no cycle needed
    # «Проверить» again with nothing changed: «Уже сохранено» with the moment of the last write
    r = submit(client, url, form_of(again, "/export"), ("do", "preview"))
    said = " ".join(flashes(client.get(r.headers["Location"]).get_data(as_text=True)))
    assert "Уже сохранено (последняя запись — 07.10.2026 15:00)" in said


def test_an_own_brand_with_the_mass_percent_reaches_the_rows_being_added_and_the_site(world):
    client, conn = world["client"], world["conn"]
    url = "/settings/channels/site/brands"
    page = client.get("/settings/channels/site?tab=brands").get_data(as_text=True)
    html = submit(client, url, form_of(page, "/brands"), ("do", "preview"), tick={("add", "KUMHO")}).get_data(as_text=True)
    assert "новый, не сохранён" in html
    win = form_of(html, "/brands")
    assert ["pick", "KUMHO", True] in win.fields                            # the row not saved yet comes ticked
    # in the open window: «Задать наценку выбранным … и добавляемым» — no «отметьте бренды», the percent goes on the new row
    html = submit(client, url, win, ("do", "preview"), fill={"mass|winter|small": "12", "mass|winter|large": "14"}).get_data(as_text=True)
    assert "отметьте бренды" not in html and "data-was-will" in html
    w2 = form_of(html, "/brands")
    assert ["o|KUMHO|winter|small", "12", True] in w2.fields
    r = submit(client, url, w2, ("do", "save"))
    assert r.status_code == 302, flashes(r.get_data(as_text=True))
    assert channels.own_rows(conn, "site")[("KUMHO", "winter")][:2] == (12.0, 14.0)
    said = " ".join(flashes(client.get(r.headers["Location"]).get_data(as_text=True)))
    assert "Сайт обновлён по выгрузке поставщика" in said
    again = client.get("/settings/channels/site?tab=brands").get_data(as_text=True)
    assert 'value="12"' in again and "новый, не сохранён" not in again
    assert "300" in world["ids"]()                                           # the own brand on the site at once


def test_the_mass_percent_with_only_and_added_ticked_reaches_unsaved_rows(world):
    client, conn = world["client"], world["conn"]
    url = "/settings/channels/site/brands"
    page = client.get("/settings/channels/site?tab=brands").get_data(as_text=True)
    html = submit(client, url, form_of(page, "/brands"), ("do", "preview"), tick={("add", "KUMHO")}).get_data(as_text=True)
    win = form_of(html, "/brands")
    html = submit(client, url, win, ("do", "preview"), untick={("pick", "KUMHO")},       # not ticked in the table: «и добавляемым» only
                  fill={"mass|winter|small": "12", "mass|winter|large": "14"}).get_data(as_text=True)
    assert "отметьте бренды" not in html
    assert ["o|KUMHO|winter|small", "12", True] in form_of(html, "/brands").fields


def test_a_change_after_the_check_is_said_and_nothing_is_written(world):
    client, conn = world["client"], world["conn"]
    url = "/settings/channels/site/export"
    page = client.get("/settings/channels/site?tab=export").get_data(as_text=True)
    html = submit(client, url, form_of(page, "/export"), ("do", "preview"), choose={"m_seasons": "own"},
                  tick={("v_seasons", "summer"), ("add_summer", "1")}).get_data(as_text=True)
    win = form_of(html, "/export")
    # the owner unticks «Зима» in the open window and presses «Сохранить» at once
    r = submit(client, url, win, ("do", "save"), untick={("v_seasons", "winter")})
    h = r.get_data(as_text=True)
    assert r.status_code == 200 and "data-reseen" in h and "Вы изменили данные после проверки" in h
    assert h.index("data-reseen") > h.index('id="was-will"')                # in the window itself, where the owner looks
    assert not any(channels.offs(conn, "site").values())                     # nothing written
    assert world["ids"]() == ["100"]
    r = submit(client, url, form_of(h, "/export"), ("do", "save"), tick={("ack", "1")})   # checked again: saved
    assert r.status_code == 302


def test_an_avito_save_says_the_unload_is_old_and_the_site_save_leaves_the_main_feed_byte_for_byte(world):
    client, conn, tmp = world["client"], world["conn"], world["tmp"]
    ref = parse_reference(REF_TEXT)

    def main_feed():
        results = cycle.run_for_accounts(conn, UNLOAD, ref, date(2026, 10, 7), tmp / "feed")
        assert all(r.ok for r in results), [(r.account_id, r.error) for r in results]
        token = connections.get_account(conn, 1)["feed_token"]
        return (tmp / "feed" / token / "next" / "avito_feed.xml").read_bytes()

    main_feed()
    before = main_feed()
    url = "/settings/channels/site/export"
    page = client.get("/settings/channels/site?tab=export").get_data(as_text=True)
    html = submit(client, url, form_of(page, "/export"), ("do", "preview"), choose={"m_seasons": "own"},
                  tick={("v_seasons", "summer"), ("add_summer", "1")}).get_data(as_text=True)
    assert submit(client, url, form_of(html, "/export"), ("do", "save")).status_code == 302
    page = client.get("/settings/channels/site?tab=brands").get_data(as_text=True)
    html = submit(client, "/settings/channels/site/brands", form_of(page, "/brands"), ("do", "preview"), tick={("add", "KUMHO")},
                  fill={"mass|winter|small": "12", "mass|winter|large": "14"}).get_data(as_text=True)
    assert submit(client, "/settings/channels/site/brands", form_of(html, "/brands"), ("do", "save")).status_code == 302
    assert main_feed() == before                                             # the site's settings never touch an Avito feed
    # an Avito account: its feed changes in the cycle only; the unload is 3 days old — said so
    url = "/settings/channels/avito-1/export"
    page = client.get("/settings/channels/avito-1?tab=export").get_data(as_text=True)
    html = submit(client, url, form_of(page, "/export"), ("do", "preview"), choose={"m_studs": "own"},
                  untick={("v_studs", "studded")}).get_data(as_text=True)
    r = submit(client, url, form_of(html, "/export"), ("do", "save"), tick={("ack", "1")})
    assert r.status_code == 302, flashes(r.get_data(as_text=True))
    said = " ".join(flashes(client.get(r.headers["Location"]).get_data(as_text=True)))
    assert "Выгрузка поставщика не обновляется с 04.10.2026 11:55" in said
