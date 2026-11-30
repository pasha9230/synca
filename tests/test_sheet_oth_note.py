"""The owner 28.11: «Примечание» of the client's row when a part of its tyres was sold from «На ОТХ» says «N шт продали с ОТХ, осталось M
шт». It is only APPENDED after what is in the cell (« · »): a note typed by hand is never written over nor emptied; a later count replaces
the panel's own earlier note only. Made-up data only."""
from __future__ import annotations

import json

from cryptography.fernet import Fernet

from test_order_sheet import FakeScript, SECRET, URL, placed, turn_on
from test_sheet_resync import SyncScript, panel_says
from test_webmim_create import NOW, db
from tires_sync import order_sheet as sheet
from tires_sync.secretbox import SecretBox

OTH_SPLIT = True
LATER = "2026-10-23T12:30:00"
ONE = "1 шт продали с ОТХ, осталось 3 шт"
TWO = "2 шт продали с ОТХ, осталось 2 шт"


def setup(tmp_path, fake):
    conn = db(tmp_path)
    box = SecretBox(Fernet.generate_key())
    turn_on(conn, box)
    a, b = placed(conn), placed(conn, client_name="Пётр")
    sheet.flush(conn, box, fake, NOW)
    first = lambda o: sorted(m for m in fake.rows if m.startswith("tires:%d:" % o))[0]
    return conn, a, b, first(a), first(b)


def failing(conn, cid):
    return conn.execute("SELECT failing FROM sheet_order WHERE order_id = ?", (cid,)).fetchone()[0]


def test_the_note_is_appended_after_the_owners_text_and_never_erases_it(tmp_path, monkeypatch):
    fake = SyncScript()
    conn, a, b, row_a, row_b = setup(tmp_path, fake)
    fake.rows[row_a]["Примечание"] = "текст владельца"                       # typed by hand
    before = {k: v for k, v in fake.rows[row_a].items() if k != "Примечание"}
    panel_says(monkeypatch, {row_a: {sheet.NOTE_FLAG: True, "Примечание": ONE}, row_b: {sheet.NOTE_FLAG: True, "Примечание": ONE}})
    sheet.send_order(conn, a, URL, SECRET, fake, LATER)
    sheet.send_order(conn, b, URL, SECRET, fake, LATER)
    # было: «Примечание» = «текст владельца»; стало: «текст владельца · 1 шт продали с ОТХ, осталось 3 шт»
    assert fake.rows[row_a]["Примечание"] == "текст владельца · " + ONE
    assert fake.rows[row_b]["Примечание"] == ONE                                # an empty cell gets the note alone
    assert {k: v for k, v in fake.rows[row_a].items() if k != "Примечание"} == before    # nothing else touched
    sent = [r for p in fake.data_posts() for r in p["rows"] if r.get("sync")]
    assert sent and all(r["fields"] == {} and "extra" not in r and r["note"] == ONE for r in sent)
    posts = len(fake.data_posts())
    assert sheet.send_order(conn, a, URL, SECRET, fake, LATER) == "нечего отправлять" and len(fake.data_posts()) == posts   # sent once
    panel_says(monkeypatch, {row_a: {sheet.NOTE_FLAG: True, "Примечание": TWO}})
    sheet.send_order(conn, a, URL, SECRET, fake, LATER)
    assert fake.rows[row_a]["Примечание"] == "текст владельца · " + TWO        # the panel's own part replaced, the owner's kept
    fake.rows[row_a]["Примечание"] = "владелец переписал"                       # the owner removed the panel's part by hand
    panel_says(monkeypatch, {row_a: {sheet.NOTE_FLAG: True, "Примечание": "3 шт продали с ОТХ, осталось 1 шт"}})
    sheet.send_order(conn, a, URL, SECRET, fake, LATER)
    assert fake.rows[row_a]["Примечание"] == "владелец переписал · 3 шт продали с ОТХ, осталось 1 шт"
    assert failing(conn, a) == 0


def test_no_note_without_a_sale_from_oth(tmp_path):
    fake = SyncScript()
    conn, a, _b, row_a, _ = setup(tmp_path, fake)
    fake.rows[row_a]["Примечание"] = "текст владельца"
    posts = len(fake.data_posts())
    sheet.send_order(conn, a, URL, SECRET, fake, LATER)
    assert fake.rows[row_a]["Примечание"] == "текст владельца" and len(fake.data_posts()) == posts


def test_a_script_before_28_11_writes_nothing_and_is_not_retried(tmp_path, monkeypatch):
    fake = FakeScript()
    conn, a, _b, row_a, _ = setup(tmp_path, fake)
    fake.rows[row_a]["Примечание"] = "текст владельца"
    panel_says(monkeypatch, {row_a: {sheet.NOTE_FLAG: True, "Примечание": ONE}})
    sheet.send_order(conn, a, URL, SECRET, fake, LATER)
    assert fake.rows[row_a]["Примечание"] == "текст владельца" and failing(conn, a) == 0
    written = json.loads(conn.execute("SELECT rows FROM sheet_order WHERE order_id = ?", (a,)).fetchone()[0])
    assert sheet.OTH_NOTE_SENT not in written[row_a]


def test_the_count_of_a_partial_sale_from_oth(tmp_path):
    """The real count (oth_sold_note): the point sold 1 of 4 from the record of the client's order — «1 шт продали…, осталось 3 шт»."""
    from test_oth_point_sale import sell
    from test_oth_storage import split
    from test_order_reserve import db as order_db
    conn = order_db(tmp_path)
    cid, x = split(conn)
    assert sheet.oth_sold_note(conn, cid) == ""
    sell(conn, x, qty=1)
    assert sheet.oth_sold_note(conn, cid) == ONE
    sell(conn, x, qty=1)
    assert sheet.oth_sold_note(conn, cid) == TWO
