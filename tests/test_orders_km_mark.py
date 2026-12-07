"""«Отметить списание КМ» of «Заказы → Ещё» (the owner 2026-12-07, km_mark): the numbers of MIM pasted → «было → станет» → «Подтвердить»:
every order of a number with an empty «Коды маркировки списаны» gets today's date and a record of its journal; a mark already there keeps
its date; the numbers with no order are listed apart; the row of the Google sheet gets «Списание» on its next send; owner and partner only."""
from __future__ import annotations

import datetime as dt
import json

import pytest
from cryptography.fernet import Fernet

from panel_helpers import login, make_app, post
from test_order_sheet import FakeScript, placed, stage, turn_on
from test_roles import person
from test_webmim_create import NOW, db
from tires_sync import km_mark, order_sheet as sheet, orders, oth_storage, store
from tires_sync.panel import texts
from tires_sync.secretbox import SecretBox

LATER = "2026-10-23T13:00:00"
OTH_SPLIT = True                                  # «На ОТХ» as production: the client's order «N О» and the record of storage «N»
APP_NOW = lambda: dt.datetime(2026, 11, 26, 9, 0, 0)    # noqa: E731 — UTC, 12:00 in Moscow: the day is 2026-11-26


def blank(conn, number="", marked="", name="Иван", code="done"):
    """An order on «Выполнено» (the fix of 2026-12-07: only the sold orders are marked) with a № MIM, put there without the checks."""
    card_id = orders.create_card(conn, {"source": "avito", "deal_kind": "webmim", "responsible": "owner", "client_name": name},
                                 "2026-11-20T10:00:00", "owner", require_contact=False)
    conn.execute("UPDATE order_card SET webmim_number = ?, codes_written_off_at = ?, stage_id = ? WHERE id = ?",
                 (number, marked, stage(conn, code)["id"], card_id))
    conn.commit()
    return card_id


def mark_of(conn, card_id):
    return orders.get_card(conn, card_id)["codes_written_off_at"]


def test_the_numbers_are_read_one_a_line_through_commas_and_spaces_each_once():
    assert km_mark.parse_numbers("  5001 \n5002,5003 ;  №5004\n\n5001\t5005 ") == ["5001", "5002", "5003", "5004", "5005"]
    assert km_mark.parse_numbers("") == [] and km_mark.parse_numbers("5001 О, № 5002") == ["5001", "5002"]
    with pytest.raises(orders.OrderError, match="Слишком много"):
        km_mark.parse_numbers(" ".join(str(i) for i in range(km_mark.MAX_NUMBERS + 1)))


def test_the_preview_marks_the_empty_keeps_the_marked_and_lists_the_missing(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    orders.ensure_pipeline(conn, NOW)
    one, two, done, other = blank(conn, "5001"), blank(conn, " 5001 "), blank(conn, "5002", "2026-11-01"), blank(conn, "5009")
    plan = km_mark.preview(conn, "5001\n5002, 5003")
    assert [o["id"] for o in plan["mark"]] == [one, two]                         # two orders of one number: both
    assert [o["id"] for o in plan["kept"]] == [done] and plan["missing"] == ["5003"]
    assert plan["mark"][0]["client"] == "Иван" and plan["mark"][0]["stage"]
    assert mark_of(conn, one) == ""                                                # the preview saves nothing
    done_now = km_mark.apply(conn, [o["id"] for o in plan["mark"]], "2026-11-26", "2026-11-26T12:00:00", "partner1")
    assert done_now == {"marked": 2, "skipped": 0, "kept": 0, "unsold": 0}
    assert mark_of(conn, one) == mark_of(conn, two) == "2026-11-26"
    assert mark_of(conn, done) == "2026-11-01" and mark_of(conn, other) == ""
    assert km_mark.EVENT in [e["text"] for e in orders.list_events(conn, one)]
    again = km_mark.apply(conn, [one, two], "2026-11-27", "2026-11-27T12:00:00", "owner")    # a second press: the date stays
    assert again == {"marked": 0, "skipped": 2, "kept": 2, "unsold": 0} and mark_of(conn, one) == "2026-11-26"
    rows = conn.execute("SELECT author, detail FROM audit WHERE action = ? ORDER BY id", (km_mark.ACTION,)).fetchall()
    assert rows[0][0] == "partner1" and json.loads(rows[0][1])["marked"] == 2
    text = texts.audit_text({"at": "2026-11-26T12:00:00", "author": "partner1", "action": km_mark.ACTION, "detail": json.loads(rows[0][1])})
    assert "Отмечено списание кодов маркировки" in text and "заказов 2" in text


def test_the_google_sheet_gets_the_tick_on_its_next_send(tmp_path):
    conn = db(tmp_path)
    box = SecretBox(Fernet.generate_key())
    turn_on(conn, box)
    fake = FakeScript()
    mine = placed(conn, webmim_number="7001")
    orders.move_card(conn, mine, stage(conn, "done")["id"], NOW, "owner")
    sheet.flush(conn, box, fake, NOW)
    assert fake.rows and all(r["Списание"] is False for r in fake.rows.values())
    plan = km_mark.preview(conn, "7001")
    km_mark.apply(conn, [o["id"] for o in plan["mark"]], "2026-10-23", "2026-10-23T12:30:00", "owner")
    sheet.flush(conn, box, fake, LATER)                                           # the ordinary send of the changed orders
    assert all(r["Списание"] is True for r in fake.rows.values()) and mine


def test_the_menu_the_preview_and_the_confirmation(tmp_path):
    app = make_app(tmp_path, NOW=APP_NOW)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-20T10:00:00")
    one, kept = blank(conn, "5001"), blank(conn, "5002", "2026-11-01")
    client = app.test_client()
    tok = login(client)
    assert 'href="/orders/km-mark"' in client.get("/orders").get_data(as_text=True)
    page = post(client, "/orders/km-mark", tok, numbers="5001\n5002\n5003").get_data(as_text=True)
    assert "Будет отмечено: 1" in page and 'name="order" value="%d"' % one in page and 'name="order" value="%d"' % kept not in page
    assert "Не найдены в панели: 1" in page and "5003" in page
    assert mark_of(conn, one) == ""
    response = post(client, "/orders/km-mark/confirm", tok, order=str(one))
    assert response.status_code == 302 and mark_of(conn, one) == "2026-11-26" and mark_of(conn, kept) == "2026-11-01"
    assert client.post("/orders/km-mark/confirm", data={"order": str(kept)}).status_code == 400            # CSRF


def test_only_the_owner_and_the_partner(tmp_path):
    app = make_app(tmp_path, NOW=APP_NOW)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-20T10:00:00")
    one = blank(conn, "5001")
    for role in ("chats", "viewer"):
        other, _ = person(app, role)
        assert "/orders/km-mark" not in other.get("/orders").get_data(as_text=True)
        assert other.get("/orders/km-mark").status_code == 403
        assert other.post("/orders/km-mark/confirm", data={"csrf": "tok", "order": str(one)}).status_code == 403
    assert mark_of(conn, one) == ""
    partner, _ = person(app, "partner")
    assert "/orders/km-mark" in partner.get("/orders").get_data(as_text=True)
    assert partner.get("/orders/km-mark").status_code == 200
    assert partner.post("/orders/km-mark/confirm", data={"csrf": "tok", "order": str(one)}).status_code == 302
    assert mark_of(conn, one) == "2026-11-26"


def test_the_tyres_on_oth_are_not_marked_neither_the_clients_order_nor_the_record(tmp_path):
    """The fix of 2026-12-07 (115 numbers pasted showed 119 orders): the tyres went to «На ОТХ» — the client's order «7002 О» is cancelled,
    the record of storage holds «7002» on «На ОТХ»: nothing of them is sold, so the number marks neither (they are listed «не отмечаем»)
    and the row of the sheet keeps «Списание» empty. (#202 marked both; the sale of these tyres later is marked — tests/test_km_section.py.)"""
    conn = db(tmp_path)
    box = SecretBox(Fernet.generate_key())
    turn_on(conn, box)
    fake = FakeScript()
    mine = placed(conn, webmim_number="7002")
    orders.move_card(conn, mine, stage(conn, "at_point")["id"], NOW, "owner")
    orders.move_card(conn, mine, stage(conn, "oth")["id"], NOW, "owner", {"cancel_reason": "Клиент не пришёл"})
    x = oth_storage.record_of(conn, mine)
    assert x and orders.get_card(conn, mine)["webmim_number"] == "7002 О" and orders.get_card(conn, x)["webmim_number"] == "7002"
    sheet.flush(conn, box, fake, NOW)
    assert fake.rows and all(r["Списание"] is False for r in fake.rows.values())
    plan = km_mark.preview(conn, "7002")
    assert plan["mark"] == [] and sorted(o["id"] for o in plan["skip"]) == sorted([mine, x]) and plan["missing"] == []
    assert dict(plan["stages"]) == {orders.stage_name(conn, "cancel"): 1, orders.stage_name(conn, "oth"): 1}
    with pytest.raises(orders.OrderError):
        km_mark.apply(conn, [o["id"] for o in plan["mark"]], "2026-10-23", "2026-10-23T12:30:00", "owner")
    assert km_mark.apply(conn, [mine, x], "2026-10-23", "2026-10-23T12:30:00", "owner") == {"marked": 0, "skipped": 2, "kept": 0, "unsold": 2}
    sheet.flush(conn, box, fake, LATER)
    assert all(r["Списание"] is False for r in fake.rows.values())


def test_the_preview_shows_what_is_not_marked_by_stage(tmp_path):
    app = make_app(tmp_path, NOW=APP_NOW)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-11-20T10:00:00")
    one, new = blank(conn, "5001"), blank(conn, "5001 О", code="cancel")
    client = app.test_client()
    tok = login(client)
    page = post(client, "/orders/km-mark", tok, numbers="5001").get_data(as_text=True)
    assert "Будет отмечено: 1" in page and 'name="order" value="%d"' % new not in page
    assert "Не отмечаем (шины не проданы): <b>1</b>" in page and "не отмечаем: этап" in page and "data-km-chips" in page
