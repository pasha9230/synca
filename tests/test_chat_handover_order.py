"""The order of a client a point handed over from «Чаты» (the owner 2026-12-05): the point's handed client as through «Звонки» or the form —
«Какая точка передала клиента» (its bonus of the handoff and its KPI by the rules as they are), «Переданные клиенты», «Передан вами» on its
«Рабочее место»; only an order made after the handover. And the search by the chat's number «Ч-7684»."""
from __future__ import annotations

import pytest

from test_point_rights import bind, world
from test_roles import person
from tires_sync import chat_handover, chats, order_manager as mgr, order_report, orders, point_notify, point_payouts, store, users

HANDED = "2026-12-05T10:00:00"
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
    return w


def _order_of_chat(w, at=LATER, stage="at_point"):
    conn = w["conn"]
    card = orders.create_card(conn, {"client_name": "Покупатель", "point_id": str(w["rust"]), "source": "avito"}, at, "o")
    stage_id = next(s["id"] for s in orders.list_stages(conn) if s["code"] == stage)
    conn.execute("UPDATE order_card SET stage_id = ?, webmim_number = '9001' WHERE id = ?", (stage_id, card))
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (card, w["petr"]["id"]))
    conn.commit()
    return card


def test_the_order_made_after_the_handover_is_the_points_handed_client(w):
    conn, chat = w["conn"], w["petr"]["id"]
    chat_handover.hand(conn, w["rust"], chat, "point1", HANDED)
    rows = mgr.point_handoffs(conn, w["rust"], "2026-12-01")
    assert [(h["label"], h["status"]) for h in rows] == [("Ч-%d" % chat, "")]                  # «передан, ждёт» with no order yet
    chat_handover.take(conn, chat, "owner", HANDED)
    assert mgr.point_handoffs(conn, w["rust"], "2026-12-01")[0]["status"] == "taken"         # «взяли в работу»
    card = _order_of_chat(w)
    assert mgr.handoff_tick(conn, LATER)["chat_orders"] == 1
    assert orders.get_card(conn, card)["source"] == "pvz"
    assert order_report.handed_points(conn)[0][card] == ("id", w["rust"])                     # the bonus and the KPI: the one rule
    assert chat_handover.handed_orders(conn, w["rust"]) [card]["chat"] == chat
    [row] = mgr.point_handoffs(conn, w["rust"], "2026-12-01")
    assert row["id"] == card and row["source"] == "чат Авито Ч-%d" % chat and row["status"] == "placed" and row["status_name"] == "В работе"
    assert point_notify.week_counts(conn, w["rust"], "2026-12-01", "2026-12-07")["handed"] == 1      # one client, never twice
    page = w["manager"].get("/my-point?tab=here").get_data(as_text=True)
    assert 'data-handed-mark="mine"' in page and "Передан вами" in page
    assert chat_handover.link_orders(conn, LATER) == []                                         # once
    point_payouts.set_source_point(conn, card, "", str(w["rust"]), LATER, "owner")              # the office takes the point off
    conn.commit()
    assert chat_handover.link_orders(conn, LATER) == [] and card not in order_report.handed_points(conn)[0]
    assert 'data-handed-mark="mine"' not in w["manager"].get("/my-point?tab=here").get_data(as_text=True)


def test_another_point_never_sees_passed_by_you(w):
    conn = w["conn"]
    chat_handover.hand(conn, w["rust"], w["petr"]["id"], "point1", HANDED)
    card = _order_of_chat(w)
    conn.execute("UPDATE order_card SET point_id = ? WHERE id = ?", (w["gamma"], card))
    conn.commit()
    chat_handover.link_orders(conn, LATER)
    other, _ = person(w["app"], "point", w["gamma"], login_="gammaman")
    assert 'data-handed-mark="mine"' not in other.get("/my-point?tab=here").get_data(as_text=True)
    assert set(chat_handover.handed_orders(conn, w["gamma"])) == set()


def test_an_order_made_before_the_handover_is_not_its(w):
    conn = w["conn"]
    card = _order_of_chat(w, at="2026-12-05T09:00:00")
    chat_handover.hand(conn, w["rust"], w["petr"]["id"], "point1", HANDED)
    assert chat_handover.link_orders(conn, LATER) == []
    assert card not in order_report.handed_points(conn)[0] and orders.get_card(conn, card)["source"] == "avito"


def test_a_closed_period_keeps_the_money_of_before(w, monkeypatch):
    conn = w["conn"]
    chat_handover.hand(conn, w["rust"], w["petr"]["id"], "point1", HANDED)
    card = _order_of_chat(w)

    def closed(*args, **kwargs):
        raise point_payouts.PayoutError("Период закрыт.")
    monkeypatch.setattr(point_payouts, "_source_guard", closed)
    assert chat_handover.link_orders(conn, LATER) == []
    assert orders.get_card(conn, card)["source"] == "avito" and card not in order_report.handed_points(conn)[0]
    assert store.get_state(conn, chat_handover.LINK_MARK + "1").startswith("refused")
    monkeypatch.undo()
    assert chat_handover.link_orders(conn, LATER) == []                                          # once: never tried again


def test_the_chat_is_found_by_its_number(w):
    conn, chat = w["conn"], w["tanya"]["id"]
    for q in ("Ч-%d" % chat, "ч-%d" % chat, "Ч%d" % chat, "ч %d" % chat, "Ч–%d" % chat):
        assert chat in chats.find(conn, q), q
        assert w["owner"].get("/chats?q=" + q).headers.get("Location", "").endswith("/chats/%d" % chat), q
        assert w["owner"].get("/search?q=" + q).headers.get("Location", "").endswith("/chats/%d" % chat), q
    assert w["manager"].get("/chats?q=Ч-%d" % chat).status_code == 200                           # another account's chat: never for the point


@pytest.mark.parametrize("view", ["off", "all"])
def test_the_marks_of_the_handover_in_both_panels_and_both_views(w, view):
    conn, chat = w["conn"], w["petr"]["id"]
    for group in ("office", "point"):
        store.set_state(conn, "ui_new.%s" % group, view)
    conn.commit()
    chat_handover.hand(conn, w["rust"], chat, "point1", HANDED)
    office_list = w["owner"].get("/chats?acc=all").get_data(as_text=True)
    assert 'data-handed-mark="open"' in office_list and "Передано точкой «Альфа»" in office_list
    opened = w["owner"].get("/chats/%d" % chat).get_data(as_text=True)
    assert opened.count("Передано точкой «Альфа»") >= 2                                          # the list and the head of the chat
    point_list = w["manager"].get("/chats/%d" % chat).get_data(as_text=True)
    assert "Передано точкой «Альфа» (вами)" in point_list and 'data-handed-mark="mine"' in point_list
    other, _ = person(w["app"], "point", w["gamma"], login_="gammaman")
    assert "Передано точкой" not in other.get("/chats").get_data(as_text=True)                    # never another point's
    chat_handover.take(conn, chat, "owner", LATER)
    taken = w["owner"].get("/chats?acc=all").get_data(as_text=True)
    assert 'data-handed-mark="taken"' in taken and 'data-handed-mark="open"' not in taken          # a history, quiet
    card = _order_of_chat(w)
    chat_handover.link_orders(conn, LATER)
    for url in ("/orders/%d" % card, "/orders"):
        page = w["owner"].get(url).get_data(as_text=True)
        assert "Передан точкой «Альфа»" in page, url
    assert "Передан вами" in w["manager"].get("/my-point?tab=here").get_data(as_text=True)
    client = conn.execute("SELECT client_id FROM client_order WHERE order_id = ?", (card,)).fetchone()
    if client is None:
        client = (conn.execute("INSERT INTO client (name, created_at) VALUES ('Покупатель', ?)", (LATER,)).lastrowid,)
        conn.execute("INSERT INTO client_order (order_id, client_id) VALUES (?, ?)", (card, client[0]))
        conn.commit()
    assert "Передан точкой «Альфа»" in w["owner"].get("/clients/%d" % client[0]).get_data(as_text=True)    # CRM: the client's orders


@pytest.mark.parametrize("view", ["off", "all"])
def test_handed_clients_show_the_chat_handover_and_the_offices_outcome(w, view):
    conn, chat = w["conn"], w["petr"]["id"]
    store.set_state(conn, "ui_new.point", view)
    conn.commit()
    chat_handover.hand(conn, w["rust"], chat, "point1", HANDED)

    def page():
        return w["manager"].get("/my-point/handed").get_data(as_text=True)
    assert "Ч-%d" % chat in page() and "Ждёт офис" in page()
    chat_handover.take(conn, chat, "owner", "2026-12-05T10:30:00")
    shown = page()
    assert "Взят в работу" in shown and "data-taken-by" in shown and "owner" not in shown.split("Переданные клиенты", 1)[-1].split("</ul>")[0]
    card = _order_of_chat(w, stage="placed")
    chat_handover.link_orders(conn, LATER)
    [row] = mgr.point_handoffs(conn, w["rust"], "2026-12-01")
    assert (row["status_name"], row["tone"], row["taken_by"]) == ("В работе", "warn", "офис")
    for code, words in (("done", "Выполнен"), ("cancel", "Не состоялось")):
        conn.execute("UPDATE order_card SET stage_id = (SELECT id FROM order_stage WHERE code = ?) WHERE id = ?", (code, card))
        conn.commit()
        assert words in page(), code


def test_the_statuses_are_one_table():
    assert set(mgr.HANDED_STATUSES) >= {"", "taken", "placed", "done", "refused", "cancelled"}
    assert all(tone in ("neutral", "warn", "ok", "err") for _words, tone in mgr.HANDED_STATUSES.values())
    assert mgr.POINT_STATUS == {k: v[0] for k, v in mgr.HANDED_STATUSES.items()}


def test_handovers_made_before_this_change_are_shown_as_they_are(w):
    conn, chat = w["conn"], w["petr"]["id"]
    conn.execute("INSERT INTO chat_handover (chat_row, point_id, point_name, at, handed_by, tasks) VALUES (?, ?, 'Альфа', ?, 'point1', '[]')",
                 (chat, w["rust"], "2026-12-04T15:00:00"))                    # a row of the base as it is now: nothing else made for it
    conn.commit()
    page = w["manager"].get("/my-point/handed").get_data(as_text=True)
    assert "Ч-%d" % chat in page and "Ждёт офис" in page
    assert w["owner"].post("/chats/%d/take" % chat, data={"csrf": "tok"}).status_code == 302
    assert "Взят в работу" in w["manager"].get("/my-point/handed").get_data(as_text=True)


def test_no_second_bonus_for_a_call_handoff_nor_a_repeated_handover(w):
    """The review of #185: an order a point handed over by a call already (order_handoff) is not bound to the chat handover too; two
    handovers of one chat before the order bind it once, to the latest."""
    conn, chat = w["conn"], w["petr"]["id"]
    chat_handover.hand(conn, w["rust"], chat, "point1", HANDED)
    card = _order_of_chat(w)
    conn.execute("INSERT INTO order_handoff (order_id, message_id, point_id, created_at) VALUES (?, 'm-1', ?, ?)", (card, w["rust"], HANDED))
    conn.commit()
    assert chat_handover.link_orders(conn, LATER) == []
    assert card not in chat_handover.handed_orders(conn) and orders.get_card(conn, card)["source"] == "avito"
    assert conn.execute("SELECT COUNT(*) FROM order_source_point WHERE order_id = ?", (card,)).fetchone()[0] == 0


def test_two_handovers_of_one_chat_bind_the_order_once(w):
    conn, chat = w["conn"], w["petr"]["id"]
    chat_handover.hand(conn, w["rust"], chat, "point1", HANDED)
    chat_handover.take(conn, chat, "owner", HANDED)
    chat_handover.hand(conn, w["rust"], chat, "point1", "2026-12-05T10:30:00")
    card = _order_of_chat(w)
    assert chat_handover.link_orders(conn, LATER) == [card]
    assert chat_handover.link_orders(conn, LATER) == []
    assert chat_handover.handed_orders(conn)[card]["handover"] == 2
