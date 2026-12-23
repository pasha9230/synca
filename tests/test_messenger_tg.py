"""«Чаты → Точки / Клиенты B2B», доработки 2026-12-17: the window of a B2B client drawn by the server («?chat=1», no script), the hours of the
answers and the phone for the urgent («Настройки чата», the administrator only), the task «Ответить» only in those hours, the tabs above the
chats; Telegram: the news of a new message to the dialog's responsible and the answer from there (a reply or «Ответить»), only from the
bound private chat of a person who may write in «Чаты»."""
from __future__ import annotations

import json
from datetime import datetime

from panel_helpers import login, make_app, post
from tires_sync import connections, messenger as ms, messenger_tg as mt, order_notify, store, users
from tires_sync.secretbox import create_key_file, load_box

NOW = "2026-12-17T11:00:00"
PASSWORD = "пароль-для-теста-1"
TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUV"
LENA_TG = "7001"


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 17, 11, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    alpha = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    users.add_user(conn, "lena", PASSWORD, NOW, role="chats", display_name="Лена")
    users.add_user(conn, "ivan", PASSWORD, NOW, role="viewer", display_name="Иван")
    users.add_user(conn, "pa", PASSWORD, NOW, role="point", point_id=alpha, display_name="Мастер Илья")
    users.add_user(conn, "shop1", PASSWORD, NOW, role="client", display_name="Шиномонтаж Один")
    conn.commit()
    return app, client, tok, conn, alpha


def as_user(app, conn, login_):
    other = app.test_client()
    with other.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = login_, store.get_session_epoch(conn, login_), "tok"
    return other


# ---- the client's window without a script -----------------------------------------------------------------------------------------------

def test_client_window_drawn_by_server(tmp_path):
    app, owner, tok, conn, alpha = setup(tmp_path)
    row = ms.client_chat(conn, "shop1", NOW)
    post(owner, "/chats/m/%d/send" % row["id"], tok, body="Счёт выставлен")
    s1 = as_user(app, conn, "shop1")
    plain = s1.get("/shop").get_data(as_text=True)
    assert 'id="mg-chat"' not in plain and ">1<" in plain                           # closed: the icon with the unread digit
    resp = s1.get("/shop?q=205&chat=1")
    page = resp.get_data(as_text=True)
    assert 'id="mg-chat"' in page and "Счёт выставлен" in page and "<script" not in page.split('id="mg-chat"')[1].split("</div>\n")[0]
    csp = s1.get("/shop/orders?chat=1").headers["Content-Security-Policy"]                  # the pages: the chat's script only (2026-12-18)
    assert "script-src 'nonce-" in csp and "'self'" not in csp.split("script-src")[1].split(";")[0]
    assert 'href="/shop/messenger"' in page and "Развернуть" in page                  # «Развернуть» — the page of the dialog
    assert 'name="back" value="/shop?q=205"' in page
    assert ms.unread_for(conn, row, "shop1", "office", NOW) == 0                      # the opened window reads them
    got = s1.post("/shop/messenger/send", data={"csrf": "tok", "body": "Спасибо", "back": "/shop?q=205"})
    assert got.status_code == 302 and got.headers["Location"].endswith("/shop?q=205&chat=1#mg-chat")
    for bad in ("//evil.example.com/x", "https://evil.example.com/shop", "/shopping", "/my-point"):
        got = s1.post("/shop/messenger/send", data={"csrf": "tok", "body": "ещё", "back": bad})
        assert got.headers["Location"].endswith("/shop/messenger#m%d" % conn.execute("SELECT MAX(id) FROM team_message").fetchone()[0])


def test_point_window_on_the_right_with_expand(tmp_path):
    app, owner, tok, conn, alpha = setup(tmp_path)
    page = as_user(app, conn, "pa").get("/my-point").get_data(as_text=True)
    assert 'data-msgr-dock="/my-point/messenger"' in page and "Развернуть" in page and 'class="mg-pop-big" href="/my-point/messenger"' in page


def test_hours_and_urgent_phone(tmp_path):
    app, owner, tok, conn, alpha = setup(tmp_path)
    pa = as_user(app, conn, "pa")
    page = pa.get("/my-point/messenger").get_data(as_text=True)
    assert "Отвечаем с 10 до 18." in page and "Срочно" not in page                   # no phone anywhere: no line of it
    store.set_state(conn, "shop.support_phone", "+7 900 000-00-01")
    page = pa.get("/my-point/messenger").get_data(as_text=True)
    assert "Срочно — звоните менеджеру" in page and "tel:+79000000001" in page       # the phone of «B2B → Настройки»
    lena = as_user(app, conn, "lena")
    assert post(lena, "/chats/settings", "tok", **{"from": "9", "to": "20", "phone": "", "tg": "1"}).status_code == 403
    assert post(owner, "/chats/settings", tok, **{"from": "9", "to": "20", "phone": "+7 900 000-00-02"}).status_code == 302
    found = ms.settings(conn)
    assert found == {"from": 9, "to": 20, "phone": "+7 900 000-00-02", "tg": False}
    page = as_user(app, conn, "shop1").get("/shop/messenger").get_data(as_text=True)
    assert "Отвечаем с 9 до 20." in page and "tel:+79000000002" in page
    post(owner, "/chats/settings", tok, **{"from": "18", "to": "10"})                 # refused: nothing changes
    assert ms.settings(conn)["from"] == 9
    r = owner.post("/chats/settings", data={"csrf": tok, "from": "18", "to": "10"}, headers={"Referer": "https://evil.example.com/chats/all"})
    assert r.headers["Location"].endswith("/chats/points")                          # another site's address is never followed (audit 2026-12-23)
    r = owner.post("/chats/settings", data={"csrf": tok, "from": "18", "to": "10"}, headers={"Referer": "http://localhost/chats/all?x=1"})
    assert r.headers["Location"].endswith("/chats/all?x=1")                         # the page of the panel it came from: as before
    assert "Настройки чата" in owner.get("/chats/points").get_data(as_text=True)


def test_wait_task_only_in_hours(tmp_path):
    app, owner, tok, conn, alpha = setup(tmp_path)
    row = ms.point_chat(conn, alpha, NOW)
    ms.send(conn, row, "pa", "them", "Помогите", "2026-12-17T17:50:00")
    assert ms.wait_tick(conn, "2026-12-17T18:30:00") == 0                            # after 18:00: waits for the morning
    assert ms.wait_tick(conn, "2026-12-18T10:04:00") == 0
    assert ms.wait_tick(conn, "2026-12-18T10:06:00") == 1                            # 10 of the evening + 5 minutes of the morning


def test_tabs_above_the_chats(tmp_path):
    app, owner, tok, conn, alpha = setup(tmp_path)
    for path in ("/chats", "/chats/points", "/chats/bot"):
        page = owner.get(path).get_data(as_text=True)
        assert page.index('class="mg-tabs"') < page.index("layout"), path


# ---- Telegram ---------------------------------------------------------------------------------------------------------------------------

class FakeTg:
    def __init__(self):
        self.calls, self.updates, self.next_id = [], [], 500

    def __call__(self, method, url, headers, body):
        name = url.rsplit("/", 1)[-1].split("?")[0]
        data = json.loads(body.decode("utf-8")) if body else {}
        self.calls.append((name, data))
        if name == "sendMessage":
            self.next_id += 1
            return 200, {}, json.dumps({"ok": True, "result": {"message_id": self.next_id}}).encode()
        if name == "getUpdates":
            got, self.updates = self.updates, []
            return 200, {}, json.dumps({"ok": True, "result": got}).encode()
        return 200, {}, b'{"ok": true, "result": true}'

    def sent(self):
        return [d for n, d in self.calls if n == "sendMessage"]


def tg_setup(tmp_path):
    app, owner, tok, conn, alpha = setup(tmp_path)
    key = tmp_path / "secret.key"
    create_key_file(key)
    box = load_box(key)
    connections.set_secret(conn, box, "telegram", 0, "bot_token", TOKEN, NOW, "o")
    order_notify.set_user_chat(conn, "lena", LENA_TG, NOW, "o")
    conn.commit()
    row = ms.point_chat(conn, alpha, NOW)
    ms.set_responsible(conn, row, "lena", "owner", NOW)
    return app, owner, conn, box, ms.chat(conn, row["id"])


def msg(update_id, chat, text, reply_to=0, from_id=None):
    m = {"message_id": 9000 + update_id, "chat": {"id": int(chat), "type": "private"}, "from": {"id": int(from_id or chat)}, "text": text}
    if reply_to:
        m["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": update_id, "message": m}


def test_news_and_answer_by_reply(tmp_path):
    app, owner, conn, box, row = tg_setup(tmp_path)
    http = FakeTg()
    assert mt.notify_tick(conn, box, NOW, http) == 0                                 # the first look only remembers where it is
    ms.send(conn, row, "pa", "them", "Клиент не пришёл", NOW)
    ms.send(conn, ms.chat(conn, row["id"]), "pa", "them", "Что делаем?", NOW)
    assert mt.notify_tick(conn, box, NOW, http) == 1
    sent = http.sent()[-1]
    assert sent["chat_id"] == LENA_TG and "Точка «Альфа»" in sent["text"] and "Что делаем?" in sent["text"] and "и ещё 1" in sent["text"]
    assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "msgr:%d" % row["id"]
    assert mt.notify_tick(conn, box, NOW, http) == 0                                 # once
    news_id = http.next_id
    http.updates = [msg(1, LENA_TG, "Держим до завтра", reply_to=news_id), msg(2, "8888", "Чужой ответ", reply_to=news_id),
                    msg(3, LENA_TG, "просто текст")]
    assert mt.poll_tick(conn, box, NOW, http) == 1
    texts = [r[0] for r in conn.execute("SELECT body FROM team_message WHERE chat_id = ? AND side = 'office'", (row["id"],))]
    assert texts == ["Держим до завтра"]
    assert conn.execute("SELECT author FROM team_message WHERE body = 'Держим до завтра'").fetchone()[0] == "lena"
    assert ms.chat(conn, row["id"])["wait_since"] == ""                               # the answer ends the wait
    assert any("Отправлено" in d["text"] for d in http.sent())
    assert "8888" in mt.seen(conn)                                                    # «Получить chat id» still sees who wrote
    assert [n for n, d in http.calls if n == "getUpdates"][-1:] == ["getUpdates"]
    http.updates = []
    mt.poll_tick(conn, box, NOW, http)
    assert [d for n, d in http.calls if n == "getUpdates"][-1]["offset"] == 4         # confirmed


def test_answer_by_button_and_rights(tmp_path):
    app, owner, conn, box, row = tg_setup(tmp_path)
    http = FakeTg()
    mt.notify_tick(conn, box, NOW, http)
    ms.send(conn, row, "pa", "them", "Вопрос", NOW)
    mt.notify_tick(conn, box, NOW, http)
    news_id = http.next_id
    press = {"update_id": 10, "callback_query": {"id": "q1", "data": "msgr:%d" % row["id"], "from": {"id": int(LENA_TG)},
                                                 "message": {"message_id": news_id, "chat": {"id": int(LENA_TG), "type": "private"}}}}
    forged = {"update_id": 11, "callback_query": {"id": "q2", "data": "msgr:%d" % (row["id"] + 50), "from": {"id": int(LENA_TG)},
                                                  "message": {"message_id": news_id, "chat": {"id": int(LENA_TG), "type": "private"}}}}
    http.updates = [forged, press, msg(12, LENA_TG, "Шины приедут завтра")]
    assert mt.poll_tick(conn, box, NOW, http) == 3
    assert [r[0] for r in conn.execute("SELECT body FROM team_message WHERE side = 'office'")] == ["Шины приедут завтра"]
    assert conn.execute("SELECT COUNT(*) FROM msgr_tg_wait").fetchone()[0] == 0
    # Лена loses «Чаты: менять» (a viewer now): her reply is refused
    conn.execute("UPDATE panel_user_role SET role = 'viewer' WHERE login = 'lena'")
    conn.commit()
    http.updates = [msg(13, LENA_TG, "ещё", reply_to=news_id)]
    mt.poll_tick(conn, box, NOW, http)
    assert [r[0] for r in conn.execute("SELECT body FROM team_message WHERE side = 'office'")] == ["Шины приедут завтра"]
    assert "больше не можете" in http.sent()[-1]["text"]


def test_news_wait_for_hours_and_switch_off(tmp_path):
    app, owner, conn, box, row = tg_setup(tmp_path)
    http = FakeTg()
    mt.notify_tick(conn, box, NOW, http)
    ms.send(conn, row, "pa", "them", "Ночью", "2026-12-17T22:00:00")
    assert mt.notify_tick(conn, box, "2026-12-17T22:01:00", http) == 0                # outside the hours: waits
    assert mt.notify_tick(conn, box, "2026-12-18T10:00:00", http) == 1
    ms.save_settings(conn, 10, 18, "", False, NOW, "owner")
    ms.send(conn, ms.chat(conn, row["id"]), "pa", "them", "Ещё", NOW)
    assert mt.notify_tick(conn, box, NOW, http) == 0
    http.updates = [msg(1, LENA_TG, "ответ", reply_to=http.next_id)]
    assert mt.poll_tick(conn, box, NOW, http) == 0 and not [n for n, d in http.calls if n == "getUpdates"]


def test_group_chat_and_owner_inbox_kept(tmp_path):
    app, owner, conn, box, row = tg_setup(tmp_path)
    connections.set_config(conn, "telegram", 0, {"chat_id": "555"}, NOW, "o")
    conn.commit()
    http = FakeTg()
    mt.notify_tick(conn, box, NOW, http)
    ms.send(conn, row, "pa", "them", "Вопрос", NOW)
    mt.notify_tick(conn, box, NOW, http)
    news_id = http.next_id
    group = {"update_id": 1, "message": {"message_id": 1, "chat": {"id": int(LENA_TG), "type": "group"}, "from": {"id": 42},
                                         "text": "из группы", "reply_to_message": {"message_id": news_id}}}
    http.updates = [group, msg(2, "555", "Список задач владельца")]
    assert mt.poll_tick(conn, box, NOW, http) == 0
    assert not conn.execute("SELECT 1 FROM team_message WHERE side = 'office'").fetchone()
    kept = mt.take_kept(conn)
    assert [u["message"]["text"] for u in kept] == ["Список задач владельца"] and mt.take_kept(conn) == []


def test_switched_off_never_sends_the_past_later(tmp_path):
    app, owner, conn, box, row = tg_setup(tmp_path)
    http = FakeTg()
    mt.notify_tick(conn, box, NOW, http)
    ms.save_settings(conn, 10, 18, "", False, NOW, "owner")
    ms.send(conn, row, "pa", "them", "Пока выключено", NOW)
    mt.notify_tick(conn, box, NOW, http)
    ms.save_settings(conn, 10, 18, "", True, NOW, "owner")
    assert mt.notify_tick(conn, box, NOW, http) == 0 and not http.sent()


def test_inbox_skips_what_the_polling_read():
    from tires_sync import notify

    def update(uid, text):
        return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": 555}, "from": {"id": 555}, "text": text}}
    http = FakeTg()
    http.updates = [update(5, "уже прочитано опросом"), update(6, "новое")]
    got = notify.read_inbox(TOKEN, "555", http=http, kept=[update(5, "уже прочитано опросом")], skip_upto=5)
    assert [m["text"] for m in got["messages"]] == ["уже прочитано опросом", "новое"]


def test_photo_after_answer_button_is_not_taken(tmp_path):
    app, owner, conn, box, row = tg_setup(tmp_path)
    conn.execute("INSERT INTO msgr_tg_wait (tg_chat, chat_id, login, until) VALUES (?, ?, 'lena', '2026-12-17T11:10:00')", (LENA_TG, row["id"]))
    conn.execute("INSERT INTO msgr_tg (tg_chat, tg_msg, chat_id, login, at) VALUES (?, 1, ?, 'lena', ?)", (LENA_TG, row["id"], NOW))
    conn.commit()
    photo = {"update_id": 1, "message": {"message_id": 70, "chat": {"id": int(LENA_TG), "type": "private"}, "from": {"id": int(LENA_TG)},
                                         "photo": [{"file_id": "P"}]}}
    assert mt.take(conn, box, photo, NOW, FakeTg(), TOKEN) is False
    assert conn.execute("SELECT COUNT(*) FROM msgr_tg_wait").fetchone()[0] == 1
