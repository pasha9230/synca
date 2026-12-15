"""A new order with «Предоплата» ticked (the owner 2026-12-14): the prepayment is whole unless «Частичная оплата» is ticked — in the window
of «Новый заказ» (before the first save) and on the first save of an empty order made by «Новый заказ» of the board, «Создать заказ» of a
chat and «Добавить заказ» of CRM. The orders made before keep their sums. The names and the sums are made up."""
from __future__ import annotations

import re

import pytest

from panel_helpers import post
from test_chats_pages import setup as chats_setup
from test_entity_card import as_role, setup as catalog_setup

from tires_sync import chats, clients, order_prepay as op, orders, users

NOW = "2026-12-10T15:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def made(reply) -> int:
    assert reply.status_code == 302, reply.get_data(as_text=True)[:400]
    return int(re.search(r"/orders/(\d+)$", reply.headers["Location"]).group(1))


def whole(conn, cid) -> bool:
    total = op.order_sum(conn, cid)
    return (total > 0 and orders._row(conn, cid)["prepay"] == 1 and orders._row(conn, cid)["prepay_amount"] == total
            and op.get(conn, cid)["full"] and op.debts(conn, [cid]) == {})


def add_tyres(conn, cid):
    orders.add_item(conn, cid, goods_id="1", name="Nokian 205/55 R16", brand_key="nokian", season="winter", diameter=16, territory="1",
                    qty=4, sale_unit=5000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, now=NOW, author="o")


# --- «Новый заказ»: the window before the first save ---------------------------------------------------------------------------------------

def test_the_new_order_window_offers_the_partial_tick(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    html = owner.get("/orders/new").get_data(as_text=True)
    assert 'name="prepay_partial"' in html and "без «Частичная оплата» = сумма заказа" in html


def test_a_new_order_with_a_typed_sum_and_no_partial_tick_is_whole(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = made(post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", item_goods_id=["1"], item_qty=["4"],
                    prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000"))
    assert whole(conn, cid)
    assert any("полная (= сумма заказа)" in e["text"] for e in orders.list_events(conn, cid))


def test_a_new_order_with_the_partial_tick_keeps_the_typed_sum(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = made(post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", item_goods_id=["1"], item_qty=["4"],
                    prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000", prepay_partial="1"))
    total = op.order_sum(conn, cid)
    assert orders._row(conn, cid)["prepay_amount"] == 3000.0 and not op.get(conn, cid)["full"]
    assert op.debts(conn, [cid]) == {cid: round(total - 3000, 2)}


def test_the_operators_new_order_is_whole_too(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    masha = as_role(app, conn, "chats")
    cid = made(post(masha, "/orders/new", "tok", client_name="Иван", client_phone="89001112233", item_goods_id=["1"], item_qty=["4"],
                    prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000"))
    assert whole(conn, cid)


def test_a_whole_prepayment_without_positions_is_refused_and_no_order_is_made(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    before = conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    reply = post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000")
    assert reply.status_code == 200 and "сумма заказа 0" in reply.get_data(as_text=True)
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == before
    cid = made(post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000",
                    prepay_partial="1"))                                         # partial without positions: the typed sum, as before
    assert orders._row(conn, cid)["prepay_amount"] == 3000.0 and not op.get(conn, cid)["full"]


def test_a_new_order_without_prepayment_is_as_before(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = made(post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", item_goods_id=["1"], item_qty=["4"]))
    assert orders._row(conn, cid)["prepay"] == 0 and op.get(conn, cid) == {"way": "", "receiver": "", "receipt_id": None, "b2b_entry": None,
                                                                          "full": False}


# --- the empty order of the board, the chat, CRM: the first save ---------------------------------------------------------------------------

def first_save_is_whole(client, tok, conn, cid):
    add_tyres(conn, cid)
    post(client, "/orders/%d/save" % cid, tok, prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000", prepay_opts="1")
    assert whole(conn, cid) and orders._row(conn, cid)["prepay_amount"] == 20000.0


def test_the_blank_order_of_the_board(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    first_save_is_whole(owner, tok, conn, made(post(owner, "/orders/blank", tok)))


def test_the_blank_order_with_its_first_position_typed_in_the_same_press(tmp_path):
    """The empty order: the first position typed in the row and «Предоплата» ticked, one «Сохранить» — whole, not refused for the sum 0."""
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = made(post(owner, "/orders/blank", tok))
    post(owner, "/orders/%d/save" % cid, tok, prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000", prepay_opts="1", goods_id="1", query="C1", qty="4",
         sale_unit="5000")
    assert len(orders.get_card(conn, cid)["items"]) == 1 and whole(conn, cid) and orders._row(conn, cid)["prepay_amount"] == 20000.0


def test_the_order_of_a_chat(tmp_path):
    app, client, tok, conn, account = chats_setup(tmp_path)
    ivan = next(c for c in chats.list_chats(conn) if c["peer_name"] == "Иван")
    post(client, "/chats/%d/create-deal" % ivan["id"], tok)
    cid = chats.get_chat(conn, ivan["id"])["order_id"]
    first_save_is_whole(client, tok, conn, cid)


def test_the_order_added_in_crm(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    orders.ensure_pipeline(conn, NOW)
    first = orders.create_card(conn, dict(client_name="Пётр", client_phone="+7 900 000 00 05"), NOW, "o")
    [(client_id,)] = conn.execute("SELECT client_id FROM client_order WHERE order_id = ?", (first,)).fetchall()
    cid = made(post(owner, "/clients/%d/new-order" % client_id, tok))
    assert cid != first
    first_save_is_whole(owner, tok, conn, cid)


def test_older_orders_keep_their_typed_sums(tmp_path):
    """До = после: an order prepaid before with its typed sum (no row of order_prepay) stays partial, its sum and debt unchanged."""
    app, owner, tok, conn = catalog_setup(tmp_path)
    orders.ensure_pipeline(conn, NOW)
    cid = orders.create_card(conn, dict(client_name="Пётр", client_phone="+7 900 000 00 06"), NOW, "o")
    add_tyres(conn, cid)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 3000 WHERE id = ?", (cid,))
    conn.commit()
    assert op.debts(conn, [cid]) == {cid: 17000.0}
    post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", item_goods_id=["1"], item_qty=["4"], prepay="1")
    assert orders._row(conn, cid)["prepay_amount"] == 3000.0 and op.debts(conn, [cid]) == {cid: 17000.0}


def test_a_refused_first_position_keeps_the_prepayment_tick_in_the_window(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = made(post(owner, "/orders/blank", tok))
    page = post(owner, "/orders/%d/save" % cid, tok, prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000", prepay_opts="1", goods_id="", query="нет такой шины",
                qty="4", sale_unit="")
    assert orders.get_card(conn, cid)["items"] == [] and orders._row(conn, cid)["prepay"] == 0
    assert re.search(r'name="prepay" value="1" checked', page.get_data(as_text=True))


def test_a_refused_prepayment_of_a_new_order_leaves_no_partial_one(tmp_path, monkeypatch):
    app, owner, tok, conn = catalog_setup(tmp_path)
    def refuse(*args, **kwargs):
        raise op.PrepayError("нельзя.")
    monkeypatch.setattr(op, "apply", refuse)
    cid = made(post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", item_goods_id=["1"], item_qty=["4"],
                    prepay="1", prepay_way="cash", prepay_how="1", prepay_amount="3000"))
    assert orders._row(conn, cid)["prepay"] == 0 and op.debts(conn, [cid]) == {}
