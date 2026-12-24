"""«Клиент забрал остаток» (order_partial.take_rest, the owner 2026-12-24): the rest of an order given in part goes back into it, the order
of the rest closes with no sale — the sale, «Касса», the point's fee and the row of the table count every tyre once. A raise of the pieces
over what the client ordered is never refused: «забрал остаток или купил ещё?» — «Клиент забрал остаток» or «Купил дополнительно»."""
from __future__ import annotations

import pytest

from panel_helpers import make_app
from test_calc_terms import as_user
from test_mypoint import manager
from test_order_partial import END, NOW, START, card, item, live, stage

from tires_sync import finance_dds, order_oth, order_partial, order_report, orders, store, users
from tires_sync import order_points as points

LATER = "2026-12-14T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def base(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-28T12:00:00")
    pid = points.save_point(conn, {"name": "Альфа", "channel": ""})
    a = card(conn, pid)
    rest = order_partial.issue(conn, a, {item(conn, a): "2"}, NOW, "менеджер")
    return app, conn, pid, a, rest


def cash(conn):
    got = finance_dds._orders(conn, dict(finance_dds.settings(conn), auto_from="2026-12-01"))
    return {k: v["revenue"] for k, v in got.items()}


def test_the_rest_goes_back_the_rest_order_closes_every_tyre_counted_once(base):
    _app, conn, pid, a, rest = base
    plan = order_partial.take_plan(conn, rest, LATER[:10])                 # from either order of the pair
    assert (plan["first"], plan["rest"], plan["was"], plan["will"], plan["why"]) == (a, rest, {"first": 2, "rest": 2}, {"first": 4}, None)
    order_partial.take_rest(conn, rest, LATER, "менеджер")
    ca, cb = orders.get_card(conn, a), orders.get_card(conn, rest)
    assert [i["qty"] for i in ca["items"]] == [4] and sum(i["qty"] for i in cb["items"]) == 0
    assert cb["stage"]["kind"] == "lost" and live(conn, rest) == []
    assert [(r["pieces"], r["sale_total"]) for r in live(conn, a)] == [(4, 20000.0)]       # one sale on all four
    assert cash(conn) == {a: 20000.0}                                                       # «Касса»: once
    assert order_report.build(conn, START, END)["fees"]["issue"] == 4 * 75                 # the point: 4 tyres, once
    assert order_report.waiting(conn, LATER[:10], pid) == []
    assert order_partial.pair(conn, a) is None and order_partial.pair(conn, rest) is None
    assert "order_partial_take_rest" in str(conn.execute("SELECT action FROM audit").fetchall())
    with pytest.raises(order_partial.PartialError):
        order_partial.take_rest(conn, a, LATER, "менеджер")                                 # once


def test_the_rest_sold_apart_its_sale_goes_into_the_first_order(base):
    _app, conn, _pid, a, rest = base
    outcome, answer, done = order_oth.sell(conn, orders.get_card(conn, rest), "менеджер Альфа", "2026-12-12T15:00:00")
    assert done, answer
    assert sum(cash(conn).values()) == 20000.0 and live(conn, rest)
    order_partial.take_rest(conn, a, LATER, "менеджер")
    assert live(conn, rest) == [] and [r["pieces"] for r in live(conn, a)] == [4]
    assert cash(conn) == {a: 20000.0}
    assert order_report.build(conn, START, END)["fees"]["issue"] == 4 * 75


def test_more_than_ordered_asks_and_bought_more_saves_as_typed(base):
    _app, conn, _pid, a, rest = base
    line = item(conn, rest)
    orders.update_item(conn, line, "1", "5000", LATER, "o")                                  # less: no question
    orders.update_item(conn, line, "2", "5000", LATER, "o")                                  # back to the order: no question
    with pytest.raises(order_partial.MoreThanOrdered) as ask:
        orders.update_item(conn, line, "3", "5000", LATER, "o")
    assert "Клиент забрал остаток или купил ещё?" in str(ask.value) and "№%d" % a in str(ask.value)
    orders.update_item(conn, line, "3", "5000", LATER, "o", more=True)                       # «Купил дополнительно»
    assert [i["qty"] for i in orders.get_card(conn, rest)["items"]] == [3]
    assert [(p["first"], p["rest"], p["total"]) for p in order_partial.over_list(conn, LATER[:10])] == [(a, rest, 4)]


def test_the_office_and_the_point_press_it(base):
    app, conn, pid, a, rest = base
    office = as_user(app, conn, "office1", "owner")
    page = office.get("/orders/%d" % rest).get_data(as_text=True)
    assert "data-take-rest" in page
    shown = office.get("/orders/%d/take-rest" % a).get_data(as_text=True)
    assert "data-take-plan" in shown and "data-take-will" in shown
    ask = office.post("/orders/%d/items/%d/update" % (rest, item(conn, rest)), data={"csrf": "tok", "qty": "3", "sale_unit": "5000"})
    text = ask.get_data(as_text=True)
    assert ask.status_code == 200 and "data-more-take" in text and "Купил дополнительно" in text
    assert [i["qty"] for i in orders.get_card(conn, rest)["items"]] == [2]                   # nothing saved until chosen
    point = manager(app, conn, pid)
    assert point.post("/my-point/%d/take-rest" % rest, data={"csrf": "tok"}).status_code == 302
    assert [i["qty"] for i in orders.get_card(conn, a)["items"]] == [4]
    other = points.save_point(conn, {"name": "Бета", "channel": ""})
    stranger = manager(app, conn, other, login_="delta")
    assert stranger.get("/my-point/%d/take-rest" % a).status_code == 403


def test_a_failure_in_the_middle_changes_nothing_the_sale_stays(base, monkeypatch):
    _app, conn, _pid, a, rest = base
    monkeypatch.setattr(orders, "move_card", lambda *args, **kw: False)
    with pytest.raises(order_partial.PartialError):
        order_partial.take_rest(conn, a, LATER, "менеджер")
    monkeypatch.undo()
    assert [(r["pieces"], r["sale_total"]) for r in live(conn, a)] == [(2, 10000.0)] and orders.get_card(conn, a)["sale_ids"] != []
    assert [i["qty"] for i in orders.get_card(conn, a)["items"]] == [2] and order_partial.pair(conn, a) is not None
    order_partial.take_rest(conn, a, LATER, "менеджер")                                     # the next press does it whole
    assert [r["pieces"] for r in live(conn, a)] == [4] and cash(conn) == {a: 20000.0}


def test_the_sale_not_written_again_is_told_in_the_order(base, monkeypatch):
    _app, conn, _pid, a, rest = base

    def broken(*args, **kw):
        raise orders.OrderError("нет связи")
    monkeypatch.setattr(orders, "record_sales", broken)
    order_partial.take_rest(conn, a, LATER, "менеджер")
    assert any("не записалась" in e["text"] for e in orders.list_events(conn, a))
