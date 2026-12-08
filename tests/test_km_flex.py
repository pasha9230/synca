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
from test_km_section import TODAY, app_with_orders, done
from test_roles import person
from tires_sync import km_done, km_files, km_mark, km_queue, orders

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
    org, link, goods = page.index("Организация"), page.index("data-km-nav"), page.index("Товар и фид")
    assert org < link < goods and page.count("data-km-nav") == 1
    assert page.index("Продажи") < org                                                 # no more in «Продажи»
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

def test_sent_marks_only_the_orders_of_the_rows_to_write_off_and_keeps_the_dates(tmp_path):
    """«Отправил» marks the sold orders of the positions with «Списать» (all of them, as the script v5: even beyond the qty of the file)
    and nothing of another position; an order marked meanwhile keeps its date and is counted as «уже было»."""
    app, conn = app_with_orders(tmp_path)
    one, two, three = done(conn), done(conn), done(conn)            # the same tyre, 4 each
    elsewhere = other(conn)                                          # another tyre, not in the file
    file_id = upload(conn, [("Nokian 205/55/16", "Склад Бета", 4)])
    f = km_files.get_file(conn, file_id)
    assert f["summary"]["lines"][0]["answer"] == "Списать" and sorted(o["id"] for o in f["orders"]) == [one, two, three]
    assert f["summary"]["lines"][0]["ids"] == [one, two, three]
    km_mark.apply(conn, [three], "2026-11-15", NOW, "partner1")     # marked by the button before «Отправил»
    client = app.test_client()
    tok = login(client)
    page = client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    assert "data-km-already" in page and "%s уже отмечен 15.11" % orders.get_card(conn, three)["webmim_number"] in page
    assert post(client, "/orders/km/files/%d/sent" % file_id, tok).status_code == 302
    assert (mark_of(conn, one), mark_of(conn, two), mark_of(conn, three), mark_of(conn, elsewhere)) == ("2026-11-26", "2026-11-26", "2026-11-15", "")
    flashes = client.get("/orders/km/files/%d" % file_id).get_data(as_text=True)
    assert "Отмечено: 2, уже было отмечено (дата не менялась): 1" in flashes
    assert sorted(p[0] for p in km_files.get_file(conn, file_id)["marked"]) == [one, two]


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
