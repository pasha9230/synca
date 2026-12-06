"""A point's handover is a request, never an order (the owner 2026-12-05): «Продажи → Переданные точками» for the office (the administrators
and the operators), «Взять клиента» (the first press wins), «Создать заказ» (the order «Передано точкой», the point's bonus and KPI by the
rules as they are), «Нет предложений» («Проверили, нечего предложить»: no order, no money); the point sees the outcome and may cancel its
request while nobody took it."""
from __future__ import annotations

import pytest

from panel_helpers import post
from test_point_rights import bind, world
from test_roles import person
from tires_sync import chat_handover, order_manager as mgr, order_report, orders, tasks, users

NOW = "2026-12-05T10:00:00"
LATER = "2026-12-05T11:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    from tires_sync.panel import routes_mypoint
    monkeypatch.setattr(routes_mypoint, "HANDED_DAYS", 100000)       # the fixed days of the tests stay inside «Переданные клиенты»


@pytest.fixture
def w(tmp_path):
    w = world(tmp_path)
    bind(w)
    w["manager"], _ = person(w["app"], "point", w["rust"])
    w["boss"], _ = person(w["app"], "owner", login_="boss")
    w["oper"], _ = person(w["app"], "chats", login_="oper")
    w["conn"].execute("UPDATE panel_user_role SET display_name = 'Борис' WHERE login = 'boss'")
    w["conn"].commit()
    return w


def _point(w):
    from tires_sync import order_points
    return order_points.get_point(w["conn"], w["rust"])


def _request(w, phone="+79005550011", kind="page"):
    return chat_handover.request(w["conn"], _point(w), kind, phone, {"size": "205/55 R16", "season": "summer", "brand": "", "comment": "4 шт"},
                                 "менеджер Альфа", NOW)["id"]


def test_the_list_is_the_offices_and_the_menu_lights_with_the_new_ones(w):
    rid = _request(w)
    for who in ("boss", "oper"):
        page = w[who].get("/handovers").get_data(as_text=True)
        assert 'data-handover="%d"' % rid in page and "+7 900 555-00-11" in page and "205/55 R16" in page
        assert "data-handovers-nav" in page and 'sb-count sb-count--red">1<' in page
    assert w["manager"].get("/handovers").status_code == 403
    viewer, _ = person(w["app"], "viewer", login_="look")
    assert viewer.get("/handovers").status_code == 403 and "data-handovers-nav" not in viewer.get("/chats").get_data(as_text=True)
    assert 'data-handover="%d"' % rid in w["boss"].get("/handovers?tab=all&k=page&p=%d" % w["rust"]).get_data(as_text=True)
    assert 'data-handover="%d"' % rid not in w["boss"].get("/handovers?tab=all&k=call").get_data(as_text=True)


def test_the_first_take_wins_and_the_second_is_told_who(w):
    conn = w["conn"]
    rid = _request(w)
    assert sorted(t["assignee"] for t in tasks.listing(conn, tab="all", login="boss", owner_login="boss", now=NOW, point=False)
                  if "Взять клиента" in t["title"]) == ["boss", "oper"]
    assert post(w["boss"], "/handovers/%d/take" % rid, "tok").status_code == 302
    answer = w["oper"].post("/handovers/%d/take" % rid, data={"csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
    assert "уже взял Борис" in answer
    h = chat_handover.get(conn, rid)
    assert h["taken_by"] == "boss" and not [t for t in tasks.listing(conn, tab="all", login="boss", owner_login="boss", now=NOW, point=False)
                                             if "Взять клиента" in t["title"]]
    assert 'data-handover="%d"' % rid in w["boss"].get("/handovers?tab=work").get_data(as_text=True)
    page = w["manager"].get("/my-point/handed").get_data(as_text=True)
    assert "Взят в работу" in page and "data-taken-by" in page


def test_make_order_gives_the_point_its_handed_client_and_the_order_its_mark(w):
    conn = w["conn"]
    rid = _request(w)
    r = post(w["oper"], "/handovers/%d/order" % rid, "tok")
    card_id = int(r.headers["Location"].rsplit("/", 1)[1])
    card = orders.get_card(conn, card_id)
    assert card["source"] == "pvz" and card["responsible"] == "oper" and card["point_id"] == w["rust"] and card["client_phone"] == "+79005550011"
    assert card["stage"]["code"] != orders.FROM_POINT[0]                                      # never «Передано с точки» (2026-12-05)
    assert order_report.handed_points(conn)[0][card_id] == ("id", w["rust"])                 # the bonus and the KPI: the one rule
    h = chat_handover.get(conn, rid)
    assert (h["outcome"], h["order_id"], h["taken_by"]) == ("order", card_id, "oper")
    assert "Передан точкой «Альфа»" in w["boss"].get("/orders/%d" % card_id).get_data(as_text=True)
    point = w["manager"].get("/my-point/handed").get_data(as_text=True)
    assert "В работе" in point
    assert "Передача уже закрыта" in w["boss"].post("/handovers/%d/nothing" % rid, data={"csrf": "tok"}, follow_redirects=True).get_data(as_text=True)


def test_nothing_to_offer_ends_it_without_an_order_and_without_money_also_for_a_row_of_before(w):
    conn = w["conn"]
    conn.execute("INSERT INTO chat_handover (chat_row, point_id, point_name, at, handed_by, tasks) VALUES (?, ?, 'Альфа', ?, 'point1', '[]')",
                 (w["petr"]["id"], w["rust"], "2026-12-04T15:00:00"))              # a request of before: a chat, no outcome
    conn.commit()
    old = conn.execute("SELECT id FROM chat_handover").fetchone()[0]
    orders_before = conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    page = w["boss"].get("/chats/%d" % w["petr"]["id"]).get_data(as_text=True)
    assert 'data-handover-actions="%d"' % old in page and "Создать заказ" in page and "Нет предложений" in page
    assert post(w["boss"], "/handovers/%d/nothing" % old, "tok").status_code == 302
    h = chat_handover.get(conn, old)
    assert h["outcome"] == "nothing" and h["order_id"] is None and conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == orders_before
    assert chat_handover.link_orders(conn, LATER) == []                                         # no money later either
    point = w["manager"].get("/my-point/handed").get_data(as_text=True)
    assert "Проверили, нечего предложить" in point
    assert chat_handover.open_of(conn) == {} and 'data-handover-actions' not in w["boss"].get("/chats/%d" % w["petr"]["id"]).get_data(as_text=True)


def test_the_point_cancels_its_request_until_somebody_takes_it(w):
    conn = w["conn"]
    rid = _request(w)
    page = w["manager"].get("/my-point/handed").get_data(as_text=True)
    assert 'action="/my-point/handover/%d/cancel"' % rid in page
    assert post(w["manager"], "/my-point/handover/%d/cancel" % rid, "tok").status_code == 302
    assert chat_handover.get(conn, rid)["outcome"] == "cancelled" and "Отменён точкой" in w["manager"].get("/my-point/handed").get_data(as_text=True)
    other = _request(w, phone="+79005550022")
    chat_handover.take_id(conn, other, "boss", NOW)
    with pytest.raises(chat_handover.HandoverError):
        chat_handover.cancel(conn, other, w["rust"], "point1", NOW)


def test_an_order_made_the_usual_way_for_the_phone_is_bound_to_the_request(w):
    conn = w["conn"]
    rid = _request(w, phone="+79005550033", kind="call")
    card = orders.create_card(conn, {"client_name": "Покупатель", "client_phone": "+7 900 555-00-33", "point_id": str(w["rust"])}, LATER, "boss")
    conn.commit()
    assert mgr.handoff_tick(conn, LATER).get("chat_orders") == 1
    assert chat_handover.get(conn, rid)["order_id"] == card and order_report.handed_points(conn)[0][card] == ("id", w["rust"])


def test_no_way_of_the_point_makes_an_order(w):
    conn = w["conn"]
    before = conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0]
    mgr.handoff(conn, "page-1", "панель: point1", {"phone": "+79005550044", "need": "шины"}, "", NOW, None, source="page", point=_point(w))
    chat_handover.hand(conn, w["rust"], w["petr"]["id"], "point1", NOW)
    assert conn.execute("SELECT COUNT(*) FROM order_card").fetchone()[0] == before
    assert sorted(r[0] for r in conn.execute("SELECT kind FROM chat_handover")) == ["chat", "page"]
    assert conn.execute("SELECT COUNT(*) FROM order_handoff").fetchone()[0] == 0


def test_the_first_taker_answers_for_the_order_and_a_second_order_or_bind_gives_no_second_bonus(w):
    conn = w["conn"]
    rid = _request(w, phone="+79005550044")
    chat_handover.take_id(conn, rid, "boss", NOW)
    card_id = chat_handover.make_order(conn, rid, "oper", LATER)
    assert orders.get_card(conn, card_id)["responsible"] == "boss"                 # the first «Взять клиента» answers for it
    with pytest.raises(chat_handover.HandoverError):
        chat_handover.make_order(conn, rid, "boss", LATER)
    assert chat_handover.link_orders(conn, "2026-12-05T12:00:00") == []           # the request has its order: nothing bound twice
    assert conn.execute("SELECT COUNT(*) FROM order_source_point WHERE order_id = ?", (card_id,)).fetchone()[0] == 1


def test_the_phone_binds_only_a_later_order_of_the_same_point(w):
    conn = w["conn"]
    early = orders.create_card(conn, {"client_name": "Покупатель", "client_phone": "+7 900 555-00-55", "point_id": str(w["rust"])},
                               "2026-12-05T09:00:00", "boss")
    conn.execute("UPDATE order_card SET stage_id = (SELECT id FROM order_stage WHERE code = 'cancel' LIMIT 1) WHERE id = ?", (early,))
    conn.commit()
    rid = _request(w, phone="+79005550055")
    assert chat_handover.link_orders(conn, LATER) == [] and chat_handover.get(conn, rid)["order_id"] is None   # made before the request


def test_an_order_the_office_took_the_point_off_is_not_shown_as_the_points(w):
    conn = w["conn"]
    from tires_sync import point_payouts
    rid = _request(w, phone="+79005550066")
    card_id = chat_handover.make_order(conn, rid, "boss", LATER)
    point_payouts.set_source_point(conn, card_id, "", str(w["rust"]), LATER, "boss")
    conn.commit()
    row = next(h for h in mgr.point_handoffs(conn, w["rust"], "2026-01-01") if h.get("handover") == rid)
    assert row["id"] == 0 and row["status"] == "taken"
