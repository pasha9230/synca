"""«Списание КМ» по правкам владельца 2026-12-09 (km_files, km_auto, routes_km): the seen № of the files (№1, №2… in the order they were
made, a draft numbered when its answer is made, never given again after a delete), the columns of our file chosen with ticks and their
order (one setting for the button and the schedule), «Сформировать сейчас» by the period of the sale or its age with the preview first,
the preview of a file made (the first lines and «Итого»). All the names, numbers and positions here are made up."""
from __future__ import annotations

import io

import openpyxl
import pytest

from panel_helpers import login, post
from test_km_files import mim
from test_km_section import TODAY, app_with_orders, done
from test_order_reserve import db as db_of
from tires_sync import km_auto, km_done, km_files, store

NOW = "2026-11-21T12:00:00"
DAY = "2026-11-21"


@pytest.fixture(autouse=True)
def warehouses(monkeypatch):
    monkeypatch.setattr(km_files, "WAREHOUSES", {"Склад Бета": "Бета"})


def sold_on(conn, cid, day):
    conn.execute("UPDATE order_card SET entered_at = ? WHERE id = ?", (day + "T12:00:00", cid))
    conn.commit()


def sheet(conn, file_id):
    ws = openpyxl.load_workbook(io.BytesIO(km_files.file_data(conn, file_id)[1])).active
    return [list(r) for r in ws.iter_rows(values_only=True)]


# ---- the № of the files -----------------------------------------------------------------------------------------------------------------

def test_the_files_get_their_number_in_order_and_a_number_is_never_given_again(tmp_path):
    conn = db_of(tmp_path)
    one, two, three = done(conn), done(conn), done(conn)
    first = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    bare = mim([("Nokian 205/55/16", "Склад Бета", 4)], heads=("Товар", "Где", "Шт"))
    draft = km_files.upload(conn, bare, "file.xlsx", DAY, "", TODAY, NOW, "owner")          # a draft: no № until its answer is made
    second = km_files.make_ours(conn, [two], TODAY, NOW, "owner")
    assert [km_files.get_file(conn, i)["no"] for i in (first, draft, second)] == [1, None, 2]
    assert km_files.get_file(conn, first)["title"].startswith("№1 · На списание")
    km_files.delete(conn, second, NOW, "owner")                                                 # the highest deleted: its № stays taken
    km_files.answer(conn, draft, {"sheet": "Лист1", "head": 3, "name": 1, "stock": 2, "qty": 3}, TODAY, NOW, "owner")
    assert km_files.get_file(conn, draft)["no"] == 3
    km_files.answer(conn, draft, {"sheet": "Лист1", "head": 3, "name": 1, "stock": 2, "qty": 3}, TODAY, NOW, "owner")   # made again: same №
    assert km_files.get_file(conn, draft)["no"] == 3
    third = km_files.make_ours(conn, [three], TODAY, NOW, "owner")
    assert km_files.get_file(conn, third)["no"] == 4
    assert [f["no"] for f in km_files.by_number(km_files.list_files(conn))] == [1, 2, 3, 4]


def test_the_files_there_before_are_numbered_once_in_the_order_of_their_id(tmp_path):
    conn = db_of(tmp_path)
    one, two = done(conn), done(conn)
    a = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    bare = mim([("Nokian 205/55/16", "Склад Бета", 4)], heads=("Товар", "Где", "Шт"))
    draft = km_files.upload(conn, bare, "file.xlsx", DAY, "", TODAY, NOW, "owner")
    b = km_files.make_ours(conn, [two], TODAY, NOW, "owner")
    conn.execute("DROP INDEX km_file_no")                                       # as before this change: the column not there
    conn.execute("ALTER TABLE km_file DROP COLUMN no")
    conn.commit()
    store._migrate(conn)
    assert [km_files.get_file(conn, i)["no"] for i in (a, draft, b)] == [1, None, 2]
    store._migrate(conn)                                                        # every start: nothing renumbered
    assert km_files.get_file(conn, b)["no"] == 2
    conn.execute("UPDATE km_file SET no = NULL WHERE id = ?", (a,))             # a start killed half-way: one without its №
    conn.commit()
    store._migrate(conn)
    assert km_files.get_file(conn, a)["no"] == 3
    bare2 = km_files.upload(conn, bare, "file2.xlsx", DAY, "", TODAY, NOW, "owner")
    km_files.delete(conn, bare2, NOW, "owner")                                  # a draft deleted: never a №, not after a restart
    store._migrate(conn)
    assert km_files.get_file(conn, bare2)["no"] is None
    import json
    from tires_sync.panel import texts
    detail = json.loads(conn.execute("SELECT detail FROM audit WHERE action = 'orders_km_file_delete' ORDER BY id DESC").fetchone()[0])
    assert "черновик, без номера" in texts.audit_text({"action": "orders_km_file_delete", "detail": detail})


def test_written_off_and_its_filter_show_the_number_not_the_id(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two = done(conn), done(conn)
    bare = mim([("Nokian 205/55/16", "Склад Бета", 4)], heads=("Товар", "Где", "Шт"))
    km_files.upload(conn, bare, "file.xlsx", DAY, "", TODAY, NOW, "owner")       # a draft takes an id, never a №
    ours = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    assert ours == 2 and km_files.get_file(conn, ours)["no"] == 1
    km_files.send(conn, ours, DAY, NOW, "owner")
    import json
    from tires_sync.panel import texts
    for action in ("orders_km_file", "orders_km_sent"):                         # the journal names the №, not the id
        detail = json.loads(conn.execute("SELECT detail FROM audit WHERE action = ? ORDER BY id DESC", (action,)).fetchone()[0])
        assert "№1 " in texts.audit_text({"action": action, "detail": detail}) and "№2" not in texts.audit_text({"action": action, "detail": detail})
    rows = {r["id"]: r for r in km_done.written(conn, TODAY)}
    assert rows[one]["how"] == "Файл №1 «Отправил»" and rows[one]["file_no"] == 1
    assert [r["id"] for r in km_done.filtered(list(rows.values()), file_id=1)] == [one]
    client = app.test_client()
    login(client)
    page = client.get("/orders/km?tab=done&file=1").get_data(as_text=True)
    assert 'href="/orders/km/files/%d">Файл №1' % ours in page and ">Файл №1</option>" in page and 'data-km-done-row="%d"' % two not in page


# ---- the columns --------------------------------------------------------------------------------------------------------------------------

def test_the_default_file_is_as_before(tmp_path):
    conn = db_of(tmp_path)
    one = done(conn)
    rows = sheet(conn, km_files.make_ours(conn, [one], TODAY, NOW, "owner"))
    assert tuple(rows[0]) == km_files.HEADS == ("Позиция", "Точка", "Шт", "№ MIM", km_files.km_queue.BONUS_HEAD)
    assert rows[-1][0] == "Итого" and rows[-1][2] == sum(r[2] for r in rows[1:-1])


def test_the_columns_are_chosen_with_ticks_and_their_order_and_both_ways_use_them(tmp_path):
    conn = db_of(tmp_path)
    one = done(conn)
    with pytest.raises(km_auto.AutoError, match="хотя бы одну"):
        km_auto.save_columns(conn, {}, NOW, "owner")
    form = {"col_qty": "1", "ord_qty": "1", "col_number": "1", "ord_number": "2", "col_sold": "1", "ord_sold": "3", "col_order": "1",
            "ord_order": "", "ord_name": "1"}                          # «Наименование» has an order but no tick: not in the file
    assert km_auto.save_columns(conn, form, NOW, "owner") == ["qty", "number", "sold", "order"]
    assert km_auto.settings(conn)["columns"] == ["qty", "number", "sold", "order"]
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, supplier_price, sale_unit) SELECT order_id, goods_id, name || ' B',"
                 " 3, supplier_price, sale_unit FROM order_item WHERE order_id = ?", (one,))
    conn.commit()
    made = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    rows = sheet(conn, made)
    assert rows[0] == ["Шт", "№ MIM", "Дата реализации", "№ заказа панели"] and len(rows) == 4
    assert rows[1][2] == "05.11.2026" and rows[1][3] == one and rows[2][0] == 3
    assert rows[-1] == [rows[1][0] + 3, "Итого", None, None]            # the sum of «Шт»; «Итого» in the first column not summed
    got = km_files.peek(km_files.file_data(conn, made)[1])             # «Итого» not in the first column: still the totals, not a line
    assert len(got["rows"]) == 2 and got["totals"] == [[str(rows[1][0] + 3), "Итого", "", ""]]
    done(conn)                                                          # a new order: the first is in the file not sent
    km_auto.add_schedule(conn, str(TODAY.weekday()), "10:00", NOW, "owner")
    import datetime as dt
    made = km_auto.run_schedules(conn, dt.datetime(2026, 11, 21, 11, 7))
    assert sheet(conn, made[0])[0] == ["Шт", "№ MIM", "Дата реализации", "№ заказа панели"]
    audit = conn.execute("SELECT detail FROM audit WHERE action = ?", (km_auto.ACTION_COLUMNS,)).fetchall()
    assert len(audit) == 1 and "Позиция" in audit[0][0]


# ---- «Сформировать сейчас» ------------------------------------------------------------------------------------------------------------------

def test_pick_by_the_period_of_the_sale_or_its_age_and_never_an_order_of_a_file_not_sent(tmp_path):
    conn = db_of(tmp_path)
    early, mid, late = done(conn), done(conn), done(conn)
    sold_on(conn, early, "2026-11-02")
    sold_on(conn, mid, "2026-11-10")
    sold_on(conn, late, "2026-11-19")
    assert km_files.pick(conn, TODAY) == [early, mid, late]
    assert km_files.pick(conn, TODAY, since="2026-11-05", until="2026-11-15") == [mid]
    assert km_files.pick(conn, TODAY, older=7) == [early, mid]                    # sold more than 7 days ago
    km_files.make_ours(conn, [early], TODAY, NOW, "owner")
    assert km_files.pick(conn, TODAY, older=7) == [mid]


def test_generate_now_shows_the_preview_then_makes_the_file_only_for_the_same_orders(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two = done(conn), done(conn)
    client = app.test_client()
    tok = login(client)
    page = post(client, "/orders/km/file/now", tok, older="").get_data(as_text=True)
    assert "data-km-make-total" in page and page.count("data-km-peek-row") == 2 and "data-km-peek-total" in page
    assert conn.execute("SELECT COUNT(*) FROM km_file").fetchone()[0] == 0                       # nothing made by the preview
    three = done(conn)                                                                             # the queue changed meanwhile
    page = post(client, "/orders/km/file/now", tok, confirm="yes", order=[str(one), str(two)]).get_data(as_text=True)
    assert "изменились после предпросмотра" in page and conn.execute("SELECT COUNT(*) FROM km_file").fetchone()[0] == 0
    got = post(client, "/orders/km/file/now", tok, confirm="yes", order=[str(one), str(two), str(three)],
               cols=",".join(km_auto.settings(conn)["columns"]))
    assert got.status_code == 302
    f = km_files.list_files(conn)[0]
    assert sorted(o["id"] for o in f["orders"]) == [one, two, three] and f["no"] == 1
    assert "data-km-file-peek" in client.get("/orders/km/files/%d" % f["id"]).get_data(as_text=True)
    empty = post(client, "/orders/km/file/now", tok, older="")                                     # all of them in the file not sent
    assert empty.status_code == 302 and "не попал ни один" in client.get(empty.headers["Location"]).get_data(as_text=True)
    four = done(conn)
    page = post(client, "/orders/km/file/now", tok, older="").get_data(as_text=True)
    cols = ",".join(km_auto.settings(conn)["columns"])
    assert 'name="cols" value="%s"' % cols in page
    km_auto.save_columns(conn, {"col_number": "1"}, NOW, "owner")                                  # the columns changed after the preview
    page = post(client, "/orders/km/file/now", tok, confirm="yes", order=[str(four)], cols=cols).get_data(as_text=True)
    assert "колонки изменились" in page and len(km_files.list_files(conn)) == 1


def test_the_schedule_tab_shows_the_columns_and_the_preview_and_a_viewer_changes_nothing(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/km?tab=schedule").get_data(as_text=True)
    assert page.count("data-km-col=") == len(km_files.COLUMNS) and "data-km-next-ask" in page and "data-km-next-file" not in page
    assert "data-km-now" in page and "data-km-next-file" in client.get("/orders/km?tab=schedule&preview=1").get_data(as_text=True)
    assert post(client, "/orders/km/columns", tok, col_number="1", ord_number="1").status_code == 302
    assert km_auto.settings(conn)["columns"] == ["number"]
    from test_roles import person
    chats, _ = person(app, "chats")
    assert "data-km-now" not in chats.get("/orders/km?tab=schedule").get_data(as_text=True)
    assert chats.post("/orders/km/columns", data={"csrf": "tok", "col_qty": "1"}).status_code == 403
    assert chats.post("/orders/km/file/now", data={"csrf": "tok"}).status_code == 403
    assert km_auto.settings(conn)["columns"] == ["number"]


def test_the_file_page_previews_an_answer_with_its_totals(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    file_id = km_files.upload(conn, mim([("Nokian 205/55/16", "Склад Бета", 4)]), "m.xlsx", DAY, "", TODAY, NOW, "owner")
    got = km_files.peek(km_files.file_data(conn, file_id)[1], layout=km_files.get_file(conn, file_id)["summary"]["layout"])
    assert got["heads"][:3] == ["Наименование номенклатуры", "Склад", "Общий итог"] and got["rows"][0][:3] == ["Nokian 205/55/16", "Склад Бета", "4"]
    assert got["heads"] and got["rows"] and got["totals"] and any("итог" in v.lower() for v in got["totals"][0])
    assert not any(any("итог" in v.lower() for v in r) for r in got["rows"])
    client = app.test_client()
    login(client)
    assert "data-km-file-peek" in client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
