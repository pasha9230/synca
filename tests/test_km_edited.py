"""«Списание КМ → Загрузить исправленный ответ» (km_edited, the owner 2026-12-09): the panel's answer corrected by hand in Excel marks the
orders by that file — the decision column found, the text of each cell read, the orders ticked only when found exactly or named by
№ MIM / № of the invoice, never guessed; «Подтвердить и отметить» marks as «Отправил» and «Отменить отправку» undoes it. All the names,
numbers and positions here are made up."""
from __future__ import annotations

import io

import openpyxl
import pytest

from panel_helpers import login, post
from test_km_files import mim
from test_km_section import TODAY, app_with_orders, done
from test_order_reserve import db as db_of
from test_roles import person
from tires_sync import km_done, km_edited, km_files, orders

NOW = "2026-11-21T12:00:00"
DAY = "2026-11-21"
TYRE = "Nokian 205/55/16"


@pytest.fixture(autouse=True)
def warehouses(monkeypatch):
    monkeypatch.setattr(km_files, "WAREHOUSES", {"Склад Бета": "Бета"})


def edited(rows, heads=("Наименование номенклатуры", "Склад", "Кол-во", "Списание", "Списание")):
    """The answer corrected by hand: (name, warehouse, qty, mine, the panel's); under it the sum alone (no word «Общий итог»)."""
    book = openpyxl.Workbook()
    ws = book.active
    ws.append(heads)
    for r in rows:
        ws.append(r)
    ws.append((None, None, sum(r[2] for r in rows), "Списать", None))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def number_of(conn, cid):
    return orders.get_card(conn, cid)["webmim_number"]


def mark_of(conn, cid):
    return orders.get_card(conn, cid)["codes_written_off_at"]


def test_the_text_of_a_cell_is_read_without_guessing():
    p = km_edited.parse
    assert p("Списать", 4)["kind"] == "write" and p("Списать", 4)["need"] == 4
    assert p("Списать 1, Не заказ интернет-магазина 3 шт.", 4)["need"] == 1
    got = p("Списать если речь про заказ от 30.11.2026 5400001 26R-1000001", 2)
    assert (got["kind"], got["mim"], got["transfer"]) == ("write", ["5400001"], ["26R-1000001"])         # never the date, never «2026»
    assert p("Списан вчерашним файлом от 07.12.2026", 4)["kind"] == "earlier"
    assert p("не списывать 4 (Бета)", 4)["kind"] == "keep" and p("Не заказ интернет-магазина.", 4)["kind"] == "foreign"
    assert p("вернули поставщику 2", 2)["kind"] == "returned" and p("что-то своё", 2)["kind"] == "unknown" and p("", 2)["kind"] == "empty"


def test_the_sum_alone_under_the_table_is_its_total_not_a_warehouse(tmp_path):
    data = edited([(TYRE, "Склад Бета", 4, "Списать", ""), ("Other 175/70/13", "Склад Бета", 1, "Списать", "")])
    layout = km_edited.read(data)["layout"]
    groups, total = km_files.groups_of(data, layout, ["Бета"])
    assert [g["n"] for g in groups] == [4, 1] and total == 4                    # before: the last position got +5 «Не заказ ИМ»


def test_an_exact_find_is_ticked_a_named_order_is_ticked_the_rest_is_never_guessed(tmp_path):
    conn = db_of(tmp_path)
    one, two = done(conn), done(conn)
    other = done(conn)
    conn.execute("UPDATE order_item SET name = 'Other 175/70/13', qty = 4 WHERE order_id = ?", (other,))
    conn.execute("UPDATE order_card SET transfer_number = '26R-1000001' WHERE id = ?", (other,))
    conn.commit()
    data = edited([(TYRE, "Склад Бета", 4, "Списать", "Не заказ интернет-магазина."),
                   ("Other 175/70/13", "Склад Бета", 4, "Списать если речь про заказ 26R-1000001", "Списать"),
                   ("Ikon 215/55/17", "Склад Бета", 2, "Списать", "Не заказ интернет-магазина."),
                   ("Ikon 235/60/18", "Склад Бета", 4, "Списан вчерашним файлом", "Списать"),
                   ("Ikon 235/50/19", "Склад Бета", 4, "не списывать 4 (Бета)", "Списать")])
    plan = km_edited.plan(conn, data, TODAY, file_day=DAY)
    assert plan["col"] == 4                                                       # alone: the first «Списание»
    rows = {r["name"]: r for r in plan["rows"]}
    nokian = rows[TYRE]
    assert [(o["id"], o["ticked"]) for o in nokian["offer"]] == [(one, True), (two, False)]            # the oldest order: exactly 4
    assert [(o["id"], o["ticked"]) for o in rows["Other 175/70/13"]["offer"]] == [(other, True)]
    assert rows["Ikon 215/55/17"]["offer"] == [] and "не найден" in rows["Ikon 215/55/17"]["note"]
    assert rows["Ikon 235/60/18"]["kind"] == "earlier" and rows["Ikon 235/60/18"]["offer"] == []
    assert rows["Ikon 235/50/19"]["kind"] == "keep" and rows["Ikon 235/50/19"]["offer"] == []
    assert sorted(plan["ticked"]) == sorted([one, other])
    short = km_edited.plan(conn, edited([(TYRE, "Склад Бета", 2, "Списать", "")]), TODAY, file_day=DAY)["rows"][0]
    assert not any(o["ticked"] for o in short["offer"]) and "Нужно 2 шт" in short["note"]           # 2 of an order of 4: nobody guesses


def test_next_to_its_file_the_column_the_owner_changed_is_taken(tmp_path):
    conn = db_of(tmp_path)
    done(conn)
    parent = km_files.upload(conn, mim([(TYRE, "Склад Бета", 4), ("Other 175/70/13", "Склад Бета", 2)]), "m.xlsx", DAY, "", TODAY, NOW, "owner")
    ours = {line["name"]: line["answer"] for line in km_files.get_file(conn, parent)["summary"]["lines"]}
    data = edited([(TYRE, "Склад Бета", 4, ours[TYRE], ours[TYRE]), ("Other 175/70/13", "Склад Бета", 2, ours["Other 175/70/13"], "Списать")],
                  heads=("Наименование номенклатуры", "Склад", "Общий итог", "Списание", "Списание"))
    plan = km_edited.plan(conn, data, TODAY, km_files.get_file(conn, parent))
    assert plan["col"] == 5 and [c["col"] for c in plan["cols"]] == [4, 5]
    assert km_edited.plan(conn, data, TODAY, km_files.get_file(conn, parent), col=4)["col"] == 4


def test_confirm_marks_the_ticked_and_the_added_and_undo_takes_them_off(tmp_path):
    conn = db_of(tmp_path)
    one, two, three = done(conn), done(conn), done(conn)
    parent = km_files.upload(conn, mim([(TYRE, "Склад Бета", 4)]), "m.xlsx", DAY, "", TODAY, NOW, "owner")
    fid = km_edited.store(conn, edited([(TYRE, "Склад Бета", 8, "Списать", "Списать")]), "otvet.xlsx", parent, "", NOW, "owner")
    assert km_files.get_file(conn, fid)["status"] == km_files.DRAFT and km_files.get_file(conn, fid)["no"] is None
    with pytest.raises(km_files.FileError, match="Не найдены"):
        km_edited.confirm(conn, fid, [one], "9999999", 4, TODAY, DAY, NOW, "owner")
    assert mark_of(conn, one) == ""
    got = km_edited.confirm(conn, fid, [one], number_of(conn, three), 4, TODAY, DAY, NOW, "owner")
    assert got["marked"] == 2 and mark_of(conn, one) == DAY and mark_of(conn, three) == DAY and mark_of(conn, two) == ""
    f = km_files.get_file(conn, fid)
    p = km_files.get_file(conn, parent)
    assert f["status"] == km_files.SENT and f["no"] == p["no"] + 1 and f["title"].startswith("№%d · Исправленный ответ к файлу №%d" % (f["no"], p["no"]))
    assert p["summary"]["replaced_by"] == fid and km_files.file_data(conn, fid)[0].startswith("ispravlen-otvet")
    how = {r["id"]: r["how"] for r in km_done.written(conn, TODAY)}
    assert how[one] == "Исправленный ответ №%d к файлу №%d" % (f["no"], p["no"])
    with pytest.raises(km_files.FileError, match="уже подтверждён"):
        km_edited.confirm(conn, fid, [two], "", 4, TODAY, DAY, NOW, "owner")
    assert km_files.unsend(conn, fid, NOW, "owner")["removed"] == 2 and mark_of(conn, one) == "" and mark_of(conn, three) == ""


def test_the_pages_upload_preview_confirm_and_the_rights(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    parent = km_files.upload(conn, mim([(TYRE, "Склад Бета", 4)]), "m.xlsx", DAY, "", TODAY, NOW, "owner")
    client = app.test_client()
    tok = login(client)
    assert "data-km-edited-upload" in client.get("/orders/km/files/%d" % parent).get_data(as_text=True)
    assert "data-km-edited-upload" in client.get("/orders/km?tab=files").get_data(as_text=True)
    data = edited([(TYRE, "Склад Бета", 4, "Списать", "Списать")])
    got = client.post("/orders/km/edited", data={"csrf": tok, "parent": str(parent), "file": (io.BytesIO(data), "otvet.xlsx")},
                      content_type="multipart/form-data")
    assert got.status_code == 302 and got.headers["Location"].endswith("/edited")
    page = client.get(got.headers["Location"]).get_data(as_text=True)
    assert 'data-km-edited-order="%d"' % one in page and "checked" in page and "data-km-edited-col" in page
    fid = int(got.headers["Location"].split("/")[-2])
    assert mark_of(conn, one) == ""                                                # the preview marks nothing
    chats, _ = person(app, "chats")
    assert chats.post("/orders/km/files/%d/edited" % fid, data={"csrf": "tok", "order": str(one)}).status_code == 403
    assert chats.post("/orders/km/edited", data={"csrf": "tok"}).status_code == 403
    assert "data-km-edited-confirm" not in chats.get("/orders/km/files/%d/edited" % fid).get_data(as_text=True)
    assert post(client, "/orders/km/files/%d/edited" % fid, tok, order=str(one), col="4").status_code == 302
    assert mark_of(conn, one) != "" and "data-km-replaced" in client.get("/orders/km/files/%d" % parent).get_data(as_text=True)
    bad = client.post("/orders/km/edited", data={"csrf": tok, "file": (io.BytesIO(b"not a table"), "x.xlsx"), "day": DAY},
                      content_type="multipart/form-data")
    assert bad.status_code == 302 and conn.execute("SELECT COUNT(*) FROM km_file WHERE kind = 'edited'").fetchone()[0] == 1


# ---- the positions found by the code and by the brand written another way (the owner 2026-12-09) ----------------------------------------

def test_the_name_of_mim_with_spaces_and_a_russian_brand_is_the_same_tyre():
    k = km_files.key
    assert k("ДаблСтар  215/50/17  T 95 DW01  Ш.") == k("DoubleStar 215/50/17 95T DW01")
    assert k("Ikon Tyres  195/65/15  T 95 Ikon Character Ice 7  XL Ш.") == k("Ikon 195/65/15 T 95 Character Ice 7")
    assert k("Кумхо  255/60/18  T 112 WI-32  XL Ш. CN") == k("Kumho 255/60/18 112T WI32")
    assert k("Nokian 205/55/16 Nordman 7") != k("Nokian 205/55/16 Nordman 8")                     # the models never glued
    assert k("Шинко 205/55/16 X1", {"шинко": "shinko"}) == k("Shinko 205/55/16 X1")


def test_the_spellings_of_the_brands_are_kept_in_the_settings_and_used(tmp_path):
    from tires_sync import km_auto
    conn = db_of(tmp_path)
    with pytest.raises(km_auto.AutoError, match="Строка 1"):
        km_auto.save_brands(conn, "Шинко", NOW, "owner")
    assert km_auto.save_brands(conn, "  Шинко  =  Shinko \n\nТойо = toyo", NOW, "owner") == {"шинко": "shinko", "тойо": "toyo"}
    assert km_files.brand_map(conn)["шинко"] == "shinko" and km_files.brand_map(conn)["кумхо"] == "kumho"
    assert "шинко = shinko" in km_auto.brands_text(conn)


def test_the_code_of_the_maker_finds_the_position_whatever_its_name(tmp_path):
    conn = db_of(tmp_path)
    one = done(conn)
    conn.execute("UPDATE order_item SET code = 'TS70001', goods_id = '900000001' WHERE order_id = ?", (one,))
    conn.commit()
    book = openpyxl.Workbook()
    ws = book.active
    ws.append(("RN модификации", "Код производителя", "Наименование номенклатуры", "Склад", "Кол-во"))
    ws.append((None, "И\TS70001", "Совсем другое имя 205/55/16", "Склад Бета", 4))
    ws.append((900000001, None, "Другая запись 205/55/16", "Склад Бета", 4))
    ws.append((None, None, "Nokian 205/55/16", "Склад Бета", 4))
    out = io.BytesIO()
    book.save(out)
    data = out.getvalue()
    layout = km_files.find_layout(data)
    assert (layout["code"], layout["rn"]) == (2, 1)
    groups, _ = km_files.groups_of(data, layout, ["Бета"])
    assert [g["code"] for g in groups] == ["TS70001", "", ""] and groups[1]["rn"] == "900000001"
    pool = km_files._units(conn, TODAY, DAY)
    assert [km_files.units_of(pool, g)[1] for g in groups] == ["code", "rn", "name"]
    assert [u["order"] for u in km_files.units_of(pool, groups[0])[0]] == [one]


# ---- the review of 2026-12-09 --------------------------------------------------------------------------------------------------------------

def test_an_order_without_a_code_is_found_by_its_name_next_to_one_found_by_the_code(tmp_path):
    conn = db_of(tmp_path)
    coded, plain = done(conn), done(conn)
    conn.execute("UPDATE order_item SET code = 'TS70001' WHERE order_id = ?", (coded,))
    conn.commit()
    g = {"name": TYRE, "code": "TS70001", "rn": "", "by": [], "n": 8, "row": 2, "end": 2}
    units, match = km_files.units_of(km_files._units(conn, TODAY, DAY), g)
    assert match == "code" and [u["order"] for u in units] == [coded, plain]
    lines, totals, go = km_files.answer_rows([dict(g, by=[("Склад Бета", "Бета", 8)])], km_files._units(conn, TODAY, DAY))
    assert lines[0]["sold"] == 8 and lines[0]["left"] == 0 and sorted(o["id"] for o in go) == [coded, plain]     # once each, none «не наш»


def test_a_forged_order_a_named_order_without_the_tyre_and_a_cyrillic_invoice(tmp_path):
    conn = db_of(tmp_path)
    one, two = done(conn), done(conn)
    conn.execute("UPDATE order_item SET name = 'Other 175/70/13' WHERE order_id = ?", (two,))
    conn.execute("UPDATE order_card SET transfer_number = '26R-1000002' WHERE id = ?", (one,))
    conn.commit()
    assert km_edited.parse("Списать 26Р-1000002", 4)["transfer"] == ["26R-1000002"]                   # «Р» typed in Cyrillic
    row = km_edited.plan(conn, edited([(TYRE, "Склад Бета", 4, "Списать: заказ %s" % number_of(conn, two), "")]), TODAY, file_day=DAY)["rows"][0]
    assert [(o["id"], o["ticked"]) for o in row["offer"]] == [(two, False)] and "нет этой шины" in row["note"]
    fid = km_edited.store(conn, edited([(TYRE, "Склад Бета", 4, "Списать", "")]), "o.xlsx", None, DAY, NOW, "owner")
    km_edited.confirm(conn, fid, [one, 999999], "", 4, TODAY, DAY, NOW, "owner")                         # an id no order has: dropped
    assert [o["id"] for o in km_files.get_file(conn, fid)["orders"]] == [one]


def test_the_file_replaced_is_never_sent_itself_and_gets_its_reminders_back_when_the_correction_is_deleted(tmp_path):
    conn = db_of(tmp_path)
    one = done(conn)
    parent = km_files.upload(conn, mim([(TYRE, "Склад Бета", 4)]), "m.xlsx", DAY, "", TODAY, NOW, "owner")
    fid = km_edited.store(conn, edited([(TYRE, "Склад Бета", 4, "Списать", "")]), "o.xlsx", parent, "", NOW, "owner")
    km_edited.confirm(conn, fid, [one], "", 4, TODAY, DAY, NOW, "owner")
    with pytest.raises(km_files.FileError, match="заменён"):
        km_files.send(conn, parent, DAY, NOW, "owner")
    km_files.unsend(conn, fid, NOW, "owner")
    km_files.delete(conn, fid, NOW, "owner")
    assert "replaced_by" not in km_files.get_file(conn, parent)["summary"]
    assert km_files.send(conn, parent, DAY, NOW, "owner")["marked"] == 1
