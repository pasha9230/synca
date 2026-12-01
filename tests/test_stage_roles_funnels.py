"""«Роль этапа» and «Воронки списком» (the owner 2026-12-01, step 1 of the map): the role of a stage is its code (1:1 for the stages made
before, always equal after); the money, the points and the Google table look at the role, never at the name or the funnel; an own stage
without a role touches nothing; «Воронка 1» is the funnel of every order made before; the board shows one funnel at a time."""
from __future__ import annotations

import pytest

from panel_helpers import post
from test_order_reserve import db as order_db, stage
from test_point_income import point
from test_point_income_rules import DAY, card, issue_of

from tires_sync import order_sheet, orders, store

DONE_AT = "2026-12-12T10:00:00"
SOLD_FEE = (300, False)     # «Выполнено» writes its sale (order_autosale, 2026-12-01): the fee of the issue comes with the sale, not the arrival


def _roles_equal_codes(conn):
    rows = conn.execute("SELECT code, role FROM order_stage").fetchall()
    assert rows and all((code or "") == role for code, role in rows)


def _go(conn, cid, *roles, when=DAY):
    for role in roles:
        target = orders.role_stage(conn, role, orders.get_card(conn, cid))
        changes = {"cancel_reason": "отменил клиент"} if role == "cancel" else None
        assert orders.move_card(conn, cid, target["id"], when, "o", changes, oth_split=False), role


def _sheet(conn, cid):
    """The rows of the Google table without «Этап» (its text is the stage's name: renaming a stage renames it there, as before)."""
    return {k: {c: v for c, v in row.items() if c != "Этап"} for k, row in order_sheet.rows_of(conn, cid, DAY).items()}


# ---- the migration --------------------------------------------------------------------------------------------------------------------

def test_an_old_database_gets_the_roles_one_to_one_and_voronka_1(tmp_path):
    path = str(tmp_path / "old.db")
    conn = store.connect(path)
    orders.ensure_pipeline(conn, DAY)
    own = orders.add_stage(conn, "Мой этап", "#123456", "open", "", 0)
    conn.execute("DROP TRIGGER order_stage_role_insert")                   # as a database of before: no role, no funnel table
    conn.execute("UPDATE order_stage SET role = ''")
    conn.execute("DROP TABLE order_pipeline")
    conn.commit()
    conn.close()
    conn = store.connect(path)                                             # the migration runs on the next start
    _roles_equal_codes(conn)
    assert orders.get_stage(conn, own)["role"] == ""
    assert {s["role"] for s in orders.list_stages(conn) if s["role"]} == {d[0] for d in orders.DEFAULT_STAGES}
    assert [(p["id"], p["name"]) for p in orders.list_pipelines(conn)] == [(1, "Воронка 1")]
    assert {r[0] for r in conn.execute("SELECT DISTINCT pipeline_id FROM order_stage")} == {1}


def test_the_role_follows_the_code_whoever_writes_the_stage(tmp_path):
    conn = order_db(tmp_path)
    conn.execute("INSERT INTO order_stage (code, name, color, position, kind) VALUES ('refused', 'Старый отказ', '#000000', 99, 'lost')")
    conn.commit()
    _roles_equal_codes(conn)
    orders.ensure_pipeline(conn, DAY)                                      # the old «refused» merges into «cancel»: still equal
    _roles_equal_codes(conn)
    cid = orders.create_card(conn, {"client_name": "Иван"}, DAY, "o")
    assert orders.get_card(conn, cid)["pipeline_id"] == 1


# ---- renaming changes nothing of the money and the table ------------------------------------------------------------------------------

def test_renaming_a_stage_changes_neither_the_fee_nor_the_table(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    before = card(conn, a, phone="+7 900 000 00 01")
    _go(conn, before, "placed", "moving", "at_point", "done", when=DONE_AT)
    fee, rows = issue_of(conn, a)[before], _sheet(conn, before)
    for s in orders.list_stages(conn):
        orders.update_stage(conn, s["id"], "Этап " + s["role"] if s["role"] else s["name"], s["color"], s["kind"], s["hint"], s["limit_hours"])
    assert issue_of(conn, a)[before] == fee == SOLD_FEE
    assert _sheet(conn, before) == rows
    after = card(conn, a, phone="+7 900 000 00 02")                         # a new order on the renamed stages: the same
    _go(conn, after, "placed", "moving", "at_point", "done", when=DONE_AT)
    assert issue_of(conn, a)[after] == SOLD_FEE


# ---- a second funnel ------------------------------------------------------------------------------------------------------------------

def test_done_of_a_second_funnel_pays_the_point_as_the_standard_one(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    second = orders.create_pipeline(conn, "Опт", DAY, {"done": "Отгружено опту", "at_point": "У точки (опт)"})
    stages = orders.list_stages(conn, second)
    assert {s["role"] for s in stages} >= set(orders.PIPELINE_ROLES) - {"talk"}
    assert next(s for s in stages if s["role"] == "done")["name"] == "Отгружено опту"
    _roles_equal_codes(conn)
    one = card(conn, a, phone="+7 900 000 00 01")
    _go(conn, one, "placed", "moving", "at_point", "done", when=DONE_AT)
    two = card(conn, a, phone="+7 900 000 00 02")
    orders.move_to_pipeline(conn, two, second, DAY, "o")                   # «Новый заказ» → «Новый заказ» of «Опт»
    assert orders.get_card(conn, two)["stage"]["pipeline_id"] == second
    _go(conn, two, "placed", "moving", "at_point", "done", when=DONE_AT)
    got = orders.get_card(conn, two)
    assert got["stage"]["name"] == "Отгружено опту" and got["stage"]["pipeline_id"] == second and got["pipeline_id"] == second
    assert issue_of(conn, a)[two] == issue_of(conn, a)[one] == SOLD_FEE
    assert _sheet(conn, two).keys() and [set(r) for r in _sheet(conn, two).values()] == [set(r) for r in _sheet(conn, one).values()]


def test_moving_between_funnels_keeps_the_role_and_writes_no_stage_move(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    second = orders.create_pipeline(conn, "Сайт", DAY)
    cid = card(conn, a)
    _go(conn, cid, "placed", "moving", "at_point")
    entered = orders.get_card(conn, cid)["entered_at"]
    stage_moves = conn.execute("SELECT COUNT(*) FROM order_event WHERE order_id = ? AND kind = 'stage'", (cid,)).fetchone()[0]
    orders.move_to_pipeline(conn, cid, second, "2026-12-11T10:00:00", "o")
    got = orders.get_card(conn, cid)
    assert got["stage"]["role"] == "at_point" and got["stage"]["pipeline_id"] == second and got["entered_at"] == entered
    assert conn.execute("SELECT COUNT(*) FROM order_event WHERE order_id = ? AND kind = 'stage'", (cid,)).fetchone()[0] == stage_moves
    _go(conn, cid, "done", when=DONE_AT)                                    # the code's moves stay in the order's funnel
    assert orders.get_card(conn, cid)["stage"]["pipeline_id"] == second
    assert issue_of(conn, a)[cid] == SOLD_FEE
    with pytest.raises(orders.OrderError):
        orders.move_to_pipeline(conn, cid, second, DAY, "o")


def test_an_own_stage_without_a_role_touches_nothing(tmp_path):
    conn = order_db(tmp_path)
    a = point(conn, "Альфа")
    own = orders.add_stage(conn, "Проверка документов", "#123456", "open", "", 0)
    assert orders.get_stage(conn, own)["role"] == ""
    with_own, plain = card(conn, a, phone="+7 900 000 00 01"), card(conn, a, phone="+7 900 000 00 02")
    _go(conn, with_own, "placed", "moving")
    assert orders.move_card(conn, with_own, own, DAY, "o")                  # a stop on the own stage on the way
    _go(conn, with_own, "at_point", "done", when=DONE_AT)
    _go(conn, plain, "placed", "moving", "at_point", "done", when=DONE_AT)
    assert issue_of(conn, a)[with_own] == issue_of(conn, a)[plain] == SOLD_FEE
    assert not conn.execute("SELECT 1 FROM order_arrival WHERE order_id = ? AND undone_at IS NOT NULL", (with_own,)).fetchone()


def test_a_name_of_another_role_is_refused_and_funnels_are_kept_apart(tmp_path):
    conn = order_db(tmp_path)
    with pytest.raises(orders.OrderError):
        orders.add_stage(conn, orders.stage_name(conn, "done"), "#123456", "open", "", 0)      # the journal would take it for «Выполнено»
    second = orders.create_pipeline(conn, "Опт", DAY)
    own = orders.add_stage(conn, "Отгрузка", "#123456", "open", "", 0, pipeline_id=second)
    assert own in {s["id"] for s in orders.list_stages(conn, second)} and own not in {s["id"] for s in orders.list_stages(conn)}
    with pytest.raises(orders.OrderError):
        orders.create_pipeline(conn, "опт", DAY)                                # the same name
    with pytest.raises(orders.OrderError):
        orders.delete_pipeline(conn, orders.DEFAULT_PIPELINE)
    for s in orders.list_stages(conn, second):
        if s["role"] and s["role"] != "talk":
            with pytest.raises(orders.OrderError):
                orders.delete_stage(conn, s["id"])                              # the roles stay in every funnel
    orders.delete_pipeline(conn, second)
    assert not conn.execute("SELECT 1 FROM order_stage WHERE pipeline_id = ?", (second,)).fetchone()


def test_a_funnel_with_an_order_cannot_be_deleted(tmp_path):
    conn = order_db(tmp_path)
    second = orders.create_pipeline(conn, "Опт", DAY)
    cid = orders.create_card(conn, {"client_name": "Иван"}, DAY, "o", stage=orders._first_stage(conn, second))
    assert orders.get_card(conn, cid)["pipeline_id"] == second
    with pytest.raises(orders.OrderError):
        orders.delete_pipeline(conn, second)


# ---- the board and the settings --------------------------------------------------------------------------------------------------------

def _office(tmp_path):
    from test_orders_pages import setup
    app, client, tok, conn = setup(tmp_path)
    return app, client, tok, conn


def test_the_board_shows_one_funnel_at_a_time(tmp_path):
    app, client, tok, conn = _office(tmp_path)
    orders.ensure_pipeline(conn, DAY)
    first = orders.create_card(conn, {"client_name": "Первый Клиент"}, DAY, "o")
    page = client.get("/orders").get_data(as_text=True)
    assert "Первый Клиент" in page and "data-funnel-filter" not in page          # one funnel: the board as before
    second = orders.create_pipeline(conn, "Опт", DAY, {"new": "Новый опт"})
    other = orders.create_card(conn, {"client_name": "Оптовый Клиент"}, DAY, "o", stage=orders._first_stage(conn, second))
    page = client.get("/orders").get_data(as_text=True)
    assert "data-funnel-filter" in page and "Первый Клиент" in page and "Оптовый Клиент" not in page
    page = client.get("/orders?f=%d" % second).get_data(as_text=True)
    assert "Оптовый Клиент" in page and "Первый Клиент" not in page and "Новый опт" in page
    page = client.get("/orders?v=list&f=%d" % second).get_data(as_text=True)
    assert "Оптовый Клиент" in page and "Первый Клиент" not in page
    assert first != other


def test_the_settings_make_a_funnel_and_show_the_roles(tmp_path):
    app, client, tok, conn = _office(tmp_path)
    page = client.get("/orders/settings").get_data(as_text=True)
    assert "Воронки и этапы" in page and "Роль: Выполнено" in page and "Роль: На точке" in page
    resp = post(client, "/orders/settings/pipeline/add", tok, name="Опт", role_done="Отгружено опту")
    assert resp.status_code == 302
    second = next(p["id"] for p in orders.list_pipelines(conn) if p["name"] == "Опт")
    page = client.get("/orders/settings?f=%d" % second).get_data(as_text=True)
    assert "Отгружено опту" in page and "Удалить воронку" in page
    post(client, "/orders/settings/stage/add", tok, name="Отгрузка", color="#123456", kind="open", limit_hours="0", f=str(second))
    assert any(s["name"] == "Отгрузка" and s["role"] == "" for s in orders.list_stages(conn, second))
    post(client, "/orders/settings/pipeline/%d/delete" % second, tok)
    assert [p["id"] for p in orders.list_pipelines(conn)] == [1]


def test_a_funnel_with_a_deleted_order_cannot_be_deleted(tmp_path):
    from tires_sync import trash
    conn = order_db(tmp_path)
    second = orders.create_pipeline(conn, "Опт", DAY)
    cid = orders.create_card(conn, {"client_name": "Иван"}, DAY, "o", stage=orders._first_stage(conn, second))
    trash.delete_order(conn, cid, DAY, "o")
    with pytest.raises(orders.OrderError):                                  # it could come back onto a stage that is gone
        orders.delete_pipeline(conn, second)
