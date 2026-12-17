"""«Доставки» and the panel of a driver (delivery.py, routes_delivery; the owner 2026-12-17, the mockup 5, step 1): the role «Водитель» sees
only his own panel and his own rows; the office puts the orders on a run; «Забрал» → «Едет на точку», «Доставил» → «На точке» (a point) or
«Выполнено» (a client's address); «Получил деньги» → a row of «Получено на карту» of the driver (the client's debt less, the driver owes
Касса); «Частично», «Не отдали», a run not delivered — alerts of the office; nothing twice on a double tap; the money before = after while
there are no drivers. Names, addresses and sums are made up."""
from __future__ import annotations

import re
from datetime import datetime

import pytest

from panel_helpers import login, make_app, post
from tires_sync import b2b_money as bm, delivery, finance, money_cash as mc, orders, store, users

NOW = "2026-12-17T10:00:00"
TODAY = "2026-12-17"
PASSWORD = "пароль-для-теста-1"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def as_user(app, conn, login_):
    other = app.test_client()
    with other.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = login_, store.get_session_epoch(conn, login_), "tok"
    return other


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 17, 7, 0, 0))         # 10:00 in Moscow
    owner = app.test_client()
    tok = login(owner)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    point = conn.execute("INSERT INTO point (name, address, manager_phone, manager_name) VALUES ('Альфа', 'ул. Примерная, 1', '+7 900 000-00-02', 'Илья')").lastrowid
    users.add_user(conn, "drv1", PASSWORD, NOW, role="driver", display_name="Водитель Один")
    users.add_user(conn, "drv2", PASSWORD, NOW, role="driver", display_name="Водитель Два")
    users.add_user(conn, "lena", PASSWORD, NOW, role="chats", display_name="Лена")
    users.add_user(conn, "ivan", PASSWORD, NOW, role="viewer", display_name="Иван")
    users.add_user(conn, "pa", PASSWORD, NOW, role="point", point_id=point, display_name="Точка А")
    users.add_user(conn, "shop1", PASSWORD, NOW, role="client", display_name="Шиномонтаж Один")
    store.set_state(conn, bm.SINCE_KEY, "2026-12-01")
    conn.commit()
    return app, owner, tok, conn, point


def card(conn, role="placed", point_id=None, b2b=False, total=10000.0, pieces=4, point=None):
    phone = "+7900222%04d" % conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    cid = orders.create_card(conn, {"client_name": "Пётр", "client_phone": phone, "point_id": str(point_id or ""),
                                    "source": "shop" if b2b else ""}, NOW, "owner", require_contact=False, many_open=True)
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, supplier_price, sale_unit) VALUES (?, 'g1', 'Ikon 205/55 R16', ?, 4321.5, ?)",
                 (cid, pieces, total / pieces))
    stage = orders.role_stage(conn, role)
    conn.execute("UPDATE order_card SET stage_id = ?, delivery_date = ? WHERE id = ?", (stage["id"], TODAY, cid))
    if b2b and point is not None:                                                # a delivery order names a point too (the stages need one)
        conn.execute("UPDATE order_card SET point_id = ? WHERE id = ?", (point, cid))
    if b2b:
        conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'shop1', ?, 'delivery', 'г. Город, ул. Складская, 5')",
                     (cid, NOW))
    conn.commit()
    return cid


def stage_of(conn, cid):
    return orders.get_card(conn, cid)["stage"]["code"]


def token(client, url):
    found = re.search(r'name="token" value="([0-9a-f]{24})"', client.get(url).get_data(as_text=True))
    return found.group(1)


def assign(owner, tok, ids, driver="drv1", day=TODAY):
    return post(owner, "/deliveries/assign", tok, order=[str(i) for i in ids], driver=driver, day=day)


def first_row(conn, cid):
    return conn.execute("SELECT id FROM delivery WHERE order_id = ? AND removed_at = ''", (cid,)).fetchone()[0]


def test_the_role_and_its_pages(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    assert users.ROLES["driver"] == "Водитель" and "driver" not in users.MATRIX["owner"]["sections"]
    d = as_user(app, conn, "drv1")
    assert d.get("/").headers["Location"].endswith("/driver")
    assert d.get("/driver").status_code == 200 and d.get("/driver/money").status_code == 200
    assert d.get("/account/password").status_code == 200 and d.get("/whats-new").status_code == 200
    for url in ("/orders", "/deliveries", "/finance", "/chats", "/my-point", "/shop", "/alerts/feed", "/search?q=1"):
        assert d.get(url).status_code in (403, 404), url
    for who in ("pa", "shop1"):                                                    # a point, a client: never the office's runs nor a driver's panel
        c = as_user(app, conn, who)
        assert c.get("/deliveries").status_code in (302, 403) and c.get("/driver").status_code in (302, 403)
    assert owner.get("/driver").status_code == 403                               # the office has no panel of a driver
    assert owner.get("/deliveries").status_code == 200
    page = owner.get("/users?tab=drivers").get_data(as_text=True)
    assert "Водитель Один" in page and "Водитель Два" in page
    assert "Водитель" in owner.get("/users?tab=invites").get_data(as_text=True)


def test_the_office_puts_orders_on_a_run(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    a = card(conn, point_id=point)
    b = card(conn, role="moving", b2b=True, point=point)
    far = card(conn, role="new", point_id=point)                                 # not ordered yet: nothing to carry
    nowhere = card(conn)                                                         # no point, no address
    ids = {c["id"] for c in delivery.candidates(conn, TODAY)}
    assert ids == {a, b}
    page = owner.get("/deliveries").get_data(as_text=True)
    assert "4321" not in page                                                    # never the supplier's price
    assert assign(owner, tok, [a, b]).status_code == 302
    assert delivery.candidates(conn, TODAY) == []
    assign(owner, tok, [a], driver="drv2")                                       # on a run already: refused
    assert conn.execute("SELECT COUNT(*) FROM delivery WHERE removed_at = ''").fetchone()[0] == 2     # not twice
    run = delivery.runs(conn, TODAY)
    assert [r["driver"] for r in run] == ["drv1"] and [s["kind"] for s in run[0]["stops"]] == ["point", "client"]
    lena = as_user(app, conn, "lena")
    assert lena.get("/deliveries").status_code == 200
    ivan = as_user(app, conn, "ivan")                                            # «смотреть»: looks, never puts on a run
    assert ivan.get("/deliveries").status_code == 200
    assert post(ivan, "/deliveries/assign", "tok", order=[str(far)], driver="drv1", day=TODAY).status_code == 403
    rows = conn.execute("SELECT id, order_id FROM delivery ORDER BY position").fetchall()
    post(owner, "/deliveries/%d/shift" % rows[1][0], tok, dir="up")
    assert [s["rows"][0]["order_id"] for s in delivery.stops(conn, "drv1", TODAY)] == [b, a]
    post(owner, "/deliveries/%d/remove" % rows[0][0], tok)
    assert {c["id"] for c in delivery.candidates(conn, TODAY)} == {a}
    with pytest.raises(delivery.DeliveryError):
        delivery.assign(conn, [a], "drv1", "2026-12-16", NOW, "owner", TODAY)    # a day gone
    with pytest.raises(delivery.DeliveryError):
        delivery.assign(conn, [a], "pa", TODAY, NOW, "owner", TODAY)             # not a driver
    assert nowhere and far


def test_the_driver_sees_only_his_own(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    a = card(conn, point_id=point)
    b = card(conn, point=point, b2b=True)
    assign(owner, tok, [a])
    assign(owner, tok, [b], driver="drv2")
    one, two = as_user(app, conn, "drv1"), as_user(app, conn, "drv2")
    page = one.get("/driver").get_data(as_text=True)
    assert "Альфа" in page and "Складская" not in page and "4321" not in page
    mine, theirs = first_row(conn, a), first_row(conn, b)
    assert one.get("/driver/stop/%d" % mine).status_code == 200
    assert one.get("/driver/stop/%d" % theirs).status_code == 404
    assert post(one, "/driver/stop/%d/delivered" % theirs, "tok", token="a" * 24).status_code == 404
    assert post(one, "/driver/picked", "tok", token="b" * 24, row=[str(theirs)]).status_code == 302
    assert stage_of(conn, b) == "placed"                                         # another's row: never moved
    assert post(one, "/driver/picked", "nope", token="c" * 24, row=[str(mine)]).status_code in (400, 403)   # CSRF


def test_picked_and_delivered_to_a_point(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    a = card(conn, point_id=point)
    assign(owner, tok, [a])
    d = as_user(app, conn, "drv1")
    row = first_row(conn, a)
    t = token(d, "/driver")
    post(d, "/driver/picked", "tok", token=t, row=[str(row)])
    assert stage_of(conn, a) == "moving"
    post(d, "/driver/picked", "tok", token=t, row=[str(row)])                    # the same press again: nothing twice
    assert conn.execute("SELECT COUNT(*) FROM order_event WHERE order_id = ? AND text LIKE 'Доставка: водитель забрал%'", (a,)).fetchone()[0] == 1
    post(d, "/driver/stop/%d/delivered" % row, "tok", token=token(d, "/driver/stop/%d" % row))
    assert stage_of(conn, a) == "at_point"                                       # the point's «Приехал»
    assert delivery.row(conn, row)["status"] == "delivered"
    assert post(owner, "/deliveries/%d/remove" % row, tok).status_code == 302 and delivery.row(conn, row)["removed_at"] == ""


def test_a_b2b_stop_money_and_delivered(tmp_path):
    """Клиент должен 10 000: водитель получил 4 000 наличными — долг заказа 6 000, водитель должен кассе 4 000 (как человек, принявший на
    карту); больше долга — отказ; «Доставил» → «Выполнено»; «Сдал в кассу» офиса гасит долг водителя."""
    app, owner, tok, conn, point = setup(tmp_path)
    b = card(conn, point=point, b2b=True)
    assign(owner, tok, [b])
    d = as_user(app, conn, "drv1")
    row = first_row(conn, b)
    page = d.get("/driver/stop/%d" % row).get_data(as_text=True)
    assert "Клиент должен" in page and "4321" not in page
    post(d, "/driver/stop/%d/money" % row, "tok", token=token(d, "/driver/stop/%d" % row), amount="4000", way="cash")
    assert bm.order_pay(conn, b)["due"] == 6000
    assert mc.owed_of(conn, "drv1") == 4000
    receipt = conn.execute("SELECT receiver, amount, order_id, comment FROM finance_card_receipt WHERE deleted_at = ''").fetchall()
    assert receipt == [("drv1", 4000.0, b, "Водитель: наличные")]
    post(d, "/driver/stop/%d/money" % row, "tok", token=token(d, "/driver/stop/%d" % row), amount="7000", way="card")
    assert mc.owed_of(conn, "drv1") == 4000                                     # more than owed: refused
    post(d, "/driver/stop/%d/delivered" % row, "tok", token=token(d, "/driver/stop/%d" % row))
    assert stage_of(conn, b) == "done"
    mc.add_handover(conn, "drv1", TODAY, "4000", "", NOW, "owner", TODAY)
    conn.commit()
    assert mc.owed_of(conn, "drv1") == 0
    assert "4 000" in d.get("/driver/money").get_data(as_text=True)


def test_money_in_a_closed_period_is_refused(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    b = card(conn, point=point, b2b=True)
    assign(owner, tok, [b])
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at) VALUES ('2026-12-15', '2026-12-21', '{}', '2026-12-17')")
    conn.commit()
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    with pytest.raises(delivery.DeliveryError):
        delivery.take_money(conn, "drv1", stop, "1000", "cash", "", TODAY, NOW, "drv1", "owner")
    conn.rollback()
    assert conn.execute("SELECT COUNT(*) FROM finance_card_receipt").fetchone()[0] == 0


def test_partial_no_money_and_late_are_alerts(tmp_path):
    app, owner, tok, conn, point = setup(tmp_path)
    a = card(conn, point_id=point)
    b = card(conn, point=point, b2b=True)
    c = card(conn, point_id=point, total=8000)
    assign(owner, tok, [a, b])
    d = as_user(app, conn, "drv1")
    ra, rb = first_row(conn, a), first_row(conn, b)
    post(d, "/driver/stop/%d/partial" % ra, "tok", token=token(d, "/driver/stop/%d" % ra), note="2 шины не приняли: брак")
    post(d, "/driver/stop/%d/money" % rb, "tok", token=token(d, "/driver/stop/%d" % rb), way="none", comment="завтра")
    assert stage_of(conn, a) == "placed"                                        # «Частично»: no move
    kinds = {x["kind"] for x in delivery.alerts(conn, TODAY)}
    assert kinds == {"partial", "money"}
    delivery.assign(conn, [c], "drv2", TODAY, NOW, "owner", TODAY)
    conn.commit()
    assert {x["kind"] for x in delivery.alerts(conn, "2026-12-18")} == {"partial", "money", "late"}
    rows = delivery.office_rows(conn, "lena", "2026-12-18")
    assert len(rows) == 3 and all(r["level"] == "yellow" for r in rows)
    assert delivery.office_rows(conn, "ivan", "2026-12-18") == []
    post(owner, "/deliveries/%d/seen" % ra, tok)
    assert {x["kind"] for x in delivery.alerts(conn, "2026-12-18")} == {"money", "late"}
    feed = as_user(app, conn, "lena").get("/alerts/feed").get_json()
    assert any(str(i["id"]).startswith("delivery-") for i in feed["items"])


def test_money_before_equals_after_without_drivers(tmp_path):
    """Пока водители ничего не сделали, «Деньги» те же: долги, касса, получатели."""
    app, owner, tok, conn, point = setup(tmp_path)
    b = card(conn, point=point, b2b=True)
    names = lambda k: k                                                          # noqa: E731
    finance.add_receipt(conn, TODAY, "lena", "1500", str(b), "", NOW, "owner", {"lena"}, names)
    conn.commit()
    before = (mc.debtors(conn), mc.kassa(conn, "2026-12-01", "2026-12-31")["after"], bm.order_pay(conn, b))
    assign(owner, tok, [b])
    as_user(app, conn, "drv1").get("/driver")
    after = (mc.debtors(conn), mc.kassa(conn, "2026-12-01", "2026-12-31")["after"], bm.order_pay(conn, b))
    assert before == after
    assert all(d["key"] != "drv1" for d in after[0])


def test_the_review_edges(tmp_path):
    """Ревью №322: рейс прошлого дня не держит заказ навсегда (снова в «Нужно отвезти», новый рейс снимает старый); «Забрал» по отменённому
    заказу — отказ; «Не отдали» на точке — отказ; остаток меньше рубля собирается; удалённый заказ не даёт тревог."""
    app, owner, tok, conn, point = setup(tmp_path)
    a = card(conn, point_id=point)
    b = card(conn, point=point, b2b=True, total=1000.5, pieces=1)
    gone = card(conn, point_id=point)
    delivery.assign(conn, [a, b, gone], "drv1", TODAY, NOW, "owner", TODAY)
    conn.commit()
    later = "2026-12-18"
    assert {c["id"] for c in delivery.candidates(conn, later)} == {a, b, gone}
    delivery.assign(conn, [a], "drv2", later, NOW, "owner", later)
    conn.commit()
    assert conn.execute("SELECT driver FROM delivery WHERE order_id = ? AND removed_at = ''", (a,)).fetchall() == [("drv2",)]
    cancel = orders.role_stage(conn, "cancel")
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (cancel["id"], b))
    conn.commit()
    with pytest.raises(delivery.DeliveryError):
        delivery.mark_picked(conn, "drv1", [first_row(conn, b)], NOW, "drv1")
    assert delivery.row(conn, first_row(conn, b))["status"] == "planned"
    placed = orders.role_stage(conn, "placed")
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (placed["id"], b))
    conn.commit()
    point_stop = delivery.stop_of(conn, "drv2", first_row(conn, a))
    with pytest.raises(delivery.DeliveryError):
        delivery.money_refused(conn, point_stop, "", NOW, "drv2")
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    delivery.take_money(conn, "drv1", stop, "1000", "cash", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    stop = delivery.stop_of(conn, "drv1", first_row(conn, b))
    assert stop["money"]["due"] == 0.5
    delivery.take_money(conn, "drv1", stop, "0,50", "cash", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    assert bm.order_pay(conn, b)["due"] == 0
    conn.execute("DELETE FROM order_card WHERE id = ?", (gone,))
    conn.commit()
    assert all(x["order_id"] != gone for x in delivery.alerts(conn, "2026-12-19"))
