"""«Остатки по местам» (stock_places, routes_stock; the owner 2026-12-02): every place is read from its own data (the unload, ОТХ of the orders
and by hand, the orders on the way and at a point, the tyres taken from ОТХ), «Свой склад» is off by default and then nothing of it shows or
writes; on, its moves change only its own rows; the feed's stock of ОТХ is the same before and after."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from panel_helpers import login, make_app, post
from test_calendar import as_user, card
from test_mypoint import manager
from tires_sync import connections, order_oth, oth_manual, oth_stock, stock_places as sp, store, users, orders

NOW = "2026-12-02T12:00:00"
PASSWORD = "пароль-для-теста-1"
G1, G2, G3 = "100001", "100002", "s2-300003"


def offer(goods_id, code, name, brand, season, w, h, d):
    return json.dumps({"goods_id": goods_id, "code": code, "name": name, "name_orig": name, "brand_raw": brand, "brand_key": brand.lower(),
                       "season": season, "width": w, "height": h, "diameter": d}, ensure_ascii=False)


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 2, 9, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    connections.list_suppliers(conn)
    conn.execute("INSERT INTO supplier (id, name, created) VALUES (2, 'Второй', '')")
    rows = [(G1, 1, offer(G1, "C-1", "Шина Альфа 205/55 R16", "Alfa", "summer", 205, 55, 16), 12, ""),
            (G2, 1, offer(G2, "C-2", "Шина Бета 185/65 R15", "Beta", "winter", 185, 65, 15), 0, ""),
            (G3, 2, offer(G3, "C-3", "Шина Гамма 225/45 R17", "Gamma", "winter", 225, 45, 17), 4, ""),
            ("100009", 1, offer("100009", "C-9", "Ушла", "Old", "summer", 175, 70, 13), 6, NOW)]
    conn.executemany("INSERT INTO catalog_item (goods_id, supplier_id, data, first_seen, last_seen, last_stock, last_price, gone_since) "
                     "VALUES (?,?,?,'','',?,0,?)", rows)
    alpha = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    test_point = conn.execute("INSERT INTO point (name) VALUES ('Тест точка')").lastrowid
    conn.commit()
    return app, client, tok, conn, alpha, test_point


def item(conn, order_id, goods_id, qty, name="Шина"):
    cur = conn.execute("INSERT INTO order_item (order_id, goods_id, code, name, qty, supplier_price, sale_unit) VALUES (?,?,?,?,?,0,0)",
                       (order_id, goods_id, "", name, qty))
    conn.commit()
    return cur.lastrowid


def world(conn, alpha, test_point):
    ids = {}
    ids["oth"] = card(conn, alpha, "Борис", "oth")
    item(conn, ids["oth"], G1, 4, "Шина Альфа 205/55 R16")
    ids["moving"] = card(conn, alpha, "Пётр", "moving")
    item(conn, ids["moving"], G2, 2, "Шина Бета 185/65 R15")
    ids["placed"] = card(conn, alpha, "Ольга", "placed")
    item(conn, ids["placed"], G1, 1)
    taken = item(conn, ids["placed"], G2, 3)
    conn.execute("INSERT INTO order_item_oth (item_id, order_id, from_item, from_order, qty, at, author) VALUES (?,?,0,0,3,?,'owner')",
                 (taken, ids["placed"], NOW))
    ids["at_point"] = card(conn, alpha, "Анна", "at_point")
    item(conn, ids["at_point"], G3, 4)
    ids["done"] = card(conn, alpha, "Иван", "done")
    item(conn, ids["done"], G1, 4)
    ids["test"] = card(conn, test_point, "Тест", "oth")
    item(conn, ids["test"], G1, 2)
    ids["point_goods"] = card(conn, alpha, "Свои", "at_point")
    item(conn, ids["point_goods"], orders.POINT_GOODS, 2)
    oth_manual.set_qty(conn, G3, alpha, 2, NOW, "owner", "")
    conn.commit()
    return ids


def by(rows, kind):
    return sorted((r["goods_id"], r["qty"], r["order_id"]) for r in rows if r["kind"] == kind)


def test_every_place_is_read_from_its_own_data(tmp_path):
    app, client, tok, conn, alpha, test_point = setup(tmp_path)
    ids = world(conn, alpha, test_point)
    rows = sp.rows(conn)
    assert by(rows, "supplier") == [(G1, 12, None), (G3, 4, None)]                 # no stock 0, no position gone from the unload
    assert by(rows, "oth") == [(G1, 4, ids["oth"]), (G3, 2, None)]                  # the order on «На ОТХ» and the manual one; no test point
    assert by(rows, "transit") == [(G1, 1, ids["placed"]), (G2, 2, ids["moving"])]  # «Заказ оформлен» and «Едет на точку»
    assert by(rows, "at_point") == [(G2, 3, ids["placed"]), (G3, 4, ids["at_point"])]   # «На точке» and the tyres taken from ОТХ; no own goods
    assert not by(rows, "own")                                                      # the module is off
    oth_row = next(r for r in rows if r["kind"] == "oth" and r["order_id"])
    assert oth_row["sale"] == 4 and oth_row["status"] == "На ОТХ" and oth_row["place"] == "ОТХ · Альфа"
    sup = next(r for r in rows if r["kind"] == "supplier" and r["goods_id"] == G3)
    assert sup["place"] == "Второй" and sup["size"] == "225/45 R17" and sup["brand"] == "Gamma" and sup["season"] == "winter"
    assert next(r for r in rows if r["order_id"] == ids["moving"])["size"] == "185/65 R15"     # from the supplier's card


def test_a_stage_of_another_funnel_counts_by_its_role(tmp_path):
    app, client, tok, conn, alpha, test_point = setup(tmp_path)
    pid = orders.create_pipeline(conn, "Опт", NOW)
    order_id = card(conn, alpha, "Опт", "new")
    stage = conn.execute("SELECT id FROM order_stage WHERE pipeline_id = ? AND role = 'moving'", (pid,)).fetchone()[0]
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage, order_id))
    item(conn, order_id, G1, 2)
    assert by(sp.rows(conn), "transit") == [(G1, 2, order_id)]


def test_filters_and_totals(tmp_path):
    app, client, tok, conn, alpha, test_point = setup(tmp_path)
    world(conn, alpha, test_point)
    rows = sp.rows(conn)
    assert {r["goods_id"] for r in sp.narrow(rows, sp.Filters(size="205 55 16"))} == {G1}
    assert {r["goods_id"] for r in sp.narrow(rows, sp.Filters(brand="gam"))} == {G3}
    assert {r["kind"] for r in sp.narrow(rows, sp.Filters(point=alpha))} == {"oth", "transit", "at_point"}
    assert {r["goods_id"] for r in sp.narrow(rows, sp.Filters(season="winter", kind="supplier"))} == {G3}
    total = sp.totals(rows)
    assert total[-1]["label"] == "Всего" and total[-1]["qty"] == sum(r["qty"] for r in rows)
    assert {t["kind"]: t["qty"] for t in total[:-1]} == {"supplier": 16, "oth": 6, "transit": 3, "at_point": 7}


def feed_view(conn):
    return (oth_stock.pieces(conn), oth_stock.by_point(conn), oth_stock.places(conn), order_oth.goods_on_oth(conn),
            conn.execute("SELECT goods_id, last_stock FROM catalog_item ORDER BY goods_id").fetchall())


def test_own_warehouse_off_by_default_and_its_moves_change_only_itself(tmp_path):
    app, client, tok, conn, alpha, test_point = setup(tmp_path)
    world(conn, alpha, test_point)
    assert not sp.own_on(conn)
    try:
        sp.add_place(conn, "Склад 1", NOW, "owner")
        raise AssertionError("must refuse while off")
    except sp.StockError:
        pass
    before = feed_view(conn)
    assert sp.set_own_on(conn, True, NOW, "owner")
    one, two = sp.add_place(conn, "Склад 1", NOW, "owner"), sp.add_place(conn, "Склад 2", NOW, "owner")
    assert sp.move(conn, "in", one, "C-1", 10, NOW, "owner") == 10                  # by the supplier's code
    assert sp.move(conn, "out", one, G1, 3, NOW, "owner") == -3
    assert sp.move(conn, "move", one, G1, 2, NOW, "owner", to_place_id=two) == -2
    assert sp.move(conn, "count", two, G1, 5, NOW, "owner") == 3
    for bad in (("out", one, G1, 99), ("in", one, "нет такой", 1), ("in", one, G1, 0), ("count", two, G1, 5)):
        try:
            sp.move(conn, bad[0], bad[1], bad[2], bad[3], NOW, "owner")
            raise AssertionError(bad)
        except sp.StockError:
            pass
    assert (sp.balance(conn, one, G1), sp.balance(conn, two, G1)) == (5, 5)
    assert by(sp.rows(conn), "own") == [(G1, 5, None), (G1, 5, None)]
    assert feed_view(conn) == before                                                # the feed's stock of ОТХ and the unload: untouched
    sp.set_own_on(conn, False, NOW, "owner")
    assert not by(sp.rows(conn), "own")
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action IN ('stock_own_module', 'stock_place_added', 'stock_move')").fetchone()[0] == 8


def test_no_module_of_the_feed_reads_the_places():
    src = Path(sp.__file__).parent
    for name in ("decide.py", "candidates.py", "sync.py", "feed.py", "cycle.py", "oth_stock.py", "avito_stock.py", "pricing.py",
                 "order_oth.py", "point_payouts.py", "finance_ledger.py", "order_sheet.py"):
        text = (src / name).read_text(encoding="utf-8")
        assert "stock_places" not in text and "stock_move" not in text, name


def test_the_page_the_rights_and_the_switch(tmp_path):
    app, client, tok, conn, alpha, test_point = setup(tmp_path)
    ids = world(conn, alpha, test_point)
    page = client.get("/stock").get_data(as_text=True)
    assert "Остатки по местам" in page and "data-stock-rows" in page and "ОТХ · Альфа" in page and "В пути → Альфа" in page
    assert "data-own-stock" not in page and 'value="own"' not in page
    assert post(client, "/stock/own/place", tok, name="Склад").status_code == 404
    assert post(client, "/stock/own/move", tok, kind="in", place="1", goods=G1, qty="1").status_code == 404
    assert "data-stock-rows" in client.get("/stock?kind=transit").get_data(as_text=True)
    assert "Шина Бета" not in client.get("/stock?kind=supplier").get_data(as_text=True)      # 0 at the supplier
    users.add_user(conn, "zaman", PASSWORD, NOW, role="partner", display_name="Заман")
    partner = as_user(app, conn, "zaman")
    assert partner.get("/stock").status_code == 200
    assert partner.post("/settings/modules", data={"csrf": "tok", "own": "1"}).status_code == 403
    assert manager(app, conn, alpha).get("/stock").status_code == 403
    assert "Модуль: Свой склад" in client.get("/settings/modules").get_data(as_text=True)
    post(client, "/settings/modules", tok, own="1")
    assert sp.own_on(conn)
    post(client, "/stock/own/place", tok, name="Склад")
    place = sp.list_places(conn)[0]["id"]
    post(client, "/stock/own/move", tok, kind="in", place=str(place), goods=G1, qty="7")
    assert sp.balance(conn, place, G1) == 7
    page = client.get("/stock").get_data(as_text=True)
    assert "data-own-stock" in page and "Свой склад · Склад" in page and "data-own-move" in page
    assert partner.post("/stock/own/move", data={"csrf": "tok", "kind": "in", "place": str(place), "goods": G1, "qty": "1"}).status_code == 403
    assert "data-own-move" not in partner.get("/stock").get_data(as_text=True)
    card_page = client.get("/orders/%d" % ids["placed"]).get_data(as_text=True)
    assert "data-stock-where" in card_page and "этот заказ" in card_page and "Свой склад · Склад" in card_page
    assert "data-stock-where" not in manager(app, conn, alpha, "gamma2").get("/orders/%d" % ids["moving"]).get_data(as_text=True)


def test_return_stages_undone_take_test_point_and_shared_code(tmp_path):
    app, client, tok, conn, alpha, test_point = setup(tmp_path)
    back = card(conn, alpha, "Глеб", "return_given")
    item(conn, back, G1, 2)
    late = card(conn, alpha, "Дина", "placed")
    undone = item(conn, late, G2, 1)
    conn.execute("INSERT INTO order_item_oth (item_id, order_id, from_item, from_order, qty, at, author, undone_at) "
                 "VALUES (?,?,0,0,1,?,'owner',?)", (undone, late, NOW, NOW))
    hidden = card(conn, test_point, "Тест", "moving")
    item(conn, hidden, G1, 5)
    conn.commit()
    rows = sp.rows(conn)
    [oth] = [r for r in rows if r["kind"] == "oth"]
    assert (oth["order_id"], oth["qty"], oth["sale"], oth["status"]) == (back, 2, 0, "На возврат")     # lies at the point, not on sale
    assert by(rows, "transit") == [(G2, 1, late)] and not by(rows, "at_point")                        # a take undone: on the way again
    assert sp.where(conn, [G2]) == {G2: [r for r in rows if r["goods_id"] == G2]}                    # the card reads the same rows
    assert sp.where(conn, ["нет такой"]) == {}
    conn.execute("INSERT INTO catalog_item (goods_id, supplier_id, data, first_seen, last_seen, last_stock, last_price, gone_since) "
                 "VALUES ('s2-1', 2, ?, '', '', 1, 0, '')", (offer("s2-1", "C-1", "Дубль", "Alfa", "summer", 205, 55, 16),))
    sp.set_own_on(conn, True, NOW, "owner")
    place = sp.add_place(conn, "Склад", NOW, "owner")
    try:
        sp.move(conn, "in", place, "C-1", 1, NOW, "owner")
        raise AssertionError("a code of two suppliers must be refused")
    except sp.StockError as err:
        assert "Id" in str(err)
    assert sp.move(conn, "in", place, "s2-1", 1, NOW, "owner") == 1
    try:
        sp.add_place(conn, "склад", NOW, "owner")
        raise AssertionError("the same name in another case")
    except sp.StockError:
        pass
