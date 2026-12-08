"""«Заказы → Списание КМ → Файлы / История» (the owner 2026-12-07, stage 2, km_files): our file «На списание» of the ticked orders, the
answer to a file of MIM by the approved rules (all sold — «Списать»; part — «Списать N, не списывать M (точка)», yellow; none — «Не заказ
интернет-магазина…», yellow; a position on several warehouses — one merged cell; «Итого» under the table), «Отправил» marks the orders
of «Списать», «Отменить отправку» takes off only the marks of that sending. Look: owner / partner / chats; do: owner / partner."""
from __future__ import annotations

import datetime as dt
import io

import openpyxl
import pytest
from cryptography.fernet import Fernet

from panel_helpers import login, make_app, post
from test_km_section import DONE_AT, TODAY, app_with_orders, done, term
from test_order_reserve import card_at, db
from test_oth_storage import split
from test_roles import person
from tires_sync import km_files, km_mark, km_queue, order_sheet as sheet, orders, store
from tires_sync.secretbox import SecretBox

OTH_SPLIT = True
NOW = "2026-11-21T12:00:00"
DAY = "2026-11-21"


@pytest.fixture(autouse=True)
def warehouses(monkeypatch):
    """The made-up warehouse «Склад Бета» is the point «Бета» (the real words of WAREHOUSES name real points)."""
    monkeypatch.setattr(km_files, "WAREHOUSES", {"Склад Бета": "Бета"})


def mim(rows, title=("Остатки на складах партнёров", None), heads=("Наименование номенклатуры", "Склад", "Общий итог"), sheet_name="Лист1"):
    """A file of MIM: a title, a blank row, the header, the rows (name, warehouse, qty), «Общий итог»."""
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = sheet_name
    ws.append(title)
    ws.append((None,))
    if heads:
        ws.append(heads)
    for r in rows:
        ws.append(r)
    ws.append(("Общий итог", None, sum(r[2] or 0 for r in rows)))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def answer_sheet(conn, file_id):
    return openpyxl.load_workbook(io.BytesIO(km_files.file_data(conn, file_id)[1])).active


def mark_of(conn, card_id):
    return orders.get_card(conn, card_id)["codes_written_off_at"]


# ---- the key and the warehouse ----------------------------------------------------------------------------------------------------------

def test_the_key_reads_one_tyre_written_apart():
    assert km_files.key("Nokian 205/55 R16") == km_files.key("Нокиан 205/55/16") == km_files.key("NOKIAN 205/55R16")
    assert km_files.key("Ikon Tyres 155/80/13 T 79 Ikon Nordman 7 Ш.") == km_files.key("Ikon 155/80/13 T 79 Nordman 7")
    assert km_files.key("Ikon 155/80/13 Nordman 7") != km_files.key("Ikon 155/80/13 Nordman 8")
    assert km_files.key("Ikon 155/80/13 Nordman 7") != km_files.key("Ikon 155/80/14 Nordman 7")


def test_the_key_is_the_scripts_key_a_dash_and_a_dot_are_dropped_not_spaces():
    """The review of 2026-12-07: «WI-31» and «WI-51» are two models (a space in place of «-» made «31» a load index); «RunFlat» is
    another tyre; the key of the script of the sverka (km_sverka.key) on its own examples."""
    assert km_files.key("Ikon Tyres 155/80/13 T 79 Ikon Nordman 7 Ш.") == "ikon 155/80/13 nordman 7"
    assert km_files.key("Кумхо 205/55/16 H 91 WI-31") == "kumho 205/55/16 wi31"
    assert km_files.key("Ikon 215/65/16 WI-31") != km_files.key("Ikon 215/65/16 WI-51")
    assert km_files.key("Ikon 215/65/16 WI-51") == km_files.key("Ikon 215/65/16 WI51")
    assert km_files.key("Nexen 225/45/17 T 94 WH-62") != km_files.key("Nexen 225/45/17 T 94 WH-12")
    assert km_files.key("Pirelli 225/45/17 W 91 Cinturato P7 RunFlat") != km_files.key("Pirelli 225/45/17 W 91 Cinturato P7")
    assert km_files.key("Nokian 205/55/16 T 94 Hakkapeliitta 10") == "nokian 205/55/16 hakkapeliitta 10"


def test_the_index_of_load_is_dropped_only_right_after_the_size_and_the_speed():
    """The second review of 2026-12-07: a number of the model stays (Nord*Frost 100 ≠ 200); the indexes after the size — «T 94», «94T»,
    «107/105», «94C» — are one tyre written apart."""
    k = km_files.key
    assert k("Gislaved 205/55/16 T 94 Nord*Frost 200") != k("Gislaved 205/55/16 T 94 Nord*Frost 100")
    assert k("Gislaved 205/55/16 T 94 Nord*Frost 200") == "gislaved 205/55/16 nord*frost 200"
    assert k("Nokian 205/55/16 T 94 Hakkapeliitta 9") == k("Nokian 205/55/16 94T Hakkapeliitta 9") == k("Nokian 205/55/16 94 T Hakkapeliitta 9")
    assert k("Nokian 205/55/16 T 94 Hakkapeliitta 9") != k("Nokian 205/55/16 T 94 Hakkapeliitta 10")
    assert k("Cordiant 205/65/16 R 107/105 Business CW-2") == k("Cordiant 205/65/16 107/105R Business CW-2") == "cordiant 205/65/16 business cw2"
    assert k("Kumho 215/65/16 T 94C Portran") == "kumho 215/65/16 portran"
    assert k("Ikon 215/65/16 T 98 WI-31") != k("Ikon 215/65/16 T 98 WI-51") and k("Ikon 215/65/16 WI-51") == k("Ikon 215/65/16 WI51")
    assert k("Pirelli 225/45/17 W 91 Cinturato P7 RunFlat") != k("Pirelli 225/45/17 W 91 Cinturato P7")


def test_a_c_stuck_to_the_size_is_no_index_of_speed():
    """The third review of 2026-12-07: «16C» (a light truck tyre) is the size, the «R» after it the index of speed."""
    k = km_files.key
    assert k("Kumho 195/75/16C R 107/105 Portran KC53") == k("Kumho 195/75 R16C 107/105R Portran KC53") == k("Kumho 195/75/16 R 107/105 Portran KC53")
    assert k("Kumho 195/75/16C R 107/105 Portran KC53") == "kumho 195/75/16 portran kc53"


def test_the_warehouse_is_the_point_by_its_name_or_by_the_words():
    """The review of 2026-12-07: the point's own name exactly or a word of WAREHOUSES — never a short name found inside another."""
    names = ["Бета", "Гамма"]
    assert km_files.point_of("  БЕТА ", names, {}) == "Бета"
    assert km_files.point_of("Склад партнёра Бета (ул. Примерная)", names, {}) == ""
    assert km_files.point_of("Склад Бетагамма", names, {}) == ""
    assert km_files.point_of("ИП Склад-Север", names, {"Север": "Гамма"}) == "Гамма"
    assert km_files.point_of("Чужой склад", names, {}) == "" and km_files.point_of("", names) == ""


def test_an_unknown_warehouse_is_said_in_the_preview_and_the_total_never_guessed(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    f = km_files.get_file(conn, km_files.upload(conn, mim([("Nokian 205/55/16", "Чужой склад", 4)]), "m.xlsx", DAY, "", TODAY, NOW, "owner"))
    assert f["summary"]["lines"][0]["by"] == [["Чужой склад", "", 4]] and f["summary"]["totals"]["unknown"] == ["Чужой склад"]
    values = [c.value for c in answer_sheet(conn, f["id"])["A"]]
    assert "Склад не распознан: Чужой склад" in values
    client = app.test_client()
    login(client)
    page = client.get("/orders/km/files/%d" % f["id"]).get_data(as_text=True)
    assert "склад не распознан" in page and "Склад не распознан: Чужой склад" in page


# ---- reading the file ------------------------------------------------------------------------------------------------------------------

def test_the_columns_are_found_by_the_headers_else_chosen_by_hand(tmp_path):
    data = mim([("Nokian 205/55/16", "Склад Бета", 4)])
    assert km_files.find_layout(data) == {"sheet": "Лист1", "head": 3, "name": 1, "stock": 2, "qty": 3}
    bare = mim([("Nokian 205/55/16", "Склад Бета", 4)], heads=("Товар", "Где", "Шт"))
    assert km_files.find_layout(bare) is None
    layout = km_files.layout_from({"sheet": "Лист1", "head": "3", "name": "A", "stock": "", "qty": "3"}, ["Лист1"])
    assert layout == {"sheet": "Лист1", "head": 3, "name": 1, "stock": 0, "qty": 3}
    groups, total = km_files.groups_of(bare, layout, ["Бета"])
    assert [(g["name"], g["n"], g["by"]) for g in groups] == [("Nokian 205/55/16", 4, [("", "", 4)])] and total == 5
    with pytest.raises(km_files.FileError):
        km_files.layout_from({"sheet": "Лист9", "head": "3", "name": "A", "qty": "C"}, ["Лист1"])
    with pytest.raises(km_files.FileError, match="xlsx"):
        km_files.find_layout(b"not a table")


def test_a_zip_bomb_or_a_giant_sheet_is_refused_before_it_is_read():
    """The review of 2026-12-07: a small .xlsx may unpack to gigabytes or declare a million rows — refused by the sizes inside the zip
    and the dimension of the sheet, before openpyxl reads the cells."""
    import zipfile
    plain = mim([("Nokian 205/55/16", "Склад Бета", 4)])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(plain)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info))
        dst.writestr("xl/media/big.bin", b"\0" * (km_files.UNZIP_MAX + 1))
    assert len(out.getvalue()) < km_files.FILE_MAX
    with pytest.raises(km_files.FileError, match="распак"):
        km_files.find_layout(out.getvalue())
    for cell in ("A%d" % (km_files.ROWS_MAX + 100), "%s1" % openpyxl.utils.get_column_letter(km_files.COLS_MAX + 1)):
        book = openpyxl.Workbook()
        book.active.append(("Наименование", "Склад", "Количество"))
        book.active[cell] = 1
        giant = io.BytesIO()
        book.save(giant)
        with pytest.raises(km_files.FileError, match="строк|колонок"):
            km_files.find_layout(giant.getvalue())
    assert km_files.find_layout(plain)


def test_the_upload_without_headers_waits_for_the_columns(tmp_path):
    conn = db(tmp_path)
    one = done(conn)
    bare = mim([("Nokian 205/55/16", "Склад Бета", 4)], heads=("Товар", "Где", "Шт"))
    file_id = km_files.upload(conn, bare, "file.xlsx", DAY, "", TODAY, NOW, "owner")
    assert km_files.get_file(conn, file_id)["status"] == km_files.DRAFT
    km_files.answer(conn, file_id, {"sheet": "Лист1", "head": 3, "name": 1, "stock": 2, "qty": 3}, TODAY, NOW, "owner")
    f = km_files.get_file(conn, file_id)
    assert f["status"] == km_files.NEW and f["write_off"] == 4 and [o["id"] for o in f["orders"]] == [one]


def test_the_day_of_the_file_is_given_or_written_in_the_file_else_no_answer(tmp_path):
    """The review of 2026-12-07: no day by default — the orders made after the file are not in it, a wrong day gives a wrong answer."""
    conn = db(tmp_path)
    done(conn)
    with pytest.raises(km_files.FileError, match="дату файла"):
        km_files.upload(conn, mim([("Nokian 205/55/16", "Склад Бета", 4)]), "m.xlsx", "", "", TODAY, NOW, "owner")
    assert km_files.list_files(conn) == []
    dated = mim([("Nokian 205/55/16", "Склад Бета", 4)], title=("Остатки на складах на 03.12.2026", None))
    assert km_files.get_file(conn, km_files.upload(conn, dated, "m.xlsx", "", "", TODAY, NOW, "owner"))["file_day"] == "2026-12-03"
    assert km_files.get_file(conn, km_files.upload(conn, dated, "m.xlsx", DAY, "", TODAY, NOW, "owner"))["file_day"] == DAY


# ---- the rules of the answer -------------------------------------------------------------------------------------------------------------

def test_all_sold_part_and_none_by_the_approved_rules(tmp_path):
    conn = db(tmp_path)
    one = done(conn)                                                      # 4 × Nokian 205/55 R16 sold at «Бета»
    a, x = split(conn)                                                    # 4 of the same on «На ОТХ» at «Бета»
    card_at(conn, "placed", DONE_AT)                                      # 4 more ordered, not at the point yet
    data = mim([("Nokian 205/55/16", "Склад Бета", 8),                    # sold 4 + OTH 4
                ("Nokian 205/55/16", "Склад Бета", 3),                    # the flat view: the same position below — one group
                ("Pirelli 225/45/17 Cinturato", "Склад Бета", 2)])        # no order of ours
    file_id = km_files.upload(conn, data, "m.xlsx", DAY, "Сотрудник", TODAY, NOW, "owner")
    f = km_files.get_file(conn, file_id)
    lines = f["summary"]["lines"]
    assert [l["name"] for l in lines] == ["Nokian 205/55/16", "Pirelli 225/45/17 Cinturato"]
    assert lines[0]["answer"] == "Списать 4, не списывать 7 (Бета)" and lines[0]["yellow"]           # the OTH 4 and the open order's 3
    assert lines[1]["answer"] == "Не заказ интернет-магазина. Разобраться с точками. Сотрудник" and lines[1]["yellow"]
    assert (f["pieces"], f["write_off"], f["keep"], f["foreign_pcs"]) == (13, 4, 7, 2)
    assert [o["id"] for o in f["orders"]] == [one] and a not in [o["id"] for o in f["orders"]]
    assert any("не закрыт" in n for n in f["summary"]["totals"]["notes"])
    ws = answer_sheet(conn, file_id)
    head = [c.value for c in ws[3]]
    col = head.index("Списание") + 1
    assert ws.cell(4, col).value == "Списать 4, не списывать 7 (Бета)" and ws.cell(4, col).fill.fgColor.rgb.endswith("FFFF00")
    assert "D4:D5" in [str(r) for r in ws.merged_cells.ranges] and ws.cell(6, col).value.startswith("Не заказ")
    values = [ws.cell(r, 1).value for r in range(1, ws.max_row + 1)]
    assert "Итого (всего в файле 13 шт):" in values and "Списать: 4 шт" in values
    assert "Не заказ интернет-магазина (разобраться с точками, Сотрудник): 2 шт" in values
    assert values.index("Итого (всего в файле 13 шт):") == values.index("Общий итог") + 2


def test_everything_sold_is_write_off_and_several_warehouses_share_one_merged_cell(tmp_path):
    conn = db(tmp_path)
    one, two = done(conn), done(conn)
    data = mim([("Nokian 205/55/16", "Склад Бета", 6), (None, "Склад Гамма", 2), ("Pirelli 225/45/17", "Склад Бета", 1)])
    file_id = km_files.upload(conn, data, "m.xlsx", DAY, "", TODAY, NOW, "owner")
    f = km_files.get_file(conn, file_id)
    lines = f["summary"]["lines"]
    assert lines[0]["answer"] == "Списать" and not lines[0]["yellow"] and lines[0]["by"] == [["Склад Бета", "Бета", 6], ["Склад Гамма", "", 2]]
    assert lines[1]["answer"] == "Не заказ интернет-магазина. Разобраться с точками."
    assert sorted(o["id"] for o in f["orders"]) == [one, two]
    ws = answer_sheet(conn, file_id)
    assert "D4:D5" in [str(r) for r in ws.merged_cells.ranges] and ws["D4"].value == "Списать" and ws["D6"].value.startswith("Не заказ")


def test_more_in_the_file_than_sold_and_the_returned(tmp_path):
    conn = db(tmp_path)
    one = done(conn)
    back = card_at(conn, "at_point", DONE_AT)
    from test_order_reserve import stage
    conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ? WHERE id = ?", (stage(conn, km_queue.RETURNED), DONE_AT, back))
    conn.commit()
    data = mim([("Nokian 205/55/16", "Склад Бета", 10)])
    f = km_files.get_file(conn, km_files.upload(conn, data, "m.xlsx", DAY, "", TODAY, NOW, "owner"))
    assert f["summary"]["lines"][0]["answer"] == ("Списать 4, вернули поставщику 4, Не заказ интернет-магазина 2 шт. Разобраться с точками.")
    assert (f["write_off"], f["returned"], f["foreign_pcs"]) == (4, 4, 2) and [o["id"] for o in f["orders"]] == [one]


def test_an_order_made_after_the_day_of_the_file_is_not_counted_and_a_formula_stays_text(tmp_path):
    conn = db(tmp_path)
    done(conn)
    book = openpyxl.Workbook()
    ws = book.active
    ws.append(("Наименование", "Склад", "Количество"))
    ws.append(("Nokian 205/55/16", "Склад Бета", 4))
    ws.append(("=1+1", "Склад Бета", 1))
    ws["A3"].data_type = "s"
    out = io.BytesIO()
    book.save(out)
    f = km_files.get_file(conn, km_files.upload(conn, out.getvalue(), "m.xlsx", "2026-10-01", "", TODAY, NOW, "owner"))
    assert f["summary"]["lines"][0]["answer"].startswith("Не заказ") and f["orders"] == []
    ws = answer_sheet(conn, f["id"])
    assert ws["A3"].value == "=1+1" and ws["A3"].data_type == "s"


def test_an_order_marked_before_is_no_sale_of_this_answer_and_every_unmarked_sale_goes_as_write_off(tmp_path):
    """The review of 2026-12-07 (the script v5, km_sverka: «уже списано» is no sale): a position whose only sale is marked already gets
    «Не заказ ИМ». The owner 2026-12-08 changed «Отправил»: only the orders found for the line «Списать» are marked, no more every
    unmarked sale of the position beyond the file."""
    app, conn = app_with_orders(tmp_path)
    old = done(conn)
    conn.execute("UPDATE order_card SET codes_written_off_at = '2026-11-10' WHERE id = ?", (old,))
    conn.commit()
    f = km_files.get_file(conn, km_files.upload(conn, mim([("Nokian 205/55/16", "Склад Бета", 4)]), "m.xlsx", DAY, "", TODAY, NOW, "owner"))
    assert f["summary"]["lines"][0]["answer"].startswith("Не заказ интернет-магазина") and f["orders"] == []
    one, two = done(conn), done(conn)
    f = km_files.get_file(conn, km_files.upload(conn, mim([("Nokian 205/55/16", "Склад Бета", 4)]), "m.xlsx", DAY, "", TODAY, NOW, "owner"))
    assert f["summary"]["lines"][0]["answer"] == "Списать" and [o["id"] for o in f["orders"]] == [one] and two
    client = app.test_client()
    login(client)
    page = client.get("/orders/km/files/%d" % f["id"]).get_data(as_text=True)
    assert "data-km-hint" in page and "ровно заказы, найденные" in page and "уже отмеченные" in page


def test_the_day_of_an_order_is_the_day_of_its_invoice_in_webmim(tmp_path):
    """The review of 2026-12-07: the day of the order is the one the Google sheet takes (calc_terms.order_day: the WebMIM invoice, else
    the day it was made), not the day the card was made."""
    from tires_sync import order_report
    conn = db(tmp_path)
    one = done(conn)                                                      # made 12.10, invoiced in WebMIM 25.11
    conn.execute("INSERT INTO webmim_order (server, id, number, create_date, seen_at) VALUES (?, 'w1', ?, '2026-11-25T10:00:00', ?)",
                 (order_report.WEBMIM_SERVER, orders.get_card(conn, one)["webmim_number"], NOW))
    conn.commit()
    data = mim([("Nokian 205/55/16", "Склад Бета", 4)])
    assert km_files.get_file(conn, km_files.upload(conn, data, "m.xlsx", DAY, "", TODAY, NOW, "owner"))["orders"] == []
    assert [o["id"] for o in km_files.get_file(conn, km_files.upload(conn, data, "m.xlsx", "2026-11-25", "", TODAY, NOW, "owner"))["orders"]] == [one]


# ---- our file -----------------------------------------------------------------------------------------------------------------------

def test_our_file_of_the_ticked_orders_with_the_bonus_and_the_total(tmp_path):
    conn = db(tmp_path)
    one, two = done(conn), done(conn, "shipped")
    a, x = split(conn)
    term(conn, supplier="3")
    with pytest.raises(km_files.FileError):
        km_files.make_ours(conn, [x], TODAY, NOW, "owner")                      # a record of OTH is no line of the queue
    file_id = km_files.make_ours(conn, [one, two, x], TODAY, NOW, "owner")
    f = km_files.get_file(conn, file_id)
    assert f["status"] == km_files.NEW and f["kind"] == km_files.OURS and f["pieces"] == 8 and sorted(o["id"] for o in f["orders"]) == [one, two]
    rows = list(answer_sheet(conn, file_id).values)
    assert rows[0] == km_files.HEADS and len(rows) == 4
    assert rows[1] == ("Nokian 205/55 R16", "Бета", 4, orders.get_card(conn, one)["webmim_number"], 480.0)
    assert rows[2] == ("Nokian 205/55 R16", "Бета", 4, orders.get_card(conn, two)["webmim_number"], 480.0)
    assert rows[-1] == ("Итого", None, 8, None, 960.0)


# ---- «Отправил» and «Отменить отправку» -------------------------------------------------------------------------------------------------

def test_sent_marks_the_orders_and_the_sheet_and_the_undo_takes_it_off(tmp_path):
    from test_order_sheet import FakeScript, placed, stage as sheet_stage, turn_on
    from test_webmim_create import db as sheet_db
    conn = sheet_db(tmp_path)
    box = SecretBox(Fernet.generate_key())
    turn_on(conn, box)
    fake = FakeScript()
    mine = placed(conn, webmim_number="7001")
    orders.move_card(conn, mine, sheet_stage(conn, "done")["id"], NOW, "owner")
    sheet.flush(conn, box, fake, NOW)
    assert fake.rows and all(r["Списание"] is False for r in fake.rows.values())
    file_id = km_files.make_ours(conn, [mine], TODAY, NOW, "owner")
    assert km_files.send(conn, file_id, DAY, NOW, "owner") == {"marked": 1, "orders": 1, "kept": 0, "unsold": 0}
    assert mark_of(conn, mine) == DAY and km_files.SENT_EVENT % km_files.get_file(conn, file_id)["title"] in [
        e["text"] for e in orders.list_events(conn, mine)]
    sheet.flush(conn, box, fake, "2026-11-21T13:00:00")
    assert all(r["Списание"] is True for r in fake.rows.values())
    with pytest.raises(km_files.FileError, match="уже"):                       # the second press
        km_files.send(conn, file_id, "2026-11-22", NOW, "owner")
    assert mark_of(conn, mine) == DAY and km_files.get_file(conn, file_id)["marked"] == [[mine, DAY, km_files._last_mark_event(conn, mine)]]
    assert km_files.unsend(conn, file_id, "2026-11-21T14:00:00", "owner") == {"removed": 1, "kept": 0, "passed": 0}
    assert mark_of(conn, mine) == "" and km_files.get_file(conn, file_id)["status"] == km_files.NEW
    sheet.flush(conn, box, fake, "2026-11-21T15:00:00")
    assert all(r["Списание"] is False for r in fake.rows.values())
    with pytest.raises(km_files.FileError):
        km_files.unsend(conn, file_id, NOW, "owner")


def test_the_undo_takes_off_only_its_own_marks(tmp_path):
    conn = db(tmp_path)
    one, two = done(conn), done(conn)
    file_id = km_files.make_ours(conn, [one, two], TODAY, NOW, "owner")
    km_mark.apply(conn, [two], "2026-11-20", NOW, "partner1")                  # marked by hand before «Отправил»
    assert km_files.send(conn, file_id, DAY, NOW, "owner") == {"marked": 1, "orders": 2, "kept": 1, "unsold": 0}
    conn.execute("UPDATE order_card SET codes_written_off_at = '2026-11-25' WHERE id = ?", (one,))   # the date changed by hand since
    conn.commit()
    assert km_files.unsend(conn, file_id, NOW, "owner") == {"removed": 0, "kept": 1, "passed": 0}
    assert mark_of(conn, one) == "2026-11-25" and mark_of(conn, two) == "2026-11-20"


def test_the_undo_leaves_a_mark_set_again_by_hand_the_same_day(tmp_path):
    """The review of 2026-12-07: the same date is not enough — the last record of the mark in the order's journal must be this sending's.
    Taken off and set again by hand in the card the same day: that mark is the person's, «Отменить отправку» keeps it."""
    conn = db(tmp_path)
    one = done(conn)
    file_id = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    km_files.send(conn, file_id, DAY, NOW, "owner")
    orders.add_event(conn, one, NOW, "partner1", "field", "Списание кодов маркировки: снято")
    orders.add_event(conn, one, NOW, "partner1", "field", "Списание кодов маркировки: отмечено")
    conn.commit()
    assert km_files.unsend(conn, file_id, NOW, "owner") == {"removed": 0, "kept": 1, "passed": 0}
    assert mark_of(conn, one) == DAY


def test_an_order_in_two_files_keeps_the_mark_while_one_of_them_is_sent(tmp_path):
    conn = db(tmp_path)
    one = done(conn)
    first = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    with pytest.raises(km_files.FileError):                     # stage 3: an order of a file not sent goes into no other file
        km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    conn.execute("INSERT INTO km_file (kind, name, created_at, created_by, status, data, pieces, write_off, orders) SELECT kind, name,"
                 " created_at, created_by, status, data, pieces, write_off, orders FROM km_file WHERE id = ?", (first,))     # a file of before
    second = conn.execute("SELECT MAX(id) FROM km_file").fetchone()[0]
    conn.commit()
    assert km_files.send(conn, first, DAY, NOW, "owner")["marked"] == 1
    assert km_files.send(conn, second, "2026-11-22", NOW, "owner")["marked"] == 0          # marked before: not its mark
    assert km_files.unsend(conn, first, NOW, "owner") == {"removed": 0, "kept": 0, "passed": 1}
    assert mark_of(conn, one) == DAY                                                          # the second file still says «Списать»
    assert km_files.unsend(conn, second, NOW, "owner") == {"removed": 1, "kept": 0, "passed": 0} and mark_of(conn, one) == ""
    rounds = km_files.history(conn)
    assert [r["id"] for r in rounds] == [second, first] and all(r["marks"].startswith("отправка отменена") for r in rounds)


def test_old_files_of_mim_are_not_kept_the_records_are(tmp_path):
    """The review of 2026-12-07: a draft older than 7 days and the file of MIM of an answer sent or undone older than 90 days lose the
    file itself (opening the section clears them); the record of the history and our answer stay."""
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    bare = mim([("Nokian 205/55/16", "Склад Бета", 4)], heads=("Товар", "Где", "Шт"))
    data = mim([("Nokian 205/55/16", "Склад Бета", 4)])
    old_draft, new_draft = (km_files.upload(conn, bare, "b.xlsx", DAY, "", TODAY, NOW, "owner") for _ in range(2))
    sent, undone, waiting = (km_files.upload(conn, data, "m.xlsx", DAY, "", TODAY, NOW, "owner") for _ in range(3))
    km_files.send(conn, sent, DAY, NOW, "owner")
    km_files.send(conn, undone, DAY, NOW, "owner")
    km_files.unsend(conn, undone, NOW, "owner")
    for file_id, at in ((old_draft, "2026-11-18T10:00:00"), (new_draft, "2026-11-20T10:00:00"), (sent, "2026-08-27T10:00:00"),
                        (undone, "2026-08-27T10:00:00"), (waiting, "2026-08-27T10:00:00")):
        conn.execute("UPDATE km_file SET created_at = ? WHERE id = ?", (at, file_id))
    conn.commit()
    client = app.test_client()
    login(client)
    assert client.get("/orders/km?tab=files").status_code == 200                       # today 26.11: 7 days back is 19.11, 90 — 28.08
    kept = {i: km_files.file_data(conn, i, source=True) is not None for i in (old_draft, new_draft, sent, undone, waiting)}
    assert kept == {old_draft: False, new_draft: True, sent: False, undone: False, waiting: True}
    assert km_files.get_file(conn, sent)["status"] == km_files.SENT and km_files.file_data(conn, sent) is not None
    assert [r["id"] for r in km_files.history(conn)].count(sent) == 1 and one
    page = client.get("/orders/km/files/%d" % old_draft).get_data(as_text=True)
    assert "Файл MIM уже удалён" in page


# ---- the pages and the rights -----------------------------------------------------------------------------------------------------------

def test_the_pages_upload_make_sent_and_undo(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/km?tab=queue").get_data(as_text=True)
    assert 'formaction="/orders/km/file"' in page
    response = post(client, "/orders/km/file", tok, order=str(one))
    assert response.status_code == 302
    ours = km_files.list_files(conn)[0]
    page = client.get("/orders/km?tab=files").get_data(as_text=True)
    assert 'data-km-file="%d"' % ours["id"] in page and "не отправлен" in page and 'action="/orders/km/answer"' in page
    response = client.post("/orders/km/answer", data={"csrf": tok, "day": "2026-11-26", "who": "",
                                                      "file": (io.BytesIO(mim([("Nokian 205/55/16", "Склад Бета", 4)])), "m.xlsx")},
                           content_type="multipart/form-data")
    assert response.status_code == 302
    answer_id = int(response.headers["Location"].rsplit("/", 1)[1])
    page = client.get("/orders/km/files/%d" % answer_id).get_data(as_text=True)
    assert "Итого: Списать 4" in page and "data-km-line" in page and 'action="/orders/km/files/%d/sent"' % answer_id in page
    assert client.get("/orders/km/files/%d/download.xlsx" % answer_id).data[:2] == b"PK"
    page = post(client, "/orders/km/files/%d/sent" % answer_id, tok).get_data(as_text=True)             # the preview first: no mark
    assert 'data-km-send-row="%d"' % one in page and mark_of(conn, one) == ""
    assert post(client, "/orders/km/files/%d/sent" % answer_id, tok, confirm="yes", v=km_files.version(km_files.get_file(conn, answer_id))).status_code == 302 and mark_of(conn, one) == "2026-11-26"
    assert post(client, "/orders/km/files/%d/sent" % answer_id, tok, confirm="yes", v=km_files.version(km_files.get_file(conn, answer_id))).status_code == 302    # the double press: nothing
    assert km_files.get_file(conn, answer_id)["marked"] == [[one, "2026-11-26", km_files._last_mark_event(conn, one)]]
    page = client.get("/orders/km?tab=history").get_data(as_text=True)
    assert 'data-km-round="%d"' % answer_id in page and "отмечено 1" in page
    assert post(client, "/orders/km/files/%d/unsend" % answer_id, tok).status_code == 302 and mark_of(conn, one) == ""
    bare = mim([("Nokian 205/55/16", "Склад Бета", 4)], heads=("Товар", "Где", "Шт"))
    assert 'name="day" value=""' in client.get("/orders/km?tab=files").get_data(as_text=True)          # no day by default
    response = client.post("/orders/km/answer", data={"csrf": tok, "day": "2026-11-26", "file": (io.BytesIO(bare), "b.xlsx")},
                           content_type="multipart/form-data")
    draft = int(response.headers["Location"].rsplit("/", 1)[1])
    assert "data-km-layout" in client.get("/orders/km/files/%d" % draft).get_data(as_text=True)
    post(client, "/orders/km/files/%d/layout" % draft, tok, sheet="Лист1", head="3", name="A", stock="B", qty="C")
    assert km_files.get_file(conn, draft)["status"] == km_files.NEW
    response = client.post("/orders/km/answer", data={"csrf": tok, "file": (io.BytesIO(b"x"), "a.xls")}, content_type="multipart/form-data")
    assert response.status_code == 302 and len(km_files.list_files(conn)) == 3


def test_the_operator_looks_the_point_and_the_viewer_never(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    file_id = km_files.make_ours(conn, [one], dt.date(2026, 11, 26), NOW, "owner")
    chats, _ = person(app, "chats")
    assert chats.get("/orders/km?tab=files").status_code == 200 and chats.get("/orders/km/files/%d" % file_id).status_code == 200
    assert chats.get("/orders/km/files/%d/download.xlsx" % file_id).status_code == 200
    assert "data-km-sent" not in chats.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    for url in ("/orders/km/file", "/orders/km/answer", "/orders/km/files/%d/sent" % file_id, "/orders/km/files/%d/unsend" % file_id,
                "/orders/km/files/%d/layout" % file_id):
        assert chats.post(url, data={"csrf": "tok", "order": str(one)}).status_code == 403
    for role in ("viewer", "point"):
        other, _ = person(app, role, point_id=orders.get_card(conn, one)["point_id"] if role == "point" else None)
        for url in ("/orders/km?tab=files", "/orders/km?tab=history", "/orders/km/files/%d" % file_id, "/orders/km/files/%d/download.xlsx" % file_id):
            assert other.get(url).status_code == 403
        assert other.post("/orders/km/files/%d/sent" % file_id, data={"csrf": "tok"}).status_code == 403
    assert mark_of(conn, one) == "" and km_files.get_file(conn, file_id)["status"] == km_files.NEW
    partner, _ = person(app, "partner")
    assert partner.post("/orders/km/files/%d/sent" % file_id, data={"csrf": "tok", "confirm": "yes", "v": km_files.version(km_files.get_file(conn, file_id))}).status_code == 302 and mark_of(conn, one) == "2026-11-26"
