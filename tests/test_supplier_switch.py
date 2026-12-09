"""«Поставщик включён / выключен» (the owner 2026-12-09): a supplier switched off is used nowhere — no feed, catalog, search, site, client's
catalog, «Остатки по местам», no download — while its settings stay; switched on again, everything is as it was. By default every
supplier is on and nothing changes (the golden feeds of test_tochki_feed_unchanged.py)."""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from test_tochki_feed_unchanged import GOLDEN, SNAPSHOT, TRIAL_1, fixed_clock, prepare  # noqa: F401  (fixed_clock: the golden day)
from test_tochki_panel import app_with, catalog_items, row
from tires_sync import catalog_archive, connections, order_search, stock_places, store, tochki_feed, users
from tires_sync.cli import main
from tires_sync.decide import SETTINGS_DRIVEN
from tires_sync.panel.data import load_merged
from tires_sync.settings_store import active_settings
from tires_sync.suppliers import load_all_parsed

NOW = "2026-12-09T10:00:00"


def feeds(tmp_path) -> dict:
    conn = store.connect(tmp_path / "t.db")
    out = {}
    for account in connections.list_accounts(conn):
        token = account["feed_token"]
        out[account["name"]] = (tmp_path / "feed" / token / "next" / "avito_feed.xml").read_text(encoding="utf-8").replace(token, "TOKEN")
    conn.close()
    return out


def publish_all(tmp_path):
    """As a publication does after a cycle: what the next feed holds is recorded as published (store.commit_pending)."""
    conn = store.connect(tmp_path / "t.db")
    for account in connections.list_accounts(conn):
        store.commit_pending(conn, account["id"], (tmp_path / "feed" / account["feed_token"] / "next" / "avito_feed.xml").read_bytes())
    conn.commit()
    conn.close()


def switch(tmp_path, sid, on):
    conn = store.connect(tmp_path / "t.db")
    changed = connections.set_supplier_on(conn, sid, on, NOW, "owner")
    conn.commit()
    conn.close()
    return changed


@pytest.fixture
def fresh_snapshot():
    SNAPSHOT["fetched_at"] = datetime.utcnow().isoformat(timespec="seconds")       # a fresh load: an old one is not used
    yield
    SNAPSHOT["fetched_at"] = "2026-10-14T09:30:00"


def test_every_supplier_is_on_by_default_and_the_first_cannot_be_switched_off(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    two = connections.create_supplier(conn, "4Точки", NOW, "owner")
    assert [s["on"] for s in connections.list_suppliers(conn)] == [True, True] and connections.suppliers_off(conn) == frozenset()
    with pytest.raises(ValueError):
        connections.set_supplier_on(conn, 1, False, NOW, "owner")
    assert connections.set_supplier_on(conn, two, False, NOW, "owner") is True
    assert connections.set_supplier_on(conn, two, False, NOW, "owner") is False                      # no change: no second record
    assert connections.get_supplier(conn, two)["on"] is False and connections.suppliers_off(conn) == {two}
    journal = [json.loads(r[0]) for r in conn.execute("SELECT detail FROM audit WHERE action = 'supplier_switched'")]
    assert journal == [{"supplier_id": two, "name": "4Точки", "on": False}]
    conn.close()


@pytest.mark.parametrize("feed_switch, trial", [(False, None), (True, TRIAL_1)])
def test_the_feeds_with_4tochki_off_are_those_without_it(tmp_path, fresh_snapshot, feed_switch, trial):
    """«до = после»: 4tochki off, the feeds of every account are byte for byte the golden ones (WebMIM's positions and prices as they were),
    even with its switch «в фид» on and account 1 in the trial (which otherwise publishes it there)."""
    args = prepare(tmp_path, feed_switch, trial)
    switch(tmp_path, 2, False)
    assert main(["run-cycle"] + args) == 0
    built = feeds(tmp_path)
    assert built == json.loads(GOLDEN.read_text(encoding="utf-8"))
    for text in built.values():
        assert "s2-" not in text and "TCH" not in text


def test_off_then_on_brings_everything_back(tmp_path, fresh_snapshot):
    args = prepare(tmp_path, True, TRIAL_1)
    assert main(["run-cycle"] + args) == 0
    before = feeds(tmp_path)
    assert "<Id>s2-TCH900</Id>" in before["Основной"]
    publish_all(tmp_path)                                                          # the 4tochki ad is live on Avito
    conn = store.connect(tmp_path / "t.db")
    settings_before = (connections.get_config(conn, "tochki", 0), conn.execute("SELECT * FROM catalog_item ORDER BY goods_id").fetchall())
    conn.close()
    switch(tmp_path, 2, False)
    assert main(["run-cycle"] + args) == 0
    assert "s2-" not in feeds(tmp_path)["Основной"]
    publish_all(tmp_path)
    conn = store.connect(tmp_path / "t.db")
    removed = conn.execute("SELECT goods_id, reason FROM ad_event WHERE event = 'removed' AND goods_id LIKE 's2-%'").fetchall()
    assert removed and {r[1] for r in removed} == {"supplier_off"}             # the owner's switch: not counted by the mass-removal guard
    assert "supplier_off" in SETTINGS_DRIVEN
    assert connections.get_config(conn, "tochki", 0) == settings_before[0]          # the settings stay
    assert tochki_feed.refresh(conn, None, tmp_path / "unload.xml", datetime.utcnow())["status"] == "off"     # no load while off
    conn.close()
    switch(tmp_path, 2, True)
    assert main(["run-cycle"] + args) == 0
    assert feeds(tmp_path) == before                                              # the same ad (its Id, price) comes back
    conn = store.connect(tmp_path / "t.db")
    rows = conn.execute("SELECT goods_id, supplier_id, gone_since FROM catalog_item ORDER BY goods_id").fetchall()
    conn.close()
    assert rows == [(r[0], r[1], r[-1]) for r in settings_before[1]]                 # nothing was marked «gone» while it was off


def test_a_webmim_supplier_switched_off_is_not_downloaded_nor_used(tmp_path):
    """A secondary WebMIM supplier: off, its file is neither fetched nor read; the panel's set and the cycle's set have none of it."""
    from tires_sync import cli
    app, client, tok, sid = app_with(tmp_path, supplier=True, webmim_address=True)
    conn = store.connect(app.config["DB_PATH"])
    connections.set_supplier_on(conn, sid, False, NOW, "owner")
    conn.commit()
    fetched = []
    original = cli.fetch_for_connection
    cli.fetch_for_connection = lambda c, b, dest, now, http=None, supplier_id=1: fetched.append(supplier_id) or {"items": 1}
    try:
        class Args:
            unload = app.config["UNLOAD_PATH"]
        cli._fetch_suppliers(conn, object(), Args, quiet=True)
    finally:
        cli.fetch_for_connection = original
    assert fetched == [1]
    settings = active_settings(conn)
    for parsed in (load_merged(conn, settings, app.config["UNLOAD_PATH"]), load_all_parsed(conn, settings, app.config["UNLOAD_PATH"])[0]):
        assert sid not in parsed.unavailable and not any(g.startswith("s%d-" % sid) for g in parsed.offers)
    conn.close()


def test_the_catalog_search_and_client_catalog_hide_4tochki_while_off(tmp_path):
    app, client, tok, sid = app_with(tmp_path, rows=[row("T1", rest=12)])
    items, _parsed = catalog_items(app)
    assert "s%d-T1" % sid in items                                                    # on: shown for viewing, as before
    conn = store.connect(app.config["DB_PATH"])
    connections.set_supplier_on(conn, sid, False, NOW, "owner")
    conn.commit()
    conn.close()
    items, _parsed = catalog_items(app)
    assert not any(g.startswith("s%d-" % sid) for g in items)
    assert "/catalog/item/s%d-T1" % sid not in client.get("/catalog?n=500").get_data(as_text=True)
    assert "s%d-T1" % sid not in client.get("/search.json", query_string={"q": "Test Model"}).get_data(as_text=True)
    assert client.get("/catalog/item/s%d-T1" % sid).status_code == 404
    conn = store.connect(app.config["DB_PATH"])
    connections.set_supplier_on(conn, sid, True, NOW, "owner")
    conn.commit()
    conn.close()
    assert "s%d-T1" % sid in catalog_items(app)[0]                                    # on again: as before


def test_the_archive_and_stock_places_leave_out_a_supplier_switched_off(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    two = connections.create_supplier(conn, "Второй", NOW, "owner")
    data = json.dumps({"goods_id": "s%d-77" % two, "code": "77", "name": "Шина 77"})
    conn.execute("INSERT INTO catalog_item (goods_id, supplier_id, data, first_seen, last_seen, last_stock, last_price, gone_since) "
                 "VALUES (?, ?, ?, ?, ?, 8, 1000, '')", ("s%d-77" % two, two, data, NOW, NOW))
    conn.execute("INSERT INTO catalog_item (goods_id, supplier_id, data, first_seen, last_seen, last_stock, last_price, gone_since) "
                 "VALUES (?, ?, ?, ?, ?, 0, 1000, ?)", ("s%d-78" % two, two, data, NOW, NOW, NOW))
    conn.commit()
    places = lambda: [r for r in stock_places.rows(conn, None, kinds=["supplier"]) if r["goods_id"].startswith("s%d-" % two)]
    assert len(places()) == 1 and catalog_archive.not_off(conn) == ""
    key_on = order_search._gone_key(conn)
    connections.set_supplier_on(conn, two, False, NOW, "owner")
    assert places() == []
    assert catalog_archive.gone_offer(conn, "s%d-78" % two) is None
    assert all(not o.goods_id.startswith("s%d-" % two) for o, _ in catalog_archive.gone_offers(conn))
    assert order_search._gone_key(conn) != key_on                                    # the search's memory follows the switch
    assert catalog_archive.item_info(conn, "s%d-77" % two) is not None                # an existing order still reads its position
    connections.set_supplier_on(conn, two, True, NOW, "owner")
    assert len(places()) == 1
    conn.close()


def test_only_the_administrator_switches_and_the_page_shows_it(tmp_path):
    app, client, tok, sid = app_with(tmp_path, rows=[row("T1")])
    page = client.get("/connections/tochki").get_data(as_text=True)
    assert "Выключить поставщика" in page and "Поставщик включён" in page
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, "partner1", "длинный-пароль-1", NOW, role="partner")
    partner = app.test_client()
    with partner.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "partner1", store.get_session_epoch(conn, "partner1"), "tok"
    conn.commit()
    conn.close()
    partner.post("/connections/suppliers/%d/switch" % sid, data={"csrf": "tok", "on": "0"})
    conn = store.connect(app.config["DB_PATH"])
    assert connections.supplier_on(conn, sid)
    conn.close()
    answer = client.post("/connections/suppliers/%d/switch" % sid, data={"csrf": tok, "on": "0"})
    assert answer.status_code == 302
    conn = store.connect(app.config["DB_PATH"])
    assert not connections.supplier_on(conn, sid)
    assert conn.execute("SELECT author FROM audit WHERE action = 'supplier_switched'").fetchone() is not None
    conn.close()
    page = client.get("/connections/tochki").get_data(as_text=True)
    assert "Включить поставщика" in page and "Поставщик выключен" in page
    assert client.post("/connections/suppliers/1/switch", data={"csrf": tok, "on": "0"}).status_code == 302
    conn = store.connect(app.config["DB_PATH"])
    assert connections.supplier_on(conn, 1)
    conn.close()
