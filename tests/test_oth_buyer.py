"""«Есть покупатель» of «Согласование возврата» checked in MIM (oth_buyer, the owner 2026-12-08): the warehouse of OTH of each point, the
check by «Проценка» (stubbed: no request to MIM), back to «На ОТХ» only when MIM has the tyres; nothing is ever written to MIM."""
from __future__ import annotations

import json

import pytest

from panel_helpers import post
from test_order_reserve import stage as stage_id
from test_oth_sale import panel
from test_oth_storage import LATER, split
from test_return_act import person
from test_webmim_create import unloaded
from tires_sync import oth_buyer, orders
from tires_sync.panel import MOSCOW_AUDIT

OTH_SPLIT = True                       # conftest: the records of storage are made, as on the server (HANDOFF §7)


class FakeMim:
    """Answers «Проценка» and the list of the territories; records every call. `fail`: the read raises."""

    def __init__(self, stock=(), territories=None, fail=None):
        self.stock, self.territories, self.fail, self.calls, self.closed = list(stock), territories, fail, [], False

    def assessment(self, pairs):
        self.calls.append(("POST", "/api/v2/assessment/goods-pack", list(pairs)))
        if self.fail:
            raise self.fail
        return list(self.stock)

    def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        if self.fail:
            raise self.fail
        return self.territories

    def close(self):
        self.closed = True


def row(goods_id, qty, storage):
    return {"brand": "IKON TYRES", "vendor_code": "A-1", "available_quantity": qty, "storage_id": int(storage), "goods_id": int(goods_id)}


def setup(tmp_path):
    """A client's order refused at the point: its tyres are a record of storage on «На ОТХ» (4 pieces)."""
    app, owner, tok, conn = panel(tmp_path)
    cid, card = split(conn)
    pid = orders.get_card(conn, card)["point_id"]
    assert pid and sum(int(i["qty"]) for i in orders.get_card(conn, card)["items"]) == 4
    return app, owner, conn, pid, card


def to_return_stage(conn, card):
    assert orders.move_card(conn, card, stage_id(conn, orders.RETURN_AGREE), LATER, "o")
    conn.commit()


def ready(tmp_path):
    app, owner, conn, pid, card = setup(tmp_path)
    to_return_stage(conn, card)
    goods = orders.get_card(conn, card)["items"][0]["goods_id"]
    unloaded(conn, goods, 8)
    return app, owner, conn, pid, card, goods


def events(conn, card):
    return [e["text"] for e in orders.list_events(conn, card)]


def stage(conn, card):
    return orders.get_card(conn, card)["stage"]["code"]


NOW = "2026-10-22T11:00:00"


# ---- the check itself ----------------------------------------------------------------------------------------------------------------

def test_confirmed_the_order_goes_back_on_sale_and_nothing_is_written_to_mim(tmp_path):
    app, owner, conn, pid, card, goods = ready(tmp_path)
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    fake = FakeMim([row(goods, 3, 5001), row(goods, 1, 5001), row(goods, 40, 99)])       # 4 on the point's warehouse; 40 elsewhere
    done, text = oth_buyer.check(conn, card, fake, NOW, "owner")
    assert done and text.startswith("Подтверждено: позиция на складе ОТХ точки «Бета» в MIM") and "4 шт" in text
    assert stage(conn, card) == "oth"
    assert any("Есть покупатель — Подтверждено" in t for t in events(conn, card))
    assert all(c[0] == "POST" and c[1].endswith("/assessment/goods-pack") for c in fake.calls)      # a read: no order, no item
    assert fake.calls[0][2] == [("A-1", "IKON TYRES")]
    audit = conn.execute("SELECT detail FROM audit WHERE action = 'oth_mim_check'").fetchone()
    assert json.loads(audit[0])["ok"] is True


@pytest.mark.parametrize("stock, said", [
    ([], "позиции «"),                                          # none at all
    ([], "нет — продать нельзя, уточните у поставщика"),
    ([("x", 2)], "только 2 шт (нужно 4) — продать нельзя, уточните у поставщика"),
])
def test_missing_or_fewer_refuses_and_the_order_stays(tmp_path, stock, said):
    app, owner, conn, pid, card, goods = ready(tmp_path)
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    fake = FakeMim([row(goods, q, 5001) for _, q in stock] + [row(goods, 10, 5002)])       # plenty on another warehouse: not the point's
    done, text = oth_buyer.check(conn, card, fake, NOW, "owner")
    assert not done and said in text and "В MIM на складе ОТХ точки «Бета» (склад MIM №5001)" in text
    assert stage(conn, card) == orders.RETURN_AGREE
    assert any(t.startswith("Есть покупатель — проверка в MIM: В MIM") for t in events(conn, card))


@pytest.mark.parametrize("fail", [OSError("down"), ValueError("bad")])
def test_mim_not_read_refuses_without_a_sale(tmp_path, fail):
    from tires_sync import webmim_orders
    app, owner, conn, pid, card, goods = ready(tmp_path)
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    for error in (fail, webmim_orders.OrdersError("/api/v2/assessment/goods-pack: код 500.", 500)):
        done, text = oth_buyer.check(conn, card, FakeMim(fail=error), NOW, "owner")
        assert not done and text.startswith("Проверить в MIM не удалось") and "Продажа не открыта" in text
        assert stage(conn, card) == orders.RETURN_AGREE
    done, text = oth_buyer.check(conn, card, None, NOW, "owner")                               # no API user at all
    assert not done and "не настроен доступ к API MIM" in text and stage(conn, card) == orders.RETURN_AGREE


def test_no_warehouse_chosen_or_no_article_refuses(tmp_path):
    app, owner, conn, pid, card, goods = ready(tmp_path)
    fake = FakeMim([row(goods, 4, 5001)])
    done, text = oth_buyer.check(conn, card, fake, NOW, "owner")
    assert not done and "не выбран склад ОТХ в MIM" in text and "Склады ОТХ точек" in text and not fake.calls
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    conn.execute("DELETE FROM catalog_item")
    conn.commit()
    done, text = oth_buyer.check(conn, card, fake, NOW, "owner")
    assert not done and "нет артикула или бренда" in text and stage(conn, card) == orders.RETURN_AGREE


def test_only_on_the_agreement_and_never_after_the_return_is_agreed(tmp_path):
    from panel_helpers import agree_return
    app, owner, conn, pid, card, goods = ready(tmp_path)
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    order_card = orders.get_card(conn, card)
    from tires_sync import order_oth
    order_oth.agree(conn, order_card, __import__("datetime").date(2026, 10, 22), NOW, "owner", day="2026-10-23")
    done, text = oth_buyer.check(conn, card, FakeMim([row(goods, 4, 5001)]), NOW, "owner")
    assert not done and "Возврат уже согласован" in text


# ---- the warehouses of the points ----------------------------------------------------------------------------------------------------

def test_the_list_of_territories_is_read_in_any_shape():
    flat = [{"id": 1, "name": "СПб-регион"}, {"id": "5001", "name": "Склад партнёр Бета", "parentName": "СПб-регион"}, {"name": "без номера"}]
    assert oth_buyer.parse_storages(flat) == [{"id": "1", "name": "СПб-регион", "parent": ""},
                                              {"id": "5001", "name": "Склад партнёр Бета", "parent": "СПб-регион"}]
    nested = {"items": [{"id": 1, "name": "СПб-регион", "children": [{"territoryId": 5001, "title": "Бета"}]}]}
    assert oth_buyer.parse_storages(nested) == [{"id": "1", "name": "СПб-регион", "parent": ""}, {"id": "5001", "name": "Бета", "parent": "СПб-регион"}]
    assert oth_buyer.parse_storages(None) == [] and oth_buyer.parse_storages("x") == []


def test_a_typed_number_is_digits_only_and_the_change_is_journaled(tmp_path):
    app, owner, conn, pid, card, goods = ready(tmp_path)
    with pytest.raises(oth_buyer.BuyerError):
        oth_buyer.set_storage(conn, pid, "12a", NOW, "owner")
    assert oth_buyer.set_storage(conn, pid, " 5001 ", NOW, "owner") and not oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    assert oth_buyer.storage_of(conn, pid)["id"] == "5001"
    assert oth_buyer.set_storage(conn, pid, "", NOW, "owner") and oth_buyer.storage_of(conn, pid) is None
    details = [json.loads(r[0]) for r in conn.execute("SELECT detail FROM audit WHERE action = 'oth_mim_storage' ORDER BY id")]
    assert [(d["was"], d["now"]) for d in details] == [("", "5001"), ("5001", "")]
    assert {"oth_mim_check", "oth_mim_storage", "oth_mim_storage_list"} <= MOSCOW_AUDIT


# ---- the panel -----------------------------------------------------------------------------------------------------------------------

def test_the_settings_page_refreshes_saves_and_finds_by_a_tyre(tmp_path, monkeypatch):
    app, owner, conn, pid, card, goods = ready(tmp_path)
    fake = FakeMim([row(goods, 4, 5001), row(goods, 12, 7)], territories=[{"id": 5001, "name": "Склад партнёр Бета"}, {"id": 7, "name": "Основной"}])
    monkeypatch.setattr(oth_buyer, "open_client", lambda conn, box, http: fake)
    page = owner.get("/connections/webmim/1").get_data(as_text=True)
    assert "data-oth-storages" in page and 'name="storage_%d"' % pid in page
    post(owner, "/connections/webmim/oth-storages/refresh", "tok")
    assert fake.calls[-1][:2] == ("GET", "/api/v2/territories")
    page = owner.get("/connections/webmim/1").get_data(as_text=True)
    assert "Список складов MIM обновлён: 2." in page and "№5001 Склад партнёр Бета" in page
    post(owner, "/connections/webmim/oth-storages", "tok", **{"storage_%d" % pid: "5001"})
    assert oth_buyer.storage_of(conn, pid) == {"id": "5001", "name": "Склад партнёр Бета"}
    post(owner, "/connections/webmim/oth-storages", "tok", **{"storage_%d" % pid: "5001", "manual_%d" % pid: "8800"})   # typed wins
    assert oth_buyer.storage_of(conn, pid)["id"] == "8800"
    assert "(введён вручную)" in owner.get("/connections/webmim/1").get_data(as_text=True)
    post(owner, "/connections/webmim/oth-storages/find", "tok", code="A-1", brand="IKON TYRES")
    page = owner.get("/connections/webmim/1").get_data(as_text=True)
    assert "data-oth-found" in page and page.index(">7<") < page.index(">5001<")                # the most first
    assert all(c[0] in ("GET", "POST") and "/orders" not in c[1] for c in fake.calls)


def test_the_card_button_checks_and_the_rights(tmp_path, monkeypatch):
    app, owner, conn, pid, card, goods = ready(tmp_path)
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    fake = FakeMim([row(goods, 1, 5001)])
    monkeypatch.setattr(oth_buyer, "open_client", lambda conn, box, http: fake)
    page = owner.get("/orders/%d" % card).get_data(as_text=True)
    assert "data-oth-buyer-check" in page and "Есть покупатель — проверить в MIM" in page
    post(owner, "/orders/%d/oth-buyer-check" % card, "tok")
    assert "только 1 шт (нужно 4)" in owner.get("/orders/%d" % card).get_data(as_text=True) and fake.closed
    assert stage(conn, card) == orders.RETURN_AGREE
    viewer = person(app, conn, "look", "viewer")
    assert "data-oth-buyer-check" not in viewer.get("/orders/%d" % card).get_data(as_text=True)
    assert post(viewer, "/orders/%d/oth-buyer-check" % card, "tok").status_code == 403
    fake.stock = [row(goods, 4, 5001)]
    post(owner, "/orders/%d/oth-buyer-check" % card, "tok")
    assert stage(conn, card) == "oth"
    assert "data-oth-buyer-check" not in owner.get("/orders/%d" % card).get_data(as_text=True)      # on sale again: no button


def test_the_marks_of_the_return_go_and_the_tyres_stay_whole(tmp_path):
    """Review: a position marked «На возврат» on «На ОТХ», then the agreement; back on sale the mark must not read as given back."""
    from tires_sync import order_oth
    app, owner, conn, pid, card = setup(tmp_path)
    item = orders.get_card(conn, card)["items"][0]
    assert order_oth.item_to_return(conn, item["id"], "2026-10-20T12:00:00", "o")
    to_return_stage(conn, card)
    unloaded(conn, item["goods_id"], 8)
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    assert sum(order_oth.pieces_here(conn, orders.get_card(conn, card)).values()) == 4
    assert conn.execute("SELECT SUM(qty) FROM oth_return WHERE order_id = ?", (card,)).fetchone()[0] == 4      # the mark is there
    done, text = oth_buyer.check(conn, card, FakeMim([row(item["goods_id"], 4, 5001)]), NOW, "owner")
    assert done, text
    after = orders.get_card(conn, card)
    assert after["stage"]["code"] == "oth" and sum(order_oth.pieces_here(conn, after).values()) == 4
    assert not order_oth.given_back(conn, card) and not order_oth.agreeing(conn, after)


def test_a_position_without_a_supplier_code_is_never_let_through(tmp_path):
    app, owner, conn, pid, card, goods = ready(tmp_path)
    oth_buyer.set_storage(conn, pid, "5001", NOW, "owner")
    conn.execute("UPDATE order_item SET goods_id = '' WHERE order_id = ?", (card,))
    conn.commit()
    fake = FakeMim([row(goods, 4, 5001)])
    done, text = oth_buyer.check(conn, card, fake, NOW, "owner")
    assert not done and "нет кода поставщика" in text and not fake.calls and stage(conn, card) == orders.RETURN_AGREE
