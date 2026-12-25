"""«Настройки → Пользователи» (the owner 2026-12-17, the mockup 2): the journal of sign-ins and the sessions, «Завершить», three wrong
passwords → the bell, the tabs and the filters, the card, «Удалить» with the open work handed over, «Восстановить» for 30 days, never
oneself nor the last administrator, «Запасной» of the client's orders."""
from __future__ import annotations

import json
import re

import pytest

from panel_helpers import login, make_app
from tires_sync import order_points as points, orders, shop_cart, store, users, users_admin

NOW = "2026-10-07T12:00:00"
PASSWORD = "длинный-пароль-1"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def conn_of(app):
    return store.connect(app.config["DB_PATH"])


def owner_client(app):
    client = app.test_client()
    login(client)
    return client


def sign_in(app, login_, password=PASSWORD, agent=UA):
    client = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', client.get("/login").get_data(as_text=True)).group(1)
    page = client.post("/login", data={"login": login_, "password": password, "csrf": tok}, headers={"User-Agent": agent},
                       environ_base={"REMOTE_ADDR": "85.140.12.34"})
    return client, page


def test_the_address_is_partly_hidden_and_the_browser_named():
    assert users_admin.mask_ip("85.140.12.34") == "85.140.*.*"
    assert users_admin.mask_ip("::ffff:178.66.1.2") == "178.66.*.*"
    assert users_admin.mask_ip("2a02:6b8::1").endswith(":*") and users_admin.mask_ip("bad") == ""
    assert users_admin.device(UA) == "Windows · Chrome"
    assert users_admin.device("Mozilla/5.0 (Linux; Android 14) AppleWebKit Chrome/131 Mobile Safari/537.36") == "Android · Chrome"
    assert users_admin.device("") == ""


def test_a_sign_in_is_written_and_one_session_ends_by_itself(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats", display_name="Анна")
    anna, page = sign_in(app, "anna")
    assert page.status_code == 302 and anna.get("/chats").status_code == 200
    other, _ = sign_in(app, "anna", agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1")
    [row] = [r for r in users_admin.logins(conn, "anna")][:1]
    assert row["ok"] and row["ip"] == "85.140.*.*"
    live = users_admin.sessions(conn, "anna", NOW)
    assert len(live) == 2 and {s["device"] for s in live} == {"Windows · Chrome", "iPhone · Safari"}
    owner = owner_client(app)
    card = owner.get("/users/u/anna?tab=logins").get_data(as_text=True)
    assert "Windows · Chrome" in card and "85.140.*.*" in card and "Завершить все сессии" in card
    windows = next(s["sid"] for s in live if s["device"] == "Windows · Chrome")
    assert owner.post("/users/sessions/%s/end" % windows, data={"csrf": "tok", "next": "/users/u/anna?tab=logins"}).status_code == 302
    assert anna.get("/chats").status_code == 302                       # that browser signs in again
    assert other.get("/chats").status_code == 200                      # the other session lives
    owner.post("/users/anna/sessions/end", data={"csrf": "tok"})
    assert other.get("/chats").status_code == 302 and users_admin.sessions(conn, "anna", NOW) == []


def test_three_wrong_passwords_of_one_login_ring_the_administrators_bell(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats")
    for _ in range(2):
        sign_in(app, "anna", "неверный-пароль-1")
    assert not conn.execute("SELECT 1 FROM audit WHERE detail LIKE '%Неверный пароль%'").fetchone()
    sign_in(app, "anna", "неверный-пароль-1")
    sign_in(app, "anna", "неверный-пароль-1")                          # once per hour and login
    notes = conn.execute("SELECT detail FROM audit WHERE detail LIKE '%Неверный пароль%'").fetchall()
    assert len(notes) == 1 and "anna" in json.loads(notes[0][0])["text"]
    sign_in(app, "nobody", "неверный-пароль-1")
    sign_in(app, "nobody", "неверный-пароль-1")
    sign_in(app, "nobody", "неверный-пароль-1")                        # a login nobody has: only the journal
    assert len(conn.execute("SELECT detail FROM audit WHERE detail LIKE '%Неверный пароль%'").fetchall()) == 1
    page = owner_client(app).get("/users/security?failed=1").get_data(as_text=True)
    assert page.count("Неверный пароль</b>") >= 4 and "неверный-пароль" not in page


def test_the_tabs_the_filters_and_the_drivers_are_empty(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    pid = points.save_point(conn, {"name": "Гамма", "manager_name": "А", "channel": "vk"})
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats", display_name="Анна")
    users.add_user(conn, "oleg", PASSWORD, NOW, role="viewer", display_name="Олег")
    users.add_user(conn, "gamma", PASSWORD, NOW, role="point", point_id=pid)
    users.add_user(conn, "shop1", PASSWORD, NOW, role="client", display_name="Мастерская")
    sign_in(app, "anna")
    owner = owner_client(app)
    staff = owner.get("/users").get_data(as_text=True)
    assert 'data-user="anna"' in staff and 'data-user="gamma"' not in staff and 'data-user="shop1"' not in staff
    assert "Windows · Chrome" in staff and "Ответственный за заказы клиентов B2B" in staff
    assert 'data-user="gamma"' in owner.get("/users?tab=points").get_data(as_text=True)
    assert 'data-user="shop1"' in owner.get("/users?tab=clients").get_data(as_text=True)
    assert "Водитель видит только свою панель" in owner.get("/users?tab=drivers").get_data(as_text=True)    # the role came (2026-12-17)
    idle = owner.get("/users?tab=staff&status=idle").get_data(as_text=True)
    assert 'data-user="oleg"' in idle and 'data-user="anna"' not in idle
    assert 'data-user="anna"' not in owner.get("/users?tab=staff&q=олег").get_data(as_text=True)
    assert 'action="/users/invite"' in owner.get("/users?tab=invites").get_data(as_text=True)


def _work(conn, login_):
    orders.ensure_pipeline(conn, NOW)
    card = orders.create_card(conn, {"client_name": "Иван", "responsible": login_}, NOW, "owner", require_contact=False)
    conn.execute("INSERT INTO callback_task (due_at, assignee, created_at, created_by) VALUES (?,?,?,?)", (NOW, login_, NOW, "owner"))
    conn.execute("INSERT INTO avito_chat (account_id, chat_id, responsible) VALUES (1, 'c-1', ?)", (login_,))
    conn.commit()
    return card


def test_delete_hands_the_open_work_over_and_restore_brings_the_person_back_switched_off(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats", display_name="Анна")
    users.add_user(conn, "oleg", PASSWORD, NOW, role="chats", display_name="Олег")
    card = _work(conn, "anna")
    anna, _ = sign_in(app, "anna")
    owner = owner_client(app)
    page = owner.get("/users/u/anna").get_data(as_text=True)
    assert "1 заказ · 1 задача · 1 чат" in page and "Передать и удалить" in page
    owner.post("/users/anna/delete", data={"csrf": "tok", "heir": ""})
    assert users_admin.deleted_at(conn, "anna") == ""                       # nobody chosen: refused
    owner.post("/users/anna/delete", data={"csrf": "tok", "heir": "oleg"})
    assert users_admin.deleted_at(conn, "anna")
    assert orders.get_card(conn, card)["responsible"] == "oleg"
    assert conn.execute("SELECT assignee FROM callback_task").fetchone()[0] == "oleg"
    assert conn.execute("SELECT responsible FROM avito_chat").fetchone()[0] == "oleg"
    assert anna.get("/chats").status_code == 302 and sign_in(app, "anna")[1].status_code == 401
    assert 'data-user="anna"' not in owner.get("/users").get_data(as_text=True)
    assert 'data-user="anna"' in owner.get("/users?tab=deleted").get_data(as_text=True)
    assert conn.execute("SELECT 1 FROM panel_user WHERE login = 'anna'").fetchone()        # nothing erased
    owner.post("/users/anna/active", data={"csrf": "tok", "active": "1"})
    assert not users.is_active(conn, "anna")                                # «Включить» never brings a deleted one back
    owner.post("/users/anna/restore", data={"csrf": "tok"})
    assert users_admin.deleted_at(conn, "anna") == "" and not users.is_active(conn, "anna")
    assert 'data-user="anna"' in owner.get("/users").get_data(as_text=True)


def test_restore_ends_after_30_days(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "anna", PASSWORD, NOW, role="viewer")
    users_admin.delete(conn, "anna", "", "2026-09-01T10:00:00", "owner")
    with pytest.raises(users_admin.AdminError):
        users_admin.restore(conn, "anna", NOW, "owner")
    assert 'data-user="anna"' not in owner_client(app).get("/users?tab=deleted").get_data(as_text=True)


def test_never_oneself_nor_the_last_administrator_and_the_partner_only_looks(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "boss", PASSWORD, NOW, role="owner")
    users.add_user(conn, "pavel", PASSWORD, NOW, role="partner")
    with pytest.raises(users_admin.AdminError, match="последний администратор"):
        users_admin.delete(conn, "boss", "", NOW, "owner")
    with pytest.raises(users_admin.AdminError, match="Себя"):
        users_admin.delete(conn, "pavel", "", NOW, "pavel")
    users.add_user(conn, "boss2", PASSWORD, NOW, role="owner")
    users_admin.delete(conn, "boss", "", NOW, "boss2")
    assert users_admin.deleted_at(conn, "boss")
    partner = app.test_client()
    with partner.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = "pavel", store.get_session_epoch(conn, "pavel"), "tok"
    assert partner.get("/users").status_code == 200 and partner.get("/users/u/boss2").status_code == 200
    assert partner.post("/users/boss2/delete", data={"csrf": "tok"}).status_code == 403
    assert "Удалить…" not in partner.get("/users/u/boss2").get_data(as_text=True)


def test_the_backup_takes_the_orders_of_the_clients_when_the_chosen_one_is_off(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats")
    users.add_user(conn, "oleg", PASSWORD, NOW, role="chats")
    before = shop_cart.responsible(conn)
    shop_cart.set_responsible(conn, "anna", NOW, "owner")
    assert shop_cart.responsible(conn) == "anna"
    users.set_active(conn, "anna", False, NOW, "owner")
    assert shop_cart.responsible(conn) == before                           # no backup: as before
    owner_client(app).post("/users/shop-responsible/backup", data={"csrf": "tok", "login": "oleg"})
    assert shop_cart.backup_setting(conn) == "oleg" and shop_cart.responsible(conn) == "oleg"


def _defaults_of(conn, login_):
    """Анна — ответственная по умолчанию везде, где такое поле есть: общие настройки, аккаунт Авито, клиент B2B."""
    from tires_sync import connections
    for key in ("orders_default_responsible", "shop_orders_responsible", "site_callback_to"):
        conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (key, login_))
    acc = connections.create_account(conn, "Аккаунт-1", NOW, "owner")
    connections.set_config(conn, "avito", acc, {"responsible": login_, "problems_to": login_}, NOW, "owner")
    users.add_user(conn, "shop1", PASSWORD, NOW, role="client", display_name="Шиномонтаж Один")
    conn.execute("INSERT INTO b2b_client (login, manager) VALUES ('shop1', ?)", (login_,))
    conn.execute("INSERT OR REPLACE INTO app_state VALUES ('bot_to', 'oleg')")                 # somebody else's: stays
    conn.execute("INSERT OR REPLACE INTO app_state VALUES ('handoff_duty', ?)", (json.dumps({"0": login_, "1": "oleg"}),))
    conn.execute("INSERT OR REPLACE INTO app_state VALUES ('handoff_duty_today', ?)", (json.dumps({"date": "2026-10-07", "login": login_}),))
    conn.commit()
    return acc


def test_delete_hands_the_defaults_to_the_one_chosen_owner_first(tmp_path):
    from tires_sync import connections
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "boss", PASSWORD, NOW, role="owner", display_name="Босс")
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats", display_name="Анна")
    users.add_user(conn, "oleg", PASSWORD, NOW, role="chats", display_name="Олег")
    acc = _defaults_of(conn, "anna")
    card = _work(conn, "anna")
    found = [d["what"] for d in users_admin.default_roles(conn, "anna")]
    assert len(found) == 8 and "Дежурный (клиенты от точек): понедельник" in found and "Ответственный клиента «Шиномонтаж Один»" in found
    owner = owner_client(app)
    page = owner.get("/users/u/anna").get_data(as_text=True)
    assert "было → станет" in page and "Ответственный аккаунта Авито «Аккаунт-1»: Анна → Босс" in page
    assert '<option value="boss" selected>' in page                         # the owner by default
    owner.post("/users/anna/delete", data={"csrf": "tok", "heir": "oleg", "defaults_heir": ""})
    assert users_admin.deleted_at(conn, "anna") == ""                       # nobody chosen for the defaults: refused, nothing handed
    assert orders.get_card(conn, card)["responsible"] == "anna"
    owner.post("/users/anna/delete", data={"csrf": "tok", "heir": "oleg", "defaults_heir": "boss"})
    assert users_admin.deleted_at(conn, "anna")
    assert orders.get_card(conn, card)["responsible"] == "oleg"            # the open work: to its own heir
    assert users_admin.default_roles(conn, "anna") == []
    assert [store.get_state(conn, k) for k in ("orders_default_responsible", "shop_orders_responsible", "site_callback_to", "bot_to")] == [
        "boss", "boss", "boss", "oleg"]
    config = connections.get_config(conn, "avito", acc)
    assert (config["responsible"], config["problems_to"]) == ("boss", "boss")
    assert conn.execute("SELECT manager FROM b2b_client WHERE login = 'shop1'").fetchone()[0] == "boss"
    assert json.loads(store.get_state(conn, "handoff_duty")) == {"0": "boss", "1": "oleg"}
    assert json.loads(store.get_state(conn, "handoff_duty_today"))["login"] == "boss"
    assert conn.execute("SELECT 1 FROM audit WHERE action = 'defaults_handed'").fetchone()


def test_without_defaults_nothing_more_is_asked_and_an_office_only_place_refuses_a_viewer(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats")
    users.add_user(conn, "ivan", PASSWORD, NOW, role="viewer")
    assert "было → станет" not in owner_client(app).get("/users/u/ivan").get_data(as_text=True)
    users_admin.delete(conn, "ivan", "", NOW, "owner")                     # nothing on him: deleted as before
    assert users_admin.deleted_at(conn, "ivan")
    users.add_user(conn, "vera", PASSWORD, NOW, role="viewer")
    conn.execute("INSERT OR REPLACE INTO app_state VALUES ('site_callback_to', 'anna')")
    conn.commit()
    with pytest.raises(users_admin.AdminError, match="Кому идут заявки с сайта"):
        users_admin.delete(conn, "anna", "", NOW, "owner", defaults_heir="vera")
    assert users_admin.deleted_at(conn, "anna") == "" and store.get_state(conn, "site_callback_to") == "anna"


def test_three_wrong_passwords_of_the_main_login_ring_too_an_empty_login_is_the_same(tmp_path):
    """The audit 2026-12-26 (A2): the shared login has no row of panel_user, its wrong passwords were never counted."""
    app = make_app(tmp_path)
    conn = conn_of(app)
    sent = "SELECT detail FROM audit WHERE detail LIKE '%Неверный пароль%'"
    sign_in(app, "owner", "неверный-пароль-1")
    sign_in(app, "", "неверный-пароль-1")
    assert not conn.execute(sent).fetchone()
    sign_in(app, "owner", "неверный-пароль-1")
    sign_in(app, "", "неверный-пароль-1")                              # once per hour
    notes = conn.execute(sent).fetchall()
    assert len(notes) == 1
    text = json.loads(notes[0][0])["text"]
    assert "основного входа «owner»" in text and "Безопасность и входы" in text and "сбросьте" not in text


def _two_admins(conn):
    users.add_user(conn, "boss2", PASSWORD, NOW, role="owner")
    users.add_user(conn, "boss3", PASSWORD, NOW, role="owner")
    users.add_user(conn, "anna", PASSWORD, NOW, role="chats")


@pytest.mark.parametrize("how", ["off", "deleted", "lower_role", "removed_on_the_server"])
def test_the_links_given_out_by_a_dismissed_administrator_end_with_them(tmp_path, how):
    """The audit 2026-12-26 (A6): an invitation made before the dismissal let the person back in for 48 hours."""
    conn = conn_of(make_app(tmp_path))
    _two_admins(conn)
    invite = users.create_invite(conn, "owner", None, "", NOW, "boss2")
    reset = users.create_login_reset(conn, "anna", NOW, "boss2", "owner")
    kept = users.create_invite(conn, "chats", None, "", NOW, "boss3")
    later = "2026-10-07T13:00:00"
    if how == "off":
        users.set_active(conn, "boss2", False, later, "boss3")
    elif how == "deleted":
        users_admin.delete(conn, "boss2", "", later, "boss3")
    elif how == "lower_role":
        users.set_role(conn, "boss2", "chats", None, "", later, "boss3")
    else:
        users.remove_user(conn, "boss2", later)
    assert users.find_invite(conn, invite, later) is None and users.find_login_reset(conn, reset, later) is None
    with pytest.raises(users.UserError):
        users.accept_invite(conn, invite, "again", PASSWORD, later)
    assert users.find_invite(conn, kept, later) is not None                                  # another administrator's link lives
    rows = conn.execute("SELECT detail FROM audit WHERE action = 'links_revoked'").fetchall()
    assert [json.loads(r[0]) for r in rows] == [{"login": "boss2", "invites": 1, "resets": 1}]


def test_the_links_live_while_the_person_stays_an_administrator_and_follow_a_new_login(tmp_path):
    conn = conn_of(make_app(tmp_path))
    _two_admins(conn)
    invite = users.create_invite(conn, "owner", None, "", NOW, "boss2")
    users.set_role(conn, "boss2", "owner", None, "Другое имя", NOW, "boss3")
    users.set_active(conn, "anna", False, NOW, "boss3")
    assert users.find_invite(conn, invite, NOW) is not None
    assert not conn.execute("SELECT 1 FROM audit WHERE action = 'links_revoked'").fetchone()      # nothing to revoke: nothing written
    reset = users.create_login_reset(conn, "boss2", NOW, "boss3", "owner")
    assert users.use_login_reset(conn, reset, "chief", PASSWORD, NOW, "owner") == "chief"
    users.set_active(conn, "chief", False, NOW, "boss3")                                      # the login was changed after the invitation
    assert users.find_invite(conn, invite, NOW) is None
