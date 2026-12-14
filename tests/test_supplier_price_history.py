"""История цены поставщика и своя цена позиции, которой нет у поставщика (слово владельца 2026-11-05): «Если ранее была у поставщика, мы цену свою
все равно можем выставить, когда она пропала из наличия, так же можно вести историю как менялась цена у поставщика. Если у поставщика в наличии
не было, то мы менять не можем цену». История: запись только при изменении закупки, первый цикл только запоминает, видит её тот, кому можно
видеть закупку (право «money»). Своя цена сама объявление не создаёт."""
from __future__ import annotations

import sqlite3

from helpers import make_offer
from panel_helpers import login, post
from test_manual_prices import BLIND, GONE, _flash, _gone_app, _owner
from test_oth_feed import ads_of, public, run
from test_panel_stale_ux import app_of, stale_setup
from test_roles import person
from test_stock_pass import AFTER, FIVE, prepared
from tires_sync import catalog_archive, store
from tires_sync.webmim import ParseResult


def _cycle(conn, at, **prices):
    catalog_archive.record(conn, ParseResult(offers={g: make_offer(goods_id=g, base_price=p) for g, p in prices.items()}), at)


def _history(conn, goods_id):
    return [(r["at"], r["was"], r["price"]) for r in catalog_archive.price_history(conn, goods_id)[0]]


# --- запись -------------------------------------------------------------------------------------------------------------------------

def test_the_first_cycle_only_remembers_and_a_row_is_written_only_when_the_purchase_changed(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    _cycle(conn, "2026-11-05T09:00:00")                                  # ни одной позиции (поставщики недоступны) — не начало истории
    assert catalog_archive.price_history(conn, "a")[1] == ""
    conn.execute("INSERT INTO catalog_item (goods_id, data, first_seen, last_seen, last_price) VALUES ('a', '{}', 'x', 'x', 4000)")
    conn.commit()                                       # архив был и до истории: его закупка — не «было» первого цикла
    _cycle(conn, "2026-11-05T10:00:00", a=5000.0, b=3000.0)
    assert _history(conn, "a") == [] and catalog_archive.price_history(conn, "a")[1] == "2026-11-05T10:00:00"
    _cycle(conn, "2026-11-05T11:00:00", a=5000.0, b=3000.0)                     # не изменилась — записи нет
    _cycle(conn, "2026-11-05T12:00:00", a=5200.0, b=3000.0, c=1000.0)           # новая позиция c — без «было»
    _cycle(conn, "2026-11-05T13:00:00", b=0.0, c=1000.0)                        # a пропала; у b закупка неизвестна — не запись
    _cycle(conn, "2026-11-05T14:00:00", a=4900.0, b=3100.0, c=1000.0)           # a вернулась с другой ценой; b: от последней известной 3 000
    assert _history(conn, "a") == [("2026-11-05T14:00:00", 5200.0, 4900.0), ("2026-11-05T12:00:00", 5000.0, 5200.0)]
    assert _history(conn, "b") == [("2026-11-05T14:00:00", 3000.0, 3100.0)] and _history(conn, "c") == []   # 0 не записывается (владелец 05.11)
    assert catalog_archive.price_history(conn, "a")[1] == "2026-11-05T10:00:00"   # с какого цикла ведётся — не меняется


def test_the_list_is_limited_newest_first(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    for n in range(catalog_archive.HISTORY_SHOWN + 5):
        _cycle(conn, "2026-11-05T%02d:00:00" % n, a=1000.0 + n)
    rows = _history(conn, "a")
    assert len(rows) == catalog_archive.HISTORY_SHOWN and rows[0][2] == 1000.0 + catalog_archive.HISTORY_SHOWN + 4


def test_the_table_is_made_on_a_database_that_did_not_have_it_and_nothing_else_is_touched(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    _cycle(conn, "2026-11-05T10:00:00", a=5000.0)
    conn.execute("DROP TABLE supplier_price_change")
    conn.execute("DROP TABLE supplier_price_last")
    conn.commit()
    conn.close()
    conn = store.connect(tmp_path / "t.db")
    assert conn.execute("SELECT goods_id, last_price FROM catalog_item").fetchall() == [("a", 5000.0)]
    assert conn.execute("SELECT COUNT(*) FROM supplier_price_change").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM supplier_price_last").fetchone()[0] == 0


def test_the_cycle_writes_the_history_and_an_own_price_alone_does_not_put_a_gone_position_on_avito(tmp_path):
    prepared(tmp_path, price_overrides={"1:102": {"price": 7000}, "2:102": {"pct": 10}})
    assert run(tmp_path, FIVE) == 0
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.row_factory = sqlite3.Row
    before = conn.execute("SELECT last_price FROM catalog_item WHERE goods_id = '103'").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM supplier_price_change").fetchone()[0] == 0       # первый цикл только запоминает
    conn.close()
    assert run(tmp_path, AFTER) == 0                                     # 102 ушла, своего остатка нет; у 103 другая закупка
    assert "102" not in ads_of(public(tmp_path, 1)) and "102_a2" not in ads_of(public(tmp_path, 2))
    conn = store.connect(tmp_path / "t.db")
    rows = conn.execute("SELECT goods_id, was, price FROM supplier_price_change").fetchall()
    assert rows == [("103", before, 6000.0)]


# --- карточка: показ и права ----------------------------------------------------------------------------------------------------------

def test_the_card_shows_the_history_to_who_may_see_the_purchase_only(tmp_path):
    app, conn, _ids = _gone_app(tmp_path)
    _cycle(conn, "2026-11-05T12:00:00", **{GONE: 4000.0})                     # пропавшая вернулась ненадолго…
    _cycle(conn, "2026-11-05T13:00:00", **{GONE: 4400.0})
    _cycle(conn, "2026-11-05T14:00:00", **{"100": 5000.0})                    # …и ушла снова
    for role in ("owner", "partner"):
        client = _owner(app)[0] if role == "owner" else person(app, role)[0]
        page = client.get("/catalog/item/%s" % GONE).get_data(as_text=True).replace("\xa0", " ")
        assert "data-price-history" in page and "4 000 ₽" in page and "4 400 ₽" in page, role
    for role in ("chats", "viewer"):                                         # каталог видят, закупку — нет
        client = person(app, role)[0]
        page = client.get("/catalog/item/%s" % GONE).get_data(as_text=True)
        assert client.get("/catalog/item/%s" % GONE).status_code == 200
        assert "data-price-history" not in page and "4 400" not in page, role


def test_a_card_without_changes_says_since_when_it_is_kept(tmp_path):
    app, conn, _ids = _gone_app(tmp_path)
    page = _owner(app)[0].get("/catalog/item/%s" % GONE).get_data(as_text=True)
    assert "data-price-history" in page and "Закупка не менялась" in page


# --- позиция, которой никогда не было у поставщика ------------------------------------------------------------------------------------

def test_a_position_never_in_the_unload_prices_are_counted_from_gets_an_own_price_too(tmp_path):
    """Владелец 09.11: «я хочу ставить свою цену даже если нет у поставщика», «пусть работает во всех» (было 05.11: нельзя)."""
    stale_setup(tmp_path)                                                    # s2-5: старый файл второго поставщика, только для просмотра
    conn = store.connect(tmp_path / "t.db")
    assert catalog_archive.item_info(conn, "s2-5") is None
    first = conn.execute("SELECT id FROM account ORDER BY id").fetchone()[0]
    conn.close()
    client = app_of(tmp_path).test_client()
    tok = login(client)
    page = client.get("/catalog/item/s2-5").get_data(as_text=True)
    assert "data-own-view" in page and 'action="/catalog/item/s2-5/own-price"' in page and "data-own-closed" not in page
    assert "data-price-history" not in page                               # её закупку цикл не пишет: истории нет
    r = post(client, "/catalog/item/s2-5/own-price", tok, kind="price", value="4500", a=[str(first)], action="save", below_ok="1")
    assert "цена начнёт действовать, когда позиция войдёт в фид" in _flash(client, r)
    r = post(client, "/catalog/item/s2-77/own-price", tok, kind="price", value="4500", a=[str(first)], action="save")
    assert "нет в выгрузке и не было в ней раньше" in _flash(client, r)       # Id, которого не было нигде: цену некуда применить
    conn = store.connect(tmp_path / "t.db")
    from tires_sync import staging
    assert staging.summary(conn)["changes"]["price_overrides"] == {"%d:s2-5" % first: {"price": 4500}}


def test_the_own_price_block_is_not_shown_to_a_role_without_the_purchase(tmp_path):
    stale_setup(tmp_path)
    client = person(app_of(tmp_path), "chats")[0]
    page = client.get("/catalog/item/s2-5").get_data(as_text=True)
    assert "data-own-view" not in page and "own-price" not in page and "data-price-history" not in page


def test_a_position_known_but_not_marked_gone_yet_gets_an_own_price_at_once(tmp_path):
    app, conn, (first, _) = _gone_app(tmp_path)
    conn.execute("UPDATE catalog_item SET gone_since = '' WHERE goods_id IN (?, ?)", (GONE, BLIND))   # пропажа ещё не принята (обвал, битый файл)
    conn.commit()
    client, tok = _owner(app)
    page = client.get("/catalog/item/%s" % GONE).get_data(as_text=True).replace("\xa0", " ")
    assert "data-own-gone" in page and "от последней известной закупки 4 000 ₽" in page
    r = post(client, "/catalog/item/%s/own-price" % GONE, tok, kind="price", value="4500", a=[str(first)], action="save")
    assert "Позиции нет у поставщика: на Авито она уйдёт" in _flash(client, r)
    post(client, "/catalog/item/%s/own-price" % GONE, tok, kind="pct", value="5", a=[str(first)], action="save")
    r = post(client, "/catalog/item/%s/own-price" % BLIND, tok, kind="pct", value="5", a=[str(first)], action="save")
    assert "Поставьте цену продажи в рублях" in _flash(client, r)
    from tires_sync import staging
    assert staging.summary(conn)["changes"]["price_overrides"] == {"%d:%s" % (first, GONE): {"pct": 5.0}}


# --- все поставщики: 4tochki до включения «в фид» (владелец 05.11: «Храни историю по всем поставщикам») -----------------------------------

def test_the_cycle_keeps_the_history_of_4tochki_shown_for_viewing_only_without_putting_it_into_the_archive(tmp_path, monkeypatch):
    from tires_sync import cli, tochki_feed
    conn = store.connect(tmp_path / "t.db")
    price = {"s3-1": 2000.0}

    def view(conn_, parsed, base):
        only = {g: make_offer(goods_id=g, base_price=p) for g, p in price.items()}
        return ParseResult(offers={**parsed.offers, **only}), frozenset(only)
    monkeypatch.setattr(tochki_feed, "catalog_view", view)
    parsed = ParseResult(offers={"100": make_offer()})
    cli._record_archive(conn, None, parsed, tmp_path / "unload.xml")
    price["s3-1"] = 2100.0
    cli._record_archive(conn, None, parsed, tmp_path / "unload.xml")
    assert [(r["was"], r["price"]) for r in catalog_archive.price_history(conn, "s3-1")[0]] == [(2000.0, 2100.0)]
    assert catalog_archive.price_history(conn, "s3-1")[1] >= catalog_archive.price_history(conn, "100")[1] != ""


def test_since_is_the_first_cycle_that_saw_the_position_not_the_first_cycle_at_all(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    _cycle(conn, "2026-11-05T10:00:00", a=5000.0)
    _cycle(conn, "2026-12-01T10:00:00", a=5100.0, b=3000.0)               # b появилась (или её поставщик подключён) через месяц
    assert catalog_archive.price_history(conn, "b")[1] == "2026-12-01T10:00:00"
    assert catalog_archive.price_history(conn, "a")[1] == "2026-11-05T10:00:00"
    assert catalog_archive.item_info(conn, "s3-1") is None                  # в архив каталога не попала: своей цены и «пропавшей» у неё нет


def test_the_card_of_a_position_shown_for_viewing_only_shows_its_history_to_who_may_see_the_purchase(tmp_path):
    stale_setup(tmp_path)
    conn = store.connect(tmp_path / "t.db")
    catalog_archive.record_prices(conn, {"s2-5": make_offer(goods_id="s2-5", base_price=3000.0)}, "2026-11-05T10:00:00")
    catalog_archive.record_prices(conn, {"s2-5": make_offer(goods_id="s2-5", base_price=3300.0)}, "2026-11-05T11:00:00")
    conn.commit()
    conn.close()
    client = app_of(tmp_path).test_client()
    login(client)
    page = client.get("/catalog/item/s2-5").get_data(as_text=True).replace("\xa0", " ")
    assert "data-price-history" in page and "3 300 ₽" in page and "data-own-view" in page
    page = person(app_of(tmp_path), "chats")[0].get("/catalog/item/s2-5").get_data(as_text=True)
    assert "data-price-history" not in page and "3 300" not in page
