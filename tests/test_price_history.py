"""«История цены» позиции, список «Своя цена ниже закупки», вопрос перед сохранением цены ниже закупки (владелец 2026-12-10).
Позиция 100 тестовой выгрузки: закупка 5 000 ₽, по бренду 4 850 ₽. Цены и настройки при просмотре не меняются."""
from __future__ import annotations

import json
import re

from panel_helpers import login, post
from test_own_price import NOW, _app
from tires_sync import own_price_log, staging, store
from tires_sync.settings_store import active_settings, confirm_draft, get_active, rollback


def _owner(app):
    client = app.test_client()
    return client, login(client)


def _confirm(conn, author="owner"):
    return confirm_draft(conn, staging.summary(conn)["draft_id"], NOW, author, strong=True)


def _rows(conn):
    return conn.execute("SELECT key, author, note, was, now FROM own_price_hist ORDER BY id").fetchall()


# --- история из версий настроек --------------------------------------------------------------------------------------------------

def test_the_history_is_read_from_every_settings_version_once(tmp_path):
    app, conn, (first, second) = _app(tmp_path)
    staging.set_own_price(conn, "100", [first], {"price": 6990}, NOW)
    v1 = _confirm(conn, "owner")
    staging.set_own_price(conn, "100", [first], {"price": 4000}, NOW)
    _confirm(conn, "partner")
    assert own_price_log.sync(conn) == 2
    key = "%d:100" % first
    assert _rows(conn) == [(key, "owner", "draft 1", None, '{"price": 6990}'), (key, "partner", "draft 2", '{"price": 6990}', '{"price": 4000}')]
    assert own_price_log.sync(conn) == 0                                                          # ничего не задваивается
    rollback(conn, v1, NOW, "owner")
    assert own_price_log.sync(conn) == 1
    assert _rows(conn)[-1] == (key, "owner", "rollback to %d" % v1, '{"price": 4000}', '{"price": 6990}')
    audit = [json.loads(d) for (d,) in conn.execute("SELECT detail FROM audit WHERE action = 'own_price_rollback'")]
    assert audit and audit[0]["changes"] == [{"key": key, "was": {"price": 4000}, "now": {"price": 6990}}]
    last = own_price_log.last_set(conn, [key])[key]
    assert last["author"] == "owner" and last["source"] == "Откат настроек к версии %d" % v1


def test_an_own_price_already_in_the_first_version_is_a_start_row(tmp_path):
    from helpers import settings_dict
    from tires_sync.settings_store import init_settings
    conn = store.connect(tmp_path / "x.db")
    init_settings(conn, settings_dict(price_overrides={"1:100": {"pct": 5}}), NOW)
    own_price_log.sync(conn)
    assert _rows(conn) == [("1:100", "system", "initial", None, '{"pct": 5}')]
    assert own_price_log.source_text("initial") == "Начальные настройки"


# --- вопрос перед сохранением -----------------------------------------------------------------------------------------------------

def test_the_card_asks_before_an_own_price_below_the_purchase(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    client, tok = _owner(app)
    page = client.get("/catalog/item/100").get_data(as_text=True)
    assert 'name="below_ok"' in page and "Да, ниже закупки" in page and "История цены" in page
    r = post(client, "/catalog/item/100/own-price", tok, kind="price", value="4000", a=[str(first)], action="save")
    assert staging.summary(conn)["draft_id"] is None                                              # без подтверждения — ничего
    assert "Цена ниже закупки на 1 000 ₽ — уверены?" in client.get(r.headers["Location"]).get_data(as_text=True)
    post(client, "/catalog/item/100/own-price", tok, kind="pct", value="-3", a=[str(first)], action="save")
    assert staging.summary(conn)["draft_id"] is None                                              # −3 % к закупке тоже ниже
    post(client, "/catalog/item/100/own-price", tok, kind="price", value="4000", a=[str(first)], action="save", below_ok="1")
    assert staging.summary(conn)["changes"]["price_overrides"] == {"%d:100" % first: {"price": 4000}}
    post(client, "/catalog/item/100/own-price", tok, kind="price", value="5200", a=[str(first)], action="save")
    assert staging.summary(conn)["changes"]["price_overrides"] == {"%d:100" % first: {"price": 5200}}    # выше закупки — без вопроса
    drafted = [json.loads(d) for (a, d) in conn.execute("SELECT author, detail FROM audit WHERE action = 'own_price_draft'")]
    assert [d["value"] for d in drafted] == [{"price": 4000}, {"price": 5200}] and drafted[0]["page"] == "карточка позиции"
    assert drafted[0]["goods"] == ["100"] and drafted[0]["draft"] == staging.summary(conn)["draft_id"]


def test_the_cell_asks_before_an_own_price_below_the_purchase(tmp_path):
    app, conn, _ = _app(tmp_path)
    client, tok = _owner(app)
    data = dict(csrf=tok, g="100", value="4500", do="save", next="/catalog")
    res = client.post("/catalog/own-price/inline", data=data, headers={"X-Requested-With": "fetch"}).get_json()
    assert not res["ok"] and "Цена ниже закупки на 500 ₽ — уверены?" in res["message"] and staging.summary(conn)["draft_id"] is None
    res = client.post("/catalog/own-price/inline", data=dict(data, below_ok="1"), headers={"X-Requested-With": "fetch"}).get_json()
    assert res["ok"] and staging.summary(conn)["draft_id"] is not None


def test_the_bulk_press_asks_before_prices_below_the_purchase(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    client, tok = _owner(app)
    data = dict(g=["100"], a=[str(first)], side="down", value="10")
    r = post(client, "/catalog/own-price/bulk", tok, **data)
    page = r.get_data(as_text=True)
    assert 'name="below_ok"' in page and "required" in page
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page).group(1)
    post(client, "/catalog/own-price/bulk", tok, step="draft", plan=plan, **data)
    assert staging.summary(conn)["draft_id"] is None
    post(client, "/catalog/own-price/bulk", tok, step="draft", plan=plan, below_ok="1", **data)
    assert staging.summary(conn)["changes"]["price_overrides"] == {"%d:100" % first: {"pct": -10.0}}


# --- страница «История цены» и список --------------------------------------------------------------------------------------------

def test_the_price_history_page_says_who_and_when_and_changes_nothing(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    client, tok = _owner(app)
    post(client, "/catalog/item/100/own-price", tok, kind="price", value="4000", a=[str(first)], action="save", below_ok="1")
    _confirm(conn, "owner")
    before = get_active(conn)
    page = client.get("/catalog/item/100/price-history").get_data(as_text=True).replace(" ", " ")
    assert get_active(conn) == before                                                             # просмотр ничего не меняет
    assert "Своя цена · Основной" in page and "цена 4 000 ₽" in page and "по настройкам фида" in page   # «ниже закупки» was found in the menu's «Цена ниже закупки» only (2026-12-23)
    assert "owner" in page and "«Применить» черновика №1" in page
    assert "Закупка у поставщика: история не ведётся — нет данных." in page                         # тестовая база без истории закупки
    assert "Наша цена: Основной" in page and "Наша цена: Сайт" in page


def test_the_price_history_counts_our_price_with_the_purchase_known_then(tmp_path):
    app, conn, (first, _) = _app(tmp_path)
    conn.execute("INSERT INTO supplier_price_last (goods_id, price, since) VALUES ('100', 5000, '2026-10-01T10:00:00')")
    conn.execute("INSERT INTO supplier_price_change (at, goods_id, was, price) VALUES ('2026-11-01T10:00:00', '100', 4000, 5000)")
    conn.commit()
    client, _ = _owner(app)
    page = client.get("/catalog/item/100/price-history").get_data(as_text=True).replace(" ", " ")
    row = page.split('data-ph-kind="supplier"', 1)[1].split("</tr>", 1)[0]
    assert "4 000 ₽" in row and "5 000 ₽" in row and "4 850 ₽" in row                              # по бренду от закупки 5 000
    assert "история с 01.10.2026" in page


def test_the_list_below_the_purchase_and_its_excel(tmp_path):
    app, conn, (first, second) = _app(tmp_path)
    client, tok = _owner(app)
    post(client, "/catalog/item/100/own-price", tok, kind="price", value="4000", a=[str(first)], action="save", below_ok="1")
    post(client, "/catalog/item/101/own-price", tok, kind="price", value="9990", a=[str(first)], action="save")
    _confirm(conn, "partner")
    page = client.get("/catalog/own-below").get_data(as_text=True).replace(" ", " ")
    assert 'data-own-below-row="%d:100"' % first in page and 'data-own-below-row="%d:101"' % first not in page
    assert "−1 000 ₽" in page and "partner" in page
    r = client.get("/catalog/own-below.xlsx")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    import io
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(r.data)).active
    assert [c.value for c in ws[2]][2:8] == ["Основной", "цена 4 000 ₽", 4000, 5000, 1000, ws[2][7].value] and ws[2][8].value == "partner"
    catalog = client.get("/catalog?own_below=1").get_data(as_text=True)
    assert 'name="g" value="100"' in catalog and 'name="g" value="101"' not in catalog
    assert active_settings(conn).price_overrides["%d:100" % first] == ("price", 4000)               # цена осталась как была


def test_a_point_or_viewer_without_money_does_not_see_the_history(tmp_path):
    app, conn, _ = _app(tmp_path)
    client = app.test_client()
    with client.session_transaction() as session:
        session.clear()
    assert client.get("/catalog/item/100/price-history").status_code in (302, 401, 403)
    assert client.get("/catalog/own-below.xlsx").status_code in (302, 401, 403)


def test_plain_words_of_the_sources_and_excel_cells_are_never_formulas():
    from tires_sync import price_history
    assert own_price_log.source_text("запланированные наценки брендов (2)") == "Наценки брендов по дате («Действует с»)"
    assert own_price_log.source_text("rollback to 7") == "Откат настроек к версии 7"
    assert price_history._cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and price_history._cell("Ikon") == "Ikon"
