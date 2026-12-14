"""Ручная закупка позиции — доделки ревью #277 (2026-12-14): запись продажи и правка закупки не перетирают друг друга; поле в карточке
не теряет правку, набранную во время сохранения; после объединения у позиции с ручной закупкой есть «Вернуть автоматическую» (как у ОТХ:
закупка из исходного заказа, WebMIM не переписывает). Только вымышленные данные."""
from __future__ import annotations

import pathlib

import pytest

from test_order_autosale import NOW, db as order_db, live, order, stage
from tires_sync import orders

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _done_without_sale(conn, cid):
    """The order on «Выполнено» with no sale yet (the button «Записать продажу» is what these tests race)."""
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, "done"), cid))
    conn.commit()


# ---- 1) the sale and the purchase never cross -------------------------------------------------------------------------------------------

def test_a_purchase_changed_while_the_sale_is_being_recorded_is_the_one_sold(tmp_path, monkeypatch):
    """«Записать продажу» прочитал заказ, в этот момент закупку поправили (до захвата записи продажи): продажа пишется с новой закупкой."""
    conn = order_db(tmp_path)
    cid = order(conn)
    _done_without_sale(conn, cid)
    item = orders.get_card(conn, cid)["items"][0]["id"]
    real, calls = orders.get_card, []

    def get_card(c, card_id):
        got = real(c, card_id)
        calls.append(card_id)
        if len(calls) == 1:                                       # right after the button read the order: a change from another tab
            orders.set_purchase(c, item, "7000", NOW, "manager1")
        return got

    monkeypatch.setattr(orders, "get_card", get_card)
    orders.record_sales(conn, cid, "2026-12-02", NOW, "owner", "2026-12-02")
    monkeypatch.setattr(orders, "get_card", real)
    sale = live(conn, cid)[0]
    assert sale["cost_total"] == round(30400.0 * 7000 / 8000, 2)            # not the old 8 000 of the first read
    assert orders.get_card(conn, cid)["items"][0]["supplier_price"] == 7000.0


def test_a_sale_recorded_just_before_the_change_is_counted_again(tmp_path, monkeypatch):
    """Правка закупки начата, а продажу записали за мгновение до её записи: правка видит продажу и пересчитывает её, как обычно."""
    conn = order_db(tmp_path)
    cid = order(conn)
    _done_without_sale(conn, cid)
    item = orders.get_card(conn, cid)["items"][0]["id"]
    real = orders._lock_item

    def lock(c, item_id):
        if not live(c, cid):
            orders.record_sales(c, cid, "2026-12-02", NOW, "owner", "2026-12-02")    # another worker got there first
        real(c, item_id)

    monkeypatch.setattr(orders, "_lock_item", lock)
    orders.set_purchase(conn, item, "7000", "2026-12-03T10:00:00", "manager1")
    sale = live(conn, cid)[0]
    assert sale["cost_total"] == round(30400.0 * 7000 / 8000, 2)
    assert "продажа пересчитана" in orders.list_events(conn, cid)[0]["text"]


def test_a_change_while_the_sale_is_written_is_refused_and_nothing_changes(tmp_path):
    conn = order_db(tmp_path)
    cid = order(conn)
    _done_without_sale(conn, cid)
    item = orders.get_card(conn, cid)["items"][0]["id"]
    conn.execute("UPDATE order_card SET sale_ids = '[-1]' WHERE id = ?", (cid,))
    conn.commit()
    with pytest.raises(orders.OrderError, match="сейчас записывается"):
        orders.set_purchase(conn, item, "7000", NOW, "manager1")
    assert not conn.in_transaction
    assert orders.get_card(conn, cid)["items"][0]["supplier_price"] == 8000.0


def test_the_position_form_does_not_change_a_sale_recorded_a_moment_ago(tmp_path, monkeypatch):
    """«Изменить» позиции (количество, цена, закупка) проверил «продажи нет», а продажу записали до его записи: отказ, продажа как была."""
    conn = order_db(tmp_path)
    cid = order(conn)
    _done_without_sale(conn, cid)
    item = orders.get_card(conn, cid)["items"][0]["id"]
    real, calls = orders._no_sale, []

    def no_sale(c, card_id):
        real(c, card_id)
        calls.append(1)
        if len(calls) == 1:
            orders.record_sales(c, cid, "2026-12-02", NOW, "owner", "2026-12-02")

    monkeypatch.setattr(orders, "_no_sale", no_sale)
    sale = None
    with pytest.raises(orders.OrderError, match="записана продажа"):
        orders.update_item(conn, item, 2, 9000, NOW, "manager1", supplier_price=7000)
    monkeypatch.setattr(orders, "_no_sale", real)
    sale = live(conn, cid)[0]
    got = orders.get_card(conn, cid)["items"][0]
    assert (got["qty"], got["sale_unit"], got["supplier_price"]) == (4, 9600.0, 8000.0)
    assert (sale["pieces"], sale["cost_total"]) == (4, 30400.0)


def test_the_sale_of_an_untouched_order_is_as_before(tmp_path):
    """До = после: заказ без правок закупки записывает продажу теми же деньгами."""
    conn = order_db(tmp_path)
    cid = order(conn)
    orders.move_card(conn, cid, stage(conn, "done"), NOW, "owner")
    sale = live(conn, cid)[0]
    assert (sale["pieces"], sale["sale_total"], sale["cost_total"]) == (4, 38400.0, 30400.0)


# ---- 2) the field of the card -----------------------------------------------------------------------------------------------------------

def test_the_field_saves_again_what_was_typed_while_saving():
    js = (ROOT / "src/tires_sync/panel/static/app.js").read_text(encoding="utf-8")
    block = js[js.index("// 13c) Позиция заказа"):js.index("// 13d) Возврат")]
    assert "Сохраним после текущего" in block                       # a change while saving is not dropped silently
    assert "pending = true" in block and "var again = pending && unit.value.trim() !== sent" in block   # only a left field is sent again
    assert "if (!typed) { unit.value = shown" in block               # the answer never overwrites what is being typed
    assert "Сохранено ✓" in block


# ---- 3) a merged position ---------------------------------------------------------------------------------------------------------------

def test_a_merged_position_with_a_hand_purchase_can_go_back_kept_off_webmim(tmp_path):
    from test_order_merge import _merge, _second
    from tests.test_order_reserve import card_at, db
    from test_oth_sale import T
    conn = db(tmp_path)
    a = card_at(conn, "moving", T)
    b = _second(conn)
    item = orders.get_card(conn, a)["items"][0]["id"]
    orders.set_purchase(conn, item, "3900", T, "o")
    new = _merge(conn, [a, b])
    got = next(i for i in orders.get_card(conn, new)["items"] if i["goods_id"] == "1")
    assert (got["supplier_price"], got["purchase_manual"]) == (3900.0, 2)                 # still hand: beats the supplier's sale
    other = next(i for i in orders.get_card(conn, new)["items"] if i["goods_id"] == "2")
    assert (other["purchase_manual"], orders.auto_purchase(conn, other["id"])) == (1, None)   # untouched: as before
    assert orders.auto_purchase(conn, got["id"]) == 4000.0                                # «Вернуть автоматическую» is offered
    orders.set_purchase(conn, got["id"], "3950", T, "o")                                  # one more hand change in the new order
    assert orders.reset_purchase(conn, got["id"], T, "o") == {"price": 4000.0}
    row = conn.execute("SELECT supplier_price, purchase_manual FROM order_item WHERE id = ?", (got["id"],)).fetchone()
    assert tuple(row) == (4000.0, 1)                                                      # the source's purchase, kept off WebMIM
    assert orders.refresh_purchase(conn, new, {"1": 9100.0}, "unload", T, "o") == 0
    assert conn.execute(
        "SELECT supplier_price FROM order_item WHERE id = ?", (got["id"],)).fetchone()[0] == 4000.0
