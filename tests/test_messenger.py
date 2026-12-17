"""«Чаты → Точки / Клиенты B2B» and the window «Офис» of a point and of a B2B client (messenger, routes_messenger; макет 4, 2026-12-17):
one dialog per point and per client; a point / a client sees only its own (404 for another's file, 403 for the office's pages); the order
in a message only of the other side, never a price; the unread; the task «Ответить» after 15 working minutes; the keeping; «Команда»
without the points' chats."""
from __future__ import annotations

import io
from datetime import datetime

from panel_helpers import login, make_app, post
from tires_sync import messenger as ms, orders, store, tasks, users

NOW = "2026-12-17T10:00:00"
PASSWORD = "пароль-для-теста-1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 17, 10, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    alpha = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    beta = conn.execute("INSERT INTO point (name) VALUES ('Бета')").lastrowid
    users.add_user(conn, "lena", PASSWORD, NOW, role="chats", display_name="Лена")
    users.add_user(conn, "ivan", PASSWORD, NOW, role="viewer", display_name="Иван")
    users.add_user(conn, "pa", PASSWORD, NOW, role="point", point_id=alpha, display_name="Мастер Илья")
    users.add_user(conn, "pb", PASSWORD, NOW, role="point", point_id=beta, display_name="Точка Б")
    users.add_user(conn, "shop1", PASSWORD, NOW, role="client", display_name="Шиномонтаж Один")
    users.add_user(conn, "shop2", PASSWORD, NOW, role="client", display_name="Шиномонтаж Два")
    conn.commit()
    return app, client, tok, conn, alpha, beta


def as_user(app, conn, login_):
    other = app.test_client()
    with other.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = login_, store.get_session_epoch(conn, login_), "tok"
    return other


def card(conn, point_id=None, number=""):
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    phone = "+7900111%04d" % conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    cid = orders.create_card(conn, {"client_name": "Пётр", "client_phone": phone, "point_id": str(point_id or "")}, NOW, "owner")
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, supplier_price, sale_unit) VALUES (?, 'g1', 'Ikon 205/55 R16', 4, 4321.5, 6789.5)", (cid,))
    if number:
        conn.execute("UPDATE order_card SET webmim_number = ? WHERE id = ?", (number, cid))
    conn.commit()
    return cid


def chat_of_point(conn, point_id):
    return ms.point_chat(conn, point_id, NOW)


def test_point_and_office_talk(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    pa = as_user(app, conn, "pa")
    page = pa.get("/my-point").get_data(as_text=True)
    assert 'data-msgr-dock="/my-point/messenger"' in page                           # the icon at the bottom left
    assert post(pa, "/my-point/messenger/send", "tok", body="Клиент не пришёл").status_code == 302
    row = chat_of_point(conn, alpha)
    assert row["wait_since"]
    lena = as_user(app, conn, "lena")
    listed = lena.get("/chats/points").get_data(as_text=True)
    assert "Точка «Альфа»" in listed and "Клиент не пришёл" in listed and "ждёт ответа" in listed
    assert ms.office_counts(conn, "lena", NOW)["point"] == 1
    assert "Клиенты B2B" in lena.get("/chats").get_data(as_text=True)                # the tabs on the Avito page too
    assert post(lena, "/chats/m/%d/send" % row["id"], "tok", body="Держим до завтра").status_code == 302
    row = chat_of_point(conn, alpha)
    assert row["wait_since"] == "" and row["responsible"] == "lena"
    assert "Держим до завтра" in pa.get("/my-point/messenger").get_data(as_text=True)
    # the other point never sees it
    pb = as_user(app, conn, "pb")
    assert "Держим до завтра" not in pb.get("/my-point/messenger").get_data(as_text=True)
    assert pb.get("/chats/m/%d" % row["id"]).status_code == 403
    assert pa.get("/chats/points").status_code == 403
    # the viewer reads, never writes
    ivan = as_user(app, conn, "ivan")
    assert ivan.get("/chats/m/%d" % row["id"]).status_code == 200
    assert post(ivan, "/chats/m/%d/send" % row["id"], "tok", body="x").status_code == 403


def test_point_feed_and_bell(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    row = chat_of_point(conn, alpha)
    post(owner, "/chats/m/%d/send" % row["id"], tok, body="Шины приедут завтра")
    pa = as_user(app, conn, "pa")
    feed = pa.get("/my-point/feed").get_json()
    assert any(i["key"].startswith("msgr-") for i in feed["items"])
    assert pa.get("/my-point/messenger/messages?after=2147483647").get_json()["unread"] == 1
    bell = pa.get("/alerts/feed").get_json()
    assert any(i["title"] == "Сообщение от офиса" for i in bell["items"])
    post(pa, "/my-point/messenger/send", "tok", body="Ок")
    office_bell = owner.get("/alerts/feed").get_json()
    assert any("Альфа" in i["title"] for i in office_bell["items"])


def test_client_dialog_isolated(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    s1, s2 = as_user(app, conn, "shop1"), as_user(app, conn, "shop2")
    assert 'class="mg-dock" href="/shop?chat=1#mg-chat"' in s1.get("/shop").get_data(as_text=True)    # a plain link: no script on the catalog
    resp = s1.post("/shop/messenger/send", data={"csrf": "tok", "body": "Счёт готов?", "file": (io.BytesIO(PNG), "фото.png")},
                   content_type="multipart/form-data")
    assert resp.status_code == 302
    file_id = conn.execute("SELECT file_id FROM team_message WHERE file_id IS NOT NULL").fetchone()[0]
    assert s1.get("/shop/messenger/file/%d" % file_id).status_code == 200
    assert s2.get("/shop/messenger/file/%d" % file_id).status_code == 404                # another client's file
    assert as_user(app, conn, "pa").get("/my-point/messenger/file/%d" % file_id).status_code == 404
    assert "Счёт готов?" not in s2.get("/shop/messenger").get_data(as_text=True)
    assert s1.get("/chats/clients").status_code == 403
    listed = owner.get("/chats/clients").get_data(as_text=True)
    assert "Шиномонтаж Один" in listed and "Шиномонтаж Два" in listed               # every client, written or not
    assert owner.get("/chats/m/file/%d" % file_id).status_code == 200
    # a file that is not a picture nor a PDF
    bad = s1.post("/shop/messenger/send", data={"csrf": "tok", "body": "", "file": (io.BytesIO(b"<script>"), "x.html")},
                  content_type="multipart/form-data", headers={"X-Requested-With": "fetch"})
    assert bad.status_code == 400 and "PDF" in bad.get_json()["error"]


def test_csrf_needed(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    pa = as_user(app, conn, "pa")
    assert pa.post("/my-point/messenger/send", data={"body": "без ключа"}).status_code == 400
    assert pa.post("/my-point/messenger/send", data={"body": "чужой", "csrf": "wrong"}).status_code == 400


def test_order_card_only_own_no_price(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    mine, other = card(conn, alpha, "5550001"), card(conn, beta, "5550002")
    s_order = card(conn, None, "5550003")
    conn.execute("INSERT INTO shop_order (order_id, login, created_at) VALUES (?, 'shop1', ?)", (s_order, NOW))
    conn.commit()
    pa = as_user(app, conn, "pa")
    bad = pa.post("/my-point/messenger/send", data={"csrf": "tok", "body": "глянь", "order": "5550002"}, headers={"X-Requested-With": "fetch"})
    assert bad.status_code == 400
    assert pa.post("/my-point/messenger/send", data={"csrf": "tok", "body": "", "order": "5550001"}).status_code == 302
    page = owner.get("/chats/m/%d" % chat_of_point(conn, alpha)["id"]).get_data(as_text=True)
    assert "Заказ №5550001" in page and "Ikon 205/55 R16 ×4" in page and "4321" not in page and "6789" not in page
    s1 = as_user(app, conn, "shop1")
    row = ms.client_chat(conn, "shop1", NOW)
    assert post(owner, "/chats/m/%d/send" % row["id"], tok, body="Ваш заказ", order="5550003").status_code == 302
    assert post(owner, "/chats/m/%d/send" % row["id"], tok, body="Не ваш", order="5550001").status_code == 302       # refused (flash)
    shown = s1.get("/shop/messenger").get_data(as_text=True)
    assert "Заказ №5550003" in shown and "/shop/orders/%d" % s_order in shown and "Не ваш" not in shown
    assert "4321" not in shown and "6789" not in shown
    assert "5550002" not in shown


def test_answer_due_working_time():
    # the hours of the answers: 10–18 by default (the owner 2026-12-17)
    assert ms.answer_due("2026-12-17T10:00:00") == datetime(2026, 12, 17, 10, 15)
    assert ms.answer_due("2026-12-17T07:30:00") == datetime(2026, 12, 17, 10, 15)
    assert ms.answer_due("2026-12-17T17:55:00") == datetime(2026, 12, 18, 10, 10)
    assert ms.answer_due("2026-12-17T19:00:00") == datetime(2026, 12, 18, 10, 15)
    assert ms.answer_due("2026-12-17T08:00:00", 9, 21) == datetime(2026, 12, 17, 9, 15)
    assert ms.answer_due("2026-12-17T23:50:00", 0, 24) == datetime(2026, 12, 18, 0, 5)


def test_wait_task_and_close(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    row = chat_of_point(conn, alpha)
    ms.set_responsible(conn, row, "lena", "owner", NOW)
    ms.send(conn, ms.chat(conn, row["id"]), "pa", "them", "Помогите", NOW)
    assert ms.wait_tick(conn, "2026-12-17T10:10:00") == 0
    assert ms.wait_tick(conn, "2026-12-17T10:16:00") == 1
    assert ms.wait_tick(conn, "2026-12-17T10:30:00") == 0                            # one task per wait
    task_id = ms.chat(conn, row["id"])["wait_task"]
    task = tasks.get(conn, task_id)
    assert task["assignee"] == "lena" and "Альфа" in task["title"] and not task["done_at"]
    ms.send(conn, ms.chat(conn, row["id"]), "lena", "office", "Ответ", "2026-12-17T10:40:00")
    assert tasks.get(conn, task_id)["done_at"]
    assert ms.chat(conn, row["id"])["wait_since"] == ""


def test_keeping(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    row = chat_of_point(conn, alpha)
    with_order = card(conn, alpha, "5550009")
    old_file = ms.send(conn, row, "pa", "them", "фото", "2026-12-01T10:00:00", filename="a.png", data=PNG)
    old_text = ms.send(conn, ms.chat(conn, row["id"]), "pa", "them", "давно", "2026-09-01T10:00:00")
    kept = ms.send(conn, ms.chat(conn, row["id"]), "pa", "them", "с заказом", "2026-09-01T10:00:00", order="5550009")
    fresh = ms.send(conn, ms.chat(conn, row["id"]), "pa", "them", "свежее", "2026-12-16T10:00:00", filename="b.png", data=PNG)
    got = ms.clean(conn, NOW)
    assert got == {"files": 1, "messages": 1}
    ids = {r[0] for r in conn.execute("SELECT id FROM team_message")}
    assert old_text not in ids and kept in ids and fresh in ids and old_file in ids
    page = owner.get("/chats/m/%d" % row["id"]).get_data(as_text=True)
    assert "файл удалён по сроку" in page
    file_id = conn.execute("SELECT file_id FROM team_message WHERE id = ?", (old_file,)).fetchone()[0]
    assert owner.get("/chats/m/file/%d" % file_id).status_code == 404
    assert with_order


def test_team_is_staff_only(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    row = chat_of_point(conn, alpha)
    resp = owner.get("/team/%d" % row["id"])
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/chats/m/%d" % row["id"])
    page = owner.get("/team").get_data(as_text=True)
    assert "Команда" in page and "Администраторы ↔" not in page
    assert "pa" not in [p["login"] for p in __import__("tires_sync.team_chat", fromlist=["x"]).people(conn, "owner")]


def test_b2b_client_point_has_no_point_dialog(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    conn.execute("INSERT INTO b2b_point (login, point_id, created_at, author) VALUES ('shop1', ?, ?, 'owner')", (beta, NOW))
    conn.commit()
    assert ms.point_chat(conn, beta, NOW) is None
    listed = owner.get("/chats/points").get_data(as_text=True)
    assert "Альфа" in listed and "Точка «Бета»" not in listed
    # an order at the client's pickup point is the client's own
    at_pickup = card(conn, beta, "5550010")
    assert ms.own_order(conn, ms.client_chat(conn, "shop1", NOW), at_pickup)
    assert not ms.own_order(conn, ms.client_chat(conn, "shop2", NOW), at_pickup)


def test_client_window_scripts_allowed(tmp_path):
    """The client's strict CSP: no outside pictures, our own messenger.js let in where the icon or the dialog is."""
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    s1 = as_user(app, conn, "shop1")
    csp = s1.get("/shop/messenger").headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "default-src 'none'" in csp
    shop = s1.get("/shop").get_data(as_text=True)                # the catalog: the icon is a plain link, never our script
    assert "messenger.js" not in shop and "data-msgr-dock" not in shop and 'href="/shop?chat=1#mg-chat"' in shop
    assert "messenger.js" in s1.get("/shop/messenger").get_data(as_text=True)


def test_working_as_point_writes_as_that_point(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    users.add_user(conn, "zaman", PASSWORD, NOW, role="partner", display_name="Заман")
    conn.commit()
    zaman = as_user(app, conn, "zaman")
    with zaman.session_transaction() as session:
        session["as_point"] = beta
    assert post(zaman, "/my-point/messenger/send", "tok", body="За точку Бета").status_code == 302
    assert ms.chat(conn, chat_of_point(conn, beta)["id"])["wait_since"]
    assert "За точку Бета" not in as_user(app, conn, "pa").get("/my-point/messenger").get_data(as_text=True)


def test_reset_responsible_moves_task_to_default(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    row = chat_of_point(conn, alpha)
    ms.set_responsible(conn, row, "lena", "owner", NOW)
    ms.send(conn, ms.chat(conn, row["id"]), "pa", "them", "Помогите", NOW)
    ms.wait_tick(conn, "2026-12-17T10:20:00")
    row = ms.chat(conn, row["id"])
    ms.set_responsible(conn, row, "", "owner", NOW)
    assert tasks.get(conn, row["wait_task"])["assignee"] == ms.default_responsible(conn, row)
