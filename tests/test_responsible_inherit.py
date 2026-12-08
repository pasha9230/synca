"""A new order made from an earlier one (the owner 2026-11-26): the earlier order's responsible switched off or deleted is never copied —
the one who makes it answers if an office person, else nobody (the usual rule). A working responsible is copied as before."""
from __future__ import annotations

import pytest

from tires_sync import chat_handover, order_chain, order_merge, order_oth, order_partial, orders, oth_point_sale, store, users
from tires_sync import order_points as points

NOW = "2026-12-10T15:00:00"
OTH_SPLIT = True                                      # as on the server: «На ОТХ» makes a record of storage


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def people(conn, pid=None):
    """boss — the office (owner), old — an office user switched off, keep — an office user at work, gone — deleted, pt — a point's user."""
    for login, role in (("boss", "owner"), ("old", "chats"), ("keep", "chats"), ("gone", "chats")):
        users.add_user(conn, login, "secret-pass-1", NOW, role=role)
    if pid is not None:
        users.add_user(conn, "pt", "secret-pass-1", NOW, role="point", point_id=pid)
    users.set_active(conn, "old", False, NOW, "boss")
    users.remove_user(conn, "gone", NOW)
    conn.commit()


def resp(conn, cid):
    return orders._row(conn, cid)["responsible"]                       # the field itself (get_card shows the maker when empty)


# ---- the rule ---------------------------------------------------------------------------------------------------------------------------

def test_the_rule_off_and_deleted_give_way_to_the_office_maker_else_nobody(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    people(conn, pid)
    assert [orders.responsible_gone(conn, x) for x in ("old", "gone", "keep", "робот", "")] == ["off", "removed", "", "", ""]
    assert orders.inherit_responsible(conn, "keep", "pt") == "keep"                        # a working one: copied as before
    assert orders.inherit_responsible(conn, "робот", "boss") == "робот"                    # a name that never was a user: as before
    assert orders.inherit_responsible(conn, "old", "boss") == "boss"
    assert orders.inherit_responsible(conn, "gone", "keep") == "keep"
    assert orders.inherit_responsible(conn, "old", "pt") == ""                              # a point's user is not the office
    assert orders.inherit_responsible(conn, "old", "boss" + orders.ACTING_MARK + "Альфа»") == ""     # the owner working as a point
    users.set_active(conn, "old", True, NOW, "boss")
    assert orders.inherit_responsible(conn, "old", "boss") == "old"                        # switched on again: copied


# ---- every way an order is made from another ----------------------------------------------------------------------------------------

def _partial_world(tmp_path):
    from test_order_partial import card, db
    tmp_path.mkdir(parents=True, exist_ok=True)
    conn = db(tmp_path)
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    people(conn, pid)
    cid = card(conn, pid)
    conn.execute("UPDATE order_card SET responsible = 'old' WHERE id = ?", (cid,))
    conn.commit()
    return conn, pid, cid


def test_add_order_of_a_card_and_of_crm(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    people(conn)
    first = orders.create_card(conn, dict(client_name="Иван", client_phone="+7 900 111-22-33", responsible="old"), NOW, "boss")
    staff = {"boss", "old", "keep"}                                                         # _chain_staff: the switched-off ones too
    assert resp(conn, order_chain.again(conn, first, NOW, "boss", staff=staff, admin="boss")[0]) == "boss"
    acting = "boss" + orders.ACTING_MARK + "Альфа»"
    second = orders.create_card(conn, dict(client_name="Пётр", client_phone="+7 900 222-33-44", responsible="old"), NOW, "boss")
    assert resp(conn, order_chain.again(conn, second, NOW, acting, staff=staff, admin="boss")[0]) == "boss"   # was «old»: the admin (20.11)
    third = orders.create_card(conn, dict(client_name="Олег", client_phone="+7 900 333-44-55", responsible="keep"), NOW, "boss")
    assert resp(conn, order_chain.again(conn, third, NOW, acting, staff=staff, admin="boss")[0]) == "keep"
    client = conn.execute("SELECT client_id FROM client_order WHERE order_id = ?", (second,)).fetchone()[0]
    assert resp(conn, order_chain.for_client(conn, client, "2026-12-10T16:00:00", acting, staff=staff, admin="boss")[0]) == "boss"
    fourth = orders.create_card(conn, dict(client_name="Анна", client_phone="+7 900 444-55-66", responsible="old"), NOW, "boss")
    made = order_chain.again(conn, fourth, NOW, acting)[0]                                 # no staff, no admin given: none, as before
    assert resp(conn, made) == "" and not orders.get_card(conn, made)["tags"]


def test_the_rest_of_a_partial_issue(tmp_path):
    from test_order_partial import item
    conn, _, a = _partial_world(tmp_path)
    assert resp(conn, order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "boss")) == "boss"
    conn2, _, b = _partial_world(tmp_path / "2")
    assert resp(conn2, order_partial.issue(conn2, b, {item(conn2, b): "2"}, NOW, "pt")) == ""


def test_a_part_split_off_on_oth(tmp_path):
    from test_order_partial import item
    conn, _, a = _partial_world(tmp_path)
    card = orders.get_card(conn, a)
    new = order_oth._split_off(conn, card, {item(conn, a): 1}, orders.role_stage(conn, "oth", card), NOW, "keep", "проверка")
    conn.commit()
    assert resp(conn, new) == "keep"


def _record(tmp_path, who="o"):
    import test_oth_storage as ts
    from test_order_reserve import db
    tmp_path.mkdir(parents=True, exist_ok=True)
    conn = db(tmp_path)
    people(conn, None)
    cid = ts.at_point(conn)
    conn.execute("UPDATE order_card SET responsible = 'old' WHERE id = ?", (cid,))
    conn.commit()
    assert orders.move_card(conn, cid, ts.stage(conn, "oth"), ts.MOVED, who, changes={"cancel_reason": "Клиент не пришёл"})
    return conn, cid, ts.record(conn, cid)


def test_the_record_of_storage_and_the_points_sale_from_it(tmp_path):
    conn, _, x = _record(tmp_path, who="boss")
    assert resp(conn, x) == "boss"                                                          # the record: the office moved it
    conn2, _, x2 = _record(tmp_path / "2", who="o")
    assert resp(conn2, x2) == ""
    conn2.execute("UPDATE order_card SET responsible = 'old' WHERE id = ?", (x2,))
    conn2.commit()
    b = oth_point_sale.sell(conn2, x2, {orders.get_card(conn2, x2)["items"][0]["id"]: 4}, "Глеб", "+7 900 333 44 55", None, None, False,
                            "2026-10-22T15:40:00", "менеджер Бета")
    assert resp(conn2, b) == ""                                                             # sold by the point: nobody, not «old»


def test_a_merge(tmp_path):
    from test_order_merge import _second
    from test_oth_sale import T, stage
    from test_order_reserve import card_at, db
    conn = db(tmp_path)
    people(conn)
    a = card_at(conn, "moving", T)
    b = _second(conn)
    conn.execute("UPDATE order_card SET responsible = 'old' WHERE id IN (?, ?)", (a, b))
    conn.commit()
    new = order_merge.merge(conn, [a, b], stage(conn, "moving"), NOW, "keep", client_from=a)
    assert resp(conn, new) == "keep"


def test_an_order_of_a_handed_client(tmp_path):
    from test_handover_requests import LATER, _request
    from test_point_rights import bind, world
    from test_roles import person
    w = world(tmp_path)
    bind(w)
    w["manager"], _ = person(w["app"], "point", w["rust"])
    person(w["app"], "owner", login_="boss")
    person(w["app"], "chats", login_="oper")
    person(w["app"], "chats", login_="taker")
    conn = w["conn"]
    rid = _request(w, phone="+79005550044")
    chat_handover.take_id(conn, rid, "taker", NOW)
    users.set_active(conn, "taker", False, NOW, "boss")
    conn.commit()
    assert resp(conn, chat_handover.make_order(conn, rid, "oper", LATER)) == "oper"        # was «taker», switched off
