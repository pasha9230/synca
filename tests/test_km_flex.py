"""«Списание КМ» по правкам владельца 2026-12-08 (km_done, km_files, routes_km): the section in the menu «Организация», the tab «Списано»
with the way and the author of each mark, «Снять отметку» after «было → станет» with a reason, the presses of «Массово по списку» in
«История», «Удалить» a file not sent (a sent one: first «Отменить отправку»), «повторяет файл №N», «уже отмечен» in the answer and
«Отправил» never changes the date of a mark already there. All the names, numbers and positions here are made up."""
from __future__ import annotations

import io
import json

import openpyxl
import pytest

from panel_helpers import login, post
from test_km_files import mim
from test_km_section import TODAY, app_with_orders, done, sell
from test_oth_storage import split
from test_roles import person
from test_order_reserve import db as db_of
from tires_sync import km_done, km_files, km_mark, km_queue, orders

OTH_SPLIT = True
NOW = "2026-11-21T12:00:00"
DAY = "2026-11-21"
OTHER = "Ikon 175/70 R13 Nordman 7"


@pytest.fixture(autouse=True)
def warehouses(monkeypatch):
    monkeypatch.setattr(km_files, "WAREHOUSES", {"Склад Бета": "Бета"})


def mark_of(conn, card_id):
    return orders.get_card(conn, card_id)["codes_written_off_at"]


def other(conn):
    """A sold order of another tyre."""
    cid = done(conn)
    conn.execute("UPDATE order_item SET name = ? WHERE order_id = ?", (OTHER, cid))
    conn.commit()
    return cid


def upload(conn, rows, day=DAY):
    return km_files.upload(conn, mim(rows), "m.xlsx", day, "", TODAY, NOW, "owner")


# ---- 1. the menu ---------------------------------------------------------------------------------------------------------------------

def test_the_section_is_in_the_menu_organization_and_its_address_works(tmp_path):
    app, conn = app_with_orders(tmp_path)
    client = app.test_client()
    login(client)
    page = client.get("/orders/km").get_data(as_text=True)
    org, link, goods = page.index("Заказы и доставка"), page.index("data-km-nav"), page.index("Товар и цены")
    assert org < link < goods and page.count("data-km-nav") == 1                       # «Заказы и доставка» since the menu of seven sections
    assert page.index("Продажи и клиенты") < org
    chats, _ = person(app, "chats")
    assert "data-km-nav" in chats.get("/orders").get_data(as_text=True) and chats.get("/orders/km").status_code == 200
    point, _ = person(app, "point", point_id=orders.get_card(conn, done(conn))["point_id"])
    assert point.get("/orders/km").status_code == 403 and "data-km-nav" not in point.get("/my-point").get_data(as_text=True)


# ---- 2. «Списано» ----------------------------------------------------------------------------------------------------------------------

def test_written_off_shows_the_way_and_the_author_of_each_mark(tmp_path):
    app, conn = app_with_orders(tmp_path)
    bulk, card, before, sent, waiting = done(conn), done(conn), done(conn), other(conn), done(conn)
    km_mark.apply(conn, [bulk], "2026-11-10", NOW, "partner1")
    orders.update_card(conn, card, {"codes_written_off_at": "2026-11-12"}, NOW, "owner")
    conn.execute("UPDATE order_card SET codes_written_off_at = '2026-10-01' WHERE id = ?", (before,))
    conn.commit()
    file_id = upload(conn, [(OTHER, "Склад Бета", 4)])
    km_files.send(conn, file_id, "2026-11-20", NOW, "owner")
    rows = {r["id"]: r for r in km_done.written(conn, TODAY)}
    assert set(rows) == {bulk, card, before, sent} and waiting not in rows
    assert (rows[bulk]["method"], rows[bulk]["how"], rows[bulk]["who"], rows[bulk]["day"]) == ("bulk", "Массово по списку", "partner1", "2026-11-10")
    assert (rows[card]["method"], rows[card]["how"], rows[card]["who"]) == ("card", "Вручную в карточке", "owner")
    assert (rows[before]["method"], rows[before]["how"], rows[before]["who"]) == ("before", "До раздела", "")
    assert (rows[sent]["method"], rows[sent]["how"], rows[sent]["file_id"]) == ("file", "Файл №%d «Отправил»" % file_id, file_id)
    assert rows[sent]["pieces"] == 4 and rows[sent]["point"] == "Бета" and rows[sent]["items"] == ["%s × 4" % OTHER]
    every = km_done.written(conn, TODAY)
    assert [r["id"] for r in km_done.filtered(every, method="card")] == [card]
    assert [r["id"] for r in km_done.filtered(every, since="2026-11-11", until="2026-11-15")] == [card]
    assert [r["id"] for r in km_done.filtered(every, query=orders.get_card(conn, before)["webmim_number"])] == [before]
    client = app.test_client()
    login(client)
    page = client.get("/orders/km?tab=done&how=bulk").get_data(as_text=True)
    assert 'data-km-done-row="%d"' % bulk in page and 'data-km-done-row="%d"' % card not in page
    page = client.get("/orders/km?tab=done").get_data(as_text=True)
    assert 'href="/orders/km/files/%d">Файл №%d' % (file_id, file_id) in page and 'action="/orders/km/unmark"' in page
    values = list(openpyxl.load_workbook(io.BytesIO(client.get("/orders/km/done.xlsx?how=card").data)).active.values)
    assert values[0][6] == "Как отмечено" and [v[1] for v in values[1:-1]] == [card] and values[-1][0] == "Итого"
    page = client.get("/orders/km").get_data(as_text=True)
    assert "data-km-done-card" in page and "4 зак." in page and "data-km-explain" in page and "подсказка системы" in page


def test_the_history_shows_a_press_of_the_bulk_mark(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two, three = done(conn), done(conn), done(conn)
    km_mark.apply(conn, [one, two], "2026-11-10", "2026-12-05T10:00:00", "partner1")
    km_mark.apply(conn, [three], "2026-11-10", "2026-12-06T10:00:00", "owner")
    presses = km_done.presses(conn)
    assert [(p["what"], p["who"]) for p in presses] == [("Отметка кнопкой: 1 заказ", "owner"), ("Отметка кнопкой: 2 заказа", "partner1")]
    client = app.test_client()
    login(client)
    page = client.get("/orders/km?tab=history").get_data(as_text=True)
    assert page.count('data-km-press="bulk"') == 2 and "Отметка кнопкой: 2 заказа" in page


def test_unmark_after_the_preview_with_a_reason_only(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two, free = done(conn), done(conn), done(conn)
    km_mark.apply(conn, [one, two], "2026-11-10", NOW, "owner")
    client = app.test_client()
    tok = login(client)
    assert post(client, "/orders/km/unmark", tok, order=[str(one)], reason="  ").status_code == 302 and mark_of(conn, one) == "2026-11-10"
    page = post(client, "/orders/km/unmark", tok, order=[str(one), str(free)], reason="по ошибке").get_data(as_text=True)
    assert 'data-km-unmark-row="%d"' % one in page and 'data-km-unmark-row="%d"' % free not in page and "Без отметки (не меняются): 1" in page
    assert mark_of(conn, one) == "2026-11-10"                                              # the preview changes nothing
    assert post(client, "/orders/km/unmark", tok, order=[str(one)], reason="по ошибке", confirm="yes").status_code == 302
    assert mark_of(conn, one) == "" and mark_of(conn, two) == "2026-11-10"
    assert km_done.UNMARK_EVENT % "по ошибке" in [e["text"] for e in orders.list_events(conn, one)]
    audit = conn.execute("SELECT detail FROM audit WHERE action = ?", (km_done.ACTION_UNMARK,)).fetchone()
    assert json.loads(audit[0])["removed"] == 1
    assert [p["what"] for p in km_done.presses(conn) if p["kind"] == "unmark"] == ["Снята отметка: 1 заказ"]
    with pytest.raises(orders.OrderError, match="нечего"):
        km_done.unmark(conn, [one, free], "ещё раз", NOW, "owner")
    assert one in [r["id"] for r in km_queue.queue(conn, TODAY)]                           # back in «К списанию»


# ---- 3. the files: delete, repeats ----------------------------------------------------------------------------------------------------

def test_a_file_not_sent_is_deleted_a_sent_one_first_undone(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    ours = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    km_files.send(conn, ours, DAY, NOW, "owner")
    with pytest.raises(km_files.FileError, match="Отменить отправку"):
        km_files.delete(conn, ours, NOW, "owner")
    assert km_files.get_file(conn, ours)["status"] == km_files.SENT and mark_of(conn, one) == DAY
    km_files.unsend(conn, ours, NOW, "owner")
    km_files.delete(conn, ours, "2026-11-22T09:00:00", "partner1")
    f = km_files.get_file(conn, ours)
    assert (f["status"], f["deleted_by"]) == (km_files.DELETED, "partner1") and km_files.file_data(conn, ours) is None and mark_of(conn, one) == ""
    with pytest.raises(km_files.FileError, match="уже удалён"):
        km_files.delete(conn, ours, NOW, "owner")
    assert km_files.pending_ids(conn) == set() and km_files.make_ours(conn, [one], TODAY, NOW, "owner")     # the order goes into a new file
    rounds = {r["id"]: r for r in km_files.history(conn)}
    assert rounds[ours]["marks"] == "удалён 22.11.2026 (partner1)" and rounds[ours]["deleted"]
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/km?tab=files").get_data(as_text=True)
    assert 'data-km-file="%d"' % ours not in page
    assert "удалён 22.11.2026" in client.get("/orders/km?tab=history").get_data(as_text=True)
    fresh = km_files.list_files(conn)[0]["id"]
    assert 'data-km-delete="%d"' % fresh in client.get("/orders/km?tab=files").get_data(as_text=True)
    assert post(client, "/orders/km/files/%d/delete" % fresh, tok).status_code == 302 and km_files.get_file(conn, fresh)["status"] == km_files.DELETED


def test_an_answer_repeating_a_file_is_said_and_never_deleted_by_itself(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    first = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4), (OTHER, "Склад Бета", 2)])
    same = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4), (OTHER, "Склад Бета", 2)])
    part = upload(conn, [(OTHER, "Склад Бета", 2)])
    new = upload(conn, [(OTHER, "Склад Бета", 3)])
    reps = km_files.repeats(km_files.list_files(conn))
    assert reps == {same: first, part: same}
    assert all(km_files.get_file(conn, i)["status"] == km_files.NEW for i in (first, same, part, new))
    client = app.test_client()
    login(client)
    page = client.get("/orders/km?tab=files").get_data(as_text=True)
    assert 'data-km-repeat="%d"' % same in page and "повторяет файл №%d" % first in page and 'data-km-repeat="%d"' % new not in page
    page = client.get("/orders/km/files/%d" % same).get_data(as_text=True)
    assert "data-km-repeat-note" in page and "data-km-delete" in page


# ---- 4. «уже отмечен» and «Отправил» ------------------------------------------------------------------------------------------------

def file_orders(conn, file_id):
    return [o["id"] for o in km_files.get_file(conn, file_id)["orders"]]


def test_sent_marks_exactly_the_orders_found_for_the_line(tmp_path):
    """The owner 2026-12-08 (final): «Отправил» marks the orders the answer found for a line «Списать» — fixed when the answer is made:
    the preview names them, the confirmation marks them, an order sold later changes nothing; another tyre is never touched."""
    app, conn = app_with_orders(tmp_path)
    one, two, three = done(conn), done(conn), done(conn)
    elsewhere = other(conn)
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    line = km_files.get_file(conn, file_id)["summary"]["lines"][0]
    assert file_orders(conn, file_id) == [one] and line["ids"] == [one] and not line["mismatch"]
    assert line["orders"][0].startswith(orders.get_card(conn, one)["webmim_number"])          # the order the answer shows
    later = done(conn)                                                         # sold after the answer: not one of its orders
    client = app.test_client()
    tok = login(client)
    page = post(client, "/orders/km/files/%d/sent" % file_id, tok).get_data(as_text=True)
    assert 'data-km-send-row="%d"' % one in page and "Будет отмечено: 1" in page and 'data-km-send-row="%d"' % later not in page
    assert mark_of(conn, one) == "" and km_files.get_file(conn, file_id)["status"] == km_files.NEW        # nothing without the confirmation
    assert post(client, "/orders/km/files/%d/sent" % file_id, tok, confirm="yes", v=km_files.version(km_files.get_file(conn, file_id))).status_code == 302
    assert [mark_of(conn, i) for i in (one, two, three, elsewhere, later)] == ["2026-11-26", "", "", "", ""]
    assert [p[0] for p in km_files.get_file(conn, file_id)["marked"]] == [one]
    assert km_files.unsend(conn, file_id, NOW, "owner")["removed"] == 1 and mark_of(conn, one) == ""      # the undo: exactly its round


def test_eight_in_the_file_are_the_two_orders_found(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two, three = done(conn), done(conn), done(conn)
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 8)])
    assert file_orders(conn, file_id) == [one, two] and km_files.get_file(conn, file_id)["summary"]["totals"]["mismatch"] == []
    assert km_files.send(conn, file_id, DAY, NOW, "owner")["marked"] == 2 and mark_of(conn, three) == ""


def test_a_line_whose_orders_are_not_its_count_is_not_marked(tmp_path):
    """2 in the file, the order found has 4: «нужно 2 шт, найдено 4 шт: заказы …», nothing marked, nothing guessed."""
    app, conn = app_with_orders(tmp_path)
    big = done(conn)
    fine = other(conn)
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 2), (OTHER, "Склад Бета", 4)])
    f = km_files.get_file(conn, file_id)
    number = orders.get_card(conn, big)["webmim_number"]
    assert f["summary"]["lines"][0]["answer"] == "Списать" and f["summary"]["lines"][0]["mismatch"]    # the answer to MIM is as before
    assert f["summary"]["totals"]["mismatch"] == [{"name": "Nokian 205/55/16", "need": 2, "found": 4, "orders": [number]}]
    assert file_orders(conn, file_id) == [fine]
    client = app.test_client()
    tok = login(client)
    page = post(client, "/orders/km/files/%d/sent" % file_id, tok).get_data(as_text=True)
    assert "data-km-send-mismatch" in page and "нужно 2 шт, найдено 4 шт: заказы %s" % number in page and "расхождением (не отметятся): 1" in page
    post(client, "/orders/km/files/%d/sent" % file_id, tok, confirm="yes", v=km_files.version(km_files.get_file(conn, file_id)))
    assert (mark_of(conn, big), mark_of(conn, fine)) == ("", "2026-11-26") and big in [r["id"] for r in km_queue.queue(conn, TODAY)]


def test_unmark_sends_false_to_the_sheet(tmp_path):
    from cryptography.fernet import Fernet
    from test_order_sheet import FakeScript, placed, stage as sheet_stage, turn_on
    from test_webmim_create import db as sheet_db
    from tires_sync import order_sheet
    from tires_sync.secretbox import SecretBox
    conn = sheet_db(tmp_path)
    box = SecretBox(Fernet.generate_key())
    turn_on(conn, box)
    fake = FakeScript()
    mine = placed(conn, webmim_number="7001")
    orders.move_card(conn, mine, sheet_stage(conn, "done")["id"], NOW, "owner")
    km_mark.apply(conn, [mine], DAY, NOW, "owner")
    order_sheet.flush(conn, box, fake, NOW)
    assert fake.rows and all(r["Списание"] is True for r in fake.rows.values())
    km_done.unmark(conn, [mine], "отмечено по ошибке", "2026-11-21T13:00:00", "owner")
    order_sheet.flush(conn, box, fake, "2026-11-21T14:00:00")
    assert all(r["Списание"] is False for r in fake.rows.values())


def test_the_filter_by_the_file(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two = done(conn), other(conn)
    first = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    second = upload(conn, [(OTHER, "Склад Бета", 4)])
    km_files.send(conn, first, DAY, NOW, "owner")
    km_files.send(conn, second, DAY, NOW, "owner")
    rows = km_done.written(conn, TODAY)
    assert [r["id"] for r in km_done.filtered(rows, file_id=first)] == [one] and [r["id"] for r in km_done.filtered(rows, file_id=second)] == [two]
    client = app.test_client()
    login(client)
    page = client.get("/orders/km?tab=done&file=%d" % second).get_data(as_text=True)
    assert 'data-km-done-row="%d"' % two in page and 'data-km-done-row="%d"' % one not in page and "Файл №%d</option>" % first in page


def test_a_marked_order_is_not_counted_and_keeps_its_date(tmp_path):
    app, conn = app_with_orders(tmp_path)
    old, one, two = done(conn), done(conn), done(conn)
    km_mark.apply(conn, [old], "2026-11-15", NOW, "partner1")                 # marked before the file: not one of its 4
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    assert file_orders(conn, file_id) == [one]
    km_mark.apply(conn, [one], "2026-11-16", NOW, "partner1")                 # marked meanwhile: «уже было», no other takes its place
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    assert "%s уже отмечен 16.11" % orders.get_card(conn, one)["webmim_number"] in page
    assert "уже было отмечено (дата не меняется): 1" in post(client, "/orders/km/files/%d/sent" % file_id, tok).get_data(as_text=True)
    post(client, "/orders/km/files/%d/sent" % file_id, tok, confirm="yes", v=km_files.version(km_files.get_file(conn, file_id)))
    assert [mark_of(conn, i) for i in (old, one, two)] == ["2026-11-15", "2026-11-16", ""]
    assert "Отмечено: 0, уже было отмечено (дата не менялась): 1" in client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)


# ---- the rights ------------------------------------------------------------------------------------------------------------------------

def test_the_operator_looks_the_point_and_the_viewer_never(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one = done(conn)
    km_mark.apply(conn, [one], "2026-11-10", NOW, "owner")
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    chats, _ = person(app, "chats")
    page = chats.get("/orders/km?tab=done").get_data(as_text=True)
    assert 'data-km-done-row="%d"' % one in page and 'action="/orders/km/unmark"' not in page and "data-km-unmark" not in page
    assert chats.get("/orders/km/done.xlsx").status_code == 200
    assert "data-km-delete" not in chats.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    assert chats.post("/orders/km/unmark", data={"csrf": "tok", "order": str(one), "reason": "x", "confirm": "yes"}).status_code == 403
    assert chats.post("/orders/km/files/%d/delete" % file_id, data={"csrf": "tok"}).status_code == 403
    for role in ("viewer", "point"):
        who, _ = person(app, role, point_id=orders.get_card(conn, one)["point_id"] if role == "point" else None)
        assert who.get("/orders/km?tab=done").status_code == 403 and who.get("/orders/km/done.xlsx").status_code == 403
        assert who.post("/orders/km/unmark", data={"csrf": "tok", "order": str(one), "reason": "x", "confirm": "yes"}).status_code == 403
    assert mark_of(conn, one) == "2026-11-10" and km_files.get_file(conn, file_id)["status"] == km_files.NEW


# ---- the review of 2026-12-08 ---------------------------------------------------------------------------------------------------------

def test_an_undo_of_a_sending_is_no_press_of_the_manual_unmark(tmp_path):
    conn = db_of(tmp_path)
    one = done(conn)
    file_id = km_files.make_ours(conn, [one], TODAY, NOW, "owner")
    km_files.send(conn, file_id, DAY, NOW, "owner")
    km_files.unsend(conn, file_id, "2026-11-22T10:00:00", "owner")
    assert mark_of(conn, one) == "" and [p for p in km_done.presses(conn) if p["kind"] == "unmark"] == []
    km_mark.apply(conn, [one], DAY, NOW, "owner")
    km_done.unmark(conn, [one], "ошибка", "2026-11-23T10:00:00", "owner")
    assert [p["what"] for p in km_done.presses(conn) if p["kind"] == "unmark"] == ["Снята отметка: 1 заказ"]


def test_a_repeat_is_only_of_the_same_day_of_the_file(tmp_path):
    conn = db_of(tmp_path)
    done(conn)
    first = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)], day="2026-11-14")
    later = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)], day="2026-11-21")
    again = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)], day="2026-11-21")
    assert km_files.repeats(km_files.list_files(conn)) == {again: later} and first


def test_the_totals_of_sent_count_the_clients_order_of_a_sale_from_oth(tmp_path):
    """A sale by the point from «На ОТХ» marks the client's order too (its row of the sheet): «отмечено 2» of 1 order of the file, never
    a negative «не проданы»."""
    app, conn = app_with_orders(tmp_path)
    a, x = split(conn)
    b = sell(conn, x, 4)
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    assert file_orders(conn, file_id) == [b]
    client = app.test_client()
    tok = login(client)
    page = post(client, "/orders/km/files/%d/sent" % file_id, tok).get_data(as_text=True)
    assert "Будет отмечено: 2" in page and 'data-km-send-row="%d"' % a in page
    post(client, "/orders/km/files/%d/sent" % file_id, tok, confirm="yes", v=km_files.version(km_files.get_file(conn, file_id)))
    page = client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    assert "Отмечено: 2, уже было отмечено (дата не менялась): 0." in page and "не проданы" not in page
    assert mark_of(conn, a) == mark_of(conn, b) == "2026-11-26"


def test_unmark_of_a_file_mark_leaves_the_file_and_its_undo(tmp_path):
    conn = db_of(tmp_path)
    one, two = done(conn), done(conn)
    file_id = km_files.make_ours(conn, [one, two], TODAY, NOW, "owner")
    km_files.send(conn, file_id, DAY, NOW, "owner")
    km_done.unmark(conn, [one], "не списан у MIM", NOW, "owner")
    assert [p[0] for p in km_files.get_file(conn, file_id)["marked"]] == [two]
    assert next(r for r in km_files.history(conn) if r["id"] == file_id)["marks"] == "отмечено 1"
    km_mark.apply(conn, [one], "2026-11-25", NOW, "owner")                     # set again by hand
    assert km_files.unsend(conn, file_id, NOW, "owner")["removed"] == 1
    assert (mark_of(conn, one), mark_of(conn, two)) == ("2026-11-25", "")


# ---- the review of PR #214 ------------------------------------------------------------------------------------------------------------

def test_an_answer_of_the_old_rule_is_made_again_or_refused(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two = done(conn), done(conn)
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    f = km_files.get_file(conn, file_id)
    old = dict(f["summary"], lines=[{k: v for k, v in line.items() if k not in ("ids", "mismatch")} for line in f["summary"]["lines"]])
    conn.execute("UPDATE km_file SET summary = ?, orders = ? WHERE id = ?",
                 (json.dumps(old), json.dumps([{"id": one, "number": ""}, {"id": two, "number": ""}]), file_id))
    conn.commit()
    with pytest.raises(km_files.FileError, match="старому правилу"):
        km_files.send(conn, file_id, DAY, NOW, "owner")
    plan = km_files.send_preview(conn, file_id, TODAY, NOW, "owner")              # the file of MIM is kept: made again by the new rule
    assert [r["id"] for r in plan["mark"]] == [one] and file_orders(conn, file_id) == [one]
    conn.execute("UPDATE km_file SET summary = ?, source = x'' WHERE id = ?", (json.dumps(old), file_id))
    conn.commit()
    client = app.test_client()
    tok = login(client)
    post(client, "/orders/km/files/%d/sent" % file_id, tok)
    assert "старому правилу" in client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    assert (mark_of(conn, one), mark_of(conn, two)) == ("", "")


def test_the_confirmation_is_of_the_version_of_the_preview(tmp_path):
    app, conn = app_with_orders(tmp_path)
    one, two = done(conn), done(conn)
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    client = app.test_client()
    tok = login(client)
    page = post(client, "/orders/km/files/%d/sent" % file_id, tok).get_data(as_text=True)
    seen = km_files.version(km_files.get_file(conn, file_id))
    assert 'name="v" value="%s"' % seen in page
    km_mark.apply(conn, [one], DAY, NOW, "owner")                                  # meanwhile: marked, the answer made again
    km_files.answer(conn, file_id, km_files.get_file(conn, file_id)["summary"]["layout"], TODAY, NOW, "owner")
    assert file_orders(conn, file_id) == [two]
    post(client, "/orders/km/files/%d/sent" % file_id, tok, confirm="yes", v=seen)
    assert "Ответ изменился" in client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    assert mark_of(conn, two) == "" and km_files.get_file(conn, file_id)["status"] == km_files.NEW


def test_an_order_of_a_line_in_doubt_is_marked_by_no_other_line(tmp_path):
    conn = db_of(tmp_path)
    both = done(conn)                                                              # Nokian × 4 and another tyre × 4
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, brand_key, season, diameter, territory, qty, sale_unit, supplier_price,"
                 " fee_pct, promo_pct) SELECT order_id, '2', ?, 'ikon', season, 13, territory, qty, sale_unit, supplier_price, fee_pct, promo_pct"
                 " FROM order_item WHERE order_id = ?", (OTHER, both))
    conn.commit()
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4), (OTHER, "Склад Бета", 2)])
    lines = km_files.get_file(conn, file_id)["summary"]["lines"]
    assert not lines[0]["mismatch"] and lines[1]["mismatch"] and lines[0]["ids"] == [] and file_orders(conn, file_id) == []


def test_write_off_n_keep_m_and_several_warehouses(tmp_path):
    from test_order_reserve import card_at
    conn = db_of(tmp_path)
    sold = done(conn)
    waiting = card_at(conn, "at_point", "2026-11-05T12:00:00")                     # on the point, not sold: «не списывать»
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 8)])
    line = km_files.get_file(conn, file_id)["summary"]["lines"][0]
    assert line["answer"] == "Списать 4, не списывать 4 (Бета)" and not line["mismatch"] and line["ids"] == [sold] and waiting
    second = done(conn)
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4), (None, "Склад Гамма", 4)])
    line = km_files.get_file(conn, file_id)["summary"]["lines"][0]
    assert line["sold"] == 8 and not line["mismatch"] and sorted(line["ids"]) == sorted([sold, second])
