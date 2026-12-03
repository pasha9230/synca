"""The sale written by itself on «Выполнено» / «Отправлен в ТК» (the owner 2026-12-01): order_autosale."""
from __future__ import annotations

import pytest

from test_orders_core import TERMS
from tires_sync import (finance_dash, finance_dds, finance_split, order_autosale, order_engine, order_intercity, order_points as points,
                        order_report, orders, sales, store)

NOW = "2026-12-02T12:00:00"
NOV = "2026-11-28T12:00:00"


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
    orders.record_sales(conn, cid, "2026-11-28", NOV, "owner", "2026-11-28")        # the button in November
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
