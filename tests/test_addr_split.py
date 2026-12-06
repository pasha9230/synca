"""«Не повторять адрес позиции на других аккаунтах» (addr_split, the owner 2026-12-05)."""
from __future__ import annotations

import dataclasses
import re
from collections import Counter
from datetime import date
from xml.etree import ElementTree as ET

from helpers import catalog_xml, commodity_xml, make_settings, settings_dict
from tires_sync import addr_split, connections, cycle, store, sync
from tires_sync.catalog import parse_reference
from tires_sync.models import Action, Decision, DecisionSet, PublishedItem
from tires_sync.settings_store import init_settings

NOW = "2026-12-05T12:00:00"
REF = '<Shiny>\n<make name="Ikon Tyres">\n<model name="Test Model"/>\n</make>\n</Shiny>'
SHARES = (("Север", 40), ("Юг", 40), ("Запад", 20))


def settings_for(base: int):
    return make_settings(point_mode="percent", point_values={str(base + i): float(s) for i, (_n, s) in enumerate(SHARES)})


def keys(base: int):
    return {str(base + i): addr_split.point_key(n) for i, (n, _s) in enumerate(SHARES)}


def taken_from(*placed):
    """placed: ({goods_id: point name}, ...) of the earlier accounts -> what addr_split.taken_before gives."""
    taken = {}
    for one in placed:
        for gid, name in one.items():
            taken.setdefault(gid, Counter())[addr_split.point_key(name)] += 1
    return taken


def names(result, base):
    back = {str(base + i): n for i, (n, _s) in enumerate(SHARES)}
    return {gid: back[p] for gid, p in result.items()}


GIDS = ["g%03d" % i for i in range(100)]
FIRST = {g: ("Север" if i % 5 < 2 else "Юг" if i % 5 < 4 else "Запад") for i, g in enumerate(GIDS)}       # 40/40/20


def test_two_accounts_three_points_no_repeat_and_the_shares_kept():
    s = settings_for(200)
    worst = {g: {"Север": "200", "Юг": "201", "Запад": "202"}[FIRST[g]] for g in GIDS}    # the second account repeats every address
    out = names(addr_split.assign(worst, Counter(), keys(200), taken_from(FIRST), s), 200)
    assert all(out[g] != FIRST[g] for g in GIDS)
    counts = Counter(out.values())
    assert abs(counts["Север"] - 40) <= 1 and abs(counts["Юг"] - 40) <= 1 and abs(counts["Запад"] - 20) <= 1


def test_only_the_repeats_move_and_a_second_cycle_moves_nothing():
    s = settings_for(200)
    mixed = {g: str(200 + (i * 7 % 5 > 1) + (i * 7 % 5 > 3)) for i, g in enumerate(GIDS)}      # its own 40/40/20, partly the same as the first
    first = addr_split.assign(mixed, Counter(), keys(200), taken_from(FIRST), s)
    out = names(first, 200)
    assert all(out[g] != FIRST[g] for g in GIDS)
    counts = Counter(out.values())
    assert abs(counts["Север"] - 40) <= 1 and abs(counts["Юг"] - 40) <= 1 and abs(counts["Запад"] - 20) <= 1
    already = names({g: mixed[g] for g in GIDS}, 200)
    clean = [g for g in GIDS if already[g] != FIRST[g]]
    moved = [g for g in GIDS if first[g] != mixed[g]]
    assert len(moved) < len(GIDS) - len(clean) + 20                       # the repeats plus a few for the shares, not everything
    again = addr_split.assign(first, Counter(), keys(200), taken_from(FIRST), s)
    assert again == first                                                  # stable between cycles
    new = dict(first, g999=None)                                           # a new position later: at most one other moves (the ±1 of the shares)
    after = addr_split.assign(new, Counter(), keys(200), taken_from(dict(FIRST, g999="Север")), s)
    assert sum(after[g] != first[g] for g in GIDS) <= 1 and names(after, 200)["g999"] != "Север"
    counts = Counter(names(after, 200).values())
    assert abs(counts["Север"] - 40.4) <= 1 and abs(counts["Юг"] - 40.4) <= 1 and abs(counts["Запад"] - 20.2) <= 1


def test_three_accounts_three_points_the_third_takes_the_point_left():
    s = settings_for(300)
    second = {g: ("Юг" if FIRST[g] == "Север" else "Север" if FIRST[g] == "Юг" else "Север") for g in GIDS}
    out = names(addr_split.assign({g: None for g in GIDS}, Counter(), keys(300), taken_from(FIRST, second), s), 300)
    assert all(out[g] not in (FIRST[g], second[g]) for g in GIDS)


def test_more_accounts_than_points_takes_the_least_repeated():
    s = settings_for(400)
    a, b, c = {"x": "Север"}, {"x": "Юг"}, {"x": "Север"}
    assert names(addr_split.assign({"x": None}, Counter(), keys(400), taken_from(a, b, c), s), 400) == {"x": "Запад"}
    a, b, c = {"x": "Север"}, {"x": "Юг"}, {"x": "Запад"}
    out = names(addr_split.assign({"x": "400"}, Counter(), keys(400), taken_from(a, b, c), s), 400)
    assert out == {"x": "Север"}                                            # every point repeats once: it stays where it is


def test_the_answer_is_always_a_point_of_the_account_itself():
    s = settings_for(500)
    out = addr_split.assign({g: "999" for g in GIDS[:10]}, Counter(), keys(500), taken_from(FIRST), s)
    assert set(out.values()) <= {"500", "501", "502"}


# --- the decisions of an account (apply) and the cycle --------------------------------------------------------------------------------------

def rows(base):
    return [{"name": n, "address_id": str(base + i), "enabled": True, "share": float(s)} for i, (n, s) in enumerate(SHARES)]


def setup(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    init_settings(conn, settings_dict(), NOW)
    a = connections.create_account(conn, "Первый", NOW, "owner")
    b = connections.create_account(conn, "Второй", NOW, "owner")
    connections.save_addresses(conn, a, "percent", None, rows(100), NOW, "owner")
    connections.save_addresses(conn, b, "percent", None, [dict(r, name=r["name"].upper()) for r in rows(200)], NOW, "owner")   # case aside
    return conn, a, b


def publish(conn, account, points):
    for gid, point in points.items():
        store._upsert(conn, PublishedItem(gid, 5000, 4000.0, point), "", account)
    conn.commit()


def test_apply_keeps_the_ids_prices_and_reasons_and_moves_only_the_address(tmp_path):
    conn, a, b = setup(tmp_path)
    publish(conn, a, {"g1": "100", "g2": "101", "g3": "102"})
    published = {g: PublishedItem(g, 5000, 4000.0, p) for g, p in {"g1": "200", "g2": "201", "g3": "202"}.items()}
    ds = DecisionSet([Decision("g1", Action.KEEP, "unchanged", 5000, "200"),
                      Decision("g2", Action.UPDATE, "price_changed", 5100, "201"),
                      Decision("g3", Action.HOLD, "oth:absent_from_supplier", 5000, "202"),
                      Decision("g4", Action.PUBLISH, "new", 4900, "200")], False)
    s = connections.effective_settings(conn, b, make_settings())
    assert addr_split.apply(conn, b, ds, published, s) is ds                 # the switch off: nothing changes
    addr_split.set_enabled(conn, b, True, NOW, "owner")
    assert addr_split.apply(conn, b, ds, published, s) is ds                 # the first account has it off: nothing to avoid
    addr_split.set_enabled(conn, a, True, NOW, "owner")
    assert addr_split.apply(conn, a, ds, published, s) is ds                 # the first account keeps its addresses
    out = {d.goods_id: d for d in addr_split.apply(conn, b, ds, published, s).decisions}
    assert out["g1"].action is Action.UPDATE and out["g1"].reason == "point_changed" and out["g1"].point != "200"
    assert out["g2"].reason == "price_changed" and out["g2"].price == 5100 and out["g2"].point != "201"
    assert out["g3"].action is Action.HOLD and out["g3"].reason.startswith("oth:") and out["g3"].point != "202"   # OTH too
    assert {d.point for d in out.values()} <= {"200", "201", "202"}
    assert [d.goods_id for d in ds.decisions] == list(out)
    bound = addr_split.apply(conn, b, ds, published, s, bound={"g1"})
    assert next(d for d in bound.decisions if d.goods_id == "g1").point == "200"          # «Распределение по брендам» wins
    audit = [r[0] for r in conn.execute("SELECT action FROM audit WHERE action = 'account_addr_split'")]
    assert len(audit) == 2


def test_a_held_ad_of_oth_gets_the_new_address_and_nothing_else():
    s = make_settings(point_mode="percent", point_values={"200": 50.0, "201": 50.0})
    ad = ET.fromstring("<Ad><Id>X1</Id><SellerAddressID>200</SellerAddressID><Description>Шины в наличии на Юге</Description></Ad>")
    sync._move_held(ad, "201", s)
    assert ad.findtext("SellerAddressID") == "201" and ad.findtext("Id") == "X1" and "Шины в наличии" in ad.findtext("Description")
    foreign = ET.fromstring("<Ad><SellerAddressID>777</SellerAddressID></Ad>")                 # not one of ours: left as saved
    sync._move_held(foreign, "201", s)
    assert foreign.findtext("SellerAddressID") == "777"
    old = ET.fromstring("<Ad><SellerAddressID>200</SellerAddressID></Ad>")                    # the switch off: the decision keeps the
    sync._move_held(old, "201", s, PublishedItem("g1", 1000, 900.0, "201"))                  # published point, the saved ad is not touched
    assert old.findtext("SellerAddressID") == "200"
    sync._move_held(old, "201", s, PublishedItem("g1", 1000, 900.0, "200"))                  # moved by addr_split: the new address
    assert old.findtext("SellerAddressID") == "201"


def feed_of(conn, tmp_path, account):
    path = tmp_path / "feed" / connections.get_account(conn, account)["feed_token"] / "next" / "avito_feed.xml"
    root = ET.fromstring(path.read_text(encoding="utf-8"))
    return {ad.findtext("Id"): ad.findtext("SellerAddressID") for ad in root.iter("Ad")}


def test_the_cycle_puts_the_second_account_at_other_points(tmp_path):
    conn, a, b = setup(tmp_path)
    xml = catalog_xml(*[commodity_xml(NNOMMODIF=str(i)) for i in range(100, 120)])
    cycle.run_for_accounts(conn, xml, parse_reference(REF), date(2026, 12, 5), tmp_path / "feed")
    before_a, before_b = feed_of(conn, tmp_path, a), feed_of(conn, tmp_path, b)
    assert len(before_b) == 20
    gid_of = lambda ad_id: re.sub(r"(-x\d+)?(_a\d+)?(_r\w+)?$", "", ad_id)
    first = {gid_of(i): p for i, p in before_a.items()}
    publish(conn, a, first)
    publish(conn, b, {gid_of(i): {"100": "200", "101": "201", "102": "202"}[first[gid_of(i)]] for i in before_b})   # all the same now
    cycle.run_for_accounts(conn, xml, parse_reference(REF), date(2026, 12, 5), tmp_path / "feed")
    assert feed_of(conn, tmp_path, b) == {i: {"100": "200", "101": "201", "102": "202"}[first[gid_of(i)]] for i in before_b}  # off: as before
    for acc in (a, b):
        addr_split.set_enabled(conn, acc, True, NOW, "owner")
    cycle.run_for_accounts(conn, xml, parse_reference(REF), date(2026, 12, 5), tmp_path / "feed")
    after_a, after_b = feed_of(conn, tmp_path, a), feed_of(conn, tmp_path, b)
    assert after_a == before_a                                                   # the first account keeps its addresses
    assert set(after_b) == set(before_b)                                         # the same Ids
    assert set(after_b.values()) <= {"200", "201", "202"}                        # only its own addresses
    name_a, name_b = {"100": "Север", "101": "Юг", "102": "Запад"}, {"200": "Север", "201": "Юг", "202": "Запад"}
    assert all(name_b[p] != name_a[first[gid_of(i)]] for i, p in after_b.items())
    counts = Counter(name_b[p] for p in after_b.values())
    assert abs(counts["Север"] - 8) <= 1 and abs(counts["Юг"] - 8) <= 1 and abs(counts["Запад"] - 4) <= 1
    view = addr_split.preview(conn, b, lambda acc: connections.effective_settings(conn, acc, make_settings()))
    assert view["same"] == 20 and view["moves"] == 20 and len(view["rows"]) == 20 and view["on"]


def test_the_tab_shows_the_switch_and_saves_it_with_a_record(tmp_path):
    from panel_helpers import login, make_app, post
    app = make_app(tmp_path)
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Основной", NOW, "owner")
    html = client.get("/connections/avito/1").get_data(as_text=True)
    assert "Не повторять адрес позиции на других аккаунтах" in html and "Совпадает адрес с другими аккаунтами" in html
    r = post(client, "/accounts/1/addresses/split", tok, on="1")
    assert r.status_code == 302 and addr_split.enabled(store.connect(app.config["DB_PATH"]), 1)
    assert "Выключить" in client.get("/connections/avito/1").get_data(as_text=True)
    post(client, "/accounts/1/addresses/split", tok, on="0")
    assert not addr_split.enabled(store.connect(app.config["DB_PATH"]), 1)
