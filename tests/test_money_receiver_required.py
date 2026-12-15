"""Money without a receiver is not counted (the owner 2026-12-15): the way of a prepayment is obligatory in the forms of the office (a new
order, the card, the operator too), «Отправлен в ТК» asks who got the payment first. The names and the sums are made up."""
from __future__ import annotations

import re

import pytest

from panel_helpers import post
from test_entity_card import as_role, setup as catalog_setup

from tires_sync import finance, order_prepay as op, orders, users

NOW = "2026-12-10T15:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def new_order(owner, tok, **extra):
    return post(owner, "/orders/new", tok, client_name="Иван", client_phone="89001112233", item_goods_id=["1"], item_qty=["4"], **extra)


def test_a_new_order_with_a_prepayment_needs_the_way(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    before = conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    reply = new_order(owner, tok, prepay="1", prepay_amount="3000")
    assert reply.status_code == 200 and "Как получена предоплата" in reply.get_data(as_text=True)
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == before          # nothing made, the window comes back
    reply = new_order(owner, tok, prepay="1", prepay_amount="3000", prepay_way="cash")
    cid = int(re.search(r"/orders/(\d+)$", reply.headers["Location"]).group(1))
    assert op.get(conn, cid)["way"] == "cash"


def test_a_new_order_paid_on_a_card_records_the_receiver(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    reply = new_order(owner, tok, prepay="1", prepay_way="card", prepay_receiver="owner")
    cid = int(re.search(r"/orders/(\d+)$", reply.headers["Location"]).group(1))
    rows = conn.execute("SELECT receiver, amount FROM finance_card_receipt WHERE order_id = ? AND deleted_at = ''", (cid,)).fetchall()
    assert [r[0] for r in rows] == ["owner"] and rows[0][1] == op.order_sum(conn, cid)


def test_the_new_order_window_shows_the_choice(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    html = owner.get("/orders/new").get_data(as_text=True)
    assert "data-prepay-way" in html and "data-prepay-receiver" in html


def test_the_card_of_an_open_order_refuses_a_prepayment_without_the_way(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = int(re.search(r"/orders/(\d+)$", new_order(owner, tok).headers["Location"]).group(1))
    post(owner, "/orders/%d/save" % cid, tok, prepay="1", prepay_opts="1", prepay_way="")
    assert not op.get(conn, cid)["way"]
    assert any("Как получена" in m for m in _flashes(owner))


def _flashes(client):
    with client.session_transaction() as s:
        return [m for _c, m in s.get("_flashes", [])]


def test_the_operator_chooses_the_way_too(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = int(re.search(r"/orders/(\d+)$", new_order(owner, tok).headers["Location"]).group(1))
    op_client = as_role(app, conn, "chats")
    html = op_client.get("/orders/%d" % cid).get_data(as_text=True)
    assert "data-prepay-way" in html
    post(op_client, "/orders/%d/save" % cid, "tok", prepay="1", prepay_part_opts="1", prepay_how="1", prepay_way="cash")
    assert op.get(conn, cid)["way"] == "cash"


def _shipped(conn):
    return conn.execute("SELECT id FROM order_stage WHERE code = 'shipped'").fetchone()[0]


def test_sent_by_a_carrier_asks_who_got_the_money(tmp_path):
    """Заказ без оплаты → «Отправлен в ТК»: сначала «Кто получил оплату?»; ответ — запись «Получено на карту» на сумму и перенос."""
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = int(re.search(r"/orders/(\d+)$", new_order(owner, tok).headers["Location"]).group(1))
    total = op.order_sum(conn, cid)
    reply = post(owner, "/orders/%d/move" % cid, tok, stage_id=str(_shipped(conn)))
    assert reply.status_code == 302 and "/tk-pay" in reply.headers["Location"]
    assert orders.get_card(conn, cid)["stage"]["code"] != "shipped"
    page = owner.get(reply.headers["Location"]).get_data(as_text=True)
    assert "Кто получил оплату" in page and 'name="tk_receiver"' in page
    post(owner, "/orders/%d/move" % cid, tok, stage_id=str(_shipped(conn)), tk_receiver="owner", tk_amount=str(total))
    assert finance.list_receipts(conn, "2026-01-01", "2100-01-01") == []                   # the move refused (no city): nothing written
    from test_intercity import city
    pid = conn.execute("INSERT INTO point (name) VALUES ('Точка-1')").lastrowid
    conn.execute("UPDATE order_card SET point_id = ?, delivery_date = '2026-12-20' WHERE id = ?", (pid, cid))
    conn.commit()
    city(conn, cid)
    conn.commit()
    post(owner, "/orders/%d/move" % cid, tok, stage_id=str(_shipped(conn)), tk_receiver="owner", tk_amount=str(total))
    rows = conn.execute("SELECT receiver, amount FROM finance_card_receipt WHERE order_id = ? AND deleted_at = ''", (cid,)).fetchall()
    assert rows == [("owner", total)]
    assert orders.get_card(conn, cid)["stage"]["code"] in ("shipped", "done")


def test_sent_by_a_carrier_paid_already_asks_nothing(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = int(re.search(r"/orders/(\d+)$", new_order(owner, tok, prepay="1", prepay_way="card", prepay_receiver="owner").headers["Location"]).group(1))
    reply = post(owner, "/orders/%d/move" % cid, tok, stage_id=str(_shipped(conn)))
    assert "/tk-pay" not in reply.headers.get("Location", "")


def test_review_296_an_old_whole_prepayment_without_the_way_still_follows_the_order(tmp_path):
    """Ревью #296: старый заказ с полной предоплатой без способа — сохранение карточки не отказывает, сумма следует за заказом."""
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = int(re.search(r"/orders/(\d+)$", new_order(owner, tok).headers["Location"]).group(1))
    total = op.order_sum(conn, cid)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = ? WHERE id = ?", (total, cid))
    conn.execute("INSERT INTO order_prepay (order_id, way, receiver, full, updated_at, updated_by) VALUES (?, '', '', 1, ?, 'o')", (cid, NOW))
    conn.commit()
    item = conn.execute("SELECT id FROM order_item WHERE order_id = ?", (cid,)).fetchone()[0]
    conn.execute("UPDATE order_item SET qty = 2 WHERE id = ?", (item,))
    conn.commit()
    post(owner, "/orders/%d/save" % cid, tok, prepay="1", prepay_opts="1", prepay_way="")
    assert not any("Как получена" in m for m in _flashes(owner))
    assert orders._row(conn, cid)["prepay_amount"] == op.order_sum(conn, cid) == total / 2
