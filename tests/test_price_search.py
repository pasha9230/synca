"""«Изменения цен → Найти позицию» (the owner 2026-12-12): a code (RN of the unload, TS… of the supplier, «Код производителя» of MIM) or a
part of the name → the list of positions; a click opens «История цены» right there — the very list of the position's page. Owner only, as
the page. Made-up data only."""
from __future__ import annotations

from panel_helpers import login
from test_own_price import _app
from tires_sync import price_history


def _page(client, url):
    return client.get(url).get_data(as_text=True).replace(" ", " ")


def test_search_by_the_code_a_part_of_it_or_the_name(tmp_path):
    app, conn, _ids = _app(tmp_path)
    from panel_helpers import UNLOAD
    from tires_sync import webmim
    parsed = webmim.parse_unload(UNLOAD if isinstance(UNLOAD, bytes) else UNLOAD.encode(), "T1")
    by_id = price_history.search(conn, parsed, {}, "102")
    assert [(r["offer"].goods_id, r["how"]) for r in by_id][:1] == [("102", "код")]
    by_code = price_history.search(conn, parsed, {}, "и\\ts1")                             # «Код производителя» of a file of MIM
    assert {r["offer"].goods_id for r in by_code} == {"100", "101", "102", "103"} and {r["how"] for r in by_code} == {"код"}
    by_name = price_history.search(conn, parsed, {}, "laufenn")
    assert [r["offer"].goods_id for r in by_name] == ["102"] and by_name[0]["how"] == "название"
    assert price_history.search(conn, parsed, {}, "  ") == [] and price_history.search(conn, parsed, {}, "zzzqqq") == []
    assert all(r["how"] != "код" for r in price_history.search(conn, parsed, {}, "и\\"))   # «И\» alone: no code, not every position without one


def test_the_page_lists_the_found_and_opens_the_history_there(tmp_path):
    app, conn, _ids = _app(tmp_path)
    client = app.test_client()
    login(client)
    page = _page(client, "/prices/changes")
    assert "Найти позицию" in page and 'name="q"' in page and "data-find-list" not in page
    page = _page(client, "/prices/changes?q=laufenn")
    assert "data-find-list" in page and 'data-find-row="102"' in page and "item=102#price-history" in page and "data-find-history" not in page
    page = _page(client, "/prices/changes?q=laufenn&item=102")
    assert "data-find-history" in page and "История цены: " in page and "(TS1)" in page and "Наша цена: Основной" in page
    assert "Закупка у поставщика: история не ведётся — нет данных." in page                     # the list of the position's page
    assert "Резкое изменение" in page                                                            # the page itself stays
    page = _page(client, "/prices/changes?q=nothing-like-it")
    assert "data-find-none" in page and "позиций не нашли" in page


def test_the_position_page_shows_the_same_history(tmp_path):
    app, conn, _ids = _app(tmp_path)
    client = app.test_client()
    login(client)
    page = _page(client, "/catalog/item/102/price-history")
    assert "Закупка у поставщика: история не ведётся — нет данных." in page and "Наша цена: Основной" in page


def test_a_non_owner_does_not_get_the_page(tmp_path):
    from test_roles import person
    app, conn, _ids = _app(tmp_path)
    other, _ = person(app, "partner")
    assert other.get("/prices/changes?q=102&item=102").status_code == 403
