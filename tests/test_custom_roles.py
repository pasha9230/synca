"""«Настройки → Роли и права» (roles.py, routes_roles): the built-in roles keep exactly the rights they had (every page, both methods,
every form, every section and right), own roles, a person's own ticks, the guards of the owner, the journal of the rights."""
from __future__ import annotations

import re

import pytest
from flask import g, session
from werkzeug.exceptions import HTTPException

from panel_helpers import make_app, shared_mark_of
from tires_sync import order_points as points, roles, store, users
from tires_sync.panel import common
from tires_sync.panel.texts import audit_text

NOW = "2026-12-01T12:00:00"
PASSWORD = "длинный-пароль-1"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def conn_of(app):
    return store.connect(app.config["DB_PATH"])


def _sample_url(rule) -> str:
    return re.sub(r"<(?:(\w+)(?:\([^)]*\))?:)?(\w+)>", lambda m: "1" if m.group(1) in ("int", "float") else "x", rule.rule)


# ---- the rights as they were before the roles became data: a copy of the old code (users.MATRIX by the role's name) -----------------

def _old_level(role, section):
    return users.MATRIX.get(role, {"sections": {}})["sections"].get(section, users.NONE)


def _old_right(role, right):
    rights = users.MATRIX.get(role, {"rights": set()})["rights"]
    if isinstance(right, tuple):                   # a route two rights open (common.NEEDS, 2026-12-04): any of them
        return any(r in rights for r in right)
    return right in rights


def _old_check_access():
    """common.check_access of master before 2026-12-01, word for word, the rights by the role's name."""
    from flask import abort, redirect, request
    endpoint = request.endpoint
    if endpoint is None or endpoint in common.OPEN:
        return None
    if not common.session_valid():
        return redirect("/login")
    user = common.current_user()
    if endpoint in common.AS_POINT_PAGES:
        if user["real_role"] not in common.AS_POINT_ROLES:
            abort(403)
        return None
    section = common.SECTION_OF.get(endpoint)
    if section is None:
        abort(403)
    role = user["role"]
    if role == "driver":                           # the role came 2026-12-17 (routes_delivery): no old rights to keep, his panel only
        if endpoint == "index":
            return redirect("/driver")
        if endpoint not in common.DRIVER_PAGES:
            abort(403)
    if role == "client":
        if endpoint == "index":
            return redirect("/shop")
        if endpoint not in common.CLIENT_PAGES:
            abort(403)
    if role == "point":
        if not user["point_id"]:
            abort(403)
        if endpoint == "index":
            return redirect("/my-point")
        args = request.view_args or {}
        if endpoint not in common.POINT_PAGES or ("card_id" in args and common._card_point(args["card_id"]) != user["point_id"]) \
                or ("chat_row" in args and not common.own_chat(args["chat_row"])) or ("event_id" in args and not common.own_event(args["event_id"])) \
                or ("call_row" in args and not common.own_call(args["call_row"])) \
                or ("client_id" in args and not common.own_client(args["client_id"])) \
                or (request.method == "POST" and "chat_row" in args and common.chat_of_other_point(args["chat_row"])) \
                or (endpoint in common.POINT_SALE_PAGES and not common._own_sale(args.get("card_id"), user["point_id"])):
            abort(403)
    # «Модули» (2026-12-12): its switch is sent with «смотреть» of «Настройка» and checks the right of the switch's own form itself
    if _old_level(role, section) < (users.EDIT if request.method == "POST" and not (role == "point" and endpoint in common.VIEW_POSTS)
                                    and endpoint not in common.HUB_POSTS else users.VIEW):
        abort(403)
    if section == "analytics" and not _old_right(role, "money"):
        abort(403)
    right = common.NEEDS.get(endpoint)
    if right and request.method == "POST" and not _old_right(role, right):
        abort(403)
    return None


def _old_can_post(endpoint):
    role = common.current_user()["role"]
    section = common.SECTION_OF.get(endpoint)
    if endpoint in common.OPEN:
        return True
    if endpoint in common.AS_POINT_PAGES:
        return common.current_user()["real_role"] in common.AS_POINT_ROLES
    if section is None or _old_level(role, section) < (users.VIEW if (role == "point" and endpoint in common.VIEW_POSTS) or endpoint in common.HUB_POSTS
                                                       else users.EDIT):   # «Модули» (2026-12-12): see check_access below
        return False
    if role == "point" and endpoint not in common.POINT_PAGES:
        return False
    if role == "client" and endpoint not in common.CLIENT_PAGES:
        return False
    if role == "driver" and endpoint not in common.DRIVER_PAGES:          # the role came 2026-12-17: his panel only
        return False
    if section == "analytics" and not _old_right(role, "money"):
        return False
    return endpoint not in common.NEEDS or _old_right(role, common.NEEDS[endpoint])


TIKTAK_FORMS = ("tiktak_save", "tiktak_switch", "tiktak_copy", "tiktak_delete", "tiktak_bulk")   # 2026-12-25: function tiktak_edit, the partner too


NEWS_FORMS = ("team_news_check", "team_news_save", "team_news_bulk")   # 2026-12-27: function panel_news, only the administrator by default
NEWS_FILES = ("team_news_export", "team_news_report_export")            # «Выгрузить» of the same function


def _old_functions(role):
    """The functions of «Роли и права» (functions.py, 2026-12-11) a built-in role had before they were switches: an action — «менять» of
    its section and the right of its forms; «Выгрузить» and a column — whoever sees the page; the owner — all."""
    from tires_sync import functions
    if role == "owner":
        return set(functions.BY_KEY)
    return {f.key for f in functions.FUNCS if role in f.bases and f.key != "panel_news" and (f.always or (f.of_right and _old_right(role, f.of_right))
                                                                   or (not f.of_right and _old_level(role, f.section) >= users.EDIT
                                                                       and (f.right is None or _old_right(role, f.right))))}


def _outcome(check):
    try:
        got = check()
    except HTTPException as err:
        return err.code
    return 200 if got is None else (got.status_code, got.headers.get("Location"))


def _sign(app, conn, login, as_point=None):
    session["user"] = login
    session["epoch"] = store.get_session_epoch(conn, None if login == app.config["AUTHOR"] else login)
    session["csrf"] = "tok"
    if login == app.config["AUTHOR"]:
        session["pw"] = shared_mark_of(app)
    if as_point is not None:
        session["as_point"] = as_point


def _decision(app, login, url, method="GET", as_point=None):
    conn = conn_of(app)
    with app.test_request_context(url, method=method):
        _sign(app, conn, login, as_point)
        return _outcome(common.check_access)


# ---- 1. the built-in roles: the same rights as before, on every page -----------------------------------------------------------------

def _people(app):
    """(login, as_point) of every built-in role: a panel user of each, the shared owner password, the owner and the partner as a point."""
    conn = conn_of(app)
    pid = points.save_point(conn, {"name": "Гамма", "manager_name": "А", "channel": "vk"})
    for role in users.ROLES:
        users.add_user(conn, role + "1", PASSWORD, NOW, role=role, point_id=pid if role == "point" else None)
    return [(r + "1", None) for r in users.ROLES] + [(app.config["AUTHOR"], None), ("owner1", pid), ("partner1", pid)]


def test_every_built_in_role_keeps_exactly_its_rights_on_every_page_and_every_form(tmp_path):
    app = make_app(tmp_path)
    who = _people(app)
    conn = conn_of(app)
    rules = [r for r in app.url_map.iter_rules() if r.methods & {"GET", "POST"}]    # a PATCH-only route (the site's API): its own bearer key
    checked, seen = 0, set()
    for login, as_point in who:
        for rule in rules:
            url = _sample_url(rule)
            for method in ("GET", "POST"):
                if method not in rule.methods:
                    continue
                with app.test_request_context(url, method=method):
                    _sign(app, conn, login, as_point)
                    new = _outcome(common.check_access)
                    g.pop("user_info", None)
                    old = _outcome(_old_check_access)
                    if method == "POST" and rule.endpoint in TIKTAK_FORMS and common.current_user()["role"] == "partner":
                        old = 200                       # the owner 2026-12-25: the partner makes his own automations of «Тик-Так»
                    if (rule.endpoint in NEWS_FORMS or rule.endpoint in NEWS_FILES) and common.current_user()["role"] != "owner" and old == 200:
                        old = 403                       # «менять» of «Команда» is not enough to send a news
                assert new == old, (login, as_point, method, rule.endpoint, new, old)
                checked += 1
                seen.add(rule.endpoint)
        with app.test_request_context("/"):
            _sign(app, conn, login, as_point)
            user = common.current_user()
            role = user["role"]
            for endpoint in list(common.SECTION_OF) + sorted(common.OPEN | common.AS_POINT_PAGES):
                assert common.can_post(endpoint) == ((_old_can_post(endpoint) and (endpoint not in NEWS_FORMS or role == "owner"))
                                                       or (endpoint in TIKTAK_FORMS and role == "partner")), (login, as_point, endpoint)
            for section in users.SECTIONS:
                for need in ("view", "edit"):
                    old = _old_level(role, section) >= (users.EDIT if need == "edit" else users.VIEW)
                    assert common.can(section, need) == old, (login, as_point, section, need)
            for right in users.RIGHTS:
                assert common.has_right(right) == _old_right(role, right), (login, as_point, right)
            for kind in ("purchase", "profit", "bonus"):                    # the money on the pages (common.sees, 2026-12-14): as «money»
                assert common.sees(kind) == (_old_right(role, "money") and role not in ("point", "client")), (login, as_point, kind)
            assert dict(user["perms"]["sections"]) == dict(users.MATRIX[role]["sections"])
            assert set(user["perms"]["rights"]) & set(users.RIGHTS) == set(users.MATRIX[role]["rights"])
            assert set(user["perms"]["rights"]) - set(users.RIGHTS) == _old_functions(role)   # the functions (2026-12-11): as before
    assert checked > 1000                     # every page of the panel, for 9 people
    assert seen == {r.endpoint for r in rules}  # the pages added since too (the calendar, the pipelines, the reviews, the Avito stock…)
    assert {"calendar_page", "orders_pipeline_add", "reviews_page", "connections_stock_push"} <= seen


def test_the_built_in_roles_are_rows_of_the_table_once(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    conn2 = store.connect(app.config["DB_PATH"])          # a second start adds nothing
    rows = conn2.execute("SELECT key, name, base, builtin FROM panel_role ORDER BY id").fetchall()
    assert rows == [(k, n, k, 1) for k, n in users.ROLES.items()]
    assert [r["name"] for r in roles.list_roles(conn)] == list(users.ROLES.values())
    assert roles.list_roles(conn)[0]["name"] == "Администратор"


# ---- 2. an own role ------------------------------------------------------------------------------------------------------------------

def _owner_client(app):
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"], s["pw"] = app.config["AUTHOR"], 0, "tok", shared_mark_of(app)
    return client


def _role_form(role_id, sections, rights) -> dict:
    """The form of one role as the page sends it («Сохранить», 2026-12-26)."""
    key = "r%d" % role_id
    form = {"csrf": "tok", "m": key}
    form.update({"m.%s.s.%s" % (key, s): str(lv) for s, lv in sections.items()})
    form.update({"m.%s.r.%s" % (key, r): "1" for r in rights})
    return form


def test_an_own_role_is_a_copy_then_its_ticks_open_and_close_pages(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    owner = _owner_client(app)
    page = owner.post("/settings/roles/new", data={"csrf": "tok", "name": "Старший оператор", "copy_from": "chats"})
    role_id = int(page.headers["Location"].rsplit("?role=r", 1)[1])
    row = roles.role_row(conn, role_id)
    assert row["base"] == "chats" and row["perms"] == roles.cap("chats", users.MATRIX["chats"]["sections"], users.MATRIX["chats"]["rights"])
    users.add_user(conn, "ivan", PASSWORD, NOW, role="viewer")
    users.set_role(conn, "ivan", "r%d" % role_id, None, "Иван", NOW, "owner")
    assert users.get_role(conn, "ivan")["role"] == "chats" and users.get_role(conn, "ivan")["role_id"] == role_id
    assert _decision(app, "ivan", "/catalog") == 200
    form = _role_form(role_id, dict(users.MATRIX["chats"]["sections"], catalog=0, analytics=1), ("send", "listen", "money"))
    assert owner.post("/settings/roles/table", data=form).status_code == 302
    assert _decision(app, "ivan", "/catalog") == 403                  # taken away
    assert _decision(app, "ivan", "/economics") == 200                # given: «Аналитика» with «видеть закупку и прибыль»
    perms = roles.perms_of(conn, "ivan")
    assert perms["sections"]["analytics"] == users.VIEW and "money" in perms["rights"]
    # the page shows it, the list of roles too
    assert "Старший оператор" in owner.get("/settings/roles").get_data(as_text=True)
    assert 'value="r%d" selected' % role_id in owner.get("/users/u/ivan").get_data(as_text=True)      # the role: in the card (2026-12-17)


def test_the_own_role_of_a_point_keeps_the_pages_of_the_point_only(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    pid = points.save_point(conn, {"name": "Гамма", "manager_name": "А", "channel": "vk"})
    role_id = roles.create(conn, "Точка+", "point", NOW, "owner")
    roles.save(conn, role_id, "Точка+", dict(users.MATRIX["point"]["sections"], catalog=2, setup=2, analytics=1), ["send", "listen", "money"], NOW, "owner")
    users.add_user(conn, "tochka", PASSWORD, NOW, role="point", point_id=pid, role_id=role_id)
    assert _decision(app, "tochka", "/my-point") == 200
    for url in ("/catalog", "/settings", "/economics", "/users"):
        assert _decision(app, "tochka", url) == 403, url             # the point's pages only, whatever the ticks


def test_an_own_role_never_gets_users_to_change_and_never_the_shop(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    role_id = roles.create(conn, "Почти админ", "partner", NOW, "owner")
    roles.save(conn, role_id, "Почти админ", {s: 2 for s in users.SECTIONS}, list(users.RIGHTS), NOW, "owner")
    perms = roles.role_row(conn, role_id)["perms"]
    assert perms["sections"]["users"] == users.VIEW and "shop" not in perms["sections"]
    assert perms["rights"] == frozenset(users.RIGHTS) - {"connections"}          # the keys: the built-in owner's only
    users.add_user(conn, "almost", PASSWORD, NOW, role="partner", role_id=role_id)
    assert users.add_user(conn, "victim", PASSWORD, NOW, role="viewer")
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "almost", 0, "tok"
    assert client.get("/users").status_code == 200                                   # «смотреть»
    assert client.post("/users/victim/role", data={"csrf": "tok", "role": "owner"}).status_code == 403
    assert client.post("/users/invite", data={"csrf": "tok", "role": "owner"}).status_code == 403
    assert client.post("/users/almost/role", data={"csrf": "tok", "role": "owner"}).status_code == 403
    for url in ("/settings/roles", "/settings/roles/%d" % role_id, "/settings/roles?tab=compare", "/settings/roles?tab=journal", "/settings/roles/user/victim"):
        assert client.get(url).status_code == 403, url
    assert client.post("/settings/roles/new", data={"csrf": "tok", "name": "x", "copy_from": "partner"}).status_code == 403
    assert client.post("/settings/roles/table", data=_role_form(role_id, {"users": 2}, ())).status_code == 403
    for url in ("rename", "hide", "show", "undo", "table/like", "table/reset", "person/victim", "%d/remove" % role_id):
        got = client.post("/settings/roles/" + url, data={"csrf": "tok", "key": "chats", "name": "y", "role": "owner", "was": "viewer"})
        assert got.status_code == 403, url
    assert client.post("/settings/roles/user/victim", data={"csrf": "tok", "s_users": "2"}).status_code == 403
    assert common.NEEDS["connections_account_keys"] == "connections"                  # «Настройка: менять», but the keys: never
    keys = next(r for r in app.url_map.iter_rules() if r.endpoint == "connections_account_keys")
    assert _decision(app, "almost", _sample_url(keys), "POST") == 403
    assert users.get_role(conn, "victim")["role"] == "viewer"
    # a row written by hand with «менять» is still read as «смотреть»
    conn.execute("UPDATE panel_role SET sections = '{\"users\": 2, \"shop\": 2}' WHERE id = ?", (role_id,))
    conn.commit()
    assert roles.perms_of(conn, "almost")["sections"] == {"users": users.VIEW, "self": users.EDIT}


def test_the_roles_page_is_the_built_in_owners_only(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    pid = points.save_point(conn, {"name": "Гамма", "manager_name": "А", "channel": "vk"})
    users.add_user(conn, "boss", PASSWORD, NOW, role="owner")
    users.add_user(conn, "zam", PASSWORD, NOW, role="partner")
    owner = _owner_client(app)
    assert owner.get("/settings/roles").status_code == 200
    assert "Роли и права" in owner.get("/history").get_data(as_text=True)   # step 4: «Настройки (общие)» open «Журнал»
    zam = app.test_client()
    with zam.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zam", 0, "tok"
    assert zam.get("/settings/roles").status_code == 403 and "/settings/roles" not in zam.get("/users").get_data(as_text=True)
    with owner.session_transaction() as s:                      # the owner working as a point: not here
        s["as_point"] = pid
    assert owner.get("/settings/roles").status_code == 403


# ---- 3. the person's own ticks -------------------------------------------------------------------------------------------------------

def test_own_ticks_over_a_built_in_role_and_a_new_role_drops_them(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "olga", PASSWORD, NOW, role="chats")
    owner = _owner_client(app)
    assert owner.get("/settings/roles/user/olga").status_code == 200
    got = owner.post("/settings/roles/user/olga", data={"csrf": "tok", "s_catalog": "0", "s_analytics": "1", "r_money": "1", "r_send": "0"})
    assert got.status_code == 302
    perms = roles.perms_of(conn, "olga")
    assert "catalog" not in perms["sections"] and perms["sections"]["analytics"] == users.VIEW
    assert "money" in perms["rights"] and "send" not in perms["rights"] and "listen" in perms["rights"]
    assert _decision(app, "olga", "/catalog") == 403 and _decision(app, "olga", "/economics") == 200
    assert _decision(app, "olga", "/orders") == 200                                   # «как в роли»
    users.set_role(conn, "olga", "viewer", None, "", NOW, "owner")
    assert users.get_role(conn, "olga")["own_perms"] == ""
    assert roles.perms_of(conn, "olga") == roles.effective(conn, {"role": "viewer"})          # the built-in role as is
    assert roles.perms_of(conn, "olga")["sections"] == users.MATRIX["viewer"]["sections"]
    assert roles.perms_of(conn, "olga")["rights"] & set(users.RIGHTS) == frozenset()
    texts = [audit_text(a) for a in roles.journal(conn)]
    assert any("личные галочки сброшены" in t for t in texts)
    assert any(t.startswith("Личные права пользователя olga:") and "Товар и фид: смотреть → нет" in t and "+ деньги: аналитика, финансы, расчёты" in t
               and "− отправлять клиенту" in t for t in texts), texts


def test_own_ticks_never_give_users_to_change_nor_the_keys_and_never_touch_an_owner(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "boss", PASSWORD, NOW, role="owner")
    users.add_user(conn, "boss2", PASSWORD, NOW, role="owner")
    users.add_user(conn, "vera", PASSWORD, NOW, role="viewer")
    roles.set_user_perms(conn, "vera", {"users": 2, "setup": 2}, {"connections": True}, NOW, "owner")
    perms = roles.perms_of(conn, "vera")
    assert perms["sections"]["users"] == users.VIEW and perms["sections"]["setup"] == users.EDIT and "connections" not in perms["rights"]
    conn.execute("UPDATE panel_user_role SET perms = '{\"rights\": {\"connections\": 1}}' WHERE login = 'vera'")
    conn.commit()
    assert "connections" not in roles.perms_of(conn, "vera")["rights"]
    with pytest.raises(users.UserError):
        roles.set_user_perms(conn, "boss", {"orders": 0}, {}, NOW, "boss2")
    conn.execute("UPDATE panel_user_role SET perms = '{\"sections\": {\"orders\": 0}, \"rights\": {\"money\": 0}}' WHERE login = 'boss'")
    conn.commit()                                                       # even written by hand: the owner keeps everything
    assert roles.perms_of(conn, "boss") == {"sections": users.MATRIX["owner"]["sections"],
                                            "rights": frozenset(users.MATRIX["owner"]["rights"]) | frozenset(roles.functions.BY_KEY)}


# ---- 4. the guards of the owner -----------------------------------------------------------------------------------------------------

def test_the_built_in_roles_are_not_changed_nor_removed_and_the_owner_is_not_copied(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    builtin_ids = [r[0] for r in conn.execute("SELECT id FROM panel_role WHERE builtin = 1")]
    for role_id in builtin_ids:
        with pytest.raises(users.UserError):
            roles.save(conn, role_id, "x", {}, [], NOW, "owner")
        with pytest.raises(users.UserError):
            roles.remove(conn, role_id, NOW, "owner")
    with pytest.raises(users.UserError):
        roles.create(conn, "Второй админ", "owner", NOW, "owner")
    with pytest.raises(users.UserError):
        roles.create(conn, "Партнёр", "chats", NOW, "owner")              # the name of a built-in role
    owner = _owner_client(app)
    owner.post("/settings/roles/rename", data={"csrf": "tok", "key": "owner", "name": "x"})
    owner.post("/settings/roles/hide", data={"csrf": "tok", "key": "owner"})
    owner.post("/settings/roles/table", data={"csrf": "tok", "m": "owner", "m.owner.s.orders": "0"})
    assert roles.builtin_names(conn) == users.ROLES and roles.role_perms(conn, "owner") == roles._builtin("owner")
    assert owner.post("/settings/roles/%d/remove" % builtin_ids[0], data={"csrf": "tok"}).status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM panel_role WHERE builtin = 1 AND removed = ''").fetchone()[0] == len(users.ROLES)   # 7 with «Водитель» (2026-12-17)
    with pytest.raises(users.UserError):                                 # an own role on the owner: never
        users.add_user(conn, "x1", PASSWORD, NOW, role="owner", role_id=roles.create(conn, "Копия", "partner", NOW, "owner"))


def test_the_system_is_never_without_an_owner(tmp_path):
    """An owner never changes nor switches off oneself (so a panel owner never removes the last other one by mistake); the shared login of
    the server is always the owner, whatever the table says."""
    app = make_app(tmp_path)
    conn = conn_of(app)
    users.add_user(conn, "boss", PASSWORD, NOW, role="owner")
    with pytest.raises(users.UserError, match="Свою роль"):
        users.set_role(conn, "boss", "partner", None, "", NOW, "boss")
    with pytest.raises(users.UserError, match="Себя"):
        users.set_active(conn, "boss", False, NOW, "boss")
    role_id = roles.create(conn, "Копия", "partner", NOW, "owner")
    with pytest.raises(users.UserError, match="Свою роль"):
        users.set_role(conn, "boss", "r%d" % role_id, None, "", NOW, "boss")
    conn.execute("UPDATE panel_role SET builtin = 0, base = 'viewer' WHERE key = 'owner'")      # even a table broken by hand
    conn.commit()
    assert roles.perms_of(conn, app.config["AUTHOR"], app.config["AUTHOR"])["sections"] == users.MATRIX["owner"]["sections"]
    assert _decision(app, app.config["AUTHOR"], "/settings/roles") == 200 and _decision(app, app.config["AUTHOR"], "/users/boss/role", "POST") == 200


def test_an_own_role_with_people_or_an_invitation_is_not_removed_and_a_removed_one_closes_everything(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    role_id = roles.create(conn, "Оператор-2", "chats", NOW, "owner")
    users.add_user(conn, "ivan", PASSWORD, NOW, role="chats", role_id=role_id)
    with pytest.raises(users.UserError, match="есть пользователи"):
        roles.remove(conn, role_id, NOW, "owner")
    users.set_role(conn, "ivan", "chats", None, "", NOW, "owner")
    users.create_invite(conn, "r%d" % role_id, None, "Новый", NOW, "owner")
    with pytest.raises(users.UserError, match="приглашение"):
        roles.remove(conn, role_id, NOW, "owner")
    conn.execute("UPDATE panel_invite SET revoked_at = ?", (NOW,))
    conn.commit()
    roles.remove(conn, role_id, NOW, "owner")
    assert "r%d" % role_id not in roles.choices(conn)
    with pytest.raises(users.UserError):
        users.set_role(conn, "ivan", "r%d" % role_id, None, "", NOW, "owner")
    conn.execute("UPDATE panel_user_role SET role_id = ? WHERE login = 'ivan'", (role_id,))      # a row left so by hand: closed, not guessed
    conn.commit()
    assert roles.perms_of(conn, "ivan") == roles.NOTHING
    assert _decision(app, "ivan", "/orders") == 403 and _decision(app, "ivan", "/") == 403


def test_an_invitation_to_an_own_role(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    role_id = roles.create(conn, "Наблюдатель+", "viewer", NOW, "owner")
    token = users.create_invite(conn, "r%d" % role_id, None, "Пётр", NOW, "owner")
    assert users.list_invites(conn, NOW)[0]["role_key"] == "r%d" % role_id
    login = users.accept_invite(conn, token, "petr", PASSWORD, NOW)
    info = users.get_role(conn, login)
    assert (info["role"], info["role_id"]) == ("viewer", role_id)
    assert any("«Наблюдатель+» (на основе «Наблюдатель»)" in audit_text(a) for a in
               [{"action": r[0], "detail": __import__("json").loads(r[1])} for r in conn.execute("SELECT action, detail FROM audit")])


def test_working_as_a_point_never_gives_more_than_ones_own_ticks(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    pid = points.save_point(conn, {"name": "Гамма", "manager_name": "А", "channel": "vk"})
    role_id = roles.create(conn, "Партнёр без заказов", "partner", NOW, "owner")
    sections = dict(users.MATRIX["partner"]["sections"], orders=1)
    roles.save(conn, role_id, "Партнёр без заказов", sections, list(users.MATRIX["partner"]["rights"]), NOW, "owner")
    users.add_user(conn, "zam", PASSWORD, NOW, role="partner", role_id=role_id)
    with app.test_request_context("/orders"):
        _sign(app, conn, "zam", pid)
        user = common.current_user()
        assert user["as_point"] == pid and user["perms"]["sections"]["orders"] == users.VIEW
        assert user["perms"]["sections"]["mypoint"] == users.EDIT


# ---- 5. the journal ------------------------------------------------------------------------------------------------------------------

def test_the_journal_of_the_rights_says_who_when_what(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    owner = _owner_client(app)
    owner.post("/settings/roles/new", data={"csrf": "tok", "name": "Кладовщик", "copy_from": "viewer"})
    role_id = conn.execute("SELECT id FROM panel_role WHERE name = 'Кладовщик'").fetchone()[0]
    owner.post("/settings/roles/rename", data={"csrf": "tok", "key": "r%d" % role_id, "name": "Склад"})
    now_on = roles.role_perms(conn, "r%d" % role_id)["rights"]
    owner.post("/settings/roles/table", data=_role_form(role_id, dict(users.MATRIX["viewer"]["sections"], orders=2), now_on | {"delete"}))
    users.add_user(conn, "kostya", PASSWORD, NOW, role="viewer")
    owner.post("/users/kostya/role", data={"csrf": "tok", "role": "r%d" % role_id, "display_name": ""})
    owner.post("/settings/roles/%d/remove" % role_id, data={"csrf": "tok"})               # refused: a person has it
    entries = roles.journal(conn)
    texts = [audit_text(a) for a in entries]
    assert entries[0]["author"] == app.config["AUTHOR"] and all(a["at"] for a in entries)
    assert "Создана роль «Кладовщик» копированием «Наблюдатель»" in texts
    assert "Роль «Склад» изменена: название «Кладовщик» → «Склад»" in texts
    assert "Права роли «Склад»: Заказы: смотреть → менять; + удалять" in texts
    assert "Роль пользователя kostya: Наблюдатель → «Склад» (на основе «Наблюдатель»)" in texts
    page = owner.get("/settings/roles?tab=journal").get_data(as_text=True)
    assert "Журнал изменений прав" in page and "«Склад» изменена" in page


def test_the_operator_got_exactly_the_two_routes_of_the_return(monkeypatch):
    """A conscious change of the built-in «Менеджер чатов» (2026-12-04, the audit: the office takes a return to its end): the right
    «oth_return» opens «Согласовано с поставщиком» (the card, «Согласованы» of /oth with its act) and «Вернули поставщику», nothing else; the partner and the owner keep them."""
    def allowed(rights):
        return {e for e, need in common.NEEDS.items()
                if any(r in rights for r in (need if isinstance(need, tuple) else (need,)))}
    chats = set(users.MATRIX["chats"]["rights"])
    assert "oth_return" in chats
    four = {"order_oth_agreed", "oth_sent_back", "oth_return_act_orders", "oth_return_act_upload",
            "order_oth_buyer"}                               # 2026-12-08: «Есть покупатель — проверить в MIM» (oth_buyer), as «Согласовано»
    assert allowed(chats) - allowed(chats - {"oth_return"}) == four
    for role in ("owner", "partner"):
        assert four <= allowed(set(users.MATRIX[role]["rights"]))
    assert not four & allowed(set(users.MATRIX["viewer"]["rights"]) | set(users.MATRIX["point"]["rights"]))
    own_partner_copy = {"money", "delete", "bulk", "send", "supplier", "listen"}        # an own role copied from the partner before it
    assert four <= allowed(own_partner_copy)
