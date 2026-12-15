"""«Финансы → Получено на карту → Получатели денег» (the owner 2026-12-12): every participant in «Кто получил» (people, points, B2B
partners), one name never twice (the main login of the shared password and the person's own user), the old rows counted as the receiver
they belong to, the list changed by the administrator (a name, hidden, merged, the wallet of ДДС)."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from panel_helpers import login, make_app, post

from tires_sync import finance, finance_ledger, finance_recipients as fr, finance_split, orders, store, users

NOW = "2026-12-12T12:00:00"
MAIN = "owner"


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    return conn


def people(conn):
    """The main login shown as «Пётр» (its name set long ago) and the same person's own panel user «Пётр» — the duplicate of 12.12."""
    users.set_main_name(conn, "Пётр", NOW, "t")
    users.add_user(conn, "petr", "длинный-пароль-1", NOW, role="owner", display_name="Пётр")
    users.add_user(conn, "anna", "длинный-пароль-1", NOW, role="chats", display_name="Анна")
    conn.execute("INSERT INTO point (name) VALUES ('Юнона')")
    conn.execute("INSERT INTO point (name) VALUES ('B2B: Шиномонтаж')")
    conn.execute("INSERT INTO point (name) VALUES ('Янино')")
    ids = {r[1]: r[0] for r in conn.execute("SELECT id, name FROM point")}
    users.add_user(conn, "yunona", "длинный-пароль-1", NOW, role="point", point_id=ids["Юнона"], display_name="Ольга")
    conn.execute("INSERT INTO b2b_point (login, point_id, created_at, author) VALUES ('shop1', ?, ?, 't')", (ids["B2B: Шиномонтаж"], NOW))
    conn.commit()
    return ids


def test_the_list_has_everybody_and_petr_once(tmp_path):
    conn = db(tmp_path)
    ids = people(conn)
    shown = fr.choices(conn, MAIN)
    labels = [o["label"] for o in shown]
    assert labels.count("Пётр") == 1                                             # the duplicate is gone
    keys = {o["login"] for o in shown}
    assert "petr" in keys and MAIN not in keys                                    # the person's own user is chosen, the shared login merged
    assert {"anna", "yunona", "point:%d" % ids["B2B: Шиномонтаж"], "point:%d" % ids["Янино"]} <= keys
    assert "point:%d" % ids["Юнона"] not in keys                                   # the point has its manager: listed by him
    items = {i["key"]: i for i in fr.listing(conn, MAIN)}
    assert items[MAIN]["auto"] and items[MAIN]["merged_into"] == "petr"
    assert items["point:%d" % ids["B2B: Шиномонтаж"]]["kind"] == "b2b"
    assert items["yunona"]["note"] == "точка «Юнона»"


def test_old_rows_of_the_duplicate_count_as_the_right_receiver(tmp_path):
    """Было: записи «owner» (общий вход «Пётр») — «Не указан» в ДДС и мимо «На руках». Стало: они — записи «petr», его кошелёк."""
    conn = db(tmp_path)
    people(conn)
    mid = finance_split.add_member(conn, "Пётр", "partner", NOW, "t")
    conn.execute("UPDATE split_member SET logins = ? WHERE id = ?", (json.dumps(["petr"]), mid))
    staff = {MAIN, "petr", "anna"}
    names = fr.label_fn(conn, MAIN)
    old = finance.add_receipt(conn, "2026-12-05", MAIN, "1000", "", "", NOW, "t", staff, names)["id"]
    finance.add_receipt(conn, "2026-12-06", "petr", "500", "", "", NOW, "t", staff, names)
    conn.commit()
    assert names(MAIN) == "Пётр"
    rows = finance.list_receipts(conn, "2026-12-01", "2026-12-31", fr.group_keys(conn, MAIN, "petr"))
    assert sorted(r["amount"] for r in rows) == [500.0, 1000.0]                     # the filter «Пётр» shows both
    assert conn.execute("SELECT receiver FROM finance_card_receipt WHERE id = ?", (old,)).fetchone()[0] == MAIN   # the row is not rewritten
    ledger = {r["receiver"]: r["to"] for r in finance_ledger.entries(conn, "2026-12-01", "2026-12-31") if r["src"] == "receipt"}
    assert ledger == {MAIN: "m:%d" % mid, "petr": "m:%d" % mid}                    # ДДС: both into Пётр's wallet
    anna = finance.add_receipt(conn, "2026-12-07", "anna", "10", "", "", NOW, "t", staff, names)["id"]
    assert next(r["to"] for r in finance_ledger.entries(conn, "2026-12-01", "2026-12-31") if r["src"] == "receipt" and r["id"] == anna) \
        == finance_ledger.NONE                                                      # not bound: «Не указан», as before


def test_an_own_binding_of_the_merged_login_stays_first(tmp_path):
    """The shared login already counted for another participant: nothing that was counted moves."""
    conn = db(tmp_path)
    people(conn)
    rc = fr.context(conn, MAIN)
    assert fr.wallet_for(MAIN, {MAIN: 7, "petr": 3}, rc["kept"], rc["resolved"]) == "m:7"


def test_two_active_users_of_one_name_are_both_kept(tmp_path):
    conn = db(tmp_path)
    users.add_user(conn, "ivan1", "длинный-пароль-1", NOW, role="chats", display_name="Иван")
    users.add_user(conn, "ivan2", "длинный-пароль-1", NOW, role="partner", display_name="Иван")
    labels = sorted(o["label"] for o in fr.choices(conn, MAIN))
    assert "Иван (ivan1)" in labels and "Иван (ivan2)" in labels


def test_rename_hide_merge_wallet_add_remove(tmp_path):
    conn = db(tmp_path)
    ids = people(conn)
    mid = finance_split.add_member(conn, "Боря", "holder", NOW, "t")
    b2b = "point:%d" % ids["B2B: Шиномонтаж"]
    yanino = "point:%d" % ids["Янино"]
    changed = fr.save(conn, [{"key": "anna", "name": "Анна (карта Сбер)", "wallet": "m:%d" % mid},
                             {"key": b2b, "wallet": finance_ledger.COMMON},
                             {"key": yanino, "hidden": True}], MAIN, NOW, "t")
    conn.commit()
    assert changed == 3
    names = fr.label_fn(conn, MAIN)
    assert names("anna") == "Анна (карта Сбер)" and users.person_name(conn, "anna") == "Анна"   # the person's name elsewhere stays
    assert "anna" in json.loads(conn.execute("SELECT logins FROM split_member WHERE id = ?", (mid,)).fetchone()[0])
    assert fr.bound_wallet(conn, b2b) == finance_ledger.COMMON
    assert yanino not in {o["login"] for o in fr.choices(conn, MAIN)}
    assert yanino in {o["login"] for o in fr.every(conn, MAIN)}
    texts = [e["text"] for e in finance.list_events(conn) if e["kind"] == "recipient"]
    assert any("Анна (карта Сбер)" in t and "Боря — свои" in t for t in texts)
    # «Разъединить» the automatic merge: the shared login is listed again, for good
    fr.save(conn, [{"key": MAIN, "merged_into": ""}], MAIN, NOW, "t")
    assert [o["label"] for o in fr.choices(conn, MAIN)].count("Пётр") == 2
    fr.save(conn, [{"key": MAIN, "merged_into": "petr"}], MAIN, NOW, "t")
    assert [o["label"] for o in fr.choices(conn, MAIN)].count("Пётр") == 1
    key = fr.add(conn, "Касса офиса", finance_ledger.COMMON, NOW, "t")
    assert key == "r:1" and fr.bound_wallet(conn, key) == finance_ledger.COMMON
    with pytest.raises(fr.RecipientError):
        fr.add(conn, "касса  офиса", "", NOW, "t")
    finance.add_receipt(conn, "2026-12-07", key, "300", "", "", NOW, "t", {key}, names)
    assert fr.remove(conn, key, NOW, "t") == "hidden"                              # it has a row: hidden, the row stays
    other = fr.add(conn, "Ошибка", "", NOW, "t")
    assert fr.remove(conn, other, NOW, "t") == "deleted"
    with pytest.raises(fr.RecipientError):
        fr.save(conn, [{"key": "anna", "wallet": "supplier"}], MAIN, NOW, "t")


def test_hand_of_the_split_counts_the_merged_rows(tmp_path):
    """«На руках»: a receiver bound to «Общая касса» is on nobody's hands and not «не привязан» either."""
    conn = db(tmp_path)
    ids = people(conn)
    mid = finance_split.add_member(conn, "Пётр", "partner", NOW, "t")
    conn.execute("UPDATE split_member SET logins = ? WHERE id = ?", (json.dumps(["petr"]), mid))
    b2b = "point:%d" % ids["B2B: Шиномонтаж"]
    fr.save(conn, [{"key": b2b, "wallet": finance_ledger.COMMON}], MAIN, NOW, "t")
    rc = fr.context(conn, MAIN)
    owner = {"petr": mid}
    assert fr.member_of(MAIN, owner, rc["kept"], rc["resolved"]) == mid
    assert fr.member_of(b2b, owner, rc["kept"], rc["resolved"]) == "elsewhere"
    assert fr.member_of("anna", owner, rc["kept"], rc["resolved"]) is None


# --- the page ------------------------------------------------------------------------------------------------------------------------

def app_of(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 12, 9, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    return app, conn


def test_the_page_shows_petr_once_and_the_owner_changes_the_list(tmp_path):
    app, conn = app_of(tmp_path)
    people(conn)
    client = app.test_client()
    tok = login(client)
    html = client.get("/finance/money/card").get_data(as_text=True)
    select = html.split('name="receiver"')[1].split("</select>")[0]
    assert select.count(">Пётр<") == 1 and "B2B: Шиномонтаж" in select and "Ольга" in select
    assert "data-recipients-link" in html                                       # the block lives in «ДДС → Кошельки» (2026-12-14)
    html = client.get("/finance/money/dds?v=opens").get_data(as_text=True)
    assert "data-recipients" in html and "Сохранить всё" in html
    r = post(client, "/finance/card/recipients/add", tok, name="Карта Ивана", wallet="")
    assert r.status_code == 302 and "r:1" in {o["login"] for o in fr.choices(conn, MAIN)}
    partner = app.test_client()
    users.add_user(conn, "partner1", "длинный-пароль-1", NOW, role="partner")
    with partner.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "partner1", store.get_session_epoch(conn, "partner1"), "tok"
    assert post(partner, "/finance/card/recipients/add", "tok", name="Чужой").status_code == 403   # the partner looks only
    assert "Менять получателей может администратор" in partner.get("/finance/money/dds?v=opens").get_data(as_text=True)
