"""«Организация → Сообщения» (team_chat, routes_team; ТЗ №82): personal chats of any roles, groups made by the administrators (members added
and removed, a channel where only the administrators write, a mute), the chats «Администраторы ↔ точка» made by themselves; a point never
sees another point's chat nor the personal chats of others; the unread counters, the link «№ заказа», the files, the journal."""
from __future__ import annotations

from datetime import datetime

from panel_helpers import login, make_app, post
from tires_sync import orders, store, team_chat as tc, users

NOW = "2026-12-10T12:00:00"
PASSWORD = "пароль-для-теста-1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 9, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    alpha = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    beta = conn.execute("INSERT INTO point (name) VALUES ('Бета')").lastrowid
    users.add_user(conn, "zaman", PASSWORD, NOW, role="partner", display_name="Заман")
    users.add_user(conn, "lena", PASSWORD, NOW, role="chats", display_name="Лена")
    users.add_user(conn, "ivan", PASSWORD, NOW, role="viewer", display_name="Иван")
    users.add_user(conn, "pa", PASSWORD, NOW, role="point", point_id=alpha, display_name="Точка А")
    users.add_user(conn, "pb", PASSWORD, NOW, role="point", point_id=beta, display_name="Точка Б")
    users.add_user(conn, "buyer", PASSWORD, NOW, role="client", display_name="Покупатель")
    conn.commit()
    return app, client, tok, conn, alpha, beta


def as_user(app, conn, login_):
    other = app.test_client()
    with other.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = login_, store.get_session_epoch(conn, login_), "tok"
    return other


def chat_id(resp) -> int:
    assert resp.status_code == 302, resp.status_code
    return int(resp.headers["Location"].split("/team/")[1].split("#")[0])


def test_direct_chat_between_office_and_point(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    lena = as_user(app, conn, "lena")
    cid = chat_id(post(lena, "/team/direct", tok, login="pa"))
    assert chat_id(post(lena, "/team/direct", tok, login="pa")) == cid                  # found again, never twice
    assert post(lena, "/team/%d/send" % cid, tok, body="Привет, точка").status_code == 302
    pa = as_user(app, conn, "pa")
    page = pa.get("/team/%d" % cid).get_data(as_text=True)
    assert "Привет, точка" in page and "Лена" in page
    assert post(pa, "/team/%d/send" % cid, tok, body="Принято").status_code == 302
    # the others never see it: the owner, another point
    assert owner.get("/team/%d" % cid).status_code == 404
    assert as_user(app, conn, "pb").get("/team/%d" % cid).status_code == 404
    assert post(as_user(app, conn, "pb"), "/team/%d/send" % cid, tok, body="чужое").status_code == 404
    assert "Принято" in lena.get("/team/%d" % cid).get_data(as_text=True)


def test_client_never_in_chats(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    assert "buyer" not in [p["login"] for p in tc.people(conn, "owner")]
    resp = post(owner, "/team/direct", tok, login="buyer")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/team")
    assert as_user(app, conn, "buyer").get("/team").status_code == 403


def test_group_made_by_admin_only(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    lena = as_user(app, conn, "lena")
    post(lena, "/team/group", tok, title="Свои", members=["pa"])
    assert conn.execute("SELECT COUNT(*) FROM team_chat WHERE kind = 'group'").fetchone()[0] == 0     # not an administrator of the chats
    cid = chat_id(post(owner, "/team/group", tok, title="Склад", members=["lena", "pa"]))
    assert set(tc.members(conn, tc.chat(conn, cid), "owner")) == {"owner", "lena", "pa"}
    assert post(lena, "/team/%d/send" % cid, tok, body="Всем привет").status_code == 302
    assert "Всем привет" in as_user(app, conn, "pa").get("/team/%d" % cid).get_data(as_text=True)
    assert as_user(app, conn, "pb").get("/team/%d" % cid).status_code == 404
    # a member who is not an administrator manages nothing
    post(lena, "/team/%d/members/add" % cid, tok, members=["pb"])
    post(lena, "/team/%d/mute" % cid, tok, login="pa", hours="forever")
    assert not tc.is_member(conn, tc.chat(conn, cid), "pb", "owner") and tc.muted_until(conn, cid, "pa", NOW) == ""


def test_channel_only_admins_write(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    cid = chat_id(post(owner, "/team/group", tok, title="Новости", members=["zaman", "lena", "pa"], admins_only="1"))
    assert post(owner, "/team/%d/send" % cid, tok, body="Новость дня").status_code == 302
    assert post(as_user(app, conn, "zaman"), "/team/%d/send" % cid, tok, body="От партнёра").status_code == 302     # the partner holds «team»
    lena = as_user(app, conn, "lena")
    post(lena, "/team/%d/send" % cid, tok, body="Можно вопрос?")
    bodies = [r[0] for r in conn.execute("SELECT body FROM team_message WHERE chat_id = ?", (cid,))]
    assert bodies == ["Новость дня", "От партнёра"]
    page = lena.get("/team/%d" % cid).get_data(as_text=True)
    assert "Новость дня" in page and "пишут только администраторы" in page and 'name="body"' not in page


def test_mute_reads_never_writes_and_ends(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    cid = chat_id(post(owner, "/team/group", tok, title="Смена", members=["lena"]))
    post(owner, "/team/%d/mute" % cid, tok, login="lena", hours="1")
    lena = as_user(app, conn, "lena")
    resp = post(lena, "/team/%d/send" % cid, tok, body="Пишу")
    assert resp.status_code == 302 and conn.execute("SELECT COUNT(*) FROM team_message").fetchone()[0] == 0
    post(owner, "/team/%d/send" % cid, tok, body="Читай")
    page = lena.get("/team/%d" % cid).get_data(as_text=True)
    assert "Читай" in page and "Вам нельзя писать" in page
    assert tc.can_write(conn, tc.chat(conn, cid), "lena", "owner", "2026-12-10T13:00:01")            # an hour later: writes again
    post(owner, "/team/%d/mute" % cid, tok, login="lena", hours="forever")
    assert not tc.can_write(conn, tc.chat(conn, cid), "lena", "owner", "2030-01-01T00:00:00")
    post(owner, "/team/%d/mute" % cid, tok, login="lena", hours="")
    assert post(lena, "/team/%d/send" % cid, tok, body="Снова пишу").status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM team_message WHERE author = 'lena'").fetchone()[0] == 1
    actions = [r[0] for r in conn.execute("SELECT action FROM team_log WHERE chat_id = ? ORDER BY id", (cid,))]
    assert actions == ["created", "added", "muted", "muted", "unmuted"]
    assert post(owner, "/team/%d/mute" % cid, tok, login="owner", hours="1").status_code == 302      # never oneself
    assert tc.muted_until(conn, cid, "owner", NOW) == ""


def test_remove_member_and_journal(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    cid = chat_id(post(owner, "/team/group", tok, title="Проект", members=["lena", "pa"]))
    post(owner, "/team/%d/send" % cid, tok, body="Секрет группы")
    post(owner, "/team/%d/members/remove" % cid, tok, login="pa")
    pa = as_user(app, conn, "pa")
    assert pa.get("/team/%d" % cid).status_code == 404
    assert "Проект" not in pa.get("/team").get_data(as_text=True)
    post(owner, "/team/%d/members/add" % cid, tok, members=["pa", "pb"])
    assert "Секрет группы" in pa.get("/team/%d" % cid).get_data(as_text=True)
    post(as_user(app, conn, "lena"), "/team/%d/members/remove" % cid, tok, login="lena")             # leaves by itself
    assert not tc.is_member(conn, tc.chat(conn, cid), "lena", "owner")
    page = owner.get("/team/%d" % cid).get_data(as_text=True)
    assert "Журнал" in page and "удалил(а) из чата Точка А" in page and "вышел(вышла) из чата" in page
    log = [(r[0], r[1], r[2]) for r in conn.execute("SELECT author, action, target FROM team_log WHERE chat_id = ? ORDER BY id", (cid,))]
    assert ("owner", "removed", "pa") in log and ("owner", "added", "pb") in log and ("lena", "left", "") in log


def test_point_chats_made_by_themselves(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    owner.get("/team")
    rows = {r[1]: r[0] for r in conn.execute("SELECT id, point_id FROM team_chat WHERE kind = 'point'")}
    assert set(rows) == {alpha, beta}
    owner.get("/team")
    assert conn.execute("SELECT COUNT(*) FROM team_chat WHERE kind = 'point'").fetchone()[0] == 2     # never twice
    a_chat = rows[alpha]
    assert set(tc.members(conn, tc.chat(conn, a_chat), "owner")) == {"owner", "zaman", "pa"}
    pa, pb = as_user(app, conn, "pa"), as_user(app, conn, "pb")
    assert post(owner, "/team/%d/send" % a_chat, tok, body="Альфа, привет").status_code == 302
    assert "Альфа, привет" in pa.get("/team/%d" % a_chat).get_data(as_text=True)
    assert pb.get("/team/%d" % a_chat).status_code == 404                                              # another point's chat
    listing = pb.get("/team").get_data(as_text=True)
    assert 'data-chat="%d"' % rows[beta] in listing and 'data-chat="%d"' % a_chat not in listing
    assert as_user(app, conn, "lena").get("/team/%d" % a_chat).status_code == 404                      # the chats manager: no right «team»
    post(owner, "/team/%d/members/remove" % a_chat, tok, login="pa")                                    # its members are counted, kept
    assert tc.is_member(conn, tc.chat(conn, a_chat), "pa", "owner")
    post(owner, "/team/%d/mute" % a_chat, tok, login="pa", hours="24")                                  # a mute there: yes
    assert post(pa, "/team/%d/send" % a_chat, tok, body="Мы тут").status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM team_message WHERE author = 'pa'").fetchone()[0] == 0
    assert post(pa, "/team/%d/mute" % a_chat, tok, login="owner", hours="24").status_code == 302      # a point never mutes
    assert tc.muted_until(conn, a_chat, "owner", NOW) == ""


def test_unread_counters_and_feed(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    lena = as_user(app, conn, "lena")
    cid = chat_id(post(owner, "/team/direct", tok, login="lena"))
    post(owner, "/team/%d/send" % cid, tok, body="Первое")
    post(owner, "/team/%d/send" % cid, tok, body="Второе")
    assert tc.unread(conn, "lena", "owner") == {cid: 2} and tc.unread(conn, "owner", "owner") == {}
    page = lena.get("/tasks").get_data(as_text=True)
    assert "data-team-count" in page
    feed = lena.get("/tasks/feed").get_json()
    assert feed["team"] == 2
    keys = [i["key"] for i in feed["items"] if i["key"].startswith("team-")]
    assert len(keys) == 2 and all(i["href"] == "/team/%d" % cid for i in feed["items"] if i["key"].startswith("team-"))
    data = lena.get("/team/%d/messages?after=0" % cid).get_json()                     # not seen: the counter stays
    assert data["total"] == 2 and "Второе" in data["html"]
    lena.get("/team/%d/messages?after=0&seen=1" % cid)
    assert tc.unread(conn, "lena", "owner") == {}
    post(owner, "/team/%d/send" % cid, tok, body="Третье")
    lena.get("/team/%d" % cid)                                                       # opening the chat reads it
    assert tc.unread(conn, "lena", "owner") == {}
    pa_chat = chat_id(post(owner, "/team/direct", tok, login="pa"))
    post(owner, "/team/%d/send" % pa_chat, tok, body="Точке")
    point_feed = as_user(app, conn, "pa").get("/my-point/feed").get_json()
    assert point_feed["team"] == 1 and any(i["key"].startswith("team-") for i in point_feed["items"])


def test_order_number_becomes_link(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    card = orders.create_card(conn, {"client_name": "Пётр", "client_phone": "+79001112233", "point_id": ""}, NOW, "owner")
    conn.execute("UPDATE order_card SET webmim_number = '5551234' WHERE id = ?", (card,))
    conn.commit()
    cid = chat_id(post(owner, "/team/direct", tok, login="lena"))
    post(owner, "/team/%d/send" % cid, tok, body="Глянь № 5551234 и №%d, а №999999 нет. <b>жирно</b>" % card)
    page = as_user(app, conn, "lena").get("/team/%d" % cid).get_data(as_text=True)
    assert page.count('href="/orders/%d"' % card) == 2
    assert "№999999" in page and 'href="/orders/999999"' not in page
    assert "&lt;b&gt;жирно&lt;/b&gt;" in page and "<b>жирно</b>" not in page


def test_files_only_for_members(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    cid = chat_id(post(owner, "/team/direct", tok, login="lena"))
    import io
    resp = owner.post("/team/%d/send" % cid, data={"csrf": tok, "body": "", "file": (io.BytesIO(PNG), "фото.png")},
                      content_type="multipart/form-data")
    assert resp.status_code == 302
    file_id = conn.execute("SELECT file_id FROM team_message").fetchone()[0]
    got = as_user(app, conn, "lena").get("/team/file/%d" % file_id)
    assert got.status_code == 200 and got.mimetype == "image/png" and got.headers["X-Content-Type-Options"] == "nosniff"
    assert as_user(app, conn, "pa").get("/team/file/%d" % file_id).status_code == 404
    bad = owner.post("/team/%d/send" % cid, data={"csrf": tok, "body": "", "file": (io.BytesIO(b"<script>"), "x.html")},
                     content_type="multipart/form-data", headers={"X-Requested-With": "fetch"})
    assert bad.status_code == 400 and "только картинка" in bad.get_json()["error"]


def test_rights_of_sections(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    cid = chat_id(post(owner, "/team/group", tok, title="Все", members=["ivan", "lena"]))
    ivan = as_user(app, conn, "ivan")                                                  # the observer: reads, never writes
    assert ivan.get("/team/%d" % cid).status_code == 200
    assert post(ivan, "/team/%d/send" % cid, tok, body="Привет").status_code == 403
    assert post(ivan, "/team/direct", tok, login="lena").status_code == 403
    pa = as_user(app, conn, "pa")
    page = pa.get("/team").get_data(as_text=True)
    assert 'href="/team"' in page and "Новая группа" not in page
    assert post(pa, "/team/group", tok, title="Точки", members=["pb"]).status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM team_chat WHERE kind = 'group'").fetchone()[0] == 1
    assert "Новая группа" in owner.get("/team").get_data(as_text=True)
    assert "Сообщения" in users.SECTIONS.values() and "team" in users.MATRIX["partner"]["rights"]
    assert "team" not in users.MATRIX["chats"]["rights"] and "team" not in users.MATRIX["client"]["sections"]


def test_removed_user_leaves_chats(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    cid = chat_id(post(owner, "/team/direct", tok, login="lena"))
    post(owner, "/team/%d/send" % cid, tok, body="Старое")
    users.remove_user(conn, "lena", NOW)
    conn.commit()
    users.add_user(conn, "lena", PASSWORD, NOW, role="chats")                          # a new person of the old login
    conn.commit()
    assert tc.visible(conn, "lena", "owner") == []
    assert as_user(app, conn, "lena").get("/team/%d" % cid).status_code == 404
    assert chat_id(post(owner, "/team/direct", tok, login="lena")) != cid


def test_admins_never_muted_nor_removed_by_each_other(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    cid = chat_id(post(owner, "/team/group", tok, title="Офис", members=["zaman", "lena"]))
    zaman = as_user(app, conn, "zaman")
    post(zaman, "/team/%d/mute" % cid, tok, login="owner", hours="forever")
    post(zaman, "/team/%d/members/remove" % cid, tok, login="owner")
    assert tc.muted_until(conn, cid, "owner", NOW) == "" and tc.is_member(conn, tc.chat(conn, cid), "owner", "owner")
    post(zaman, "/team/%d/mute" % cid, tok, login="lena", hours="forever")              # a member who is not an administrator: yes
    post(zaman, "/team/%d/members/remove" % cid, tok, login="lena")
    post(owner, "/team/%d/send" % cid, tok, body="Пока Лены нет")
    post(owner, "/team/%d/members/add" % cid, tok, members=["lena"])
    assert tc.can_write(conn, tc.chat(conn, cid), "lena", "owner", NOW)                  # added again: the old mute is gone
    assert tc.unread(conn, "lena", "owner") == {}                                         # the history is not «unread»


def test_working_as_point_is_that_point(tmp_path):
    app, owner, tok, conn, alpha, beta = setup(tmp_path)
    owner.get("/team")
    chats = {r[1]: r[0] for r in conn.execute("SELECT id, point_id FROM team_chat WHERE kind = 'point'")}
    zaman = as_user(app, conn, "zaman")
    with zaman.session_transaction() as session:
        session["as_point"] = alpha
    assert zaman.get("/team/%d" % chats[alpha]).status_code == 200
    assert zaman.get("/team/%d" % chats[beta]).status_code == 404                        # not more than the point
    assert post(zaman, "/team/group", tok, title="Как точка", members=["pa"]).status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM team_chat WHERE kind = 'group'").fetchone()[0] == 0


def test_own_point_role_never_holds_team_right(tmp_path):
    from tires_sync import roles
    assert "team" not in roles.cap("point", {"team": 2}, ["team", "send"])["rights"]
    assert "team" in roles.cap("partner", {"team": 2}, ["team"])["rights"]
