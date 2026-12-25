"""The B2B price never depends on the Avito feed (the owner 2026-12-18): a position or a disc missing from Avito (not published, not in the
feed, taken off by hand) is priced by our conditions alone and shown; what the feed carries keeps its price to the rouble («до = после»)."""
from __future__ import annotations

import json

from test_b2b_wheels import discs, switch
from test_shop import NOW, make_shop
from tires_sync import b2b_program, b2b_wheels, settings_store, store
from tires_sync.panel import routes_shop as rs


def _prices(app, conn):
    offers = rs._offers(app, conn).offers.values()
    return {v.offer.goods_id: (v.price, v.rec) for v in rs._visible(app, conn, offers, "buyer")}


def _off_avito(conn, goods_ids):
    """Nothing published on Avito, every brand excluded, the positions taken off by hand: the feed of Avito would carry none of them."""
    vid, raw = settings_store.get_active(conn)
    raw["enabled"] = []
    raw["excluded_brands"] = sorted({k.rpartition("|")[0] for k in raw.get("pricing", {})})
    raw["overrides"] = dict(raw.get("overrides") or {}, **{"1:%s" % g: "off" for g in goods_ids})
    conn.execute("UPDATE settings_version SET json = ? WHERE id = ?", (json.dumps(raw, ensure_ascii=False), vid))
    conn.commit()


def _program_on(conn):
    store.set_state(conn, b2b_program.SETTINGS_KEY, json.dumps(dict(b2b_program.DEFAULTS, on=True)))
    b2b_program.set_models(conn, "buyer", {"sells": "1"}, NOW, "owner")
    conn.commit()


def test_tyres_off_avito_keep_the_price_of_our_conditions(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    before = _prices(app, conn)
    assert before and all(rec is None for _p, rec in before.values())
    _off_avito(conn, before)
    assert _prices(app, conn) == before                                        # no program: the conditions, the feed is not read


def test_tyres_off_avito_keep_the_program_price(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    _program_on(conn)
    before = _prices(app, conn)
    assert before and all(rec for _p, rec in before.values())                 # the program prices every position
    _off_avito(conn, before)
    assert _prices(app, conn) == before                                        # the level's discount from our conditions, as before


def _old_visible(conn, login, items, today):
    """The rule before 2026-12-18 (#321): a brand not published on Avito or a disc taken off by hand — hidden."""
    raw = settings_store.get_active(conn)[1]
    rules, manual = raw.get("wheel_pricing") or {}, raw.get("overrides") or {}
    from tires_sync.webmim import brand_key
    out = []
    for item in b2b_wheels.visible(conn, login, items, today):
        disc = item.offer.disc
        hand = manual.get("1:w-" + disc.goods_id)
        if hand == "off" or (not (rules.get(brand_key(disc.brand)) or {}).get("enabled", False) and hand != "on"):
            continue
        out.append(item)
    return out


def test_publish_hides_discs_in_b2b_as_on_avito_and_the_published_keep_their_price(tmp_path):
    """«Публиковать» acts in every channel (the owner 2026-12-25; it replaces 2026-12-18 «Авито не прячет»): a brand not ticked, a disc taken
    off by hand — not shown to the client; a published disc keeps its price, with the level's discount as before."""
    app, client, conn, _ = make_shop(tmp_path)
    rows = [("41", "Brand", "1000", "8"), ("42", "Hidden", "1000", "8"), ("43", "Brand", "2000", "8"), ("44", "Nopct", "1000", "8")]
    rules = {"BRAND": {"pct_small": 10, "pct_large": 10, "enabled": True}, "HIDDEN": {"pct_small": 15, "pct_large": 15, "enabled": False}}
    discs(app, conn, rows=rows, rules=rules)
    vid, raw = settings_store.get_active(conn)
    raw["overrides"] = dict(raw.get("overrides") or {}, **{"1:w-43": "off"})                     # taken off the feed by hand
    conn.execute("UPDATE settings_version SET json = ? WHERE id = ?", (json.dumps(raw, ensure_ascii=False), vid))
    conn.commit()
    switch(conn)
    items = list(b2b_wheels.fresh(conn, app.config["UNLOAD_PATH"]).values())
    for program in (False, True):
        if program:
            _program_on(conn)
        now = {i.offer.disc.goods_id: i.price for i in b2b_wheels.visible(conn, "buyer", items, NOW[:10])}
        old = {i.offer.disc.goods_id: i.price for i in _old_visible(conn, "buyer", items, NOW[:10])}
        assert now == old and set(now) == {"41"}                           # «Hidden» not ticked, 43 off by hand, «Nopct» no price
        if not program:
            assert now == {"41": 1100}
        else:
            assert now["41"] < 1100                                        # the level's discount acts as before
