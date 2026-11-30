"""#83 stage 2 (the owner 2026-11-30): an order added to a client's order («Добавить заказ», «Новый заказ этому клиенту») writes to the
client's chat of that order: one client, one chat for all of their orders. The chat stays the first order's; nothing goes to Avito here
(the http is a fake)."""
from __future__ import annotations

from test_manual_order_messages import message, page, ready
from test_send_popup import SENT, _texts
from panel_helpers import post
from tires_sync import chats, order_call, order_chain as chain, order_engine as engine, order_manager, orders


def _again(client, tok, conn, card_id) -> int:
    before = {r[0] for r in conn.execute("SELECT id FROM order_card")}
    r = post(client, "/orders/%d/again" % card_id, tok)
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    made = {r[0] for r in conn.execute("SELECT id FROM order_card")} - before
    assert len(made) == 1
    return made.pop()


def _send(client, tok, card_id, task, chat_row):
    return client.post("/orders/%d/task/%d/send" % (card_id, task["id"]), data={"csrf": tok, "text": task["body"], "chat": str(chat_row)},
                       headers={"X-Requested-With": "fetch"})


def test_an_added_order_gets_the_chat_and_its_stage_message_goes_to_that_chat(tmp_path):
    app, client, tok, conn, tanya, _ivan = ready(tmp_path, SENT)
    first = tanya["order_id"]
    added = _again(client, tok, conn, first)
    assert chain.chat_order(conn, added) == first and chain.chat_order(conn, first) == first
    assert order_manager._client_chat(conn, added) == (tanya["id"], "")
    assert not order_call.no_chat(conn, orders.get_card(conn, added))                     # written to, not called
    body = page(client, added)                                                             # the card shows the chat, without «Отвязать»
    assert "Ч-%d" % tanya["id"] in body and "data-chat-shared" in body and "привязан к заказу" in body
    task = message(conn, added)                                                            # the rule of the first stage (the order's number is in it)
    chat, why = engine.send_target(conn, task)
    assert chat["id"] == tanya["id"] and why == ""
    assert "Заказ №%d принят." % added in task["body"]
    r = _send(client, tok, added, task, tanya["id"])
    assert r.get_json()["ok"], r.get_data(as_text=True)[:300]
    sent = _texts(app)
    assert len(sent) == 1 and tanya["chat_id"] in sent[0][1]
    assert engine.get_task(conn, task["id"])["status"] == "done"
    r = _send(client, tok, added, task, tanya["id"])                                       # a second press: never sent twice
    assert not r.get_json()["ok"] and len(_texts(app)) == 1
    assert chats.get_chat(conn, tanya["id"])["order_id"] == first                         # the chat stays the first order's
    assert all(t["status"] != "done" for t in engine.list_tasks(conn, first) if t["kind"] == "message")   # nothing of the first order went


def test_an_own_chat_of_the_added_order_comes_first(tmp_path):
    app, client, tok, conn, tanya, ivan = ready(tmp_path)
    added = _again(client, tok, conn, tanya["order_id"])
    post(client, "/orders/%d/save" % added, tok, chat_bind=str(ivan["id"]))
    assert chats.get_chat(conn, ivan["id"])["order_id"] == added
    assert chain.chat_order(conn, added) == added and engine.send_target(conn, message(conn, added))[0]["id"] == ivan["id"]
    assert "data-chat-shared" not in page(client, added)


def test_an_added_order_of_an_order_without_a_chat_stays_without_one(tmp_path):
    app, client, tok, conn, tanya, ivan = ready(tmp_path)
    first = orders.create_card(conn, dict(client_name="Пётр", client_phone="+7 900 555-66-77"), "2026-10-13T12:00:00", "o")
    added = _again(client, tok, conn, first)
    assert chain.chat_order(conn, added) == added
    chat, why = engine.send_target(conn, message(conn, added))
    assert chat is None and "нет чата" in why
    assert order_manager._client_chat(conn, added) == (None, "у заказа нет чата Авито")
    assert order_call.no_chat(conn, orders.get_card(conn, added))
    assert "data-chat-shared" not in page(client, added) and _texts(app) == []


def test_an_order_untied_from_the_chain_no_longer_writes_to_the_chat(tmp_path):
    app, client, tok, conn, tanya, _ivan = ready(tmp_path)
    added = _again(client, tok, conn, tanya["order_id"])
    chain.unlink(conn, added, "2026-10-13T12:05:00", "o")
    assert chain.chat_order(conn, added) == added and engine.send_target(conn, message(conn, added))[0] is None
