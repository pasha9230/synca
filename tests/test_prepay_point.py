"""The point and «Работать как точка» (the owner 2026-12-14: a prepayment is whole unless «Частичная оплата» is ticked): the point never
types a prepayment (its window is read-only, /orders/<id>/save is not among common.POINT_PAGES), so its window shows the prepayment as it
is — the tick «Частичная оплата» ticked or not, the sum «= сумма заказа» — and nothing of the money is opened to it. The names and the sums
are made up."""
from __future__ import annotations

import re

from panel_helpers import post
from test_prepay_answers import office_app

from tires_sync import order_prepay as op, orders, store, users

NOW = "2026-12-10T15:00:00"


def point_card(conn, pid):
    """The point's own sale (order_points.own_sales: «Из наличия точки», never ordered): the order window a point opens; 4 × 5 000."""
    cid = orders.create_card(conn, dict(client_name="Иван", client_phone="+7 900 000 00 01", point_id=pid, deal_kind="stock"), NOW, "o",
                             many_open=True)
    orders.add_item(conn, cid, goods_id="1", name="Nokian 205/55 R16", brand_key="nokian", season="winter", diameter=16, territory="1",
                    qty=4, sale_unit=5000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, now=NOW, author="o")
    conn.commit()
    return cid


def point_user(app, conn, pid):
    users.add_user(conn, "alfa", "pass-word-1", NOW, role="point", point_id=pid)
    conn.commit()
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(user="alfa", epoch=store.get_session_epoch(conn, "alfa"), csrf="tok")
    return client


PARTIAL = re.compile(r'name="prepay_partial" value="1"( checked)?')


def test_the_points_window_shows_the_partial_tick_read_only_and_no_way(tmp_path):
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": "1"}, NOW, "owner")
    op.apply(conn, cid, {}, NOW, "owner", NOW[:10], set(), lambda k: k)                 # whole: 20 000
    html = point_user(app, conn, pid).get("/orders/%d" % cid).get_data(as_text=True)
    assert "<fieldset disabled" in html and 'id="ow-main" method="post"' not in html     # read-only, as before
    assert PARTIAL.search(html).group(1) is None                                        # whole: not ticked
    assert 'name="prepay_way"' not in html and 'name="prepay_receiver"' not in html
    assert "обязательна, если отмечена" not in html and "без «Частичная оплата» = сумма заказа" in html
    assert "4 000" not in html and "4000" not in html                                    # the purchase stays hidden


def test_old_and_partial_orders_show_the_tick_ticked_and_keep_their_sums(tmp_path):
    """До = после: the sum typed before (no row of order_prepay) is partial — the point sees the tick ticked, the sum and the debt stay."""
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 3000 WHERE id = ?", (cid,))
    conn.commit()
    html = point_user(app, conn, pid).get("/orders/%d" % cid).get_data(as_text=True)
    assert PARTIAL.search(html).group(1) == " checked"
    assert orders._row(conn, cid)["prepay_amount"] == 3000.0 and op.debts(conn, [cid]) == {cid: 17000.0}


def test_the_point_still_cannot_save_the_window_nor_make_an_order(tmp_path):
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)
    alfa = point_user(app, conn, pid)
    assert post(alfa, "/orders/%d/save" % cid, "tok", prepay="1", prepay_amount="6000", prepay_part_opts="1").status_code == 403
    assert post(alfa, "/orders/new", "tok", client_name="Пётр", client_phone="89001112244", prepay="1").status_code == 403
    assert orders._row(conn, cid)["prepay"] == 0 and op.get(conn, cid)["way"] == ""


def test_working_as_a_point_the_window_is_the_points(tmp_path):
    app, conn, pid = office_app(tmp_path)
    cid = point_card(conn, pid)
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 3000 WHERE id = ?", (cid,))
    users.add_user(conn, "boss", "pass-word-1", NOW, role="owner")
    conn.commit()
    boss = app.test_client()
    with boss.session_transaction() as session:
        session.update(user="boss", epoch=store.get_session_epoch(conn, "boss"), csrf="tok", as_point=pid)
    html = boss.get("/orders/%d" % cid).get_data(as_text=True)
    assert PARTIAL.search(html).group(1) == " checked" and 'name="prepay_way"' not in html and "<fieldset disabled" in html
    assert post(boss, "/orders/%d/save" % cid, "tok", prepay="1", prepay_amount="", prepay_part_opts="1").status_code == 403
    assert orders._row(conn, cid)["prepay_amount"] == 3000.0
