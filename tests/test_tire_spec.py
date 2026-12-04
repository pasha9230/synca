"""«Вес и объём» (tire_spec, the owner 2026-12-04): one tyre's weight and volume entered by hand by the office, shown for 1 piece and for a
quantity on the catalog card (without a script by ?qty=) and in the order card per position and in all; no value is said in words, never 0."""
from __future__ import annotations

import pytest

from panel_helpers import login, make_app, post
from test_calendar import card
from test_mypoint import manager
from tests.test_roles import person
from tires_sync import orders, store, tire_spec

NOW = "2026-12-04T12:00:00"


def test_parse_and_lines():
    assert tire_spec.parse("9,8", "Вес", tire_spec.MAX_KG) == 9.8
    assert tire_spec.parse(" 0.061 ", "Объём", tire_spec.MAX_M3) == 0.061
    assert tire_spec.parse("", "Вес", tire_spec.MAX_KG) is None
    for bad in ("0", "-1", "abc", "1e3", "301", "0,001"):
        with pytest.raises(tire_spec.SpecError):
            tire_spec.parse(bad, "Вес", tire_spec.MAX_KG)
    spec = {"weight": 9.8, "volume": 0.061}
    assert tire_spec.line(spec, 1)["text"] == "9,8 кг · 0,061 м³"
    assert tire_spec.line(spec, 4)["text"] == "39,2 кг · 0,244 м³"
    assert tire_spec.line(None, 4)["text"] == "вес не указан"
    assert tire_spec.line({"weight": 10.0, "volume": None}, 2)["text"] == "20 кг · объём не указан"
    assert tire_spec.kg(1234.5) == "1 234,5 кг"
    with pytest.raises(tire_spec.SpecError):
        tire_spec.parse("0,0004", "Объём", tire_spec.MAX_M3)                                   # would print «0 м³»


def test_save_logs_and_clears(tmp_path):
    conn = store.connect(tmp_path / "db.sqlite")
    assert tire_spec.save(conn, "100", 9.8, 0.061, NOW, "owner") == ("вес не указан · объём не указан", "9,8 кг · 0,061 м³")
    assert tire_spec.save(conn, "100", 9.8, 0.061, NOW, "owner")[0] == "9,8 кг · 0,061 м³"          # no change: no log row
    assert len(tire_spec.log_of(conn, "100")) == 1
    tire_spec.save(conn, "100", None, None, NOW, "partner")
    assert tire_spec.get(conn, ["100"]) == {} and len(tire_spec.log_of(conn, "100")) == 2


def test_catalog_card_block_entry_and_rights(tmp_path):
    app = make_app(tmp_path)
    owner = app.test_client()
    tok = login(owner)
    conn = store.connect(app.config["DB_PATH"])
    html = owner.get("/catalog/item/100").get_data(as_text=True)
    assert "data-tire-spec" in html and "вес не указан" in html and "0 кг" not in html
    r = post(owner, "/catalog/item/100/spec", tok, weight="9,8", volume="0,061")
    assert r.status_code == 302 and tire_spec.get(conn, ["100"])["100"]["weight"] == 9.8
    html = owner.get("/catalog/item/100?qty=2").get_data(as_text=True)
    assert "9,8 кг · 0,061 м³" in html and "19,6 кг · 0,122 м³" in html and "tire_spec.js" in html
    assert "39,2 кг · 0,244 м³" in owner.get("/catalog/item/100").get_data(as_text=True)          # 4 by default: a set
    for odd in ("%C2%B2", "-3", "0", "x"):                                                             # «²» and the like: a set, never a 500
        assert "39,2 кг · 0,244 м³" in owner.get("/catalog/item/100?qty=" + odd).get_data(as_text=True)
    post(owner, "/catalog/item/100/spec", tok, weight="abc", volume="")
    assert tire_spec.get(conn, ["100"])["100"]["weight"] == 9.8                                    # a refused value changes nothing
    for role in ("partner", "chats"):
        who, _c = person(app, role)
        assert who.post("/catalog/item/100/spec", data={"csrf": "tok", "weight": "10", "volume": ""}).status_code == 302
    assert tire_spec.get(conn, ["100"])["100"] == {"weight": 10.0, "volume": None, "at": tire_spec.get(conn, ["100"])["100"]["at"],
                                                   "author": tire_spec.get(conn, ["100"])["100"]["author"]}
    viewer, _c = person(app, "viewer")
    assert viewer.post("/catalog/item/100/spec", data={"csrf": "tok", "weight": "1"}).status_code == 403
    assert 'action="/catalog/item/100/spec"' not in viewer.get("/catalog/item/100").get_data(as_text=True)
    assert owner.post("/catalog/item/100/spec", data={"weight": "1"}).status_code in (400, 403)            # no CSRF
    assert post(owner, "/catalog/item/nope/spec", tok, weight="1").status_code == 404
    assert len(tire_spec.log_of(conn, "100")) == 2                                    # the same value again: no row


def test_order_card_rows_and_total(tmp_path):
    app = make_app(tmp_path)
    owner = app.test_client()
    login(owner)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    pid = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    conn.commit()
    order_id = card(conn, pid, "Иван", "new")
    for goods, qty in (("100", 4), ("200", 2), ("point", 1)):
        conn.execute("INSERT INTO order_item (order_id, goods_id, code, name, qty, supplier_price, sale_unit) VALUES (?,?,?,?,?,0,0)",
                     (order_id, goods, "", "Шина " + goods, qty))
    conn.commit()
    tire_spec.save(conn, "100", 9.8, 0.061, NOW, "owner")
    html = owner.get("/orders/%d" % order_id).get_data(as_text=True)
    assert "1 шт: 9,8 кг · 0,061 м³ / 4 шт: 39,2 кг · 0,244 м³" in html and html.count("data-item-weight") == 1   # no line without data
    total = html.split("data-order-weight>", 1)[1].split("</span>", 1)[0]
    assert total == "Вес и объём (6 шт): 39,2 кг · 0,244 м³ (без данных позиций: 1)"
    assert "data-order-weight" not in manager(app, conn, pid).get("/orders/%d" % order_id).get_data(as_text=True)
    conn.execute("DELETE FROM tire_spec")
    conn.commit()
    html = owner.get("/orders/%d" % order_id).get_data(as_text=True)
    assert "data-item-weight" not in html and "data-order-weight" not in html            # no data: no total line either


def test_rights_tables():
    from tires_sync.panel import common
    assert common.SECTION_OF["tire_spec_save"] == "orders" and "tire_spec_save" not in common.POINT_PAGES
