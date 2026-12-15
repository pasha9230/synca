"""The sale written by itself on «Выполнено» / «Отправлен в ТК» (the owner 2026-12-01): order_autosale."""
from __future__ import annotations

import pytest

from test_orders_core import TERMS
from tires_sync import (finance_dash, finance_dds, finance_split, order_autosale, order_engine, order_intercity, order_points as points,
                        order_report, orders, sales, store)

NOW = "2026-12-02T12:00:00"
NOV = "2026-11-26T12:00:00"                                              # before order_autosale.START (27.11)


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOV)
    return conn


def stage(conn, code):
    return next(s["id"] for s in orders.list_stages(conn) if s["code"] == code)


def order(conn, now=NOW, name="Точка", far=False, **unset):
    cid = orders.create_card(conn, {"client_name": "Иван"}, now, "owner")
    orders.add_item(conn, cid, goods_id="G1", name="Pirelli 225/55 R17", brand_key="PIRELLI", season="winter", diameter=17,
                    territory="103261489424", qty=4, sale_unit=9600.0, supplier_price=8000.0, terms=TERMS, fee_pct=3.0,
                    promo_pct=2.0, now=now, author="owner")
    for column in unset:                                                           # a price unknown (a point tyre before its purchase)
        conn.execute("UPDATE order_item SET %s = 0 WHERE order_id = ?" % column, (cid,))
    conn.commit()
    if far:
        order_intercity.save(conn, cid, {"enabled": "1", "city": "Город", "carrier": "ПЭК", "track": ""}, now, "owner")
    pid = points.save_point(conn, {"name": "%s %d" % (name, cid)})
    orders.update_card(conn, cid, {"point_id": str(pid), "delivery_date": now[:10], "client_phone": "+7 900 000 00 15"}, now, "owner")
    return cid


def live(conn, cid=None):
    rows = [r for r in sales.list_sales(conn, "2026-01-01", "2026-12-31") if r["source"] == "order"]
    return [r for r in rows if cid is None or r["note"] == "Заказ №%d" % cid]


def test_done_writes_the_sale_on_the_day_it_entered_once(tmp_path):
    conn = db(tmp_path)
    cid = order(conn)
    assert orders.move_card(conn, cid, stage(conn, "done"), NOW, "manager") is True
    rows = live(conn, cid)
    assert [(r["day"], r["pieces"], r["sale_total"]) for r in rows] == [("2026-12-02", 4, 38400.0)]
    assert rows[0]["author"] == "manager"                                          # the very record of the button (record_sales)
    card = orders.get_card(conn, cid)
    assert card["sale_ids"] == [rows[0]["id"]]
    assert any("Продажа записана автоматически" in e["text"] for e in orders.list_events(conn, cid))
    with pytest.raises(orders.OrderError, match="уже"):                            # the button after it: no second sale
        orders.record_sales(conn, cid, "2026-12-02", NOW, "owner", "2026-12-02")
    order_intercity.save(conn, cid, {"enabled": "1", "city": "Город", "carrier": "ПЭК", "track": ""}, NOW, "owner")
    assert orders.move_card(conn, cid, stage(conn, "shipped"), NOW, "owner") is True   # «Выполнено» → «Отправлен в ТК»: the same sale
    assert len(live(conn, cid)) == 1
    assert order_autosale.sweep(conn, NOW) == []                                   # nothing left to the sweep


def test_shipped_writes_the_sale_too(tmp_path):
    conn = db(tmp_path)
    cid = order(conn, far=True)
    assert orders.move_card(conn, cid, stage(conn, "shipped"), NOW, "owner") is True
    assert [(r["day"], r["pieces"]) for r in live(conn, cid)] == [("2026-12-02", 4)]


def test_back_to_work_reverses_and_a_new_entry_writes_it_again_never_two_live(tmp_path):
    conn = db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    first = live(conn, cid)[0]["id"]
    assert orders.move_card(conn, cid, stage(conn, "at_point"), "2026-12-03T10:00:00", "owner") is True
    assert live(conn, cid) == [] and orders.get_card(conn, cid)["sale_ids"] == []
    gone = conn.execute("SELECT reversed_at, reversed_by FROM sale WHERE id = ?", (first,)).fetchone()
    assert gone == ("2026-12-03T10:00:00", "owner")                                # the existing reversal: reversed_at
    orders.move_card(conn, cid, stage(conn, "done"), "2026-12-04T10:00:00", "owner")
    assert [r["day"] for r in live(conn, cid)] == ["2026-12-04"]
    orders.move_card(conn, cid, stage(conn, "cancel"), "2026-12-05T10:00:00", "owner", {"cancel_reason": "передумал"})
    assert live(conn, cid) == []


def test_a_sale_reversed_by_hand_on_done_is_not_written_again(tmp_path):
    conn = db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    assert orders.reverse_sales(conn, cid, NOW, "owner") == 1
    assert order_autosale.sweep(conn, NOW) == [] and live(conn, cid) == []
    orders.record_sales(conn, cid, "2026-12-02", NOW, "owner", "2026-12-02")          # the button still works
    assert len(live(conn, cid)) == 1


def test_the_rule_record_sale_after_the_automatic_one_is_skipped(tmp_path):
    conn = db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    card = orders.get_card(conn, cid)
    tid = conn.execute("INSERT INTO order_task (order_id, rule_id, stage_id, entered_at, kind, arg, status, title, created_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", (cid, 1, card["stage_id"], card["entered_at"], "record_sale", "", "pending", "Записать продажу",
                                                     NOW)).lastrowid
    conn.commit()
    assert order_engine.run_task(conn, tid, NOW, "owner") == "skipped"
    assert len(live(conn, cid)) == 1


@pytest.mark.parametrize("over", [{"supplier_price": 1}])          # no price of the sale: «Выполнено» itself is refused (missing_for)
def test_without_a_price_nothing_is_written_and_the_manager_gets_a_task(tmp_path, over):
    conn = db(tmp_path)
    cid = order(conn, **over)
    assert orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner") is True    # the move stands
    assert live(conn, cid) == []
    found = conn.execute("SELECT title, note FROM callback_task WHERE order_id = ?", (cid,)).fetchall()
    assert len(found) == 1 and "Продажа не записана" in found[0][0] and "Записать продажу" in found[0][1]
    assert order_autosale.sweep(conn, NOW) == []                                   # once per stay: no second task
    assert conn.execute("SELECT COUNT(*) FROM callback_task WHERE order_id = ?", (cid,)).fetchone()[0] == 1


def test_the_sweep_shows_then_writes_from_december_once_and_never_touches_november(tmp_path):
    conn = db(tmp_path)
    old = order(conn, now=NOV)
    orders.move_card(conn, old, stage(conn, "done"), NOV, "owner")                 # November: no sale by itself
    assert live(conn, old) == []
    new = order(conn)
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage(conn, "done"), "2026-12-01T15:00:00", new))
    conn.commit()                                                                  # entered before this version: no move marked it
    shown = order_autosale.sweep(conn, NOW, apply=False)
    assert [(d["order"], d["day"], d["pieces"], d["sum"], d["write"]) for d in shown] == [(new, "2026-12-01", 4, 38400.0, True)]
    assert live(conn) == []                                                        # the dry run writes nothing
    done = order_autosale.sweep(conn, NOW)
    assert [d["done"] for d in done] == ["sold"] and [r["day"] for r in live(conn, new)] == ["2026-12-01"]
    assert order_autosale.sweep(conn, NOW) == [] and len(live(conn)) == 1          # idempotent; November untouched


def test_a_closed_period_is_not_written(tmp_path):
    conn = db(tmp_path)
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?,?,?,?,?)",
                 ("2026-12-01", "2026-12-02", "{}", NOW, "owner"))
    conn.commit()
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    assert live(conn, cid) == []


def test_every_page_of_money_sees_the_automatic_sale_the_same(tmp_path):
    conn = db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    rows = live(conn, cid)
    revenue, margin = sum(r["sale_total"] for r in rows), sum(r["margin_total"] for r in rows)
    brief = finance_dash.brief(conn, "2026-12-01", "2026-12-31")                    # «Дашборд»
    assert (brief["revenue"], brief["profit"], brief["pieces"], brief["orders"]) == (revenue, margin, 4, 1)
    report = order_report.build(conn, "2026-12-01", "2026-12-31")                   # «Отчёт за период»
    assert report["total"]["sale"] == revenue
    dds = finance_dds._orders(conn, finance_dds.settings(conn))                     # «ДДС»
    assert dds[cid]["revenue"] == revenue and dds[cid]["day"] == "2026-12-02"
    split = finance_split.compute(conn, "2026-12-01", "2026-12-31")                 # «Раздел прибыли»
    assert split["total"]["revenue"] == revenue


def _issue(conn):
    report = order_report.build(conn, "2026-10-01", "2026-12-31")
    return sorted((key[1], e["order"], round(e["issue"], 2), e["issue_pieces"], e["day"]) for key, found in report["payouts"].items()
                  for e in found)


def test_the_points_fee_of_the_issue_is_the_same_with_the_automatic_sale(tmp_path, monkeypatch):
    def run(path, auto):
        conn = store.connect(str(path))
        orders.ensure_pipeline(conn, NOV)
        if not auto:
            monkeypatch.setattr(order_autosale, "on_enter", lambda *a, **k: None)
        cid = order(conn)
        orders.move_card(conn, cid, stage(conn, "at_point"), NOW, "owner")
        orders.move_card(conn, cid, stage(conn, "done"), "2026-12-03T11:00:00", "owner")
        monkeypatch.undo()
        return _issue(conn), live(conn, cid)
    before, none = run(tmp_path / "a.db", False)
    after, some = run(tmp_path / "b.db", True)
    assert none == [] and len(some) == 1
    assert before == after and before and before[0][2:] == (300.0, 4, "2026-12-03")


def test_a_november_sale_is_still_reversed_only_by_hand_before_the_move(tmp_path):
    conn = db(tmp_path)
    cid = order(conn, now=NOV)
    orders.move_card(conn, cid, stage(conn, "done"), NOV, "owner")
    orders.record_sales(conn, cid, NOV[:10], NOV, "owner", NOV[:10])                 # the button in November
    with pytest.raises(orders.OrderError, match="сторнируйте"):
        orders.move_card(conn, cid, stage(conn, "at_point"), NOW, "owner")
    assert len(live(conn, cid)) == 1 and orders.get_card(conn, cid)["stage"]["code"] == "done"


def test_a_sale_of_a_closed_period_is_not_reversed_by_a_move(tmp_path):
    conn = db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?,?,?,?,?)",
                 ("2026-12-01", "2026-12-02", "{}", NOW, "owner"))
    conn.commit()
    with pytest.raises(orders.OrderError, match="закрыт: сторно продажи"):     # the closed period named (2026-12-04), not «сторнируйте»
        orders.move_card(conn, cid, stage(conn, "at_point"), "2026-12-03T10:00:00", "owner")
    assert len(live(conn, cid)) == 1


def _done_on(conn, cid, moment):
    """The order on «Выполнено» since `moment`, entered before this version: no move marked the stay (sweep takes it)."""
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage(conn, "done"), moment, cid))
    conn.commit()


def _point_of(conn, cid):
    return orders.get_card(conn, cid)["point_id"]


def test_a_sale_written_by_a_person_on_a_closed_day_pays_as_before(tmp_path):
    """Only the sales written by themselves are left unpaid: «Записать продажу» by a person on 28.11 pays the point as it always did."""
    import json
    conn = db(tmp_path)
    cid = order(conn, now="2026-11-28T09:00:00")
    orders.move_card(conn, cid, stage(conn, "done"), "2026-11-28T10:00:00", "owner")
    conn.execute("INSERT INTO point_close (upto, point_id, at, author, amount, count, detail) VALUES (?,?,?,?,?,?,?)",
                 ("2026-11-30", _point_of(conn, cid), "2026-12-05T10:00:00", "owner", 0.0, 0, json.dumps({"points": {}, "ids": []})))
    conn.commit()
    rows = live(conn, cid)
    assert [r["author"] for r in rows] == ["owner"]                                # the move on 28.11 wrote it (by the person)
    assert [e[2:] for e in _issue(conn) if e[1] == cid] == [(300.0, 4, "2026-11-28")]


def test_the_orders_done_from_27_11_get_their_sale_and_the_closed_points_stay_as_they_were(tmp_path):
    """The owner 2026-12-15: the money is counted from 27.11 included — the orders done 27–30.11 get their sale by themselves (sweep);
    the points are paid from 01.12: for a point closed up to 30.11 those sales are not seen (point_arrival.late_sales) — its fees and
    account stay as they were; a point not closed is paid as always; the sales from 01.12 and their fees are as before; 26.11 untouched;
    no sale twice; ДДС gets the money of 27–30.11."""
    import json
    conn = db(tmp_path)
    before_start = order(conn, now=NOV)
    _done_on(conn, before_start, "2026-11-26T18:00:00")                            # 26.11: shared already, untouched
    closed_a = order(conn, now="2026-11-27T09:00:00")
    _done_on(conn, closed_a, "2026-11-27T00:30:00")                                # 27.11 included
    closed_b = order(conn, now="2026-11-30T09:00:00")
    _done_on(conn, closed_b, "2026-11-30T23:30:00")
    open_point = order(conn, now="2026-11-29T09:00:00")
    _done_on(conn, open_point, "2026-11-29T12:00:00")                              # its point not closed: paid as always
    december = order(conn)
    orders.move_card(conn, december, stage(conn, "done"), "2026-12-01T10:00:00", "owner")    # sold by the move, as before
    closed = {str(_point_of(conn, c)): {"count": 0, "amount": 0.0} for c in (before_start, closed_a, closed_b, december)}
    conn.execute("INSERT INTO point_close (upto, point_id, at, author, amount, count, detail) VALUES (?,?,?,?,?,?,?)",
                 ("2026-11-30", None, "2026-12-05T10:00:00", "owner", 0.0, 0, json.dumps({"points": closed, "ids": []})))
    conn.commit()
    dec_sales = [(r["id"], r["day"], r["pieces"], r["sale_total"], r["margin_total"]) for r in live(conn) if r["day"] >= "2026-12-01"]
    fees_before = _issue(conn)
    assert len(dec_sales) == 1 and [e for e in fees_before if e[1] == december] == [(_point_of(conn, december), december, 300.0, 4,
                                                                                         "2026-12-01")]
    done = order_autosale.sweep(conn, NOW)
    assert sorted(d["order"] for d in done) == sorted([closed_a, closed_b, open_point]) and {d["done"] for d in done} == {"sold"}
    assert [r["day"] for r in live(conn, closed_a)] == ["2026-11-27"] and [r["day"] for r in live(conn, closed_b)] == ["2026-11-30"]
    assert live(conn, before_start) == []
    assert [r["author"] for r in live(conn, closed_a)] == [order_autosale.AUTHOR]
    assert [(r["id"], r["day"], r["pieces"], r["sale_total"], r["margin_total"]) for r in live(conn)
            if r["day"] >= "2026-12-01"] == dec_sales                               # the sales from 01.12: before = after
    fees_after = _issue(conn)
    assert [e for e in fees_after if e[1] != open_point] == fees_before             # the closed points: nothing new, nothing gone
    assert [e[2:] for e in fees_after if e[1] == open_point] == [(300.0, 4, "2026-11-29")]   # a point not closed: as always
    assert order_autosale.sweep(conn, NOW) == [] and len(live(conn)) == 4          # once only
    finance_dds.refresh(conn, NOW)                                                 # the money of 27–30.11 is in ДДС («Считать с» 27.11)
    days = {r[0] for r in conn.execute("SELECT day FROM finance_auto")}
    assert {"2026-11-27", "2026-11-30"} <= days and "2026-11-26" not in days


def _point_items(conn):
    from tires_sync import point_payouts
    return {e["item"]: (e["total"], e["due"], e["status"]) for e in point_payouts.items(conn, "2026-10-23", "2026-12-15")}


def _close_all(conn, point_id):
    """«Закрыть расчёт по 30.11»: every item owed «Рассчитан», then the closing."""
    import json
    for item, (total, due, _) in _point_items(conn).items():
        if total:
            conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?,?,?,?,?,?)",
                         (point_id, item, total, "2026-11-30", "2026-12-05T10:00:00", "owner"))
    conn.execute("INSERT INTO point_close (upto, point_id, at, author, amount, count, detail) VALUES (?,?,?,?,?,?,?)",
                 ("2026-11-30", point_id, "2026-12-05T10:00:00", "owner", 0.0, 0, json.dumps({"points": {}, "ids": []})))
    conn.commit()


def test_a_closed_point_paid_by_the_arrival_keeps_it_when_the_late_sale_comes(tmp_path, monkeypatch):
    """The review 2026-12-15: the orders done 27–30.11 were paid by their arrival (no sale then) and settled by the closing; their late
    sale changes nothing for the point — also when the tyres were taken from «На ОТХ» of another order (no «переплата»)."""
    from test_point_income_rules import _take_from, card, go, order_db, point
    monkeypatch.setattr(order_autosale, "on_enter", lambda *a, **k: None)          # as on the server before START moved: no sale then
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    plain = card(conn, a, phone="+7 900 000 00 21")
    go(conn, plain, "placed", "moving", "at_point", "done", when="2026-11-28T10:00:00")
    first = card(conn, a, phone="+7 900 000 00 22")
    go(conn, first, "placed", "moving", "at_point", "cancel", when="2026-11-27T10:00:00")
    taker = card(conn, a, phone="+7 900 000 00 23")
    _take_from(conn, taker, first, 4)
    go(conn, taker, "placed", "moving", "at_point", "done", when="2026-11-29T10:00:00")
    monkeypatch.undo()
    _close_all(conn, a)
    settled = _point_items(conn)
    assert settled and all(due == 0 for _, due, _ in settled.values())
    order_autosale.sweep(conn, NOW)
    assert {r["note"] for r in live(conn)} >= {"Заказ №%d" % plain, "Заказ №%d" % taker}   # the sales are written
    assert _point_items(conn) == settled                                            # the point: before = after, nothing owed
