"""«Настройки → Роли и права», the table «роль × функция» (functions.py, roles.set_role, the owner 2026-12-11): the functions inside the
sections switched per role — by default exactly as before (test_custom_roles: every page, every form), switched they open and close their
forms, files and columns; the built-in roles too; only the owner; every change in the journal."""
from __future__ import annotations

import io
import re

import openpyxl
import pytest

from panel_helpers import login, make_app, post
from test_custom_roles import _decision, _people, conn_of
from test_km_section import app_with_orders, done
from test_roles import person
from tires_sync import export_any, functions, roles, users
from tires_sync.panel import common
from tires_sync.panel.texts import audit_text

NOW = "2026-12-11T10:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def head_of(data: bytes) -> list:
    sheet = openpyxl.load_workbook(io.BytesIO(data)).active
    return [c.value for c in next(sheet.iter_rows())]


def owner_client(app):
    client = app.test_client()
    login(client)
    return client


# ---- the tables of the functions name no ghosts ---------------------------------------------------------------------------------------

def test_every_function_names_real_forms_of_one_section_and_right_and_every_export_has_its_function(tmp_path):
    app = make_app(tmp_path)
    rules = {r.endpoint: r for r in app.url_map.iter_rules()}
    for fn in functions.FUNCS:
        assert fn.group in functions.GROUPS and fn.label
        for e in fn.endpoints:
            assert e in rules and "POST" in rules[e].methods, e
            assert common.SECTION_OF.get(e) == fn.section, e           # the default (functions.default) = what check_access asked
            assert common.NEEDS.get(e) == fn.right, e
    for e, fn in functions.EXPORT_ENDPOINT.items():
        assert e in rules and fn in functions.BY_KEY, e
    files = {e for e, r in rules.items() if re.search(r"export|\.xlsx|\.csv", r.rule)}
    documents = {"settings_channel_export", "orders_km_file_download", "orders_km_file_source", "finance_split_act", "finance_report_act",
                 "finance_report_saved_act"}                           # a channel's feed, the files of MIM, the acts: not «Выгрузить»
    assert files - documents == set(functions.EXPORT_ENDPOINT)
    import tires_sync
    from pathlib import Path
    sections = set()
    for path in Path(tires_sync.__file__).parent.glob("*.py"):
        sections |= set(re.findall(r'export_any\.Spec\("([a-z_]+)"', path.read_text(encoding="utf-8")))
    sections |= {"dash_x"}                                           # dash_export: «dash_» + the chart
    assert sections and all(functions.of_spec(s) for s in sections), [s for s in sections if not functions.of_spec(s)]


# ---- the table: the owner only, the journal --------------------------------------------------------------------------------------------

def test_the_table_is_the_owners_and_shows_every_role_the_owner_locked(tmp_path):
    app = make_app(tmp_path)
    owner = owner_client(app)
    pages = {key: owner.get("/settings/roles?role=" + key).get_data(as_text=True) for key in users.ROLES}      # one role at a time (2026-12-26)
    assert "data-roles-search" in pages["chats"] and "roles_matrix.js" in pages["chats"]
    assert 'name="m.chats.r.km_mark"' in pages["chats"] and 'name="m.partner.s.orders"' in pages["partner"]
    assert 'name="m.chats.' not in pages["partner"]
    assert 'name="m.owner.' not in pages["owner"]                      # «Администратор»: always everything
    assert 'name="m.client.r.export_shop"' in pages["client"] and 'name="m.client.r.export_orders"' not in pages["client"]
    assert 'name="m.point.r.export_orders"' in pages["point"] and 'name="m.point.r.km_mark"' not in pages["point"]
    partner, conn = person(app, "partner")
    assert partner.get("/settings/roles").status_code == 403
    assert post(partner, "/settings/roles/table", "tok", m="chats", **{"m.chats.r.km_mark": "1"}).status_code == 403
    assert post(partner, "/settings/roles/table/like", "tok", key="chats", source="partner").status_code == 403
    assert "km_mark" not in roles.role_perms(conn, "chats")["rights"]


def _form_of(conn, key):
    """The column as the page sends it, unchanged."""
    perms = roles.role_perms(conn, key)
    base = key if key in users.ROLES else roles.role_row(conn, key[1:])["base"]
    data = {"m.%s.s.%s" % (key, s): str(perms["sections"].get(s, 0)) for s in roles.shown_sections(base)}
    data.update({"m.%s.r.%s" % (key, k): "1" for k in roles.shown_keys(base) if k in perms["rights"]})
    return data


def test_saving_the_table_unchanged_changes_nothing_and_writes_nothing(tmp_path):
    app = make_app(tmp_path)
    owner = owner_client(app)
    conn = conn_of(app)
    data = {"m": ["partner", "chats", "viewer", "point", "client"]}
    for key in data["m"]:
        data.update(_form_of(conn, key))
    assert post(owner, "/settings/roles/table", "tok", **data).status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM panel_role WHERE funcs != ''").fetchone()[0] == 0
    assert not [a for a in roles.journal(conn) if a["action"] == "role_funcs"]


def test_a_function_switched_on_for_the_operator_opens_its_forms_and_the_journal_says_it(tmp_path):
    app = make_app(tmp_path)
    who = _people(app)
    conn = conn_of(app)
    url = "/orders/km/skip"
    assert _decision(app, "chats1", url, "POST") == 403                                     # before: «Списание КМ» marks are the supplier's
    owner = owner_client(app)
    data = dict(_form_of(conn, "chats"), m="chats")
    data["m.chats.r.km_mark"] = "1"
    post(owner, "/settings/roles/table", "tok", **data)
    assert "km_mark" in roles.role_perms(conn, "chats")["rights"]
    assert _decision(app, "chats1", url, "POST") == 200                                     # the operator now marks
    assert _decision(app, "chats1", "/orders/km/file", "POST") == 403                 # the files stay the supplier's
    assert _decision(app, "viewer1", url, "POST") == 403                                    # the other roles as before
    entry = next(a for a in roles.journal(conn) if a["action"] == "role_funcs")
    text = audit_text(entry)
    assert "Менеджер чатов" in text and "+ Списание КМ: «Отметить списание КМ»" in text
    assert entry["author"]
    # switched off again: as before, and the switch is gone (the default holds)
    data.pop("m.chats.r.km_mark")
    post(owner, "/settings/roles/table", "tok", **data)
    assert _decision(app, "chats1", url, "POST") == 403
    assert who


def test_an_export_switched_off_hides_the_button_and_refuses_the_file(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    chats, _ = person(app, "chats")
    assert chats.get("/orders/km/export.xlsx").status_code == 200
    assert "data-xport" in chats.get("/orders/km?tab=queue").get_data(as_text=True)
    roles.set_role(conn, "chats", {}, set(roles.role_perms(conn, "chats")["rights"]) - {"export_km"}, NOW, "owner")
    assert chats.get("/orders/km/export.xlsx").status_code == 403
    assert chats.get("/orders/km/done.xlsx").status_code == 403
    assert "data-xport" not in chats.get("/orders/km?tab=queue").get_data(as_text=True)
    owner = owner_client(app)
    assert owner.get("/orders/km/export.xlsx").status_code == 200                          # the owner: always


def test_the_km_bonus_column_switched_off_for_the_operator_leaves_the_page_and_the_file(tmp_path):
    app, conn = app_with_orders(tmp_path)
    done(conn)
    chats, _ = person(app, "chats")
    assert "Ожидаемый бонус ₽" in head_of(chats.get("/orders/km/export.xlsx").get_data())
    page = chats.get("/orders/km?tab=queue").get_data(as_text=True)
    assert "data-km-bonus-cell" in page
    roles.set_role(conn, "chats", {}, set(roles.role_perms(conn, "chats")["rights"]) - {"km_bonus"}, NOW, "owner")
    head = head_of(chats.get("/orders/km/export.xlsx?xc=bonus&xc=note&xc=id").get_data())
    assert head == ["Заказ"]
    assert "Ожидаемый бонус ₽" not in head_of(chats.get("/orders/km/export.xlsx").get_data())
    page = chats.get("/orders/km?tab=queue").get_data(as_text=True)
    assert "data-km-bonus-cell" not in page and "data-km-total" not in page
    assert "data-km-bonus" not in chats.get("/orders/km").get_data(as_text=True)
    owner = owner_client(app)
    assert "Ожидаемый бонус ₽" in head_of(owner.get("/orders/km/export.xlsx").get_data())


def test_a_built_in_role_changed_then_back_as_in_the_system(tmp_path):
    app = make_app(tmp_path)
    _people(app)
    conn = conn_of(app)
    assert _decision(app, "viewer1", "/orders/1/delete", "POST") == 403
    before = roles.role_perms(conn, "viewer")
    roles.set_role(conn, "viewer", {"orders": 2}, set(before["rights"]) | {"delete"}, NOW, "owner")
    assert roles.role_perms(conn, "viewer")["sections"]["orders"] == users.EDIT and "delete" in roles.role_perms(conn, "viewer")["rights"]
    assert _decision(app, "viewer1", "/orders/1/delete", "POST") != 403
    roles.reset_builtin(conn, "viewer", NOW, "owner")
    assert roles.role_perms(conn, "viewer") == before
    assert _decision(app, "viewer1", "/orders/1/delete", "POST") == 403
    assert [a["detail"].get("how") for a in roles.journal(conn) if a["action"] == "role_funcs"] == ["как в системе", None]
    with pytest.raises(users.UserError):
        roles.set_role(conn, "owner", {}, set(), NOW, "owner")


def test_the_guards_hold_in_the_table(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    roles.set_role(conn, "partner", {"users": 2}, set(roles.role_perms(conn, "partner")["rights"]) | {"connections"}, NOW, "owner")
    perms = roles.role_perms(conn, "partner")
    assert perms["sections"]["users"] == users.VIEW and "connections" not in perms["rights"]
    roles.set_role(conn, "chats", {}, set(roles.role_perms(conn, "chats")["rights"]) | {"price_edit"}, NOW, "owner")
    assert "price_edit" not in roles.role_perms(conn, "chats")["rights"]           # the price pages show the purchase: «Видеть закупку» first
    roles.set_role(conn, "chats", {}, set(roles.role_perms(conn, "chats")["rights"]) | {"price_edit", "money"}, NOW, "owner")
    assert "price_edit" not in roles.role_perms(conn, "chats")["rights"]           # «Правка цен» needs «Видеть закупку», not «деньги»
    roles.set_role(conn, "chats", {}, set(roles.role_perms(conn, "chats")["rights"]) | {"price_edit", "see_purchase"}, NOW, "owner")
    assert {"price_edit", "see_purchase"} <= roles.role_perms(conn, "chats")["rights"]
    roles.set_role(conn, "point", {}, set(roles.role_perms(conn, "point")["rights"]) | {"see_purchase", "see_profit", "see_bonus"}, NOW, "owner")
    assert not {"see_purchase", "see_profit", "see_bonus"} & roles.role_perms(conn, "point")["rights"]   # never a point
    roles.set_role(conn, "point", {}, set(roles.role_perms(conn, "point")["rights"]) | {"km_mark", "export_shop"}, NOW, "owner")
    assert not {"km_mark", "export_shop"} & roles.role_perms(conn, "point")["rights"]


def test_like_another_role_and_an_own_role_keeps_its_switches(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    owner = owner_client(app)
    post(owner, "/settings/roles/table/like", "tok", key="viewer", source="chats")
    viewer, chats = roles.role_perms(conn, "viewer"), roles.role_perms(conn, "chats")
    assert viewer["sections"] == chats["sections"] and viewer["rights"] == chats["rights"]
    assert "как у роли «Менеджер чатов»" in audit_text(next(a for a in roles.journal(conn) if a["action"] == "role_funcs"))
    with pytest.raises(users.UserError):
        roles.copy_like(conn, "client", "partner", NOW, "owner")                # another kind: the sections are not the same
    assert "/settings/roles/table/like" in owner.get("/settings/roles?role=partner").get_data(as_text=True)
    assert "/settings/roles/table/like" not in owner.get("/settings/roles?role=client").get_data(as_text=True)      # no other role of a client
    rid = roles.create(conn, "Старший", "chats", NOW, "owner")
    key = "r%d" % rid
    roles.set_role(conn, key, {}, set(roles.role_perms(conn, key)["rights"]) - {"export_orders"} | {"km_mark"}, NOW, "owner")
    perms = roles.role_perms(conn, key)
    assert "km_mark" in perms["rights"] and "export_orders" not in perms["rights"]
    roles.save(conn, rid, "Старший", perms["sections"], [r for r in perms["rights"] if r in users.RIGHTS], NOW, "owner")   # its own page
    assert roles.role_perms(conn, key) == perms                                     # the switches stay


def test_a_point_without_the_export_of_orders_and_working_as_a_point(tmp_path):
    app = make_app(tmp_path)
    who = dict(_people(app))
    conn = conn_of(app)
    pid = conn.execute("SELECT id FROM point").fetchone()[0]
    assert _decision(app, "point1", "/orders/export.xlsx") == 200
    assert _decision(app, "owner1", "/orders/export.xlsx", as_point=pid) == 200
    roles.set_role(conn, "point", {}, set(roles.role_perms(conn, "point")["rights"]) - {"export_orders"}, NOW, "owner")
    assert _decision(app, "point1", "/orders/export.xlsx") == 403
    assert _decision(app, "owner1", "/orders/export.xlsx", as_point=pid) == 403          # as the point: the point's switches
    assert _decision(app, "owner1", "/orders/export.xlsx") == 200
    assert who


def test_a_persons_own_tick_of_a_function(tmp_path):
    app = make_app(tmp_path)
    _people(app)
    conn = conn_of(app)
    owner = owner_client(app)
    page = owner.get("/settings/roles/user/chats1").get_data(as_text=True)
    assert 'name="r_km_mark"' in page and "Списание КМ" in page
    post(owner, "/settings/roles/user/chats1", "tok", r_km_mark="1")
    assert _decision(app, "chats1", "/orders/km/skip", "POST") == 200
    assert _decision(app, "point1", "/orders/km/skip", "POST") == 403


def test_the_export_window_reads_the_function(tmp_path):
    spec = export_any.Spec("km_queue", "К списанию", [export_any.Field("id", "Заказ", export_any.OFFICE, 8)])
    assert functions.of_spec(spec.section) == "export_km" and functions.of_spec("dash_sales") == "export_dashboard"
    assert functions.of_spec("shop_orders") == "export_shop" and functions.of_spec("fin_journal") == "export_finance"


# ---- the money on the pages: three functions instead of one right (common.sees, the owner 2026-12-14) -------------------------------------



def test_the_three_money_functions_by_default_follow_the_money_right_and_never_a_point(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    for key in users.ROLES:
        perms = roles.role_perms(conn, key)
        money = "money" in perms["rights"] and key not in ("point", "client")
        assert {"see_purchase", "see_profit", "see_bonus"} <= perms["rights"] if money else not {"see_purchase", "see_profit", "see_bonus"} & perms["rights"], key
    owner = owner_client(app)
    page = owner.get("/settings/roles?role=partner").get_data(as_text=True)
    assert "Видеть закупку" in page and "Видеть прибыль" in page and "Видеть бонус + ЕЖ" in page
    assert 'name="m.point.r.see_purchase"' not in owner.get("/settings/roles?role=point").get_data(as_text=True)
    assert 'name="m.client.r.see_profit"' not in owner.get("/settings/roles?role=client").get_data(as_text=True)


def test_the_partner_without_the_profit_keeps_the_purchase_in_the_list_and_the_file(tmp_path):
    from tires_sync import orders_list
    assert orders_list.allowed(frozenset({"purchase"})) == tuple(c for c in orders_list.COLUMNS if c not in ("Прибыль %", "Прибыль ₽"))
    assert orders_list.allowed(True) == orders_list.allowed(frozenset({"purchase", "profit"}))
    assert orders_list.allowed(False) == orders_list.allowed(frozenset())
    rows = [{"values": {"Сумма MIM": 10.0, "Сумма продажи": 20.0}}]
    assert orders_list.totals(rows, frozenset({"purchase"})) == {"Сумма MIM": 10.0, "Сумма продажи": 20.0}
    app = make_app(tmp_path)
    conn = conn_of(app)
    partner, _ = person(app, "partner")
    head = head_of(partner.get("/orders/export.xlsx?xc=cost&xc=bonus&xc=profit&xc=id").get_data())
    assert "Закупка MIM, ₽" in head and "Бонус + ЕЖ, ₽" in head and "Ожидаемая прибыль, ₽" in head
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - {"see_profit"}, NOW, "owner")
    head = head_of(partner.get("/orders/export.xlsx?xc=cost&xc=bonus&xc=profit&xc=id").get_data())
    assert "Закупка MIM, ₽" in head and "Бонус + ЕЖ, ₽" in head and "Ожидаемая прибыль, ₽" not in head
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - {"see_purchase", "see_bonus"}, NOW, "owner")
    head = head_of(partner.get("/orders/export.xlsx?xc=cost&xc=bonus&xc=profit&xc=id").get_data())
    assert "Закупка MIM, ₽" not in head and "Бонус + ЕЖ, ₽" not in head
    assert partner.get("/orders?v=list").status_code == 200                 # «Итого по фильтру» without the purchase and the profit
    assert partner.get("/prices/bulk").status_code == 403                    # the price pages show the purchase
    assert partner.get("/catalog/own-below").status_code == 403


def test_the_operator_given_the_purchase_sees_it_and_nothing_else_of_the_money(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    chats, _ = person(app, "chats")
    assert chats.get("/catalog/own-below").status_code == 403
    roles.set_role(conn, "chats", {}, set(roles.role_perms(conn, "chats")["rights"]) | {"see_purchase"}, NOW, "owner")
    assert chats.get("/catalog/own-below").status_code == 200
    assert chats.get("/economics").status_code == 403                       # the analytics stay the right «деньги»
    head = head_of(chats.get("/orders/export.xlsx?xc=cost&xc=bonus&xc=profit&xc=id").get_data())
    assert "Закупка MIM, ₽" in head and "Бонус + ЕЖ, ₽" not in head and "Ожидаемая прибыль, ₽" not in head


def test_the_list_of_orders_with_one_of_the_two_money_columns(tmp_path):
    app = make_app(tmp_path)
    conn = conn_of(app)
    partner, _ = person(app, "partner")
    assert partner.get("/orders?v=list").status_code == 200
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - {"see_profit"}, NOW, "owner")
    assert partner.get("/orders?v=list").status_code == 200                  # only the purchase
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) | {"see_profit"} - {"see_purchase"}, NOW, "owner")
    assert partner.get("/orders?v=list").status_code == 200                  # only the profit
