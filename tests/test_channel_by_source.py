"""The channel of an order without an Avito chat (the owner 2026-12-08): by «Откуда» — the clients' catalog «B2B», «Сайт», a hand-over of
a point «Точки», an order the office typed itself «Офис»; a chosen channel wins; an order of a chat keeps its account (its profit the
same); «Офис», «Точки», «B2B» made once with the shares of account 1; a closed period never counted again. The names and the sums are
made up."""
from __future__ import annotations

from tires_sync import connections, finance_split as fs, order_channel, period_report as pr, store
from test_finance_dash import NOW, card, db, sale, two_accounts

PERIOD = ("2026-11-16", "2026-11-30")


def chan(conn, label) -> int:
    return next(c["id"] for c in fs.settings(conn)["channels"] if c["label"] == label)


def account(conn, name, label):
    found = connections.create_account(conn, name, NOW, "owner")
    connections.set_sheet_label(conn, found, label, NOW, "owner")
    conn.commit()
    return found


def chat(conn, account_id, order_id):
    conn.execute("INSERT INTO avito_chat (account_id, chat_id, order_id) VALUES (?, ?, ?)", (account_id, "c%d" % order_id, order_id))
    conn.commit()


def source(conn, order_id, code):
    conn.execute("UPDATE order_card SET source = ? WHERE id = ?", (code, order_id))
    conn.commit()


def base(conn):
    """Акк-1 (А 50 / Б 50), Акк-2 (А 100). Orders (a sale 20.11 of 4 tyres each): 1 — a chat of Акк-2 (margin 8 000); 2 — the office's own
    (6 000); 3 — the catalog (5 000); 4 — a hand-over of a point, no chat (4 000); 5 — a hand-over of a point in a chat of Акк-1 (3 000);
    6 — the site (2 000); 7 — a chat of an account without a label (1 000)."""
    two_accounts(conn)
    acc1, acc2, nolabel = account(conn, "Первый", "Акк-1"), account(conn, "Второй", "Акк-2"), account(conn, "Третий", "")
    for oid, margin in ((1, 8000), (2, 6000), (3, 5000), (4, 4000), (5, 3000), (6, 2000), (7, 1000)):
        card(conn, oid, "done", "2026-11-20", [(4, 10000, "Альфатайр Зима 205/55 R16")])
        sale(conn, "2026-11-20", oid, 40000, (40000 - margin) / 4)
    chat(conn, acc2, 1)
    source(conn, 3, "shop")
    source(conn, 4, "pvz")
    source(conn, 5, "pvz")
    chat(conn, acc1, 5)
    source(conn, 6, "site")
    chat(conn, nolabel, 7)


def by_label(result) -> dict:
    return {a["label"]: a for a in result["accounts"]}


def test_the_channels_are_made_once_with_the_shares_of_account_1(tmp_path):
    conn = db(tmp_path)
    assert fs.ensure_auto_channels(conn, NOW) == {}                       # no account with shares yet: nothing
    two_accounts(conn)
    made = fs.ensure_auto_channels(conn, NOW)
    assert set(made) == {"b2b", "office", "points", "bot"}
    data = fs.settings(conn)
    acc1 = next(c for c in data["channels"] if c["label"] == "Акк-1")
    for label in ("B2B", "Офис", "Точки", "Бот"):
        c = next(c for c in data["channels"] if c["label"] == label)
        assert c["kind"] == "own" and [(v["from"], v["shares"]) for v in c["versions"]] == [(v["from"], v["shares"]) for v in acc1["versions"]]
    assert any("новый канал: Офис" in e["text"] and "«Акк-1»" in e["text"] for e in fs.finance.list_events(conn, 100))
    # renamed and hidden by the owner: never made again
    office = made["office"]
    fs.save_channels(conn, [{"id": office, "label": "Офис продаж", "aliases": "", "source": "", "hidden": True}], NOW, "owner")
    assert fs.ensure_auto_channels(conn, NOW)["office"] == office
    assert [c["label"] for c in fs.settings(conn)["channels"]].count("Офис") == 0
    # the migration of a base with accounts makes them (and once)
    conn.close()
    conn = store.connect(str(tmp_path / "x.db"))
    assert len([c for c in fs.settings(conn)["channels"] if c["kind"] == "own"]) == 4


def test_a_channel_the_owner_already_has_is_taken_as_it_is(tmp_path):
    conn = db(tmp_path)
    two_accounts(conn)
    own = fs.add_channel(conn, "Точки", "own", NOW, "owner")
    assert fs.ensure_auto_channels(conn, NOW)["points"] == own
    assert not next(c for c in fs.settings(conn)["channels"] if c["id"] == own)["versions"]      # its shares: the owner's, none made up
    assert own not in fs.made_channels(conn) and len(fs.made_channels(conn)) == 3


def test_two_processes_make_them_once(tmp_path):
    """The panel and a timer starting at once: one set of channels (BEGIN IMMEDIATE, the state read again inside)."""
    conn = db(tmp_path)
    two_accounts(conn)
    other = store.connect(str(tmp_path / "x.db"))                       # its migration made them already
    other.execute("SELECT 1").fetchone()
    first = fs.ensure_auto_channels(conn, NOW)
    second = fs.ensure_auto_channels(other, NOW)
    conn.execute("DELETE FROM app_state WHERE key = ?", (fs.AUTO_KEY,))  # as if both had read the state before the other wrote it
    conn.commit()
    fs.ensure_auto_channels(other, NOW)
    labels = [c["label"] for c in fs.settings(conn)["channels"]]
    assert first == second and labels.count("Офис") == labels.count("Точки") == labels.count("B2B") == labels.count("Бот") == 1


def test_the_orders_without_a_chat_go_by_their_source_and_those_of_a_chat_are_the_same(tmp_path):
    conn = db(tmp_path)
    base(conn)
    before = fs.compute(conn, *PERIOD)
    labels_before = fs._order_labels(conn, range(1, 8))
    assert labels_before == {1: "Акк-2", 2: "", 3: "", 4: "", 5: "Акк-1", 6: "Сайт", 7: ""}     # «Сайт» is always there
    fs.ensure_auto_channels(conn, NOW)
    got = fs._order_labels(conn, range(1, 8))
    assert got == {1: "Акк-2", 2: "Офис", 3: "B2B", 4: "Точки", 5: "Акк-1", 6: "Сайт", 7: ""}
    after = fs.compute(conn, *PERIOD)
    a, b = by_label(before), by_label(after)
    for label in ("Акк-1", "Акк-2"):                                       # the orders of a chat: the same profit, the same tyres
        assert (a[label]["profit"], a[label]["sold"], a[label]["revenue"]) == (b[label]["profit"], b[label]["sold"], b[label]["revenue"])
    assert a["без аккаунта"]["profit"] == 16000 and b["без аккаунта"]["profit"] == 1000      # only the chat of an account without a label
    assert (b["Офис"]["profit"], b["B2B"]["profit"], b["Точки"]["profit"], b["Сайт"]["profit"]) == (6000, 5000, 4000, 2000)
    assert after["total"]["profit"] == before["total"]["profit"] and after["total"]["revenue"] == before["total"]["revenue"]
    assert order_channel.of_orders(conn, [2])[2] == {"label": "Офис", "manual": False, "id": chan(conn, "Офис")}


def test_a_chosen_channel_wins_and_the_unknown_is_still_asked_for(tmp_path):
    conn = db(tmp_path)
    base(conn)
    fs.ensure_auto_channels(conn, NOW)
    order_channel.set_channel(conn, 3, chan(conn, "Акк-1"), NOW, "owner")
    assert fs._order_labels(conn, [3])[3] == "Акк-1"
    found = [(i["key"], i.get("order")) for i in pr.build(conn, "custom", *PERIOD)["issues"] if i["kind"] == "noacc"]
    assert found == [("noacc:o7", 7)]                                      # the chat of an account without a label: «Указать канал»
    order_channel.set_channel(conn, 7, chan(conn, "Акк-2"), NOW, "owner")
    left = [i for i in pr.build(conn, "custom", *PERIOD)["issues"] if i["kind"] in ("noacc", "noshare")]
    assert [i["key"] for i in left] == ["noshare:2026-11-16:2026-11-30:сайт"]   # «Сайт» has no shares here: the owner sets them


def test_an_auto_channel_with_nothing_is_not_shown_and_the_shares_split_its_profit(tmp_path):
    conn = db(tmp_path)
    two_accounts(conn)
    acc2 = account(conn, "Второй", "Акк-2")
    card(conn, 1, "done", "2026-11-20", [(4, 10000, "Альфатайр Зима 205/55 R16")])
    sale(conn, "2026-11-20", 1, 40000, 8000)
    chat(conn, acc2, 1)
    before = fs.compute(conn, *PERIOD)
    fs.ensure_auto_channels(conn, NOW)
    after = fs.compute(conn, *PERIOD)
    assert [a["label"] for a in after["accounts"]] == [a["label"] for a in before["accounts"]] == ["Акк-1", "Акк-2"]
    assert after["people"] == before["people"]
    card(conn, 2, "done", "2026-11-21", [(4, 10000, "Альфатайр Зима 205/55 R16")])
    sale(conn, "2026-11-21", 2, 40000, 8500)                              # the office's own order: «Офис», shared as Акк-1 (50 / 50)
    office = by_label(fs.compute(conn, *PERIOD))["Офис"]
    assert office["profit"] == 6000 and office["shares"] == by_label(after)["Акк-1"]["shares"]


def test_a_closed_period_keeps_its_count(tmp_path):
    conn = db(tmp_path)
    base(conn)
    for oid in range(1, 8):                                                # every order has its channel: the period closes
        if oid not in (1, 5):
            order_channel.set_channel(conn, oid, chan(conn, "Акк-1"), NOW, "owner")
    pid = fs.close_period(conn, "2026-11-16", "2026-11-22", NOW, "owner")
    kept = fs.get_period(conn, pid)["result"]
    for oid in range(1, 8):
        if oid not in (1, 5):
            conn.execute("UPDATE order_card SET sale_channel = 0 WHERE id = ?", (oid,))
    conn.commit()
    fs.ensure_auto_channels(conn, NOW)
    assert fs.get_period(conn, pid)["result"] == kept
    assert by_label(kept)["Акк-1"]["profit"] == 8000 - 8000 + 6000 + 5000 + 4000 + 3000 + 2000 + 1000
