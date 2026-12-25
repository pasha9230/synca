"""«Закупка» of a position typed in the order's card (the owner 2026-12-12): saved as the field is left («Сохранено»), marked «вручную»,
beats the supplier's price and its sale, «Вернуть автоматическую» takes it back; the journal says «было → стало» and who (only for who sees
the money); a sold order gets its sale line counted again, a closed period refuses. The right: «money» + the function «Правка закупки»
(owner and partner by default). Made-up data only."""
from __future__ import annotations

import json

import pytest

from test_order_autosale import NOW, db as order_db, live, order, stage
from test_order_purchase import UNLOAD_PRICE, card_html, items, new_order
from test_order_window import setup
from test_roles import person
from panel_helpers import post
from tires_sync import calc_terms, functions, order_sheet, orders, roles, supplier_sale, users

FETCH = {"X-Requested-With": "fetch"}


class Pricing(dict):
    """calc_terms.pricing_of with a register of supplier's sales (supplier_sale.SALE_ATTR)."""


def with_sale(goods_id, price, start="2026-01-01"):
    p = Pricing()
    p.sales = {goods_id: [(start, "", price)]}
    return p


# ---- the one rule ------------------------------------------------------------------------------------------------------------------------

def test_a_hand_purchase_beats_the_sale_price_and_an_automatic_one_does_not():
    pricing = with_sale("G1", 7000.0)
    assert supplier_sale.purchase_of(pricing, "G1", "2026-12-05", 8000.0) == (7000.0, True)               # as before (#261)
    assert supplier_sale.purchase_of(pricing, "G1", "2026-12-05", 7500.0, hand=True) == (7500.0, True)    # the hand one is THE purchase
    assert supplier_sale.purchase_of(pricing, "G2", "2026-12-05", 7500.0, hand=True) == (7500.0, False)
    assert supplier_sale.purchase_of(None, "G1", "2026-12-05", 8000.0) == (8000.0, False)
    assert supplier_sale.is_hand({"purchase_manual": 2}) and not supplier_sale.is_hand({"purchase_manual": 1})   # 1: kept from another order
    item = {"goods_id": "G1", "supplier_price": 7500.0, "qty": 4, "purchase_manual": 2, "sale_unit": 9000, "fee_pct": 0, "promo_pct": 0,
            "terms": {}, "brand_key": "X", "season": "winter", "diameter": 17}
    assert orders.item_money(item, pricing, "2026-12-05")["cost"] == 30000.0
    assert orders.item_money(dict(item, purchase_manual=1), pricing, "2026-12-05")["cost"] == 28000.0     # unchanged: the sale price


# ---- an order not sold yet ---------------------------------------------------------------------------------------------------------------

def test_set_and_reset_change_the_purchase_mark_it_and_journal_was_and_now(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    item = orders.get_card(conn, cid)["items"][0]
    got = orders.set_purchase(conn, item["id"], "7 650,5", NOW, "manager1")
    assert got == {"changed": True, "price": 7650.5}
    row = conn.execute("SELECT supplier_price, purchase_manual, purchase_auto FROM order_item WHERE id = ?", (item["id"],)).fetchone()
    assert tuple(row) == (7650.5, 2, 8000.0)
    event = [e for e in orders.list_events(conn, cid) if e["kind"] == "purchase"][0]
    assert event["author"] == "manager1" and "8 000 ₽ → 7 650,50 ₽" in event["text"] and "вручную" in event["text"]
    assert orders.set_purchase(conn, item["id"], "7650.50", NOW, "manager1")["changed"] is False              # the same: nothing new
    orders.set_purchase(conn, item["id"], "7700", NOW, "manager1")
    assert conn.execute("SELECT purchase_auto FROM order_item WHERE id = ?", (item["id"],)).fetchone()[0] == 8000.0     # the first automatic one
    with pytest.raises(orders.OrderError, match="Закупка за 1 шт"):
        orders.set_purchase(conn, item["id"], "0", NOW, "manager1")
    assert orders.reset_purchase(conn, item["id"], NOW, "manager2") == {"price": 8000.0}
    row = conn.execute("SELECT supplier_price, purchase_manual FROM order_item WHERE id = ?", (item["id"],)).fetchone()
    assert tuple(row) == (8000.0, 0)
    assert "вернули автоматическую" in orders.list_events(conn, cid)[0]["text"]
    with pytest.raises(orders.OrderError, match="и так автоматическая"):
        orders.reset_purchase(conn, item["id"], NOW, "manager2")
    actions = [json.loads(r[0])["source"] for r in conn.execute("SELECT detail FROM audit WHERE action = 'order_item_purchase' ORDER BY id")]
    assert actions == ["manual", "manual", "auto_back"]


def test_reset_of_a_position_kept_from_another_order_keeps_it_off_webmim(tmp_path):
    """Ревью #277: позиция «с ОТХ» / из объединения (пометка 1, закупка из исходного заказа) → закупка вручную → «Вернуть автоматическую»:
    возвращается прежняя закупка И пометка 1 — WebMIM её снова не переписывает."""
    conn = order_db(tmp_path)
    cid = order(conn)
    item = orders.get_card(conn, cid)["items"][0]
    conn.execute("UPDATE order_item SET supplier_price = 6500, purchase_manual = 1 WHERE id = ?", (item["id"],))
    conn.commit()
    orders.set_purchase(conn, item["id"], "7000", NOW, "owner")
    orders.set_purchase(conn, item["id"], "7100", NOW, "owner")
    assert orders.auto_purchase(conn, item["id"]) == 6500.0
    assert orders.reset_purchase(conn, item["id"], NOW, "owner") == {"price": 6500.0}
    row = conn.execute("SELECT supplier_price, purchase_manual FROM order_item WHERE id = ?", (item["id"],)).fetchone()
    assert tuple(row) == (6500.0, 1)
    assert orders.refresh_purchase(conn, cid, {"G1": 9100.0}, "unload", NOW, "owner") == 0
    assert orders.get_card(conn, cid)["items"][0]["supplier_price"] == 6500.0
    orders.set_purchase(conn, item["id"], "7200", NOW, "owner")                  # a second hand run starts from 6 500 again
    assert orders.auto_purchase(conn, item["id"]) == 6500.0


def test_webmim_keeps_off_a_hand_purchase(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    item = orders.get_card(conn, cid)["items"][0]
    orders.set_purchase(conn, item["id"], "7000", NOW, "owner")
    assert orders.refresh_purchase(conn, cid, {"G1": 9100.0}, "unload", NOW, "owner") == 0
    assert orders.get_card(conn, cid)["items"][0]["supplier_price"] == 7000.0


def test_the_profit_the_sheet_and_the_km_bonus_read_the_hand_purchase(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    card = orders.get_card(conn, cid)
    before = orders.totals(card["items"])["cost"]
    orders.set_purchase(conn, card["items"][0]["id"], "7000", NOW, "owner")
    card = orders.get_card(conn, cid)
    assert orders.totals(card["items"])["cost"] == round(before * 7000 / 8000, 2)
    rows = order_sheet.card_rows(conn, card, NOW)
    assert [r["Цена MIM"] for r in rows.values()] == [7000.0]                                          # «Закупка» of the sheet


# ---- a sold order ------------------------------------------------------------------------------------------------------------------------

def test_a_sold_order_gets_its_sale_line_counted_again_and_the_ddc_refreshed(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    sale = live(conn, cid)[0]
    item = orders.get_card(conn, cid)["items"][0]
    orders.set_purchase(conn, item["id"], "7000", "2026-12-03T10:00:00", "owner")
    after = live(conn, cid)[0]
    assert after["id"] == sale["id"] and after["day"] == sale["day"] and after["sale_total"] == sale["sale_total"]
    assert after["cost_total"] == round(sale["cost_total"] * 7000 / 8000, 2) and after["margin_total"] > sale["margin_total"]
    assert "продажа пересчитана" in orders.list_events(conn, cid)[0]["text"]
    orders.reset_purchase(conn, item["id"], "2026-12-03T11:00:00", "owner")
    back = live(conn, cid)[0]
    assert (back["cost_total"], back["margin_total"]) == (sale["cost_total"], sale["margin_total"])      # до = после


def test_a_sold_order_in_a_closed_period_refuses_the_change(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?,?,?,?,?)",
                 ("2026-11-30", "2026-12-06", "{}", NOW, "owner"))
    conn.commit()
    item = orders.get_card(conn, cid)["items"][0]
    with pytest.raises(orders.OrderError, match="закрыт: правка закупки проданного заказа с датой 02.12.2026"):
        orders.set_purchase(conn, item["id"], "7000", "2026-12-08T10:00:00", "owner")
    assert orders.get_card(conn, cid)["items"][0]["supplier_price"] == 8000.0 and live(conn, cid)[0]["cost_total"] == 30400.0


# ---- the card, the right, the journal ----------------------------------------------------------------------------------------------------

def test_the_card_saves_by_fetch_and_shows_the_mark_and_the_reset(tmp_path, monkeypatch):
    app, client, tok, conn = setup(tmp_path, monkeypatch)
    cid = new_order(client, tok)
    item = items(conn, cid)["100"]
    body = card_html(client, cid)
    assert 'action="/orders/%d/items/%d/purchase"' % (cid, item["id"]) in body and "data-buy-save" in body and "Сохранить закупку" in body
    r = client.post("/orders/%d/items/%d/purchase" % (cid, item["id"]), data={"csrf": tok, "supplier_price": "4750,5"}, headers=FETCH)
    assert r.status_code == 200 and r.get_json() == {"ok": True, "text": "Сохранено", "price": 4750.5, "sum": 19002.0, "hand": True}
    body = card_html(client, cid)
    assert "вручную" in body and "Вернуть автоматическую" in body and "Закупка «" in body and "4 750,50" in body
    r = client.post("/orders/%d/items/%d/purchase" % (cid, item["id"]), data={"csrf": tok, "supplier_price": "abc"}, headers=FETCH)
    assert r.status_code == 400 and r.get_json()["ok"] is False
    r = post(client, "/orders/%d/items/%d/purchase/reset" % (cid, item["id"]), tok)
    assert r.status_code == 302 and items(conn, cid)["100"]["supplier_price"] == UNLOAD_PRICE
    assert items(conn, cid)["100"]["purchase_manual"] == 0


def test_the_right_is_money_plus_the_function_partner_yes_operator_no_and_the_journal_hides_the_sums(tmp_path, monkeypatch):
    app, client, tok, conn = setup(tmp_path, monkeypatch)
    cid = new_order(client, tok)
    item = items(conn, cid)["100"]
    post(client, "/orders/%d/items/%d/purchase" % (cid, item["id"]), tok, supplier_price="4100")
    partner, _ = person(app, "partner")
    assert "data-buy-save" in card_html(partner, cid)
    r = partner.post("/orders/%d/items/%d/purchase" % (cid, item["id"]), data={"csrf": "tok", "supplier_price": "4200"}, headers=FETCH)
    assert r.status_code == 200 and items(conn, cid)["100"]["supplier_price"] == 4200.0
    chats, _ = person(app, "chats")
    body = card_html(chats, cid)
    assert "Закупка «" not in body and "4 200" not in body and "4 100" not in body
    from tires_sync import order_manager
    monkeypatch.setattr(order_manager, "take", lambda *a, **k: True)          # «взяли в работу» on opening: the journal read again
    body = card_html(chats, cid)
    assert "Закупка «" not in body and "4 200" not in body and "4 100" not in body
    r = chats.post("/orders/%d/items/%d/purchase" % (cid, item["id"]), data={"csrf": "tok", "supplier_price": "1"}, headers=FETCH)
    assert r.status_code == 403 and items(conn, cid)["100"]["supplier_price"] == 4200.0
    fn = functions.BY_KEY["purchase_edit"]
    assert fn.requires == ("money", "see_purchase") and fn.group == "Деньги"
    assert set(fn.endpoints) == {"order_item_purchase", "order_item_purchase_reset", "order_item_sale_mark"}
