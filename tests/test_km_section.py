"""«Заказы → Списание КМ» (the owner 2026-12-07, km_queue, routes_km): «К списанию» counts itself from the sold orders, «Не реализовано»
lists what MIM must not write off, «Бонус (условие бренда)» is the supplier's % of a bonus brand only; the owner, the partner and the
operator look, the owner and the partner mark and take out of the queue; a point and a viewer never."""
from __future__ import annotations

import datetime as dt
import io

import pytest

from panel_helpers import login, make_app, post
from test_order_reserve import card_at, db, stage
from test_oth_point_sale import BUYER, PHONE, item
from test_oth_storage import split
from test_roles import person
from tires_sync import calc_terms, km_mark, km_queue, order_sheet, orders, oth_point_sale, oth_storage, store

OTH_SPLIT = True
DONE_AT = "2026-11-05T12:00:00"
TODAY = dt.date(2026, 11, 21)
APP_NOW = lambda: dt.datetime(2026, 11, 26, 9, 0, 0)    # noqa: E731 — UTC


def done(conn, code="done"):
    if code == "done":
        return card_at(conn, code, DONE_AT)
    cid = card_at(conn, "at_point", DONE_AT)                                  # «Отправлен в ТК» asks the delivery to another city: put there
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage(conn, code), DONE_AT, cid))
    conn.commit()
    return cid


def sell(conn, x, qty):
    """«Продать» of the point on «На ОТХ», in the queue's period."""
    return oth_point_sale.sell(conn, x, {item(conn, x): qty}, BUYER, PHONE, None, None, False, DONE_AT, "менеджер Бета")


def ids(rows):
    return [r["id"] for r in rows]


def term(conn, supplier="3", our="2", radius=""):
    calc_terms.add_term(conn, {"brand_key": "nokian", "season": "", "radius": radius, "supplier_pct": supplier, "our_pct": our,
                               "valid_from": "2026-10-01"}, DONE_AT, "owner")


# ---- the queue -----------------------------------------------------------------------------------------------------------------------

def test_the_queue_is_the_sold_orders_without_the_mark_and_never_a_record_of_oth(tmp_path):
    conn = db(tmp_path)
    one, shipped = done(conn), done(conn, "shipped")
    marked = done(conn)
    conn.execute("UPDATE order_card SET codes_written_off_at = '2026-10-20' WHERE id = ?", (marked,))
    conn.commit()
    a, x = split(conn)                                                       # the client's order «N О» (Отмена) and the record on «На ОТХ»
    placed = card_at(conn, "placed", DONE_AT)
    queue = km_queue.queue(conn, TODAY)
    assert sorted(ids(queue)) == sorted([one, shipped])
    assert {r["code"] for r in queue} == {"done", "shipped"} and all(r["pieces"] == 4 and r["days"] == 16 for r in queue)
    assert a not in ids(queue) and x not in ids(queue) and placed not in ids(queue)
    assert queue[0]["number"] == orders.get_card(conn, queue[0]["id"])["webmim_number"] and queue[0]["point"] == "Бета"


def test_taken_out_with_a_reason_only_written_in_the_journal_and_back(tmp_path):
    conn = db(tmp_path)
    one, two = done(conn), done(conn)
    with pytest.raises(orders.OrderError, match="причину"):
        km_queue.skip(conn, [one], "  ", DONE_AT, "owner")
    assert km_queue.skip(conn, [one], "шины свои", DONE_AT, "owner") == 1
    assert ids(km_queue.queue(conn, TODAY)) == [two]
    assert km_queue.SKIP_EVENT % "шины свои" in [e["text"] for e in orders.list_events(conn, one)]
    assert km_queue.unskip(conn, one, DONE_AT, "owner") and sorted(ids(km_queue.queue(conn, TODAY))) == [one, two]
    assert km_queue.UNSKIP_EVENT in [e["text"] for e in orders.list_events(conn, one)]


def test_the_filters_by_point_stage_age_and_search(tmp_path):
    conn = db(tmp_path)
    one, shipped = done(conn), done(conn, "shipped")
    conn.execute("UPDATE order_card SET entered_at = '2026-11-19T10:00:00' WHERE id = ?", (shipped,))
    conn.commit()
    rows = km_queue.queue(conn, TODAY)
    assert ids(km_queue.filtered(rows, code="shipped")) == [shipped] and ids(km_queue.filtered(rows, code="done")) == [one]
    assert ids(km_queue.filtered(rows, old=True)) == [one]                    # 16 days > 14; the other 2
    number = orders.get_card(conn, shipped)["webmim_number"]
    assert ids(km_queue.filtered(rows, query=number)) == [shipped]
    assert len(km_queue.filtered(rows, query="205 55 R16")) == 2 and km_queue.filtered(rows, query="225/45") == []
    point_id = orders.get_card(conn, one)["point_id"]
    assert len(km_queue.filtered(rows, point_id=point_id)) == 2 and km_queue.filtered(rows, point_id=point_id + 99) == []


# ---- the bonus -----------------------------------------------------------------------------------------------------------------------

def test_the_bonus_is_the_condition_of_the_google_sheet_without_the_own_percent(tmp_path):
    conn = db(tmp_path)
    one = done(conn)
    term(conn, supplier="3", our="2")
    rows = order_sheet.rows_of(conn, one, DONE_AT)
    in_sheet = round(sum(r[order_sheet.TERMS_PART] for r in rows.values()), 2)
    got = km_queue.bonus(conn, orders.get_card(conn, one))
    assert got == {"sum": in_sheet, "without": 0, "why": {}} and in_sheet == 480.0          # 16 000 × 3 %, no ЁЖ
    lines = km_queue.queue(conn, TODAY, with_bonus=True)
    assert lines[0]["bonus"]["sum"] == 480.0 and km_queue.total_bonus(lines) == {"sum": 480.0, "without": 0}     # the light card: the same


def test_no_term_a_discount_brand_or_no_percent_is_no_bonus_never_0(tmp_path):
    conn = db(tmp_path)
    one = done(conn)
    card = orders.get_card(conn, one)
    assert km_queue.bonus(conn, card) == {"sum": None, "without": 1, "why": {"нет условия": 1}}
    assert km_queue.bonus_text(km_queue.bonus(conn, card)) == "нет бонуса (нет условия)"
    term(conn, supplier="3", radius="15")                                     # a row of R15 only: the R16 tyre has none
    assert km_queue.bonus(conn, card)["why"] == {"нет условия": 1}
    term(conn, supplier="3")
    discount = {"nokian|winter": {"pct_small": 5, "pct_large": 5}}           # a markup in «Бренды и наценки»: the discount is inside MIM's price
    assert km_queue.bonus(conn, card, pricing=discount) == {"sum": None, "without": 1, "why": {"скидка в цене MIM": 1}}
    assert km_queue.bonus(conn, card, pricing={"nokian|winter": {"pct_small": -5, "pct_large": -5}})["sum"] == 480.0
    term(conn, supplier="0", our="2")
    assert km_queue.bonus(conn, card)["why"] == {"«Поставщик %» пуст": 1}
    assert km_queue.total_bonus(km_queue.queue(conn, TODAY, with_bonus=True)) == {"sum": 0, "without": 1}


# ---- «Не реализовано» ------------------------------------------------------------------------------------------------------------------

def test_not_sold_by_stage_with_what_mim_is_told(tmp_path):
    conn = db(tmp_path)
    a, x = split(conn)
    agree = card_at(conn, "at_point", DONE_AT)
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, orders.RETURN_AGREE), agree))
    given = card_at(conn, "at_point", DONE_AT)
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, orders.RETURN_GIVEN), given))
    returned = card_at(conn, "at_point", DONE_AT)                             # «Вернули поставщику» 16 days ago: shown
    old = card_at(conn, "at_point", DONE_AT)                                  # … 61 days ago: no more
    for cid, entered in ((returned, DONE_AT), (old, "2026-09-21T10:00:00")):
        conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage(conn, km_queue.RETURNED), entered, cid))
    came = card_at(conn, "at_point", DONE_AT)                                 # «На точке»: the tyres came
    orders.move_card(conn, came, stage(conn, "cancel"), DONE_AT, "o", changes={"cancel_reason": "другое: передумал"})
    before = card_at(conn, "moving", DONE_AT)                                 # cancelled before the tyres came
    orders.move_card(conn, before, stage(conn, "cancel"), DONE_AT, "o", changes={"cancel_reason": "другое: передумал"})
    sold = done(conn)
    conn.commit()
    rows = {r["id"]: r for r in km_queue.unrealized(conn, TODAY)}
    assert set(rows) == {x, agree, given, returned, came} and old not in rows                               # not A «N О», not the cancel before the arrival, not the sale
    assert rows[x]["kind"] == "oth" and rows[x]["say"] == "не списывать 4 (Бета)" and rows[x]["next"] == km_queue.NEXT["oth"]
    assert rows[agree]["say"] == "не списывать 4 (Бета)" and rows[given]["say"] == "не списывать 4 (Бета)"     # «На возврат»: still at the point
    assert rows[given]["stage"] == "На возврат" and rows[returned]["stage"] == "Вернули поставщику"
    assert rows[returned]["say"] == "вернули поставщику 4" and "60 дней" in rows[returned]["next"]
    assert rows[came]["stage"] == "Отмена после приезда" and a not in rows and before not in rows and sold not in rows
    assert [(k, n) for k, _name, n in km_queue.unreal_counts(list(rows.values()))] == [
        ("oth", 1), (orders.RETURN_AGREE, 1), (orders.RETURN_GIVEN, 1), (km_queue.RETURNED, 1), ("cancel_came", 1)]


# ---- #202: only what is sold, the sale from «На ОТХ» on the right row ---------------------------------------------------------------

def test_the_numbers_mark_only_the_sold_order_never_the_record_or_the_clients_cancelled_order(tmp_path):
    conn = db(tmp_path)
    a, x = split(conn)
    number = orders.get_card(conn, x)["webmim_number"]
    plan = km_mark.preview(conn, number)
    assert plan["mark"] == [] and sorted(o["id"] for o in plan["skip"]) == sorted([a, x])
    assert km_mark.apply(conn, [a, x], "2026-11-01", DONE_AT, "owner") == {"marked": 0, "skipped": 2, "kept": 0, "unsold": 2}     # a form sent by hand
    assert orders.get_card(conn, a)["codes_written_off_at"] == orders.get_card(conn, x)["codes_written_off_at"] == ""


def test_a_sale_by_the_point_from_oth_marks_the_sale_and_the_clients_row_of_the_sheet(tmp_path):
    conn = db(tmp_path)
    a, x = split(conn)
    order_sheet.enroll(conn, a, DONE_AT)
    first = sell(conn, x, qty=1)
    plan = km_mark.preview(conn, orders.get_card(conn, x)["webmim_number"])
    assert [o["id"] for o in plan["mark"]] == [first]                         # 3 tyres still on OTH: A's row is not «Выполнено» yet
    second = sell(conn, x, qty=3)
    plan = km_mark.preview(conn, orders.get_card(conn, x)["webmim_number"])
    assert sorted(o["id"] for o in plan["mark"]) == sorted([a, first, second]) and x in [o["id"] for o in plan["skip"]]
    assert next(o for o in plan["mark"] if o["id"] == a)["row_of"] in (first, second)
    km_mark.apply(conn, [o["id"] for o in plan["mark"]], "2026-11-01", DONE_AT, "owner")
    rows = order_sheet.rows_of(conn, a, DONE_AT)
    assert rows and all(r["Списание"] is True and r["Этап"] == orders.stage_name(conn, "done") for r in rows.values())
    assert orders.get_card(conn, x)["codes_written_off_at"] == ""
    assert first not in ids(km_queue.queue(conn, TODAY)) and second not in ids(km_queue.queue(conn, TODAY))


def test_the_queue_shows_the_row_of_the_sheet_of_a_sale_by_the_point(tmp_path):
    conn = db(tmp_path)
    a, x = split(conn)
    b = sell(conn, x, qty=4)
    row = next(r for r in km_queue.queue(conn, TODAY) if r["id"] == b)
    assert row["row_of"] == a and oth_storage.is_record(conn, x) and x not in ids(km_queue.queue(conn, TODAY))
    plan = km_mark.preview_ids(conn, [b])
    assert sorted(o["id"] for o in plan["mark"]) == sorted([a, b])


# ---- the pages and the rights --------------------------------------------------------------------------------------------------------

def app_with_orders(tmp_path):
    app = make_app(tmp_path, NOW=APP_NOW)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, DONE_AT)
    return app, conn


def test_the_pages_the_excel_and_the_mark_of_the_ticked(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two = done(conn), done(conn, "shipped")
    a, x = split(conn)
    term(conn, supplier="3")
    client = app.test_client()
    tok = login(client)
    assert 'href="/supplier"' in client.get("/orders").get_data(as_text=True)          # «Работа с поставщиком» (2026-12-24) → «Списание КМ»
    page = client.get("/orders/km").get_data(as_text=True)
    assert "Ждут списания" in page and "2 зак." in page and "Ожидаемый бонус ₽" in page and "960.00" in page and "Без № MIM" not in page
    page = client.get("/orders/km?tab=queue").get_data(as_text=True)
    assert 'name="order" value="%d"' % one in page and 'name="order" value="%d"' % x not in page and "960.00" in page
    assert 'data-check-all="order"' in page and 'name="order" value="%d" aria-label' % one in page           # not ticked by default
    page = client.get("/orders/km?tab=queue&st=shipped").get_data(as_text=True)
    assert 'name="order" value="%d"' % two in page and 'name="order" value="%d"' % one not in page
    page = client.get("/orders/km?tab=unreal").get_data(as_text=True)
    assert "не списывать 4 (Бета)" in page and "На ОТХ 1" in page
    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(client.get("/orders/km/export.xlsx?st=done").data))
    values = list(book.active.values)
    assert values[0][8:] == ("Строка таблицы", "Ожидаемый бонус ₽", "Пометка") and [v[1] for v in values[1:-1]] == [one]
    assert values[1][9] == 480.0 and values[-1][0] == "Итого" and values[-1][5] == 4 and values[-1][9] == 480.0
    page = post(client, "/orders/km/mark", tok, order=[str(one), str(x)]).get_data(as_text=True)
    assert "Будет отмечено: 1" in page and 'name="order" value="%d"' % one in page and 'name="order" value="%d"' % x not in page
    response = post(client, "/orders/km-mark/confirm", tok, order=str(one), back="km")
    assert response.status_code == 302 and response.headers["Location"].endswith("/orders/km?tab=queue")
    assert orders.get_card(conn, one)["codes_written_off_at"] == "2026-11-26"
    page = post(client, "/orders/km/skip", tok, order=str(two), reason="шины свои").get_data(as_text=True)
    assert "Убрать 1 из очереди" in page and 'data-confirm-title="Убрать 1 заказ из очереди?"' in page and two in ids(km_queue.queue(conn, TODAY))
    assert post(client, "/orders/km/skip", tok, order=str(two), reason="шины свои", confirm="yes").status_code == 302
    assert two not in ids(km_queue.queue(conn, TODAY))


def test_the_operator_looks_but_does_not_mark_a_point_and_a_viewer_never(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    chats, _ = person(app, "chats")
    assert chats.get("/orders/km?tab=queue").status_code == 200 and chats.get("/orders/km/export.xlsx").status_code == 200
    assert 'href="/supplier"' in chats.get("/orders").get_data(as_text=True)
    assert chats.get("/supplier").headers["Location"].endswith("/orders/km")             # the operator: only «Списание КМ» of the group
    assert 'formaction="/orders/km/mark"' not in chats.get("/orders/km?tab=queue").get_data(as_text=True)
    for url in ("/orders/km/mark", "/orders/km/skip", "/orders/km/unskip/%d" % one):
        assert chats.post(url, data={"csrf": "tok", "order": str(one), "reason": "x"}).status_code == 403
    for role in ("viewer", "point"):
        other, _ = person(app, role, point_id=orders.get_card(conn, one)["point_id"] if role == "point" else None)
        assert other.get("/orders/km").status_code == 403 and other.get("/orders/km/export.xlsx").status_code == 403
        assert other.post("/orders/km/skip", data={"csrf": "tok", "order": str(one), "reason": "x"}).status_code == 403
    assert orders.get_card(conn, one)["codes_written_off_at"] == "" and ids(km_queue.queue(conn, TODAY)) == [one]


# ---- the review of 2026-12-07 -------------------------------------------------------------------------------------------------------

def test_the_queue_starts_on_the_1st_of_november_and_needs_a_number(tmp_path):
    conn = db(tmp_path)
    first, before, bare = done(conn), done(conn), done(conn)
    conn.execute("UPDATE order_card SET entered_at = ? WHERE id = ?", (km_queue.FROM_DAY + "T00:00:00", first))
    conn.execute("UPDATE order_card SET entered_at = '2026-10-31T23:59:00' WHERE id = ?", (before,))
    conn.execute("UPDATE order_card SET webmim_number = '' WHERE id = ?", (bare,))
    conn.commit()
    assert km_queue.FROM_DAY == "2026-11-01" and ids(km_queue.queue(conn, TODAY)) == [first]
    assert ids(km_queue.queue(conn, TODAY, no_number=True)) == [bare]


def test_the_lists_never_read_the_whole_card_of_each_order(tmp_path, monkeypatch):
    conn = db(tmp_path)
    one = done(conn)
    a, x = split(conn)
    monkeypatch.setattr(orders, "get_card", lambda *a, **k: (_ for _ in ()).throw(AssertionError("get_card in a list")))
    calls = []
    from tires_sync import order_oth
    real = order_oth.migrated_since
    monkeypatch.setattr(order_oth, "migrated_since", lambda conn: calls.append(1) or real(conn))
    assert ids(km_queue.queue(conn, TODAY, with_bonus=True)) == [one] and calls == [1]    # once for the whole list
    assert [r["id"] for r in km_queue.unrealized(conn, TODAY)] == [x]
    assert km_queue.queue(conn, TODAY)[0]["items"] == ["Nokian 205/55 R16 × 4"]


def test_the_skipped_list_hides_an_order_deleted_since(tmp_path):
    conn = db(tmp_path)
    one, two = done(conn), done(conn)
    km_queue.skip(conn, [one, two], "шины свои", DONE_AT, "owner")
    conn.execute("DELETE FROM order_card WHERE id = ?", (two,))
    conn.commit()
    assert [s["id"] for s in km_queue.skipped(conn)] == [one]


def test_the_excel_keeps_a_formula_as_text_and_names_the_row_of_the_sheet(tmp_path):
    import openpyxl
    conn = db(tmp_path)
    a, x = split(conn)
    b = sell(conn, x, 4)
    conn.execute("UPDATE order_item SET name = '=HYPERLINK(\"http://example.com\")' WHERE order_id = ?", (b,))
    conn.commit()
    sheet = openpyxl.load_workbook(io.BytesIO(km_queue.export(km_queue.queue(conn, TODAY, with_bonus=True)))).active
    row = [c for c in sheet[2]]
    assert row[1].value == b and row[4].data_type == "s" and row[4].value.startswith("=HYPERLINK")
    assert row[8].value == "заказ №%d" % a


def test_the_confirmation_names_the_marked_before_and_the_unsold_apart(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, marked = done(conn), done(conn)
    conn.execute("UPDATE order_card SET codes_written_off_at = '2026-11-10' WHERE id = ?", (marked,))
    conn.commit()
    a, x = split(conn)
    bare = done(conn)
    conn.execute("UPDATE order_card SET webmim_number = '' WHERE id = ?", (bare,))
    conn.commit()
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/km").get_data(as_text=True)
    assert "Без № MIM (не в очереди): 1" in page and 'href="/orders/km?tab=queue&amp;nonum=1"' in page
    page = client.get("/orders/km?tab=queue&nonum=1").get_data(as_text=True)
    assert 'data-km-nonum-row="%d"' % bare in page and 'data-km-row="%d"' % one not in page
    page = post(client, "/orders/km-mark/confirm", tok, order=[str(one), str(marked), str(x)], back="km").get_data(as_text=True)
    page = client.get("/orders/km?tab=queue").get_data(as_text=True)
    assert "заказов: 1; уже были отмечены (дата не менялась): 1; шины не проданы, не отмечены: 1" in page
