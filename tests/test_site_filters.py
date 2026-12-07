"""«Подключения → Сайт → Что выгружать» (site_filters, the owner 2026-12-07): «Как на Авито» by default changes nothing of the catalog of
the site; «Свои настройки» choose brands (with a price), seasons, studs, radii, types of car, suppliers; tyres at the points always go
while the box is on; the preview counts before the save; the feed and the settings of Avito are never touched."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from helpers import make_offer, make_settings
from test_site_api import NOW, world
from tires_sync import filters, oth_stock, site_catalog, site_filters, site_hooks, store
from tires_sync.models import Season
from tires_sync.settings_store import active_settings, get_active


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    from tires_sync import users
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def settings():
    """IKON and PIRELLI winter on Avito; NOKIAN has a price (winter and summer) but is switched off on Avito."""
    return make_settings(pricing={"IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28},
                                  "PIRELLI|winter": {"pct_small": -5.85, "pct_large": -6.2},
                                  "NOKIAN|winter": {"pct_small": 5.0, "pct_large": 5.0}, "NOKIAN|summer": {"pct_small": 5.0, "pct_large": 5.0}})


def offers():
    return [make_offer(goods_id="1"),                                                         # IKON winter R16: on Avito
            make_offer(goods_id="2", brand_key="PIRELLI", brand_raw="Pirelli", diameter=17, studded=True),
            make_offer(goods_id="3", brand_key="NOKIAN", brand_raw="Nokian"),                 # priced, off on Avito
            make_offer(goods_id="4", brand_key="NOKIAN", brand_raw="Nokian", season=Season.SUMMER, diameter=18),
            make_offer(goods_id="5", brand_key="NOBRAND", brand_raw="Nobrand"),               # no price at all
            make_offer(goods_id="6", diameter=14),                                            # below the minimal radius of Avito
            make_offer(goods_id="7", name="IKON старше 3-х лет"),                             # old production
            make_offer(goods_id="8", car_type="C", diameter=15),
            make_offer(goods_id="s2-9", brand_key="PIRELLI", brand_raw="Pirelli")]          # the second supplier


def own(**kw):
    rule = site_filters.clean({"mode": "own", "brands": ["IKON TYRES", "PIRELLI", "NOKIAN"], "seasons": ["summer", "winter", "all"],
                               "studs": ["studded", "plain"], "radii": list(range(13, 25)), "car_types": ["", "C"], "suppliers": [1, 2]})
    rule.update(kw)
    return rule


def ids(conn, rule=None, at_points=None, monkeypatch=None, cfg=None):
    if monkeypatch is not None:
        monkeypatch.setattr(oth_stock, "by_point", lambda conn: dict(at_points or {}))
    return sorted(site_catalog.build(conn, offers(), cfg or settings(), None, None, NOW[:10], rule=rule))


def test_as_on_avito_by_default_the_catalog_is_exactly_what_it_was(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn, cfg = w["conn"], settings()
    assert site_filters.saved(conn) is None and site_filters.get(conn)["mode"] == "avito"
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {("3", w["point"]): 4})
    now = site_catalog.build(conn, offers(), cfg, None, None, NOW[:10])
    # the rule before this change: filters.exclusion_reason with on_oth, a price, the minimum
    before = [o.goods_id for o in offers() if not filters.exclusion_reason(o, cfg, on_oth=o.goods_id == "3")
              and (site_catalog.pricing.position_price(o, cfg) or 0) > 0]
    assert sorted(now) == sorted(before) == ["1", "2", "3", "8", "s2-9"]             # «3»: off on Avito, but at a point
    assert now == site_catalog.build(conn, offers(), cfg, None, None, NOW[:10], rule=site_filters.default())
    site_filters.save(conn, dict(own(), mode="avito", brands=["NOKIAN"]), NOW, "owner")   # the boxes kept, the mode «Как на Авито»
    assert site_catalog.build(conn, offers(), cfg, None, None, NOW[:10]) == now


def test_own_settings_choose_brands_seasons_studs_radii_types_suppliers(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn = w["conn"]
    assert ids(conn, own(), monkeypatch=monkeypatch) == ["1", "2", "3", "4", "6", "8", "s2-9"]   # NOKIAN on; no price, old — never
    assert ids(conn, own(brands=["NOKIAN"])) == ["3", "4"]
    assert ids(conn, own(seasons=["summer"])) == ["4"]
    assert ids(conn, own(studs=["plain"])) == ["1", "3", "4", "6", "8", "s2-9"]               # «2» studded; summer «4» not touched
    assert ids(conn, own(radii=[16])) == ["1", "3", "s2-9"]
    assert ids(conn, own(car_types=["C"])) == ["8"]
    assert ids(conn, own(suppliers=[2])) == ["s2-9"]


def test_tyres_at_the_points_go_always_while_the_box_is_on(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn, at = w["conn"], {("4", w["point"]): 4, ("7", w["point"]): 4}
    assert ids(conn, own(brands=["IKON TYRES"]), at, monkeypatch) == ["1", "4", "6", "8"]     # «4» at a point; «7» old — never
    assert ids(conn, own(brands=["IKON TYRES"], points_always=False), at, monkeypatch) == ["1", "6", "8"]


def test_the_preview_counts_and_the_next_refresh_takes_off_with_a_removed_rev_and_a_ping(tmp_path, monkeypatch):
    w = world(tmp_path)
    conn, cfg = w["conn"], settings()
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    site_catalog.refresh(conn, site_catalog.build(conn, offers(), cfg, None, None, NOW[:10]), NOW)
    rule = own(brands=["IKON TYRES", "NOKIAN"])
    counts = site_filters.preview(conn, offers(), cfg, rule, NOW[:10])
    assert counts == {"now": 4, "then": 5, "removed": 2, "added": 3}           # off: 2, s2-9; on: 3, 4, 6
    assert site_filters.saved(conn) is None                                     # the preview keeps nothing
    assert site_filters.preview(conn, offers(), cfg, rule, NOW[:10], unavailable=[2])["removed"] == 1   # a supplier not read keeps its rows
    said = site_filters.save(conn, rule, NOW, "owner", counts)
    assert "режим: свои настройки" in said
    pings = []
    monkeypatch.setattr(site_hooks, "enqueue", lambda conn, kind, data, now: pings.append((kind, data)))
    done = site_catalog.refresh(conn, site_catalog.build(conn, offers(), cfg, None, None, NOW[:10]), NOW)
    assert done == {"rev": 2, "changed": 3, "removed": 2}
    assert site_catalog.removed_since(conn, 1) == ["2", "s2-9"] and pings == [("catalog.changed", {"rev": 2, "changed": 3, "removed": 2})]
    row = conn.execute("SELECT detail FROM audit WHERE action = 'site_filters'").fetchone()
    assert json.loads(row[0])["then"] == 5
    with pytest.raises(ValueError):
        site_filters.save(conn, own(brands=[]), NOW, "owner")


def test_the_feed_and_the_settings_of_avito_are_never_touched(tmp_path):
    w = world(tmp_path)
    conn, cfg = w["conn"], active_settings(w["conn"])
    raw, reasons = get_active(conn), [filters.exclusion_reason(o, cfg) for o in offers()]
    site_filters.save(conn, own(brands=["NOKIAN"]), NOW, "owner")
    assert get_active(conn) == raw and [filters.exclusion_reason(o, active_settings(conn)) for o in offers()] == reasons
    src = Path(site_filters.__file__).parent
    users = sorted(str(p.relative_to(src)).replace("\\", "/") for p in src.rglob("*.py")
                   if p.name != "site_filters.py" and re.search(r"site_filters\.|import[^\n]*\bsite_filters\b", p.read_text(encoding="utf-8")))
    assert users == ["panel/routes_site.py", "site_catalog.py"]                 # nothing of the feed or of Avito reads it


def test_the_page_previews_saves_once_and_journals(tmp_path):
    from panel_helpers import post
    w = world(tmp_path)
    page = w["owner"].get("/connections/site?tab=export").get_data(as_text=True)
    assert 'name="mode" value="avito" checked' in page and 'data-brand-filter="site-brands"' in page and "data-site-preview" not in page
    form = dict(mode="own", brand=["IKON TYRES"], season=["winter"], stud=["plain", "studded"], radius=["16"], car=[""], supplier=["1"],
                points_always="1")
    shown = post(w["owner"], "/connections/site/filters", "tok", do="preview", **form)
    assert shown.status_code == 200 and "data-site-preview" in shown.get_data(as_text=True)
    assert site_filters.saved(w["conn"]) is None
    r = post(w["owner"], "/connections/site/filters", "tok", do="save", **form)
    assert r.status_code == 302 and r.headers["Location"].endswith("/connections/site?tab=export")
    kept = site_filters.saved(w["conn"])
    assert kept["mode"] == "own" and kept["brands"] == ["IKON TYRES"] and kept["radii"] == [16] and kept["points_always"]
    assert w["conn"].execute("SELECT author FROM audit WHERE action = 'site_filters'").fetchone()[0] == "owner"
    zaman = w["app"].test_client()
    with zaman.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zaman", store.get_session_epoch(w["conn"], "zaman"), "tok"
    assert "data-brand-filter" in zaman.get("/connections/site?tab=export").get_data(as_text=True)
    assert post(zaman, "/connections/site/filters", "tok", do="save", **dict(form, brand=["PIRELLI"])).status_code in (302, 403)
    assert site_filters.saved(w["conn"])["brands"] == ["IKON TYRES"]                      # the partner looks, the administrator changes


def test_a_big_cut_is_saved_only_from_the_window_and_an_empty_group_is_refused(tmp_path, monkeypatch):
    from panel_helpers import post
    from tires_sync.panel import data
    w = world(tmp_path)
    conn = w["conn"]
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: {})
    site_catalog.refresh(conn, site_catalog.build(conn, offers(), settings(), None, None, NOW[:10]), NOW)   # 5 on the site
    parsed = type("P", (), {"offers": {o.goods_id: o for o in offers()}, "unavailable": set()})()
    monkeypatch.setattr(data, "load_merged", lambda *a, **k: parsed)
    monkeypatch.setattr("tires_sync.panel.routes_site.local_iso", lambda: NOW, raising=False)
    form = dict(mode="own", brand=["IKON TYRES"], season=["winter"], stud=["plain", "studded"], radius=["16"], car=[""], supplier=["1"],
                points_always="1")                                                   # left: «1» only — 4 of 5 off
    shown = post(w["owner"], "/connections/site/filters", "tok", do="save", **form)
    page = shown.get_data(as_text=True)
    assert shown.status_code == 200 and "data-site-confirm" in page and site_filters.saved(conn) is None
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', page).group(1)
    other = post(w["owner"], "/connections/site/filters", "tok", do="save_confirmed", seen=seen, **dict(form, radius=["17"]))
    assert other.status_code == 200 and site_filters.saved(conn) is None             # other boxes than in the window: asked again
    r = post(w["owner"], "/connections/site/filters", "tok", do="save_confirmed", seen=seen, **form)
    assert r.status_code == 302 and site_filters.saved(conn)["brands"] == ["IKON TYRES"]
    small = dict(form, brand=["IKON TYRES", "PIRELLI"], season=["winter"], radius=["14", "15", "16", "17"], car=["", "C"], supplier=["1", "2"])
    assert post(w["owner"], "/connections/site/filters", "tok", do="save", **small).status_code == 302   # nothing off: at once
    for key in ("season", "radius", "car", "supplier", "brand"):
        before = site_filters.saved(conn)
        assert post(w["owner"], "/connections/site/filters", "tok", do="save", **dict(small, **{key: []})).status_code == 200
        assert site_filters.saved(conn) == before
        with pytest.raises(ValueError):
            site_filters.check(site_filters.from_form(type("F", (), {"get": dict(small).get,
                                                                      "getlist": lambda self, k, s=dict(small, **{key: []}): s.get(k, [])})()))


@pytest.mark.parametrize("raw", ['{"mode": "own", "brands": 5}', '{"mode": "own", "radii": "16"}', '{"mode": "own", "suppliers": {"a": 1}}',
                                 '[1, 2]', '"own"', 'not json'])
def test_a_broken_rule_in_the_base_reads_as_avito_and_the_tab_opens(tmp_path, raw):
    w = world(tmp_path)
    store.set_state(w["conn"], site_filters.KEY, raw)
    assert site_filters.get(w["conn"])["mode"] == "avito"
    with pytest.raises(ValueError):
        site_filters.clean({"brands": 5})
    assert w["owner"].get("/connections/site?tab=export").status_code == 200
