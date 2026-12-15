"""«Аналитика → Финансы» (the owner 2026-11-30, stage 1): «Расходы» and «Получено на карту» with the order's comment and «Предоплата»;
the owner and the partner only."""
from __future__ import annotations

from datetime import datetime

import pytest
from panel_helpers import login, make_app, post

from tires_sync import finance, orders, store, users

NOW = "2026-11-30T12:00:00"
STAFF = {"owner", "anna"}


def names(login):
    return {"owner": "Владелец", "anna": "Анна"}.get(login, login)


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    return conn


# --- «Расходы» -----------------------------------------------------------------------------------------------------------------------

def test_expenses_add_change_delete_softly_with_the_journal_and_totals(tmp_path):
    conn = db(tmp_path)
    a = finance.add_expense(conn, "2026-11-05", "Сервер VPS", "1 400", "", NOW, "owner")
    b = finance.add_expense(conn, "2026-11-10", "  Своя   статья ", "500,50", "реклама", NOW, "owner")
    finance.add_expense(conn, "2026-11-12", "Сервер VPS", "100", "", NOW, "owner")
    finance.add_expense(conn, "2026-10-31", "Домен", "300", "", NOW, "owner")              # out of the period
    conn.commit()
    assert "Своя статья" in finance.articles(conn) and finance.articles(conn)[:7] == list(finance.DEFAULT_ARTICLES)
    rows = finance.list_expenses(conn, "2026-11-01", "2026-11-30")
    assert [r["amount"] for r in rows] == [100.0, 500.5, 1400.0]
    totals = {t["name"]: (t["count"], t["amount"]) for t in finance.totals_by(rows, "article")}
    assert totals == {"Сервер VPS": (2, 1500.0), "Своя статья": (1, 500.5)}
    assert [r["id"] for r in finance.list_expenses(conn, "2026-11-01", "2026-11-30", "Своя статья")] == [b]
    assert finance.update_expense(conn, a, "2026-11-05", "Сервер VPS", "1500", "", NOW, "owner") is True
    assert finance.update_expense(conn, a, "2026-11-05", "Сервер VPS", "1500", "", NOW, "owner") is False
    finance.delete_expense(conn, b, NOW, "owner")
    conn.commit()
    assert {r["id"] for r in finance.list_expenses(conn, "2026-11-01", "2026-11-30")} == {a, 3}
    assert conn.execute("SELECT deleted_by FROM finance_expense WHERE id = ?", (b,)).fetchone()[0] == "owner"   # kept, marked
    assert "Своя статья" in finance.articles(conn)                                        # typed once: stays in the list
    texts = [e["text"] for e in finance.list_events(conn)]
    assert any(t.startswith("Расход удалён") for t in texts) and any("было" in t and "1 400 ₽" in t and "1 500 ₽" in t for t in texts)
    for bad in (dict(day="30.11.2026"), dict(article=" "), dict(amount="0"), dict(amount="-5"), dict(amount="много")):
        args = dict(day="2026-11-30", article="Домен", amount="10")
        args.update(bad)
        with pytest.raises(finance.FinanceError):
            finance.add_expense(conn, args["day"], args["article"], args["amount"], "", NOW, "owner")
    with pytest.raises(finance.FinanceError):
        finance.delete_expense(conn, b, NOW, "owner")                                     # deleted already


# --- «Получено на карту» ------------------------------------------------------------------------------------------------------------

def card(conn, cid):
    return orders.get_card(conn, cid)


def test_a_receipt_without_an_order_touches_no_order(tmp_path):
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="Иван", comment="Звонить после 18"), NOW, "o")
    got = finance.add_receipt(conn, "2026-11-30", "anna", "3000", "", "", NOW, "owner", STAFF, names)
    conn.commit()
    assert got["id"] and finance.order_total(conn, cid) == 0
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"], c["comment"]) == (0, 0, "Звонить после 18")
    with pytest.raises(finance.FinanceError, match="Кто получил"):
        finance.add_receipt(conn, "2026-11-30", "chuzhoy", "3000", "", "", NOW, "owner", STAFF, names)
    with pytest.raises(finance.FinanceError, match="Заказа №999"):
        finance.add_receipt(conn, "2026-11-30", "anna", "3000", "999", "", NOW, "owner", STAFF, names)


def test_a_receipt_with_an_order_writes_paid_once_ticks_prepay_and_sums(tmp_path):
    """Было: комментарий «Звонить после 18», предоплаты нет. Стало после 3000 ₽: «Звонить после 18\\nОплачено», «Предоплата» 3000;
    после ещё 2000 ₽: «Оплачено» один раз, 5000; удалили запись на 3000: 2000, «Оплачено» осталось; удалили и вторую: предоплаты нет."""
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="Иван", comment="Звонить после 18"), NOW, "o")
    first = finance.add_receipt(conn, "2026-11-29", "anna", "3000", "№%d" % cid, "перевод", NOW, "owner", STAFF, names)
    conn.commit()
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"], c["comment"]) == (1, 3000.0, "Звонить после 18\nОплачено")
    texts = [e["text"] for e in orders.list_events(conn, cid)]
    assert any(t.startswith("Получено на карту: 3 000 ₽ (Анна, 29.11.2026)") for t in texts)
    assert "Предоплата: да" in texts and "Сумма предоплаты: 3000" in texts
    second = finance.add_receipt(conn, "2026-11-30", "owner", "2000", str(cid), "", NOW, "owner", STAFF, names)
    conn.commit()
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"]) == (1, 5000.0) and c["comment"].count("Оплачено") == 1
    info = finance.card_info(conn, cid)
    assert info["total"] == 5000.0 and not info["mismatch"] and [r["amount"] for r in info["rows"]] == [3000.0, 2000.0]
    finance.delete_receipt(conn, first["id"], NOW, "owner", names)
    conn.commit()
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"], c["comment"]) == (1, 2000.0, "Звонить после 18\nОплачено")
    finance.delete_receipt(conn, second["id"], NOW, "owner", names)
    conn.commit()
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"], c["comment"]) == (0, 0, "Звонить после 18\nОплачено")
    assert finance.card_info(conn, cid) is None


def test_paid_is_never_added_twice_nor_over_the_limit(tmp_path):
    conn = db(tmp_path)
    there = orders.create_card(conn, dict(client_name="А", comment="клиент: оплачено переводом"), NOW, "o")
    unpaid = orders.create_card(conn, dict(client_name="Б", client_phone="+7 900 000 00 02", comment="не оплачено"), NOW, "o")
    full = orders.create_card(conn, dict(client_name="В", client_phone="+7 900 000 00 03", comment="x" * orders.MAX_COMMENT), NOW, "o")
    for cid in (there, unpaid, full):
        finance.add_receipt(conn, "2026-11-30", "anna", "100", str(cid), "", NOW, "owner", STAFF, names)
    conn.commit()
    assert card(conn, there)["comment"] == "клиент: оплачено переводом"
    assert card(conn, unpaid)["comment"] == "не оплачено\nОплачено"
    assert card(conn, full)["comment"] == "x" * orders.MAX_COMMENT and card(conn, full)["prepay_amount"] == 100.0
    assert any("не дописано" in e["text"] for e in orders.list_events(conn, full))


def test_an_own_prepay_sum_is_never_overwritten_and_the_difference_shows(tmp_path):
    """Было: «Предоплата» 1500 ₽ вписана менеджером. Стало после 3000 ₽ на карту: 1500 ₽ осталось, расхождение видно."""
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="Иван", prepay="1", prepay_amount="1500"), NOW, "o")
    got = finance.add_receipt(conn, "2026-11-30", "anna", "3000", str(cid), "", NOW, "owner", STAFF, names)
    conn.commit()
    assert got["own"] is True
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"]) == (1, 1500.0)
    info = finance.card_info(conn, cid)
    assert info["mismatch"] and (info["prepay"], info["total"]) == (1500.0, 3000.0)
    assert finance.list_receipts(conn, "2026-11-01", "2026-11-30")[0]["mismatch"] is True
    finance.delete_receipt(conn, got["id"], NOW, "owner", names)                         # its own sum stays after the delete too
    conn.commit()
    assert (card(conn, cid)["prepay"], card(conn, cid)["prepay_amount"]) == (1, 1500.0)


def test_an_own_sum_equal_to_the_receipts_is_still_own(tmp_path):
    """Было: менеджер вписал 1500 ₽. На карту пришло 1500 (ничего не меняется), запись удалили: 1500 и галочка остаются;
    новая запись 2000: 1500 остаётся, расхождение видно."""
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="Иван", prepay="1", prepay_amount="1500"), NOW, "o")
    got = finance.add_receipt(conn, "2026-11-30", "anna", "1500", str(cid), "", NOW, "owner", STAFF, names)
    finance.delete_receipt(conn, got["id"], NOW, "owner", names)
    conn.commit()
    assert (card(conn, cid)["prepay"], card(conn, cid)["prepay_amount"]) == (1, 1500.0)
    assert finance.add_receipt(conn, "2026-11-30", "anna", "2000", str(cid), "", NOW, "owner", STAFF, names)["own"] is True
    assert card(conn, cid)["prepay_amount"] == 1500.0 and finance.card_info(conn, cid)["mismatch"]


def test_a_sum_changed_by_hand_after_a_receipt_becomes_own(tmp_path):
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="Иван"), NOW, "o")
    finance.add_receipt(conn, "2026-11-30", "anna", "3000", str(cid), "", NOW, "owner", STAFF, names)
    orders.update_card(conn, cid, {"prepay_amount": "3500"}, NOW, "o")
    got = finance.add_receipt(conn, "2026-11-30", "anna", "2000", str(cid), "", NOW, "owner", STAFF, names)
    conn.commit()
    assert got["own"] is True and card(conn, cid)["prepay_amount"] == 3500.0


def test_the_full_comment_note_is_written_once(tmp_path):
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="В", comment="x" * orders.MAX_COMMENT), NOW, "o")
    for _ in range(2):
        finance.add_receipt(conn, "2026-11-30", "anna", "100", str(cid), "", NOW, "owner", STAFF, names)
    conn.commit()
    assert sum("не дописано" in e["text"] for e in orders.list_events(conn, cid)) == 1
    assert card(conn, cid)["prepay_amount"] == 200.0


def test_a_sum_without_the_tick_is_own_and_gets_the_tick(tmp_path):
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="Иван", prepay_amount="700"), NOW, "o")
    finance.add_receipt(conn, "2026-11-30", "anna", "700", str(cid), "", NOW, "owner", STAFF, names)
    conn.commit()
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"]) == (1, 700.0) and not finance.card_info(conn, cid)["mismatch"]


def test_the_prepay_tick_alone_makes_no_receipt(tmp_path):
    conn = db(tmp_path)
    cid = orders.create_card(conn, dict(client_name="Иван"), NOW, "o")
    orders.update_card(conn, cid, {"prepay": "1", "prepay_amount": "2000"}, NOW, "o")
    assert conn.execute("SELECT COUNT(*) FROM finance_card_receipt").fetchone()[0] == 0
    assert finance.card_info(conn, cid) is None


def test_moving_a_receipt_to_another_order_follows_both(tmp_path):
    conn = db(tmp_path)
    one = orders.create_card(conn, dict(client_name="А", client_phone="+7 900 000 00 01"), NOW, "o")
    two = orders.create_card(conn, dict(client_name="Б", client_phone="+7 900 000 00 02"), NOW, "o")
    got = finance.add_receipt(conn, "2026-11-30", "anna", "1000", str(one), "", NOW, "owner", STAFF, names)
    conn.commit()
    finance.update_receipt(conn, got["id"], "2026-11-30", "anna", "1200", str(two), "", NOW, "owner", STAFF, names)
    conn.commit()
    assert (card(conn, one)["prepay"], card(conn, one)["prepay_amount"]) == (0, 0)
    assert (card(conn, two)["prepay"], card(conn, two)["prepay_amount"], card(conn, two)["comment"]) == (1, 1200.0, "Оплачено")
    assert card(conn, one)["comment"] == "Оплачено"                                      # nothing erased


# --- the pages and the rights ------------------------------------------------------------------------------------------------------

def app_of(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 11, 30, 9, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    return app, conn


def as_user(app, conn, login_name, role, point_id=None):
    users.add_user(conn, login_name, "длинный-пароль-1", "2026-11-01T10:00:00", role=role, point_id=point_id)
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = login_name, store.get_session_epoch(conn, login_name), "tok"
    return client


def test_only_the_owner_and_the_partner_see_and_change_it(tmp_path):
    app, conn = app_of(tmp_path)
    owner = app.test_client()
    login(owner)
    assert 'href="/finance"' in owner.get("/orders").get_data(as_text=True)
    assert owner.get("/finance").status_code == 200 and owner.get("/finance/money/card").status_code == 200
    partner = as_user(app, conn, "partner1", "partner")
    assert 'href="/finance"' in partner.get("/orders").get_data(as_text=True)
    r = post(partner, "/finance/expense", "tok", day="2026-11-30", article="Домен", amount="300", comment="")
    assert r.status_code == 302 and finance.list_expenses(conn, "2026-11-01", "2026-11-30")[0]["author"] == "partner1"
    conn.execute("INSERT INTO point (name) VALUES ('Т1')")
    conn.commit()
    point_id = conn.execute("SELECT id FROM point").fetchone()[0]
    for login_name, role, pid in (("chats1", "chats", None), ("viewer1", "viewer", None), ("point1", "point", point_id)):
        other = as_user(app, conn, login_name, role, pid)
        assert other.get("/finance").status_code == 403 and other.get("/finance/money/card").status_code == 403
        assert post(other, "/finance/expense", "tok", day="2026-11-30", article="Домен", amount="1").status_code == 403
        assert post(other, "/finance/card", "tok", day="2026-11-30", receiver="owner", amount="1").status_code == 403
        assert post(other, "/finance/expense/1/delete", "tok").status_code == 403
        page = other.get("/whats-new").get_data(as_text=True)
        assert 'href="/finance"' not in page
    assert len(finance.list_expenses(conn, "2026-11-01", "2026-11-30")) == 1


def test_the_pages_write_and_the_card_shows_the_receipt(tmp_path):
    app, conn = app_of(tmp_path)
    client = app.test_client()
    tok = login(client)
    cid = orders.create_card(conn, dict(client_name="Иван"), NOW, "o")
    post(client, "/finance/expense", tok, day="2026-11-30", article="Своя", amount="250", comment="тест")
    html = client.get("/finance").get_data(as_text=True)
    assert "Своя" in html and "250" in html and 'value="Сервер VPS"' in html
    eid = finance.list_expenses(conn, "2026-11-01", "2026-11-30")[0]["id"]
    assert 'name="id" value="%d"' % eid in client.get("/finance?edit=%d" % eid).get_data(as_text=True)
    post(client, "/finance/expense", tok, id=str(eid), day="2026-11-30", article="Своя", amount="260", comment="тест")
    assert finance.get_expense(conn, eid)["amount"] == 260.0
    post(client, "/finance/expense/%d/delete" % eid, tok)
    assert finance.list_expenses(conn, "2026-11-01", "2026-11-30") == []
    found = client.get("/finance/money/card?q=Иван").get_data(as_text=True)
    assert "order=%d" % cid in found
    assert 'value="%d"' % cid in client.get("/finance/money/card?order=%d" % cid).get_data(as_text=True)
    r = post(client, "/finance/card", tok, day="2026-11-30", receiver="owner", amount="4000", order=str(cid), comment="")
    assert r.status_code == 302
    c = card(conn, cid)
    assert (c["prepay"], c["prepay_amount"], c["comment"]) == (1, 4000.0, "Оплачено")
    page = client.get("/orders/%d?tab=main" % cid).get_data(as_text=True)
    assert "data-card-receipts" in page and "/finance/card?" in page and "data-card-mismatch" not in page
    assert "Получено на карту" in client.get("/finance/money/card").get_data(as_text=True)
    bad = post(client, "/finance/card", tok, day="2026-11-30", receiver="nobody", amount="1", order="", comment="")
    assert bad.status_code == 302 and "Кто получил" in client.get(bad.headers["Location"]).get_data(as_text=True)
