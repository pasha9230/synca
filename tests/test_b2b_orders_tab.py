"""«Заказы» → «B2C» / «B2B» (the owner 2026-12-07, b2b_orders): the orders of the clients' catalog on their own tab (they lay in the funnel
«B2B» unseen), a new one lit until taken in work, the office told (the bell, Telegram; no task), the mark «B2B» and the count of the menu, the search. Made-up names and numbers."""
from __future__ import annotations

import json

import pytest

from panel_helpers import login
from test_roles import PASSWORD, sign_in
from test_shop_cart import add, checkout, keys, page, shop
from tires_sync import b2b_orders, clients, order_alerts, order_channel, order_notify, orders, store, users

NOW = "2026-10-07T12:00:00"


def placed(tmp_path, **kw):
    """A catalog order of «buyer» (2 tyres, delivery); the office: the owner, the partner «zaman1» (the manager of the clients' orders),
    the operator «oper1», a viewer «view1» (never told)."""
    app, client, conn, tg, pid = shop(tmp_path, **kw)
    users.add_user(conn, "oper1", PASSWORD, NOW, role="chats")
    users.add_user(conn, "view1", PASSWORD, NOW, role="viewer")
    order_notify.set_user_chat(conn, "oper1", "777", NOW, "owner")
    conn.commit()
    add(client, keys(page(client))[0], qty="2")
    r = checkout(client)
    assert r.status_code == 302
    card_id = int(r.headers["Location"].rsplit("/", 1)[1])
    office = app.test_client()
    login(office)
    return {"app": app, "conn": conn, "tg": tg, "id": card_id, "office": office}


def html(client, url):
    r = client.get(url)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)


def move_on(conn, card_id, who="zaman1"):
    pid = order_channel.b2b_pipeline(conn)
    nxt = orders.role_stage(conn, "talk", pipeline_id=pid)                     # «Переговоры»: nothing to fill (off the board of «B2B»)
    assert orders.move_card(conn, card_id, nxt["id"], "2026-10-07T12:30:00", who)


@pytest.mark.parametrize("new_view", [False, True])
def test_the_catalog_order_is_on_the_b2b_tab_lit_and_never_on_b2c(tmp_path, new_view):
    s = placed(tmp_path)
    conn, cid, office = s["conn"], s["id"], s["office"]
    if new_view:
        store.set_state(conn, "ui_new.office", "all")
        conn.commit()
    b2c_card = orders.create_card(conn, dict(client_name="Пётр", client_phone="+7 900 555-00-01"), NOW, "owner")
    pid = order_channel.b2b_pipeline(conn)
    for view in ("board", "list"):
        b2c = html(office, "/orders?v=%s" % view)
        assert "data-orders-tabs" in b2c and 'data-otab="b2b"' in b2c and "data-b2b-new" in b2c       # the count of the new ones
        assert ('data-card="%d"' % cid) not in b2c and ('/orders/%d"' % cid) not in b2c
        assert ('/orders/%d"' % b2c_card) in b2c
        b2b = html(office, "/orders?v=%s&f=%d" % (view, pid))
        assert ('/orders/%d"' % cid) in b2b and "is-b2b-new" in b2b and ('/orders/%d"' % b2c_card) not in b2b
        assert "data-b2b-mark" in b2b and "data-b2b-mark" not in b2c and "orders-tab--hot" in b2c and "data-nav-b2b" in b2c
        assert 'name="f" value="%d"' % pid in b2b                       # the filters keep the tab
        assert b2b.count("data-b2b-mark") == 1                           # one mark per order (it was doubled in the old view)
    move_on(conn, cid)
    b2b = html(office, "/orders?v=list&f=%d" % pid)
    assert ('/orders/%d"' % cid) in b2b and "is-b2b-new" not in b2b and "data-b2b-new" not in b2b
    assert "orders-tab--hot" not in b2b and "data-nav-b2b" not in b2b


def test_the_office_sees_it_in_the_bell_without_a_task_until_it_is_processed(tmp_path):
    s = placed(tmp_path)
    conn, cid = s["conn"], s["id"]
    owner = order_notify.get_owner_login(conn)
    assert conn.execute("SELECT COUNT(*) FROM callback_task WHERE order_id = ?", (cid,)).fetchone()[0] == 0     # the owner: no task
    for who in (owner, "zaman1", "oper1"):
        rows = [r for r in order_alerts.page_rows(conn, who, NOW) if r["kind"] == "b2b_new"]
        assert len(rows) == 1 and rows[0]["href"] == "/orders/%d" % cid
    assert not [r for r in order_alerts.page_rows(conn, "view1", NOW) if r["kind"] == "b2b_new"]
    assert "Новый B2B-заказ" in html(s["office"], "/alerts")
    move_on(conn, cid)
    conn.commit()
    assert b2b_orders.fresh_ids(conn) == set() and not [r for r in order_alerts.page_rows(conn, owner, NOW) if r["kind"] == "b2b_new"]
    conn.execute("UPDATE order_card SET responsible = '' WHERE id = ?", (cid,))    # moved on, but nobody answers for it: still new
    conn.commit()
    assert b2b_orders.fresh_ids(conn) == {cid}


@pytest.mark.usefixtures("telegram_for_everything")
def test_telegram_goes_to_the_office_and_the_manager_once(tmp_path):
    s = placed(tmp_path)
    sent = [json.loads(c[3]) for c in s["tg"].calls if "sendMessage" in c[1]]
    by_chat = {}
    for body in sent:
        by_chat.setdefault(body["chat_id"], []).append(body["text"])
    assert any("Новый B2B-заказ №%d" % s["id"] in t for t in by_chat["777"])          # the operator
    assert any("Новый B2B-заказ №%d" % s["id"] in t for t in by_chat["1000"])         # the owner's chat of the alerts
    assert len(by_chat["555"]) == 1 and "из каталога клиента" in by_chat["555"][0]   # the manager: the message of the order only


def test_the_search_finds_it_and_the_client_of_the_crm_has_it(tmp_path):
    s = placed(tmp_path)
    conn, cid, office = s["conn"], s["id"], s["office"]
    pid = order_channel.b2b_pipeline(conn)
    b2c = html(office, "/orders?q=9001112233")
    assert "data-other-found" in b2c and "«B2B»: 1" in b2c and "f=%d" % pid in b2c
    found = office.get("/search.json?q=9001112233").get_json()
    items = [i for g in found["groups"] if g["key"] == "orders" for i in g["items"]]
    assert any(i["url"] == "/orders/%d" % cid and i["subtitle"].startswith("B2B") for i in items)
    assert clients.client_of_order(conn, cid) is not None


def test_a_point_never_gets_the_tabs(tmp_path):
    s = placed(tmp_path)
    conn = s["conn"]
    from tires_sync import order_points
    pt = order_points.save_point(conn, {"name": "Гамма", "address": "ул. Тестовая, 2"})
    users.add_user(conn, "pt9", PASSWORD, NOW, role="point", point_id=pt)
    conn.commit()
    client = s["app"].test_client()
    sign_in(client, conn, "pt9")
    assert "data-orders-tabs" not in html(client, "/orders")
