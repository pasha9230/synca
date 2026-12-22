"""The owner 2026-12-22 (audit 22.12, п.3): the clients' catalog counts in «B2B», the site in «Сайт», the bot in «Бот» — even when the
responsible has a signature of an Avito account (was 2026-12-09: the signature first). A channel chosen by hand still wins; the office's
own orders keep the signature; a closed period keeps its count. «Было → станет» on made-up data. The names and the sums are made up."""
from __future__ import annotations

from tires_sync import finance_split as fs, order_channel, users
from test_channel_by_source import PERIOD, base, by_label, chan, source
from test_finance_dash import NOW, card, db, sale


def signed(conn):
    """base() + manager «Анна» signed «Акк-1» is the responsible of the office's own 2, the catalog 3, the site 6 and the bot 8 (1 500)."""
    base(conn)
    users.add_user(conn, "anna", "pass-word-1", NOW, role="partner")
    users.set_sheet_label(conn, "anna", "Акк-1", NOW, "owner")
    card(conn, 8, "done", "2026-11-20", [(4, 10000, "Альфатайр Зима 205/55 R16")])
    sale(conn, "2026-11-20", 8, 40000, (40000 - 1500) / 4)
    source(conn, 8, "bot")
    conn.execute("UPDATE order_card SET responsible = 'anna' WHERE id IN (2, 3, 6, 8)")
    conn.commit()


def old_rule(monkeypatch):
    monkeypatch.setattr(fs, "SOURCE_FIRST", ())
    monkeypatch.setattr(fs, "SOURCE_ROLE", {"shop": "b2b", "pvz": "points"})


def test_the_catalog_the_site_and_the_bot_go_by_source_before_the_signature(tmp_path, monkeypatch):
    conn = db(tmp_path)
    signed(conn)
    fs.ensure_auto_channels(conn, NOW)
    with monkeypatch.context() as m:
        old_rule(m)
        was_labels = fs._order_labels(conn, range(1, 9))
        was = fs.compute(conn, *PERIOD)
    now_labels = fs._order_labels(conn, range(1, 9))
    now = fs.compute(conn, *PERIOD)
    assert was_labels == {1: "Акк-2", 2: "Акк-1", 3: "Акк-1", 4: "Точки", 5: "Акк-1", 6: "Акк-1", 7: "", 8: "Акк-1"}
    assert now_labels == {1: "Акк-2", 2: "Акк-1", 3: "B2B", 4: "Точки", 5: "Акк-1", 6: "Сайт", 7: "", 8: "Бот"}
    a, b = by_label(was), by_label(now)
    print("было:", {k: v["profit"] for k, v in a.items()}, "\nстанет:", {k: v["profit"] for k, v in b.items()})
    assert a["Акк-1"]["profit"] == 6000 + 5000 + 3000 + 2000 + 1500 and b["Акк-1"]["profit"] == 6000 + 3000
    assert (b["B2B"]["profit"], b["Сайт"]["profit"], b["Бот"]["profit"]) == (5000, 2000, 1500)
    assert now["total"]["profit"] == was["total"]["profit"] and now["total"]["revenue"] == was["total"]["revenue"]
    assert a["Акк-2"] == b["Акк-2"]


def test_a_chosen_channel_still_wins_and_a_chat_of_a_catalog_order_goes_by_source(tmp_path):
    conn = db(tmp_path)
    signed(conn)
    fs.ensure_auto_channels(conn, NOW)
    order_channel.set_channel(conn, 3, chan(conn, "Акк-2"), NOW, "owner")
    assert fs._order_labels(conn, [3])[3] == "Акк-2"
    source(conn, 5, "shop")                                               # a chat of Акк-1, but the catalog's order: «B2B»
    assert fs._order_labels(conn, [5])[5] == "B2B"


def test_no_channel_of_the_source_keeps_the_signature(tmp_path, monkeypatch):
    """«Бот» not made (no account with shares when the base started, or the owner's own set): the signature, as before."""
    conn = db(tmp_path)
    signed(conn)
    monkeypatch.setattr(fs, "AUTO_CHANNELS", (("b2b", "B2B"), ("office", "Офис"), ("points", "Точки")))
    raw = fs._auto_raw(conn)
    raw.pop("bot", None)
    conn.execute("UPDATE app_state SET value = ? WHERE key = ?", (fs.json.dumps(raw), fs.AUTO_KEY))
    conn.commit()
    fs.ensure_auto_channels(conn, NOW)
    got = fs._order_labels(conn, [3, 8])
    assert got[3] == "B2B" and got[8] == "Акк-1"


def test_a_closed_period_keeps_its_count(tmp_path):
    conn = db(tmp_path)
    signed(conn)
    for oid in (4, 6, 7):                                                  # «Сайт» has no shares here
        order_channel.set_channel(conn, oid, chan(conn, "Акк-1"), NOW, "owner")
    pid = fs.close_period(conn, "2026-11-16", "2026-11-22", NOW, "owner")
    kept = fs.get_period(conn, pid)["result"]
    fs.ensure_auto_channels(conn, NOW)
    assert fs.get_period(conn, pid)["result"] == kept
    assert by_label(kept)["Акк-1"]["profit"] > 0 and "Бот" not in by_label(kept)    # closed with the old channels
