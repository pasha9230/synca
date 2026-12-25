"""«Распродажа» by hand on an order's position (the owner 2026-12-25): bought at a sale of the supplier that is not in the panel's list —
no bonus nor discount of the brand, ЕЖ stays; «было → станет» before the click, the journal and the audit, the same button takes it off;
a sold order gets its sale line counted again, a closed period refuses; a sale of a marked order is written without the bonus. Made-up data."""
from __future__ import annotations

import json

import pytest

from test_order_autosale import NOW, db as order_db, live, order, stage
from test_order_purchase import card_html, items, new_order
from test_order_window import setup
from test_roles import person
from panel_helpers import post
from tires_sync import calc_terms, orders, supplier_sale


def test_the_rule_a_marked_position_has_no_bonus_and_keeps_its_purchase_and_ezh():
    assert supplier_sale.purchase_of(None, "G1", "2026-12-05", 8000.0, marked=True) == (8000.0, True)
    assert supplier_sale.purchase_of(None, "G1", "2026-12-05", 8000.0, hand=True, marked=True) == (8000.0, True)
    assert supplier_sale.purchase_of(None, "G1", "2026-12-05", 8000.0) == (8000.0, False)          # as before
    assert supplier_sale.is_marked({"sale_mark": 1}) and not supplier_sale.is_marked({"sale_mark": 0}) and not supplier_sale.is_marked(None)


def test_mark_and_unmark_an_order_not_sold_was_and_will_in_the_journal(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    card = orders.get_card(conn, cid)
    item = card["items"][0]
    before = item["money"]
    pre = orders.sale_mark_preview(conn, card)[item["id"]]
    assert pre["on"] is False and pre["profit_was"] == round(before["margin"], 2) and pre["profit_will"] < pre["profit_was"]
    assert pre["was"] == round(before["bonus"], 2) > 0 and pre["will"] == 0                       # the card shows the bonus
    got = orders.set_sale_mark(conn, item["id"], True, NOW, "owner")
    assert got["changed"] and (got["was"], got["will"]) == (pre["profit_was"], pre["profit_will"])
    after = orders.get_card(conn, cid)["items"][0]
    assert after["sale_mark"] == 1 and after["money"]["bonus"] == 0 and after["money"]["monthly"] == before["monthly"]
    assert after["money"]["cost"] == 8000.0 * 4 and round(after["money"]["margin"], 2) == pre["profit_will"]   # no discount either: the full purchase
    event = [e for e in orders.list_events(conn, cid) if e["kind"] == "purchase"][0]
    assert "«Распродажа»" in event["text"] and "без бонуса" in event["text"]
    assert orders.set_sale_mark(conn, item["id"], True, NOW, "owner") == {"changed": False}
    orders.set_sale_mark(conn, item["id"], False, NOW, "owner")
    back = orders.get_card(conn, cid)["items"][0]
    assert back["sale_mark"] == 0 and back["money"] == before                                          # до = после
    audit = [json.loads(r[0]) for r in conn.execute("SELECT detail FROM audit WHERE action = 'order_item_sale_mark' ORDER BY id")]
    assert [a["on"] for a in audit] == [True, False] and audit[0]["было"] == pre["profit_was"] and audit[0]["бонус_станет"] == 0


def test_a_marked_order_writes_its_sale_without_the_bonus(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    item = orders.get_card(conn, cid)["items"][0]
    orders.set_sale_mark(conn, item["id"], True, NOW, "owner")
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    sale = live(conn, cid)[0]
    assert sale["bonus_total"] == 0 and sale["monthly_total"] > 0


def test_a_sold_order_gets_its_sale_line_counted_again_and_back(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    sale = live(conn, cid)[0]
    assert sale["bonus_total"] > 0
    item = orders.get_card(conn, cid)["items"][0]
    orders.set_sale_mark(conn, item["id"], True, "2026-12-03T10:00:00", "owner")
    after = live(conn, cid)[0]
    assert after["id"] == sale["id"] and after["sale_total"] == sale["sale_total"] and after["cost_total"] == 8000.0 * 4   # no discount
    assert after["bonus_total"] == 0 and after["monthly_total"] == sale["monthly_total"] and after["margin_total"] < sale["margin_total"]
    assert "продажа пересчитана" in orders.list_events(conn, cid)[0]["text"]
    orders.set_sale_mark(conn, item["id"], False, "2026-12-03T11:00:00", "owner")
    back = live(conn, cid)[0]
    assert (back["bonus_total"], back["margin_total"]) == (sale["bonus_total"], sale["margin_total"])


def test_a_sold_order_in_a_closed_period_refuses_the_mark(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?,?,?,?,?)",
                 ("2026-11-30", "2026-12-06", "{}", NOW, "owner"))
    conn.commit()
    item = orders.get_card(conn, cid)["items"][0]
    with pytest.raises(orders.OrderError, match="закрыт"):
        orders.set_sale_mark(conn, item["id"], True, "2026-12-08T10:00:00", "owner")
    assert orders.get_card(conn, cid)["items"][0]["sale_mark"] == 0 and live(conn, cid)[0]["bonus_total"] > 0


def test_the_card_button_confirms_was_and_will_and_the_right_is_money(tmp_path, monkeypatch):
    app, client, tok, conn = setup(tmp_path, monkeypatch)
    cid = new_order(client, tok)
    item = items(conn, cid)["100"]
    body = card_html(client, cid)
    assert 'action="/orders/%d/items/%d/sale-mark"' % (cid, item["id"]) in body and "Распродажа: без бонуса" in body
    assert "Бонус бренда: было" in body and "Отменить можно этой же кнопкой" in body and "рибыль" not in body
    r = post(client, "/orders/%d/items/%d/sale-mark" % (cid, item["id"]), tok, on="1")
    assert r.status_code == 302 and items(conn, cid)["100"]["sale_mark"] == 1
    body = card_html(client, cid)
    assert "Снять «Распродажа»" in body and "data-sale-mark-on" in body
    chats, _ = person(app, "chats")
    assert "sale-mark" not in card_html(chats, cid)
    r = chats.post("/orders/%d/items/%d/sale-mark" % (cid, item["id"]), data={"csrf": "tok", "on": "0"})
    assert r.status_code == 403 and items(conn, cid)["100"]["sale_mark"] == 1


def test_the_mark_goes_with_the_tyre_on_a_merge_and_the_dashboard_line_reads_it(tmp_path, monkeypatch):
    """Ревью #384: объединение заказов переносит позицию со своей отметкой; строка «по Условиям расчёта» Дашборда её видит."""
    from tires_sync import finance_dash, order_merge
    conn = order_db(tmp_path)
    a, b = order(conn), order(conn)
    orders.update_card(conn, b, {"point_id": str(orders.get_card(conn, a)["point"]["id"])}, NOW, "owner")   # one point: a merge needs it
    item = orders.get_card(conn, a)["items"][0]
    orders.set_sale_mark(conn, item["id"], True, NOW, "owner")
    new = order_merge.merge(conn, [a, b], stage(conn, "at_point"), NOW, "o", client_from=a)
    marks = sorted(i["sale_mark"] for i in orders.get_card(conn, new)["items"] if int(i["qty"]) > 0)
    assert marks == [0, 1]
    orders.move_card(conn, new, stage(conn, "done"), NOW, "owner")
    seen = []
    real = calc_terms.order_margin
    monkeypatch.setattr(calc_terms, "order_margin", lambda items, *a, **k: seen.extend(items) or real(items, *a, **k))
    finance_dash._terms_of_orders(conn, "2026-01-01", "2026-12-31")
    assert sorted(int(i["sale_mark"]) for i in seen if int(i["qty"]) > 0) == [0, 1]     # the dashboard's line reads the mark
