"""«Канал продажи» of an order and the funnel «B2B» (2026-12-04, step 10 of the map): the channel by default as before, chosen by hand →
«Раздел прибыли» counts it there, «Без канала» of «Требует решения» with its action, a channel without shares asked for, the orders of the
clients' catalog into «B2B», the hand-overs of the points as before. The names and the sums are made up."""
from __future__ import annotations

import pytest
from panel_helpers import login, post

from tires_sync import finance_split as fs, order_channel, orders, period_report as pr, store
from test_finance_dash import NOW, card, db, sale, two_accounts
from test_office_orders_new_view import flag, w  # noqa: F401  (the fixture)


def chan(conn, label) -> int:
    return next(c["id"] for c in fs.settings(conn)["channels"] if c["label"] == label)


def base(conn):
    """Акк-1 (А 50 / Б 50), Акк-2 (А 100). Order 1: a sale 20.11 of 4 tyres, margin 8 000, no chat (no account)."""
    two_accounts(conn)
    card(conn, 1, "done", "2026-11-20", [(4, 10000, "Альфатайр Зима 205/55 R16")])
    sale(conn, "2026-11-20", 1, 40000, 8000)
    conn.commit()


def unknown(conn, order_id):
    """The order in a chat of an Avito account without «Подпись в таблице заказов»: its channel stays unknown (an order without a chat
    goes by «Откуда» since 2026-12-08: test_channel_by_source)."""
    from tires_sync import connections
    acc = connections.create_account(conn, "Без подписи %d" % order_id, NOW, "owner")
    conn.execute("INSERT INTO avito_chat (account_id, chat_id, order_id) VALUES (?, ?, ?)", (acc, "u%d" % order_id, order_id))
    conn.commit()


# ---- the channel -----------------------------------------------------------------------------------------------------------------------

def test_by_default_the_channel_is_found_as_before(tmp_path):
    """No channel chosen: the label of «Раздел прибыли» is the one of before (finance_split._order_labels), the order without a chat
    «без канала»; «Откуда» of a channel still takes its orders."""
    conn = db(tmp_path)
    base(conn)
    shop = orders.create_card(conn, {"client_name": "Клиент", "client_phone": "+79990000001", "source": "shop"}, NOW, "owner")
    got = order_channel.of_orders(conn, [1, shop])
    assert got[1] == {"label": "", "manual": False, "id": None} and got[shop]["label"] == ""
    site = chan(conn, "Сайт")
    fs.save_channels(conn, [{"id": site, "label": "Сайт", "aliases": "", "source": "shop", "hidden": False}], NOW, "owner")
    got = order_channel.of_orders(conn, [1, shop])
    assert got[shop] == {"label": "Сайт", "manual": False, "id": site} and got[1]["label"] == ""
    r = fs.compute(conn, "2026-11-16", "2026-11-30")
    assert [a["label"] for a in r["accounts"]] == ["Акк-1", "Акк-2", "без аккаунта"]
    assert next(a for a in r["accounts"] if a["label"] == "без аккаунта")["profit"] == 8000


def test_a_channel_chosen_by_hand_counts_the_order_there(tmp_path):
    """Order 1 (no chat) → «Акк-2» by hand: its margin 8 000 is Акк-2's, А gets it all (100 %); no problem left; the journal says it;
    back to «Определяется сам» — «без аккаунта» again. The shares and the margin are the same: only the channel moved."""
    conn = db(tmp_path)
    base(conn)
    before = fs.compute(conn, "2026-11-16", "2026-11-30")
    assert before["problems"] and before["total"]["profit"] == 8000
    assert order_channel.set_channel(conn, 1, chan(conn, "Акк-2"), NOW, "owner") is True
    assert order_channel.set_channel(conn, 1, chan(conn, "Акк-2"), NOW, "owner") is False          # nothing changed
    assert order_channel.of_orders(conn, [1])[1] == {"label": "Акк-2", "manual": True, "id": chan(conn, "Акк-2")}
    r = fs.compute(conn, "2026-11-16", "2026-11-30")
    acc2 = next(a for a in r["accounts"] if a["label"] == "Акк-2")
    assert acc2["profit"] == 8000 and acc2["sold"] == 4 and not r["problems"]
    # the net: 8 000 − the points' accrual of «Пункты выдачи» 300 (4 tyres × 75, an expense by itself since 2026-12-07)
    assert {p["name"]: p["share"] for p in r["people"]} == {"Партнёр А": 7700, "Партнёр Б": 0}
    assert r["total"]["profit"] == before["total"]["profit"] and r["total"]["revenue"] == before["total"]["revenue"]
    assert any("Канал продажи: «без канала» → «Акк-2» (выбран вручную)" in e["text"] for e in orders.list_events(conn, 1))
    order_channel.set_channel(conn, 1, "0", NOW, "owner")
    assert order_channel.of_orders(conn, [1])[1]["label"] == "" and fs.compute(conn, "2026-11-16", "2026-11-30")["problems"]


def test_a_channel_is_not_changed_for_a_sale_of_a_closed_period_nor_to_a_hidden_one(tmp_path):
    conn = db(tmp_path)
    base(conn)
    with pytest.raises(orders.OrderError, match="нет в «Разделе прибыли»"):
        order_channel.set_channel(conn, 1, 9999, NOW, "owner")
    order_channel.set_channel(conn, 1, chan(conn, "Акк-2"), NOW, "owner")
    fs.close_period(conn, "2026-11-16", "2026-11-22", NOW, "owner")
    with pytest.raises(orders.OrderError, match="закрытом периоде"):
        order_channel.set_channel(conn, 1, chan(conn, "Акк-1"), NOW, "owner")
    assert order_channel.of_orders(conn, [1])[1]["label"] == "Акк-2"


def test_without_a_channel_the_report_asks_for_it_with_the_action_and_a_channel_without_shares_too(tmp_path):
    """«Требует решения»: «Без канала» of order 1 with the order to choose for; the channel chosen — gone. «Сайт» chosen (no shares):
    «Задайте доли канала» — the panel never makes the shares up."""
    conn = db(tmp_path)
    base(conn)
    found = [i for i in pr.build(conn, "custom", "2026-11-16", "2026-11-30")["issues"] if i["kind"] in ("noacc", "noshare")]
    assert [(i["key"], i["title"], i.get("order")) for i in found] == [("noacc:o1", "Без канала", 1)]
    order_channel.set_channel(conn, 1, chan(conn, "Сайт"), NOW, "owner")
    found = [i for i in pr.build(conn, "custom", "2026-11-16", "2026-11-30")["issues"] if i["kind"] in ("noacc", "noshare")]
    assert [(i["title"], i["link"]) for i in found] == [("Задайте доли канала", "/finance/split/settings")]
    assert "«Сайт»" in found[0]["text"] and "7 700" in found[0]["text"]                     # 8 000 − the points' 300
    order_channel.set_channel(conn, 1, chan(conn, "Акк-1"), NOW, "owner")
    assert not [i for i in pr.build(conn, "custom", "2026-11-16", "2026-11-30")["issues"] if i["kind"] in ("noacc", "noshare")]


def test_the_report_page_gives_the_channel_choice_and_the_card_takes_it_back_to_the_report(tmp_path):
    from test_finance import app_of
    app, conn = app_of(tmp_path)
    base(conn)
    unknown(conn, 1)
    client = app.test_client()
    tok = login(client)
    page = client.get("/finance/report?kind=custom&from=2026-11-16&to=2026-11-30").get_data(as_text=True)
    assert 'action="/orders/1/channel"' in page and "Указать канал" in page
    r = post(client, "/orders/1/channel", tok, channel=str(chan(conn, "Акк-1")), back="/finance/report?kind=custom&from=2026-11-16&to=2026-11-30")
    assert r.status_code == 302 and r.headers["Location"].endswith("/finance/report?kind=custom&from=2026-11-16&to=2026-11-30")
    assert order_channel.of_orders(conn, [1])[1]["label"] == "Акк-1"
    card_page = client.get("/orders/1").get_data(as_text=True)
    assert "data-sale-channel" in card_page and "выбран вручную" in card_page


# ---- the list, the filter, Excel, the side panel ----------------------------------------------------------------------------------------

def test_the_list_shows_and_filters_the_channel_and_the_side_panel_sets_it(w):  # noqa: F811
    conn, ids = w["conn"], w["ids"]
    flag(w, "all")
    fs.save_members(conn, [{"id": None, "name": "Партнёр А", "role": "holder", "logins": []}], NOW, "owner")
    a = fs.settings(conn)["members"][0]["id"]
    fs.save_accounts(conn, [{"label": "Акк-1", "aliases": "", "shares": {a: "100"}}], NOW, "owner")
    conn.commit()
    unknown(conn, ids["c"])
    client = w["app"].test_client()
    tok = login(client)
    r = post(client, "/orders/bulk/channel", tok, id=[str(ids["a"]), str(ids["b"])], channel=str(chan(conn, "Акк-1")), back="/orders?v=list")
    assert r.status_code == 302
    got = order_channel.of_orders(conn, ids.values())
    assert got[ids["a"]]["label"] == got[ids["b"]]["label"] == "Акк-1" and got[ids["c"]]["label"] == ""
    page = client.get("/orders?v=list&ch=%d" % chan(conn, "Акк-1")).get_data(as_text=True)
    assert "<th>Канал</th>" in page and 'data-row="%d"' % ids["a"] in page and 'data-row="%d"' % ids["c"] not in page
    page = client.get("/orders?v=list&ch=none").get_data(as_text=True)
    assert 'data-row="%d"' % ids["c"] in page and 'data-row="%d"' % ids["a"] not in page
    import io
    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(client.get("/orders/export.xlsx?ch=none").data))
    rows = list(book.active.values)
    assert "Канал" in rows[0] and [r[0] for r in rows[1:]] == [ids["c"]]


def test_a_point_never_gets_the_channel(w):  # noqa: F811
    from test_roles import sign_in
    flag(w, "all")
    client = w["app"].test_client()
    sign_in(client, w["conn"], "pt1")
    assert post(client, "/orders/%d/channel" % w["ids"]["a"], "tok", channel="0").status_code in (302, 403)
    assert w["conn"].execute("SELECT sale_channel FROM order_card WHERE id = ?", (w["ids"]["a"],)).fetchone()[0] == 0


# ---- the funnel «B2B» ------------------------------------------------------------------------------------------------------------------

def test_the_catalog_lands_in_b2b_and_the_hand_over_of_a_point_as_before(tmp_path):
    conn = db(tmp_path)
    stage = order_channel.shop_stage(conn, NOW)
    pid = order_channel.b2b_pipeline(conn)
    assert pid and stage["pipeline_id"] == pid and stage["role"] == "new" and stage["name"] == order_channel.B2B_NEW
    names = {s["role"]: s for s in orders.list_stages(conn, pid)}
    assert {"new", "placed", "moving", "at_point", "done", "cancel"} <= set(names)
    assert not names["talk"]["on_board"] and not names["wait"]["on_board"] and names["placed"]["on_board"]
    assert order_channel.shop_stage(conn, NOW)["id"] == stage["id"]                        # made once
    handed = orders.ensure_from_point_stage(conn)                                          # a point's client: «Воронка 1», as before
    assert handed["pipeline_id"] == orders.DEFAULT_PIPELINE and handed["code"] == "from_point"
    # an old order of the catalog stays where it is; moved by hand — the same role, money unchanged
    old = orders.create_card(conn, {"client_name": "Клиент", "client_phone": "+79990000003", "source": "shop"}, NOW, "owner", stage=handed)
    assert orders.get_card(conn, old)["stage"]["pipeline_id"] == orders.DEFAULT_PIPELINE
    # the owner deletes the empty «B2B»: the catalog goes to «Передано с точки» again, never made again
    orders.delete_pipeline(conn, pid)
    assert order_channel.shop_stage(conn, NOW)["code"] == "from_point" and order_channel.b2b_pipeline(conn) is None


def test_the_funnel_is_made_by_the_migration_only_where_the_catalog_has_orders(tmp_path):
    conn = db(tmp_path)
    assert order_channel.b2b_pipeline(conn) is None and len(orders.list_pipelines(conn)) == 1     # a new base: nothing until an order
    old = orders.create_card(conn, {"client_name": "Клиент", "client_phone": "+79990000004", "source": "shop"}, NOW, "owner",
                             stage=orders.ensure_from_point_stage(conn))
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'buyer', ?, 'delivery', 'x')", (old, NOW))
    conn.commit()
    conn.close()
    conn = store.connect(str(tmp_path / "x.db"))
    pid = order_channel.b2b_pipeline(conn)
    assert pid and orders.get_card(conn, old)["stage"]["code"] == "from_point"                 # the old order is not moved


def test_the_side_panel_moves_the_selected_into_b2b(w):  # noqa: F811
    conn, ids = w["conn"], w["ids"]
    flag(w, "all")
    pid = order_channel.ensure_b2b(conn, NOW)
    client = w["app"].test_client()
    tok = login(client)
    page = client.get("/orders?v=list").get_data(as_text=True)
    assert 'action="/orders/bulk/pipeline"' in page and "B2B" in page and 'name="src"' in page
    r = post(client, "/orders/bulk/pipeline", tok, id=[str(ids["a"]), str(ids["b"])], f=str(pid), back="/orders?v=list")
    assert r.status_code == 302
    moved = {k: orders.get_card(conn, v)["stage"] for k, v in ids.items()}
    assert moved["a"]["pipeline_id"] == moved["b"]["pipeline_id"] == pid and moved["c"]["pipeline_id"] == orders.DEFAULT_PIPELINE
    assert moved["a"]["role"] == "new"


def test_an_old_order_of_the_catalog_on_from_point_moves_to_the_first_stage_of_b2b(tmp_path):
    conn = db(tmp_path)
    old = orders.create_card(conn, {"client_name": "Клиент", "client_phone": "+79990000005", "source": "shop"}, NOW, "owner",
                             stage=orders.ensure_from_point_stage(conn))
    pid = order_channel.ensure_b2b(conn, NOW)
    stage = orders.move_to_pipeline(conn, old, pid, NOW, "owner")
    assert stage["pipeline_id"] == pid and stage["role"] == "new"
    assert any("первый этап" in e["text"] for e in orders.list_events(conn, old))


def test_the_funnel_not_made_never_loses_the_order_of_the_client(tmp_path, monkeypatch):
    conn = db(tmp_path)

    def broken(*a, **kw):
        raise orders.OrderError("Название уже у этапа с другой ролью")
    monkeypatch.setattr(orders, "create_pipeline", broken)
    assert order_channel.shop_stage(conn, NOW)["code"] == "from_point"                    # as before
    assert conn.execute("SELECT 1 FROM app_state WHERE key = ?", (order_channel.B2B_KEY,)).fetchone() is None   # tried again next time
    monkeypatch.undo()
    assert order_channel.shop_stage(conn, NOW)["pipeline_id"] == order_channel.b2b_pipeline(conn)


def test_a_payment_to_the_point_in_a_closed_period_keeps_the_channel_too(tmp_path):
    """A refused order (no sale): its point's payment lies on the day of the result — a closed period keeps its channel."""
    conn = db(tmp_path)
    two_accounts(conn)
    card(conn, 2, "cancel", "2026-11-18", [(4, 10000, "Альфатайр Зима 205/55 R16")], reason="не выкупил")
    fs.close_period(conn, "2026-11-16", "2026-11-22", NOW, "owner")
    with pytest.raises(orders.OrderError, match="закрытом периоде"):
        order_channel.set_channel(conn, 2, chan(conn, "Акк-1"), NOW, "owner")


def test_the_channel_is_money_a_manager_of_the_chats_cannot_change_it(w):  # noqa: F811
    from test_roles import sign_in
    flag(w, "all")
    client = w["app"].test_client()
    sign_in(client, w["conn"], "chat1")
    assert "data-sale-channel" not in client.get("/orders/%d" % w["ids"]["a"]).get_data(as_text=True)
    site = str(chan(w["conn"], "Сайт"))
    post(client, "/orders/%d/channel" % w["ids"]["a"], "tok", channel=site)
    post(client, "/orders/bulk/channel", "tok", id=[str(w["ids"]["a"])], channel=site, back="/orders?v=list")
    assert w["conn"].execute("SELECT sale_channel FROM order_card WHERE id = ?", (w["ids"]["a"],)).fetchone()[0] == 0


def test_a_making_left_by_a_killed_process_is_tried_again_later(tmp_path):
    conn = db(tmp_path)
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?)", (order_channel.B2B_KEY, order_channel.MAKING + "2026-11-30T11:55:00"))
    conn.commit()
    assert order_channel.ensure_b2b(conn, NOW) is None                                     # 5 minutes: another process is making it
    assert order_channel.ensure_b2b(conn, "2026-11-30T12:30:00") is not None              # 35 minutes: made
