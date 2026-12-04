"""«Свои поля» и «Виды задач» (custom_fields, tasks.kind_types, routes_fields; the owner 2026-12-02, step 6 of the map): a field of every kind
is made and checks its values, the value shows on the card and goes to its journal, the lists filter by it, the file has it, a date is in
«Календарь»; an own kind of task is set, filtered and coloured, and the tasks the panel sets itself stay as they were."""
from __future__ import annotations

import io
from datetime import datetime

import pytest

from panel_helpers import login, make_app, post
from test_mypoint import manager
from tires_sync import custom_fields as cf, due_calendar as cal, orders, store, tasks, users

NOW = "2026-12-10T12:00:00"
PASSWORD = "пароль-для-теста-1"


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 10, 9, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    conn.commit()
    return app, client, tok, conn


def as_user(app, conn, login_, role):
    users.add_user(conn, login_, PASSWORD, NOW, role=role, display_name=login_)
    conn.commit()
    other = app.test_client()
    with other.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = login_, store.get_session_epoch(conn, login_), "tok"
    return other


def make(conn, entity, name, kind, **kw):
    return cf.save_field(conn, None, entity=entity, name=name, kind=kind, now=NOW, author="owner", **kw)


def new_card(conn, name="Иван", point_id=None):
    phone = "+7900%07d" % (1000000 + conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0])
    card_id = orders.create_card(conn, {"client_name": name, "client_phone": phone, "point_id": str(point_id) if point_id else ""}, NOW, "owner")
    conn.commit()
    return card_id


# ---- the fields ------------------------------------------------------------------------------------------------------------------------

def test_a_field_of_every_kind_keeps_only_values_of_its_kind(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    orders.ensure_pipeline(conn, NOW)
    ids = {k: make(conn, "order", "Поле " + k, k, options="Да, срочно\nНет\n\nНет") for k in cf.KINDS}
    got = {f["kind"]: f for f in cf.list_fields(conn, "order")}
    assert set(got) == set(cf.KINDS) and got["list"]["options"] == ["Да, срочно", "Нет"] and got["text"]["options"] == []
    assert cf.clean(got["text"], "  два   слова ") == "два слова"
    assert cf.clean(got["number"], "1 234,50") == "1234.5" and cf.clean(got["number"], "7") == "7"
    assert cf.clean(got["date"], "15.12.2026") == "2026-12-15" and cf.clean(got["date"], "2026-12-15") == "2026-12-15"
    assert cf.clean(got["bool"], "1") == "1" and cf.clean(got["bool"], "") == ""
    assert cf.clean(got["list"], "Нет") == "Нет"
    for kind, bad in (("number", "много"), ("date", "завтра"), ("list", "Может быть")):
        with pytest.raises(cf.FieldError):
            cf.clean(got[kind], bad)
    assert cf.shown(got["date"], "2026-12-15") == "15.12.2026" and cf.shown(got["number"], "1234.5") == "1234,5"
    with pytest.raises(cf.FieldError):
        make(conn, "order", "поле TEXT", "text")                       # the same name (any case) once per entity
    with pytest.raises(cf.FieldError):
        make(conn, "order", "Пустой список", "list")
    assert make(conn, "client", "Поле text", "text")                   # a client's field may share an order's name
    assert len(ids) == 5


def test_the_kind_and_the_entity_stay_as_made_and_the_order_changes(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    orders.ensure_pipeline(conn, NOW)
    a, b = make(conn, "order", "А", "text"), make(conn, "order", "Б", "number")
    cf.save_field(conn, b, entity="client", name="Б2", kind="date", now=NOW, author="owner")
    f = cf.get_field(conn, b)
    assert (f["entity"], f["kind"], f["name"]) == ("order", "number", "Б2")
    cf.shift_field(conn, b, -1, NOW, "owner")
    assert [x["id"] for x in cf.list_fields(conn, "order")] == [b, a]


def test_the_value_shows_on_the_card_goes_to_the_journal_and_a_wrong_one_saves_nothing(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    num, need = make(conn, "order", "Пробег", "number"), make(conn, "order", "Источник", "list", options="Сайт\nАвито", required=True)
    flag = make(conn, "order", "Срочно", "bool")
    card_id = new_card(conn)
    page = client.get("/orders/%d" % card_id).get_data(as_text=True)
    assert "Дополнительные поля" in page and "Пробег" in page and "data-field-missing" in page      # the required one is lit
    resp = post(client, "/orders/%d/fields" % card_id, tok, fields=[str(num), str(need), str(flag)], **{"cf_%d" % num: "12,5", "cf_%d" % need: "Сайт",
                                                                                                         "cf_%d" % flag: "1"})
    assert resp.status_code == 302
    assert cf.values_of(conn, "order", card_id) == {num: "12.5", need: "Сайт", flag: "1"}
    events = [r[0] for r in conn.execute("SELECT text FROM order_event WHERE order_id = ? AND kind = 'field'", (card_id,))]
    assert "Поле «Пробег» заполнено: «12,5»" in events and "Поле «Срочно»: Нет → Да" in events
    page = client.get("/orders/%d" % card_id).get_data(as_text=True)
    assert "data-field-missing" not in page and 'value="12,5"' in page and "Поле «Источник» заполнено" in page
    post(client, "/orders/%d/fields" % card_id, tok, fields=[str(num), str(need), str(flag)], **{"cf_%d" % num: "много", "cf_%d" % need: ""})
    assert cf.values_of(conn, "order", card_id) == {num: "12.5", need: "Сайт", flag: "1"}           # one wrong value: nothing saved
    post(client, "/orders/%d/fields" % card_id, tok, fields=[str(num), str(need), str(flag)], **{"cf_%d" % num: "", "cf_%d" % need: "Сайт"})
    assert cf.values_of(conn, "order", card_id) == {need: "Сайт"}                                 # emptied, unticked
    assert "Поле «Пробег» очищено (было «12,5»)" in [r[0] for r in conn.execute("SELECT text FROM order_event WHERE kind = 'field'")]


def test_a_field_of_a_funnel_or_a_stage_shows_only_there_and_a_hidden_one_nowhere(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    new = conn.execute("SELECT id FROM order_stage WHERE code = 'new' AND pipeline_id = 1").fetchone()[0]
    placed = conn.execute("SELECT id FROM order_stage WHERE code = 'placed' AND pipeline_id = 1").fetchone()[0]
    only_placed = make(conn, "order", "Только оформлен", "text", stages=[str(placed)])
    hidden = make(conn, "order", "Скрытое", "text", hidden=True)
    card_id = new_card(conn)
    shown = [r["field"]["id"] for r in cf.card(conn, "order", card_id, 1, new)]
    assert only_placed not in shown and hidden not in shown
    assert only_placed in [r["field"]["id"] for r in cf.card(conn, "order", card_id, 1, placed)]
    assert "Только оформлен" not in client.get("/orders/%d" % card_id).get_data(as_text=True)


def test_a_clients_field_on_the_card_in_the_events_and_in_the_filter_of_crm(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    vip, kind = make(conn, "client", "VIP", "bool"), make(conn, "client", "Тип клиента", "list", options="Опт\nРозница")
    a = conn.execute("INSERT INTO client (name, created_at, created_by) VALUES ('Анна', ?, 'owner')", (NOW,)).lastrowid
    b = conn.execute("INSERT INTO client (name, created_at, created_by) VALUES ('Борис', ?, 'owner')", (NOW,)).lastrowid
    conn.commit()
    assert "Дополнительные поля" in client.get("/clients/%d" % a).get_data(as_text=True)
    post(client, "/clients/%d/fields" % a, tok, fields=[str(vip), str(kind)], **{"cf_%d" % vip: "1", "cf_%d" % kind: "Опт"})
    assert cf.values_of(conn, "client", a) == {vip: "1", kind: "Опт"}
    page = client.get("/clients/%d" % a).get_data(as_text=True)
    assert "Поле «Тип клиента» заполнено: «Опт»" in page                                            # «События» of the card
    listed = client.get("/clients?cf%d=1" % vip).get_data(as_text=True)
    assert "/clients/%d" % a in listed and "/clients/%d\"" % b not in listed
    listed = client.get("/clients?cf%d=0" % vip).get_data(as_text=True)
    assert "/clients/%d\"" % b in listed and "/clients/%d\"" % a not in listed
    assert 'data-custom-filter="%d"' % kind in listed
    assert "/clients/%d\"" % a in client.get("/clients?cf%d=Опт" % kind).get_data(as_text=True)


def test_the_orders_filter_by_a_list_and_a_yes_no_and_the_file_has_the_columns(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    src, urgent = make(conn, "order", "Источник", "list", options="Сайт\nАвито"), make(conn, "order", "Срочно", "bool")
    a, b = new_card(conn, "Аркадий"), new_card(conn, "Борис")
    cf.save_values(conn, "order", a, {src: "Сайт", urgent: "1"}, NOW, "owner")
    cf.save_values(conn, "order", b, {src: "Авито"}, NOW, "owner")
    page = client.get("/orders?v=list&cf%d=1" % urgent).get_data(as_text=True)
    assert "Аркадий" in page and "Борис" not in page and 'data-custom-filter="%d"' % src in page
    page = client.get("/orders?v=list&cf%d=0" % urgent).get_data(as_text=True)
    assert "Борис" in page and "Аркадий" not in page
    assert "Борис" in client.get("/orders?v=list&cf%d=%s" % (src, "Авито")).get_data(as_text=True)
    import openpyxl
    rows = list(openpyxl.load_workbook(io.BytesIO(client.get("/orders/export.xlsx").get_data())).active.iter_rows(values_only=True))
    head = list(rows[0])
    assert head[-2:] == ["Источник", "Срочно"]
    by_client = {r[3]: r for r in rows[1:]}
    assert by_client["Аркадий"][-2:] == ("Сайт", "Да") and by_client["Борис"][-2] == "Авито"
    rows = list(openpyxl.load_workbook(io.BytesIO(client.get("/orders/export.xlsx?cf%d=1" % urgent).get_data())).active.iter_rows(values_only=True))
    assert [r[3] for r in rows[1:]] == ["Аркадий"]


def test_a_date_field_is_in_the_calendar_of_the_office_only(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    day = make(conn, "order", "Дата примерки", "date")
    birthday = make(conn, "client", "День рождения", "date")
    card_id = new_card(conn, "Пётр")
    cid = conn.execute("INSERT INTO client (name, created_at, created_by) VALUES ('Анна', ?, 'owner')", (NOW,)).lastrowid
    conn.commit()
    cf.save_values(conn, "order", card_id, {day: "2026-12-14"}, NOW, "owner")
    cf.save_values(conn, "client", cid, {birthday: "2026-12-20"}, NOW, "owner")
    found = cal.events(conn, "2026-12-01", "2026-12-31", NOW, cal.Scope(login="owner", office=True, money=True, finance=True))
    fields = [e for e in found if e["type"] == "field"]
    assert [(e["day"], e["href"]) for e in fields] == [("2026-12-14", "/orders/%d" % card_id), ("2026-12-20", "/clients/%d" % cid)]
    assert "Дата примерки" in fields[0]["title"]
    assert "field" not in cal.Scope(login="m", point=1).types()


def test_the_rights_a_point_and_an_observer_save_nothing_the_partner_changes_no_settings(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    point = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    conn.commit()
    f = make(conn, "order", "Пробег", "text")
    card_id = new_card(conn, point_id=point)
    gamma = manager(app, conn, point)
    assert "Дополнительные поля" not in gamma.get("/orders/%d" % card_id).get_data(as_text=True)
    assert post(gamma, "/orders/%d/fields" % card_id, "tok", fields=[str(f)], **{"cf_%d" % f: "x"}).status_code == 403
    viewer = as_user(app, conn, "vera", "viewer")
    assert post(viewer, "/orders/%d/fields" % card_id, "tok", fields=[str(f)], **{"cf_%d" % f: "x"}).status_code == 403
    partner = as_user(app, conn, "zaman", "partner")
    assert partner.get("/orders/settings/fields").status_code == 200
    assert post(partner, "/orders/settings/fields/save", "tok", entity="order", name="Новое", kind="text").status_code == 403
    assert post(partner, "/orders/%d/fields" % card_id, "tok", fields=[str(f)], **{"cf_%d" % f: "x"}).status_code == 302
    assert cf.values_of(conn, "order", card_id) == {f: "x"}
    assert post(client, "/orders/settings/fields/save", tok, entity="order", name="Новое", kind="list", options="А\nБ").status_code == 302
    assert [x["name"] for x in cf.list_fields(conn, "order")] == ["Пробег", "Новое"]


# ---- the kinds of tasks ----------------------------------------------------------------------------------------------------------------

def test_an_own_kind_of_task_is_set_without_a_text_with_its_default_term_filtered_and_coloured(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    assert post(client, "/orders/settings/task-types/save", tok, key="", name="Встреча", color="teal", default_hours="3").status_code == 302
    key = next(k["key"] for k in tasks.kind_types(conn) if k["name"] == "Встреча")
    assert tasks.kind_choices(conn)[key] == "Встреча"
    card_id = new_card(conn)
    post(client, "/tasks/new", tok, kind=key, order_id=str(card_id), assignee="owner", date="", time="", title="")
    task = tasks.of_place(conn, order_id=card_id)[0]
    assert (task["kind"], task["kind_label"], task["kind_key"], task["color"]) == ("other", "Встреча", key, "teal")
    assert task["due_at"] == "2026-12-10T15:00"                                     # 12:00 Moscow + 3 h
    assert "Задача: Встреча — " in conn.execute("SELECT text FROM order_event WHERE kind = 'task'").fetchone()[0]
    tasks.add(conn, kind="other", title="Сверить", due_at="2026-12-11T10:00", note="", now=NOW, author="owner", assignee="owner")
    mine = lambda kind: [t["kind_label"] for t in tasks.listing(conn, tab="all", login="owner", owner_login="owner", now=NOW, point=False, kind=kind)]
    assert mine(key) == ["Встреча"] and mine("other") == ["Другое"]
    assert "Встреча" in client.get("/tasks?tab=all&kind=%s" % key).get_data(as_text=True)
    found = [e for e in cal.events(conn, "2026-12-10", "2026-12-11", NOW, cal.Scope(login="owner", office=True)) if e["type"] == "task"]
    assert [(e["color"], e["title"]) for e in found] == [("teal", "Встреча"), ("violet", "Другое: Сверить")]
    post(client, "/orders/settings/task-types/save", tok, key=key, name="Встреча", color="teal", default_hours="3", hidden="1")
    assert key not in tasks.kind_choices(conn) and key in tasks.kind_choices(conn, with_hidden=True)
    with pytest.raises(tasks.TaskError):
        tasks.add(conn, kind=key, title="", due_at="", note="", now=NOW, author="owner", assignee="owner")


def test_the_built_in_kinds_keep_their_names_and_rules_only_the_colour_and_the_term_change(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    card_id = new_card(conn)
    with pytest.raises(tasks.TaskError):                                             # «Другое» still needs its text
        tasks.add(conn, kind="other", title="", due_at="2026-12-11T10:00", note="", now=NOW, author="owner", assignee="owner")
    with pytest.raises(tasks.TaskError):                                             # and a date, as long as no default term is set
        tasks.add(conn, kind="order", title="", due_at="", note="", now=NOW, author="owner", assignee="owner", order_id=card_id)
    post(client, "/orders/settings/task-types/save", tok, key="callback", name="Позвонить!", color="red", default_hours="2")
    kinds = {k["key"]: k for k in tasks.kind_types(conn)}
    assert kinds["callback"]["name"] == "Перезвонить" and kinds["callback"]["color"] == "red" and tasks.KINDS["callback"] == "Перезвонить"
    tid = tasks.add(conn, kind="callback", title="", due_at="", note="", now=NOW, author="owner", assignee="owner", order_id=card_id)
    t = tasks.get(conn, tid)
    assert (t["kind"], t["kind_label"], t["type_id"], t["color"], t["due_at"]) == ("callback", "Перезвонить", None, "red", "2026-12-10T14:00")
    with pytest.raises(tasks.TaskError):
        tasks.save_type(conn, "", name="перезвонить", color="red", default_hours="0", hidden=False, now=NOW, author="owner")


def test_the_tasks_the_panel_sets_itself_are_as_before(tmp_path):
    """A task set by the code (a title it looks for later, a built-in kind) reads back as it did: the same kind, label and title; its
    searches by title find it; no type."""
    conn = store.connect(tmp_path / "t.db")
    orders.ensure_pipeline(conn, NOW)
    card_id = orders.create_card(conn, {"client_name": "Иван", "client_phone": "+79001112233"}, NOW, "owner")
    tasks.save_type(conn, "", name="Встреча", color="teal", default_hours="1", hidden=False, now=NOW, author="owner")
    tid = tasks.add(conn, kind="return", title="Вернуть шины поставщику", due_at="2026-12-11T10:00", note="", now=NOW, author="system",
                    assignee="owner", order_id=card_id)
    row = conn.execute("SELECT kind, title, type_id FROM callback_task WHERE id = ?", (tid,)).fetchone()
    assert row == ("return", "Вернуть шины поставщику", None)
    t = tasks.get(conn, tid)
    assert (t["kind_label"], t["kind_key"], t["color"]) == ("Возврат поставщику", "return", "violet")
    assert conn.execute("SELECT id FROM callback_task WHERE order_id = ? AND title = ? AND done_at IS NULL", (card_id, "Вернуть шины поставщику")).fetchone()[0] == tid
    legacy = conn.execute("SELECT %s FROM callback_task WHERE id = ?" % ", ".join(tasks.FIELDS), (tid,)).fetchone()
    assert tasks._row(legacy)["kind_label"] == "Возврат поставщику"                            # a row of FIELDS alone still reads
