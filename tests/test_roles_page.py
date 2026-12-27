"""«Настройки → Роли и права» of 2026-12-26: the people and their roles on top, the rights of one role, a role renamed, copied, hidden,
removed with its people moved, «Вернуть как было»; never without an administrator."""
from __future__ import annotations

import re

import pytest

from panel_helpers import make_app
from test_custom_roles import NOW, PASSWORD, _owner_client, _people as every_role, _role_form, conn_of
from tires_sync import functions, order_points as points, roles, users
from tires_sync.panel import role_words
from tires_sync.panel.texts import audit_text


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def panel(tmp_path):
    app = make_app(tmp_path)
    return app, conn_of(app), _owner_client(app)


def _post(client, url, **data):
    got = client.post("/settings/roles/" + url, data=dict(data, csrf="tok"), follow_redirects=True)
    assert got.status_code == 200, url
    return got.get_data(as_text=True)


def _page(client, key=""):
    return client.get("/settings/roles" + ("?role=" + key if key else "")).get_data(as_text=True)


def _card(page, key):
    return re.search(r'data-role-card="%s">(.*?)</a>' % key, page, re.S).group(1)


# ---- the page ------------------------------------------------------------------------------------------------------------------------

def test_the_people_come_first_and_a_role_says_who_has_it(panel):
    app, conn, owner = panel
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats", display_name="Ольга")
    page = _page(owner)
    assert page.index('id="people"') < page.index("rl-cards") < page.index('id="role"')
    assert "Ольга" in _card(page, "chats") and "пока никому не назначена" in _card(page, "viewer")
    assert "людей: " not in page and "встроенная" not in page
    assert 'data-role="chats"' in page                                           # the first role with people is open
    assert app.config["AUTHOR"] in _card(page, "owner")                                 # the main login is an administrator too
    assert 'href="/users?tab=invites"' in page


def test_every_section_right_and_function_has_plain_words_and_one_place(panel):
    assert set(role_words.SECTIONS) == set(users.SECTIONS) - {"self"}
    assert set(role_words.RIGHTS) == (set(users.RIGHTS) - roles.OWNER_ONLY_RIGHTS) | set(functions.BY_KEY)
    for base in users.ROLES:
        if base == "owner":
            continue
        shown = [it["key"] if it["kind"] == "right" else "s:" + it["key"] for g in role_words.groups(base) for it in g["items"]]
        assert sorted(shown) == sorted(["s:" + s for s in roles.shown_sections(base)] + roles.shown_keys(base)), base
    assert [it["key"] for g in role_words.groups("driver") for it in g["items"]] == ["driver"]       # the ticks that would do nothing: not shown


def test_every_role_and_tab_opens_and_an_unknown_role_is_no_error(panel):
    app, conn, owner = panel
    every_role(app)
    for query in ["?role=" + k for k in users.ROLES] + ["", "?role=r99", "?role=zzz", "?tab=compare", "?tab=journal", "?tab=x"]:
        assert owner.get("/settings/roles" + query).status_code == 200, query
    role_id = roles.create(conn, "Старший", "chats", NOW, "owner")
    assert owner.get("/settings/roles/%d" % role_id).headers["Location"].endswith("/settings/roles?role=r%d" % role_id)     # the old address


# ---- the role of a person ------------------------------------------------------------------------------------------------------------

def test_a_person_gets_another_role_on_the_page_and_keeps_the_name(panel):
    app, conn, owner = panel
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats", display_name="Ольга")
    page = _post(owner, "person/olga", role="viewer", was="chats", back="chats")
    info = users.get_role(conn, "olga")
    assert (info["role"], info["display_name"]) == ("viewer", "Ольга")
    assert "Ольга: роль «Менеджер чатов» → «Наблюдатель»." in page and 'data-role="chats"' in page       # back to the role that was open
    assert "уже изменили" in _post(owner, "person/olga", role="partner", was="chats")                     # an old page
    assert users.get_role(conn, "olga")["role"] == "viewer"
    assert "нужна точка" in _post(owner, "person/olga", role="point", was="viewer")
    pid = points.save_point(conn, {"name": "Гамма", "manager_name": "А", "channel": "vk"})
    _post(owner, "person/olga", role="point", was="viewer", point_id=str(pid))
    assert users.get_role(conn, "olga")["point_id"] == pid
    assert owner.post("/settings/roles/person/nobody", data={"csrf": "tok", "role": "viewer"}).status_code == 404


def test_the_last_administrator_keeps_the_role_and_stays_on(panel):
    app, conn, owner = panel
    users.add_user(conn, "boss", PASSWORD, NOW, role="owner")
    assert "последний администратор" in _post(owner, "person/boss", role="viewer", was="owner").lower()
    assert users.get_role(conn, "boss")["role"] == "owner"
    owner.post("/users/boss/role", data={"csrf": "tok", "role": "partner"})                                # the card asks the same
    owner.post("/users/boss/active", data={"csrf": "tok", "active": "0"})
    assert users.get_role(conn, "boss")["role"] == "owner" and users.is_active(conn, "boss")
    users.add_user(conn, "boss2", PASSWORD, NOW, role="owner")
    _post(owner, "person/boss", role="viewer", was="owner")
    assert users.get_role(conn, "boss")["role"] == "viewer"
    with pytest.raises(users.UserError, match="последний администратор"):
        users.set_active(conn, "boss2", False, NOW, "owner")


# ---- the roles -----------------------------------------------------------------------------------------------------------------------

def test_a_built_in_role_is_renamed_everywhere_and_its_rights_stay(panel):
    app, conn, owner = panel
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats")
    before = roles.perms_of(conn, "olga")
    _post(owner, "rename", key="chats", name="Оператор")
    assert roles.perms_of(conn, "olga") == before and users.get_role(conn, "olga")["role"] == "chats"
    assert "Оператор" in owner.get("/users/u/olga").get_data(as_text=True) and "Оператор" in owner.get("/users").get_data(as_text=True)
    assert "Роль «Оператор» изменена: название «Менеджер чатов» → «Оператор»" in [audit_text(a) for a in roles.journal(conn)]
    for taken in ("Партнёр", "оператор"):
        with pytest.raises(users.UserError):
            roles.create(conn, taken, "viewer", NOW, "owner")
    with pytest.raises(users.UserError):
        roles.rename(conn, "viewer", "Оператор", NOW, "owner")
    with pytest.raises(users.UserError):                                                # the system's name of another role: reserved
        roles.rename(conn, "viewer", "Менеджер чатов", NOW, "owner")
    assert roles.rename(conn, "chats", "Менеджер чатов", NOW, "owner") and not roles.rename(conn, "chats", "Менеджер чатов", NOW, "owner")


def test_a_copy_takes_the_role_as_it_is_now(panel):
    app, conn, owner = panel
    rights = set(roles.role_perms(conn, "chats")["rights"])
    roles.set_role(conn, "chats", {"catalog": 0}, rights - {"export_orders"} | {"km_mark"}, NOW, "owner")
    new = "r%d" % roles.create(conn, "Копия", "chats", NOW, "owner")
    assert roles.role_perms(conn, new) == roles.role_perms(conn, "chats")
    again = "r%d" % roles.create(conn, "Копия 2", new, NOW, "owner")
    assert roles.role_perms(conn, again) == roles.role_perms(conn, "chats")


def test_a_role_with_people_goes_only_with_a_role_for_them(panel):
    app, conn, owner = panel
    role_id = roles.create(conn, "Старший", "chats", NOW, "owner")
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats", role_id=role_id, display_name="Ольга")
    assert "выберите, на какую роль" in _post(owner, "%d/remove" % role_id)
    for bad in ("owner", "client", "point", "driver", "r%d" % role_id, "zzz"):
        _post(owner, "%d/remove" % role_id, move_to=bad)
        assert roles.role_row(conn, role_id)["removed"] == "" and users.get_role(conn, "olga")["role_id"] == role_id, bad
    _post(owner, "%d/remove" % role_id, move_to="viewer")
    info = users.get_role(conn, "olga")
    assert (info["role"], info["role_id"], info["display_name"]) == ("viewer", None, "Ольга")
    assert roles.role_row(conn, role_id)["removed"]
    assert "Роль «Старший» удалена; люди переведены на «Наблюдатель»: 1" in [audit_text(a) for a in roles.journal(conn)]


def test_a_built_in_role_is_hidden_and_comes_back(panel):
    app, conn, owner = panel
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats")
    own = roles.create(conn, "Старший", "chats", NOW, "owner")
    users.add_user(conn, "ivan", PASSWORD, NOW, role="chats", role_id=own)
    mine = roles.perms_of(conn, "ivan")
    assert "выберите, на какую роль" in _post(owner, "hide", key="chats")
    page = _post(owner, "hide", key="chats", move_to="viewer")
    assert "Скрытые роли: 1" in page and users.get_role(conn, "olga")["role"] == "viewer"
    assert "chats" not in roles.choices(conn) and roles.perms_of(conn, "ivan") == mine       # an own role on it works on
    for give in (lambda: users.set_role(conn, "olga", "chats", None, "", NOW, "owner"), lambda: users.create_invite(conn, "chats", None, "", NOW, "owner")):
        with pytest.raises(users.UserError, match="скрыта"):
            give()
    assert 'data-role="chats"' in _post(owner, "show", key="chats")
    users.set_role(conn, "olga", "chats", None, "", NOW, "owner")
    texts = [audit_text(a) for a in roles.journal(conn)]
    assert "Роль «Менеджер чатов» скрыта; люди переведены на «Наблюдатель»: 1" in texts and "Роль «Менеджер чатов» снова показана" in texts
    users.create_invite(conn, "viewer", None, "", NOW, "owner")
    with pytest.raises(users.UserError, match="приглашение"):
        roles.hide_builtin(conn, "viewer", NOW, "owner")


def test_the_people_of_a_point_role_move_all_or_nobody(panel):
    app, conn, owner = panel
    pids = [points.save_point(conn, {"name": n, "manager_name": "А", "channel": "vk"}) for n in ("Альфа", "Бета")]
    key = "r%d" % roles.create(conn, "Точка+", "point", NOW, "owner")
    for login, pid in zip(("anna", "boris"), pids):
        users.add_user(conn, login, PASSWORD, NOW, role="point", point_id=pid, role_id=int(key[1:]), display_name=login.title())
    roles.set_user_perms(conn, "anna", {"chats": 0}, {}, NOW, "owner")
    conn.execute("DELETE FROM point WHERE id = ?", (pids[1],))
    conn.commit()
    with pytest.raises(users.UserError, match="Boris"):
        roles.remove(conn, key[1:], NOW, "owner", "point")
    assert users.get_role(conn, "anna")["role_id"] == int(key[1:]) and users.get_role(conn, "anna")["own_perms"]
    conn.execute("UPDATE panel_user_role SET active = 0, deleted_at = ? WHERE login = 'boris'", (NOW,))        # deleted: never blocks
    conn.commit()
    assert roles.remove(conn, key[1:], NOW, "owner", "point") == 2
    for login, pid in zip(("anna", "boris"), pids):
        info = users.get_role(conn, login)
        assert (info["role"], info["role_id"], info["point_id"], info["own_perms"]) == ("point", None, pid, "")
    assert sum(a["action"] == "user_role" for a in roles.journal(conn)) == 2 and conn_of(app).execute(
        "SELECT removed FROM panel_role WHERE id = ?", (key[1:],)).fetchone()[0]


# ---- the rights ----------------------------------------------------------------------------------------------------------------------

def test_the_last_change_of_the_rights_goes_back(panel):
    app, conn, owner = panel
    role_id = roles.create(conn, "Старший", "chats", NOW, "owner")
    key = "r%d" % role_id
    before = roles.role_perms(conn, key)
    page = _post(owner, "table", **_role_form(role_id, dict(before["sections"], catalog=0), before["rights"] - {"send"} | {"delete"}))
    assert "Сохранено." in page and "Товар, цены и фид: смотреть → нет" in page and "Удалять: включено" in page and "Вернуть как было" in page
    entry = re.search(r'name="entry" value="(\d+)"', page).group(1)
    _post(owner, "undo", key=key, entry=entry)
    assert roles.role_perms(conn, key) == before
    assert "обновите страницу" in _post(owner, "undo", key=key, entry=entry)            # the old page pressed again: nothing
    assert roles.role_perms(conn, key) == before
    assert any("(вернули как было)" in audit_text(a) for a in roles.journal(conn))


def test_a_right_that_needs_another_one_is_said_not_silently_dropped(panel):
    app, conn, owner = panel
    role_id = roles.create(conn, "Старший", "chats", NOW, "owner")
    perms = roles.role_perms(conn, "r%d" % role_id)
    page = _post(owner, "table", **_role_form(role_id, perms["sections"], perms["rights"] | {"price_edit"}))
    assert "Не включилось: «Менять цены»" in page and "price_edit" not in roles.role_perms(conn, "r%d" % role_id)["rights"]
    page = _post(owner, "table", **_role_form(role_id, perms["sections"], perms["rights"] | {"price_edit", "see_purchase"}))
    assert "Не включилось" not in page and "price_edit" in roles.role_perms(conn, "r%d" % role_id)["rights"]


def test_opening_the_page_changes_nobodys_rights(panel):
    app, conn, owner = panel
    every_role(app)
    before = {u["login"]: roles.perms_of(conn, u["login"]) for u in users.list_users(conn)}
    for key in users.ROLES:
        page = _page(owner, key)
        form = {n: v for n, v in re.findall(r'<input type="(?:radio|checkbox)" name="(m\.[^"]+)" value="(\d)" checked>', page)}
        if key != "owner":
            assert form and "Изменений нет." in _post(owner, "table", m=key, **form), key            # saved as shown: nothing changes
    assert {u["login"]: roles.perms_of(conn, u["login"]) for u in users.list_users(conn)} == before


def test_an_old_page_never_brings_a_right_back(panel):
    app, conn, owner = panel
    role_id = roles.create(conn, "Старший", "chats", NOW, "owner")
    key = "r%d" % role_id
    shown = roles.role_perms(conn, key)
    mark = re.search(r'name="was\.%s" value="(\w+)"' % key, _page(owner, key)).group(1)
    roles.set_role(conn, key, {}, shown["rights"] - {"send"}, NOW, "owner")
    page = _post(owner, "table", **{"was." + key: mark}, **_role_form(role_id, shown["sections"], shown["rights"]))
    assert "уже изменили" in page and "Изменений нет" not in page and "send" not in roles.role_perms(conn, key)["rights"]


def test_a_change_made_on_the_old_page_of_a_role_is_never_jumped_over(panel):
    app, conn, owner = panel
    role_id = roles.create(conn, "Старший", "chats", NOW, "owner")
    key, perms = "r%d" % role_id, roles.role_perms(conn, "chats")
    roles.set_role(conn, key, {}, perms["rights"] - {"send"}, NOW, "owner")
    entry = roles.last_change(conn, key)["id"]
    now_on = roles.role_row(conn, role_id)["perms"]
    roles.save(conn, role_id, "Старший", dict(now_on["sections"], orders=1), now_on["rights"], NOW, "owner")
    assert roles.last_change(conn, key) is None and "Вернуть как было</button>" not in _page(owner, key)
    with pytest.raises(users.UserError):
        roles.undo_last(conn, key, entry, NOW, "owner")
    assert "send" not in roles.role_perms(conn, key)["rights"]


def test_a_role_hidden_from_its_own_page_is_not_opened_again(panel):
    app, conn, owner = panel
    got = owner.post("/settings/roles/hide", data={"key": "viewer", "csrf": "tok"}, follow_redirects=True,
                     headers={"Referer": "http://localhost/settings/roles?role=viewer"})      # panel/stay.py brings role= back
    page = got.get_data(as_text=True)
    assert got.status_code == 200 and "Скрытые роли: 1" in page and 'data-role="viewer"' not in page
