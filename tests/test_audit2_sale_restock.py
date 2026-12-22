"""Аудит 22.12, пункт 5: распродажа «пока есть остаток» не видит пополнения склада поставщика.

Остаток на старте распродажи 4 шт (supplier_sale.stock_at_start). Между часовыми циклами остаток продали и поставщик завёз новую
партию (10 шт, обычная цена): цикл ни разу не видит 0 — распродажа не заканчивается, заказы через неделю считаются по цене
распродажи (закупка ниже, бонуса нет), а своя цена распродажи остаётся на Авито. Тест ПАДАЕТ на master — это показ проблемы.
Позиции и цены вымышленные."""
from __future__ import annotations

import pytest

from test_own_price import NOW, _app
from tires_sync import calc_terms, own_price_end, supplier_sale, users
from tires_sync.settings_store import active_settings


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


class O:
    def __init__(self, stock):
        self.stock, self.name, self.name_orig, self.code = stock, "Ikon test", "Ikon test", "TS1"


def test_a_restock_above_the_start_ends_the_sale(tmp_path):
    app, conn, _ = _app(tmp_path)
    conn.execute("INSERT INTO supplier_sale (goods_id, sale_price, mode, valid_from, created, author, until_stock, stock_at_start)"
                 " VALUES ('100', 4050, 'keep', '2026-12-01', '2026-12-01T09:00:00', 'owner', 1, 4)")
    conn.commit()
    assert own_price_end.run(conn, {"100": O(2)}, (), NOW, "2026-12-05") == []          # распродажа идёт: 2 из 4
    own_price_end.run(conn, {"100": O(10)}, (), NOW, "2026-12-06")                      # новая партия: 10 > 4 на старте
    # было: распродажа жива, заказ 13.12 считается по 4 050 (закупка из выгрузки 5 000)
    assert supplier_sale.purchase_of(calc_terms.pricing_of(conn), "100", "2026-12-13", 5000) == (5000.0, False)


# --- решение владельца 22.12: распродажа только на остаток со старта -----------------------------------------------------------------

def _sale(conn, start, mode="keep"):
    conn.execute("INSERT INTO supplier_sale (goods_id, sale_price, mode, valid_from, created, author, until_stock, stock_at_start)"
                 " VALUES ('100', 4050, ?, '2026-12-01', '2026-12-01T09:00:00', 'owner', 1, ?)", (mode, start))
    conn.commit()


def test_the_start_stock_sold_ends_the_sale_though_no_cycle_saw_zero(tmp_path):
    app, conn, _ = _app(tmp_path)
    _sale(conn, 4)
    assert own_price_end.run(conn, {"100": O(2)}, (), NOW, "2026-12-05") == []          # продано 2 из 4
    assert own_price_end.run(conn, {"100": O(3)}, (), NOW, "2026-12-06") == []          # +1 новая, но не больше старта
    lines = own_price_end.run(conn, {"100": O(1)}, (), NOW, "2026-12-07")               # ещё −2: продано 4 из 4
    assert lines and own_price_end.START_SOLD in lines[0] and supplier_sale.active_ids(conn) == set()
    pricing = calc_terms.pricing_of(conn)
    assert supplier_sale.purchase_of(pricing, "100", "2026-12-07", 5000) == (4050.0, True)     # заказ в день конца — по распродаже
    assert supplier_sale.purchase_of(pricing, "100", "2026-12-08", 5000) == (5000.0, False)


def test_a_new_batch_ends_the_sale_and_takes_its_own_price_off_avito(tmp_path):
    app, conn, (first, second) = _app(tmp_path)
    _sale(conn, 4, mode="markup")
    keys = ["%d:100" % first, "%d:100" % second]
    own_price_end.set_prices(conn, {k: {"price": 4990} for k in keys}, NOW, "owner", "тест", until_stock=True,
                             source=own_price_end.SALE_SOURCE)
    own_price_end.set_prices(conn, {"%d:101" % first: {"price": 7000}}, NOW, "owner", "руками", until_stock=True, source="карточка")
    assert all(k in active_settings(conn).price_overrides for k in keys)
    lines = own_price_end.run(conn, {"100": O(10), "101": O(20)}, (), NOW, "2026-12-06")
    assert any(own_price_end.NEW_BATCH in x and "распродажа поставщика закончилась" in x for x in lines)
    po = active_settings(conn).price_overrides
    assert not any(k in po for k in keys) and po["%d:101" % first] == ("price", 7000)          # своя цена не распродажи — как была
    assert supplier_sale.purchase_of(calc_terms.pricing_of(conn), "100", "2026-12-13", 5000) == (5000.0, False)


def test_an_old_sale_without_its_start_stock_keeps_the_old_rule(tmp_path):
    app, conn, _ = _app(tmp_path)
    _sale(conn, 0)
    assert own_price_end.run(conn, {"100": O(2)}, (), NOW, "2026-12-05") == []
    assert own_price_end.run(conn, {"100": O(10)}, (), NOW, "2026-12-06") == []          # без старта — по-старому, только 0
    assert supplier_sale.active_ids(conn) == {"100"}
    assert conn.execute("SELECT stock_seen, stock_sold FROM supplier_sale").fetchone() == (-1, 0)
    assert own_price_end.run(conn, {"100": O(0)}, (), NOW, "2026-12-07")


def test_a_supplier_not_read_changes_nothing(tmp_path):
    app, conn, _ = _app(tmp_path)
    _sale(conn, 4)
    assert own_price_end.run(conn, {}, (1,), NOW, "2026-12-05") == []
    assert conn.execute("SELECT stock_seen, stock_sold FROM supplier_sale").fetchone() == (-1, 0)
    assert supplier_sale.active_ids(conn) == {"100"}


def test_a_sale_whose_own_price_waits_in_the_draft_waits_too(tmp_path):
    from tires_sync import staging
    app, conn, (first, _) = _app(tmp_path)
    _sale(conn, 4, mode="markup")
    key = "%d:100" % first
    staging.set_own_price(conn, "100", [first], {"price": 4990}, NOW)
    own_price_end.set_end(conn, key, {"price": 4990}, "", True, NOW, "owner", own_price_end.SALE_SOURCE)
    conn.commit()
    assert own_price_end.run(conn, {"100": O(10)}, (), NOW, "2026-12-06") == []          # цена ждёт «Применить» — распродажа тоже
    assert supplier_sale.active_ids(conn) == {"100"} and own_price_end.open_ends(conn)
