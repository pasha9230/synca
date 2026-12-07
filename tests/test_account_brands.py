"""«Бренды» of an Avito account (the owner 2026-12-07): an account carries only the brands ticked on its tab; nothing switched off — the
feed as before; the general exclusion stays above it; positions «На ОТХ» stay; the window «было → станет» before saving; the journal."""
from __future__ import annotations

import json
from datetime import date, timedelta

from helpers import catalog_xml, commodity_xml, make_offer, settings_dict
from panel_helpers import login, make_app, post
from tires_sync import account_brands, connections, cycle, publishing, store
from tires_sync.catalog import parse_reference
from tires_sync.filters import exclusion_reason
from tires_sync.settings_store import active_settings, init_settings

NOW = "2026-10-14T10:00:00"
TODAY = date(2026, 10, 14)
REF = parse_reference('<Shiny>\n<make name="Ikon Tyres">\n<model name="Test Model"/>\n</make>\n'
                      '<make name="Pirelli">\n<model name="Test Model"/>\n</make>\n</Shiny>')


def two_brands(n=3):
    rows = [commodity_xml(NNOMMODIF=str(i), SMNFCODE="I%d" % i) for i in range(1, n + 1)]
    rows += [commodity_xml(NNOMMODIF=str(100 + i), SMARKA="Pirelli", SMODIFNAME="PIRELLI 205/55/16 T 94 Test Model",
                           SMODIFNAME_ORIG="Pirelli 205/55/16 T 94 Test Model", SMNFCODE="P%d" % i) for i in range(1, n + 1)]
    return catalog_xml(*rows)


def prepared(tmp_path, accounts=2, **settings):
    conn = store.connect(tmp_path / "t.db")
    init_settings(conn, settings_dict(**settings), NOW)
    for i in range(accounts):
        connections.create_account(conn, "A%d" % (i + 1), NOW, "owner")
        connections.set_live(conn, i + 1, True, NOW, "owner")
    return conn


def feed(tmp_path, conn, account_id):
    token = connections.get_account(conn, account_id)["feed_token"]
    return (tmp_path / "feed" / token / "next" / "avito_feed.xml").read_text(encoding="utf-8")


def test_nothing_switched_off_leaves_the_settings_and_the_feed_as_they_were(tmp_path):
    conn = prepared(tmp_path)
    general = active_settings(conn)
    before = connections.effective_settings(conn, 1, general)
    account_brands.set_off(conn, 2, ["PIRELLI"], NOW, "owner")                # another account's choice
    assert connections.effective_settings(conn, 1, general) == before
    assert before.excluded_brands == general.excluded_brands
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    assert feed(tmp_path, conn, 1).count("<Id>") == 6                        # all brands, as without the tab


def test_a_brand_off_on_one_account_leaves_only_that_account(tmp_path):
    conn = prepared(tmp_path)
    account_brands.set_off(conn, 2, ["PIRELLI"], NOW, "owner")
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    one, two = feed(tmp_path, conn, 1), feed(tmp_path, conn, 2)
    assert one.count("<Id>") == 6
    assert two.count("<Id>") == 3 and "Pirelli" not in two and "PIRELLI" not in two


def test_a_published_brand_switched_off_is_taken_off_in_the_next_cycle(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    cycle.run_for_accounts(conn, two_brands(4), REF, TODAY, tmp_path / "feed")
    publishing.publish_live_accounts(conn, tmp_path / "feed")
    assert len(store.load_published(conn, 1)) == 8
    account_brands.set_off(conn, 1, ["PIRELLI"], NOW, "owner")
    cycle.run_for_accounts(conn, two_brands(4), REF, TODAY + timedelta(days=1), tmp_path / "feed")
    assert feed(tmp_path, conn, 1).count("<Id>") == 4                        # removed, not held by the mass-removal guard


def test_the_general_exclusion_stays_above_the_account_and_oth_stays(tmp_path):
    conn = prepared(tmp_path, excluded_brands=["IKON TYRES"])
    account_brands.set_off(conn, 1, ["PIRELLI"], NOW, "owner")
    eff = connections.effective_settings(conn, 1, active_settings(conn))
    assert eff.excluded_brands == frozenset({"IKON TYRES", "PIRELLI"})
    assert exclusion_reason(make_offer(brand_key="PIRELLI"), eff) == "brand_excluded"
    assert exclusion_reason(make_offer(brand_key="PIRELLI"), eff, on_oth=True) is None         # the tires lie at the point already
    # the general views (catalog, economics, orders) keep the brand: only the feed narrows
    assert connections.effective_settings(conn, 1, active_settings(conn), account_brands=False).excluded_brands == frozenset({"IKON TYRES"})


def test_second_supplier_keys_and_the_journal(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    done = account_brands.set_off(conn, 1, ["S2:IKON TYRES", "PIRELLI"], NOW, "boss")
    assert done == {"off": ["PIRELLI", "S2:IKON TYRES"], "on": []}
    assert account_brands.label("S2:IKON TYRES", {2: "Второй"}) == "IKON TYRES (Второй)"
    assert account_brands.set_off(conn, 1, ["S2:IKON TYRES"], NOW, "boss") == {"off": [], "on": ["PIRELLI"]}
    rows = [(a, json.loads(d)) for a, d in conn.execute("SELECT author, detail FROM audit WHERE action = 'account_brands' ORDER BY id")]
    assert rows[-1] == ("boss", {"account_id": 1, "brand": "PIRELLI", "on": True})
    assert len(rows) == 3


def test_selection_keeps_brands_that_are_not_in_the_list():
    assert account_brands.selection({"A", "B"}, {"B", "GONE"}, ["B"]) == {"A", "GONE"}


def test_preview_counts_what_goes_and_warns_when_the_check_would_stop_the_feed(tmp_path):
    conn = prepared(tmp_path, accounts=1)
    cycle.run_for_accounts(conn, two_brands(4), REF, TODAY, tmp_path / "feed")
    publishing.publish_live_accounts(conn, tmp_path / "feed")
    from tires_sync.webmim import parse_unload
    settings = active_settings(conn)
    parsed = parse_unload(two_brands(4), settings.territory_rn)
    p = account_brands.preview(conn, 1, settings, parsed, REF, {"PIRELLI"}, TODAY + timedelta(days=1))
    assert p["gone"] == 4 and p["came"] == 0 and p["by_brand"] == [{"label": "PIRELLI", "gone": 4, "came": 0}]
    assert p["before_ads"] == 8 and p["after_ads"] == 4 and p["warning"] == ""          # half: the check lets it through
    p = account_brands.preview(conn, 1, settings, parsed, REF, {"PIRELLI", "IKON TYRES"}, TODAY + timedelta(days=1))
    assert p["gone"] == 8 and "не останется" in p["warning"]
    assert account_brands.off(conn, 1) == set()                                        # the preview saves nothing


# --- the panel ------------------------------------------------------------------------------------------------------

def panel(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    connections.create_account(conn, "Второй", NOW, "owner")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    return app, client, tok, conn


def test_tab_lists_the_general_brands_ticked_by_default(tmp_path):
    app, client, tok, conn = panel(tmp_path)
    html = client.get("/connections/avito/1").get_data(as_text=True)
    assert 'data-acc-tab="brands"' in html and "Выгружать на этот аккаунт" in html
    assert 'name="on" value="IKON TYRES" checked' in html and 'name="on" value="PIRELLI" checked' in html


def test_save_goes_through_the_window_and_only_then_writes(tmp_path):
    app, client, tok, conn = panel(tmp_path)
    r = post(client, "/connections/accounts/1/brands/preview", tok, on=["IKON TYRES"])
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "было → станет" in html and "Выключить:</b> PIRELLI" in html
    assert "Снимется объявлений (позиций)" in html and "Не удалось посчитать" not in html          # counted by the cycle's own decisions
    assert 'name="confirm" value="1"' in html and 'name="on" value="IKON TYRES"' in html
    assert account_brands.off(conn, 1) == set()                                        # nothing saved yet
    assert post(client, "/connections/accounts/1/brands", tok, on=["IKON TYRES"]).status_code == 400   # not without the window
    r = post(client, "/connections/accounts/1/brands", tok, on=["IKON TYRES"], confirm="1")
    assert r.status_code == 302 and r.headers["Location"].endswith("/connections/avito/1#tab-brands")
    assert account_brands.off(conn, 1) == {"PIRELLI"} and account_brands.off(conn, 2) == set()
    page = client.get("/connections/avito/1").get_data(as_text=True)
    assert 'name="on" value="PIRELLI" aria-label' in page                               # unticked now
    brands = client.get("/settings/brands").get_data(as_text=True)
    assert "только: Второй" in brands


def test_unchanged_choice_does_not_open_the_window(tmp_path):
    app, client, tok, conn = panel(tmp_path)
    r = post(client, "/connections/accounts/1/brands/preview", tok, on=["IKON TYRES", "PIRELLI"])
    assert r.status_code == 302 and account_brands.off(conn, 1) == set()
