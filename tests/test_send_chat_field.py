"""A message to the client of an order with no chat bound goes to the chat its field «Чат Авито» names (the owner 2026-12-08, orders №725,
№701: the link saved, the chat not bound; №727, №693: the chat of the link is the neighbouring order's of the same client). A free chat is
bound first as a person binds it; a chat of another order stays that order's (only the same client's); a link that names no chat of the
panel, a chat the owner unlinked and an account that may not write say why. A 402 to the end tells the administrator once a day per
account (the repeats are unchanged). Nothing goes to Avito here (the http is a fake)."""
from __future__ import annotations

import pytest

from test_manual_order_messages import make, message, ready
from test_send_popup import SENT, _texts
from test_send_settle import refused402, settle, at
from test_chat_send_refusal import Refusing
from test_stuck_sending import NOW, env, journal  # noqa: F401  (env is a fixture)
from tires_sync import chat_deals as deals, chats, cli, order_engine as engine, order_manager, orders, unsent


def _page_of(chat: dict) -> str:
    return "https://www.avito.ru/profile/messenger/channel/%s" % chat["chat_id"]


def _send(client, tok, card_id, task, chat_row):
    return client.post("/orders/%d/task/%d/send" % (card_id, task["id"]), data={"csrf": tok, "text": task["body"], "chat": str(chat_row)},
                       headers={"X-Requested-With": "fetch"})


def _unbound_order(client, tok, conn, chat: dict, **fields) -> int:
    """An order whose field names the chat while the chat is not bound to it (what the panel had for №725 and №701)."""
    cid = make(client, tok, avito_chat=_page_of(chat), **fields)
    conn.execute("UPDATE avito_chat SET order_id = NULL WHERE order_id = ?", (cid,))
    conn.commit()
    return cid


def _events(conn, card_id) -> list:
    return [r[0] for r in conn.execute("SELECT text FROM order_event WHERE order_id = ? ORDER BY id", (card_id,))]


def test_a_free_chat_of_the_field_is_bound_and_the_message_goes_to_it(tmp_path):
    app, client, tok, conn, _tanya, ivan = ready(tmp_path, SENT)
    cid = _unbound_order(client, tok, conn, ivan)
    task = message(conn, cid)
    chat, why = engine.send_target(conn, task)
    assert why == "" and chat["id"] == ivan["id"] and chat["order"] is None
    r = _send(client, tok, cid, task, ivan["id"])
    assert r.get_json()["ok"], r.get_data(as_text=True)[:300]
    sent = _texts(app)
    assert len(sent) == 1 and ivan["chat_id"] in sent[0][1]
    assert chats.get_chat(conn, ivan["id"])["order_id"] == cid                              # bound as a person binds it
    assert any("привязан по полю «Чат Авито»" in t for t in _events(conn, cid))
    assert engine.send_target(conn, task)[0]["id"] == ivan["id"]


def test_a_chat_of_another_order_of_the_same_client_gets_the_message_and_stays_that_orders(tmp_path):
    app, client, tok, conn, _tanya, ivan = ready(tmp_path, SENT)
    other = orders.create_card(conn, dict(client_name="Иван"), NOW, "o")
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (other, ivan["id"]))
    conn.commit()
    cid = make(client, tok, avito_chat=_page_of(ivan))
    assert chats.get_chat(conn, ivan["id"])["order_id"] == other                            # the save did not move it
    task = message(conn, cid)
    chat, why = engine.send_target(conn, task)
    assert why == "" and chat["id"] == ivan["id"] and chat["order"] == other
    r = _send(client, tok, cid, task, ivan["id"])
    assert r.get_json()["ok"], r.get_data(as_text=True)[:300]
    assert len(_texts(app)) == 1 and chats.get_chat(conn, ivan["id"])["order_id"] == other  # never moved
    assert any("в чат Ч-%d заказа №%d" % (ivan["id"], other) in t for t in _events(conn, cid))


def test_a_chat_of_another_clients_order_gets_nothing(tmp_path):
    app, client, tok, conn, _tanya, ivan = ready(tmp_path, SENT)
    other = orders.create_card(conn, dict(client_name="Пётр", client_phone="+7 900 111-22-33"), NOW, "o")
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (other, ivan["id"]))
    conn.commit()
    cid = make(client, tok, avito_chat=_page_of(ivan), client_phone="+7 900 444-55-66")
    task = message(conn, cid)
    chat, why = engine.send_target(conn, task)
    assert chat is None and why == engine.FIELD_OTHER % ("Ч-%d" % ivan["id"], other)
    r = _send(client, tok, cid, task, ivan["id"])
    assert not r.get_json()["ok"] and _texts(app) == []
    assert unsent.of_order(conn, cid)                                                       # shown as «не дошло»: a person decides


def test_the_same_name_with_a_phone_on_one_side_only_is_not_the_same_client(tmp_path):
    """Review: a chat order with no phone and a name from Avito is never taken by the name alone for an order with a phone."""
    app, client, tok, conn, _tanya, ivan = ready(tmp_path, SENT)
    other = orders.create_card(conn, dict(client_name="Иван"), NOW, "o")
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ?", (other, ivan["id"]))
    conn.commit()
    cid = make(client, tok, avito_chat=_page_of(ivan), client_phone="+7 900 444-55-66")
    chat, why = engine.send_target(conn, message(conn, cid))
    assert chat is None and why == engine.FIELD_OTHER % ("Ч-%d" % ivan["id"], other)


def test_a_link_that_names_no_chat_of_the_panel_says_so(tmp_path):
    app, client, tok, conn, _tanya, _ivan = ready(tmp_path, SENT)
    cid = make(client, tok, avito_chat="https://www.avito.ru/profile/messenger/channel/u2i-nothere123")
    chat, why = engine.send_target(conn, message(conn, cid))
    assert chat is None and why == engine.FIELD_MISSING
    assert why == "В поле «Чат Авито» ссылка, которой нет в чатах панели — проверьте ссылку или аккаунт."
    assert order_manager._client_chat(conn, cid) == (None, "в поле «Чат Авито» ссылка, которой нет в чатах панели — проверьте ссылку или аккаунт")
    assert _texts(app) == []


def test_an_empty_field_says_no_chat_as_before(tmp_path):
    app, client, tok, conn, _tanya, _ivan = ready(tmp_path)
    cid = make(client, tok)
    assert engine.send_target(conn, message(conn, cid)) == (None, engine.NO_CHAT_WHY)


def test_a_chat_the_owner_unlinked_is_not_taken(tmp_path):
    app, client, tok, conn, _tanya, ivan = ready(tmp_path, SENT)
    cid = _unbound_order(client, tok, conn, ivan)
    conn.execute("UPDATE avito_chat SET unlinked = 1 WHERE id = ?", (ivan["id"],))
    conn.commit()
    task = message(conn, cid)
    chat, why = engine.send_target(conn, task)
    assert chat is None and why == engine.FIELD_UNLINKED % ("Ч-%d" % ivan["id"])
    assert not _send(client, tok, cid, task, ivan["id"]).get_json()["ok"]
    assert _texts(app) == [] and chats.get_chat(conn, ivan["id"])["order_id"] in (None, 0)
    assert deals.bind_named_chats(conn, NOW) == 0 and chats.get_chat(conn, ivan["id"])["order_id"] in (None, 0)


def test_an_account_that_may_not_write_sends_nothing_and_binds_nothing(tmp_path):
    app, client, tok, conn, _tanya, ivan = ready(tmp_path, SENT)
    cid = _unbound_order(client, tok, conn, ivan)
    conn.execute("UPDATE account SET chats_send = 0")
    conn.commit()
    task = message(conn, cid)
    assert engine.send_target(conn, task) == (None, engine.NO_SEND_WHY)
    assert not _send(client, tok, cid, task, ivan["id"]).get_json()["ok"]
    assert _texts(app) == [] and chats.get_chat(conn, ivan["id"])["order_id"] in (None, 0)


def test_the_messages_that_go_by_themselves_take_the_field_too(tmp_path):
    app, client, tok, conn, _tanya, ivan = ready(tmp_path)
    cid = _unbound_order(client, tok, conn, ivan)
    went = []
    status, why, _copy = order_manager.send_to_client(conn, orders.get_card(conn, cid), "Добрый день", "tok-field", lambda c, t, k: went.append(c),
                                                      NOW)
    assert (status, why) == ("sent", "") and went == [ivan["id"]]
    assert chats.get_chat(conn, ivan["id"])["order_id"] == cid


def test_the_minute_binds_the_free_chat_of_a_saved_field(tmp_path):
    """The cause of №725/№701: the link was saved while its chat was not in the panel yet (or by someone without «Чаты»); the minute's
    sync binds it once the chat is there, only when one order names it."""
    app, client, tok, conn, _tanya, ivan = ready(tmp_path)
    cid = _unbound_order(client, tok, conn, ivan)
    now = orders.get_card(conn, cid)["created_at"]
    assert deals.bind_named_chats(conn, now) == 1
    assert chats.get_chat(conn, ivan["id"])["order_id"] == cid
    assert any("привязан по полю «Чат Авито»" in t for t in _events(conn, cid))
    assert deals.bind_named_chats(conn, now) == 0                                           # once


def test_the_minute_leaves_a_chat_two_orders_name(tmp_path):
    app, client, tok, conn, _tanya, ivan = ready(tmp_path)
    one = _unbound_order(client, tok, conn, ivan)
    _unbound_order(client, tok, conn, ivan)
    assert deals.bind_named_chats(conn, orders.get_card(conn, one)["created_at"]) == 0
    assert chats.get_chat(conn, ivan["id"])["order_id"] in (None, 0)


# --- 402: the administrator is told once a day per account -------------------------------------------------------------------------------

def test_a_402_to_the_end_tells_the_administrator_once_a_day(env, monkeypatch):
    conn, chat_row, _card = env
    told = []
    monkeypatch.setattr(cli, "_alert", lambda conn_, box, text, **kw: told.append((text, kw.get("critical"))) or True)
    sender = Refusing(*[refused402() for _ in range(4)])
    with pytest.raises(chats.ChatSendRetry):
        chats.send_reply(conn, sender, chat_row, "Добрый день", "tok-1", NOW, "owner")
    cli._refused_402_look(conn, None, NOW)
    assert told == []                                                                       # a first 402 is repeated, not told
    settle(conn, sender, at(61))
    settle(conn, sender, at(122))
    assert settle(conn, sender, at(183)) == {"failed": 1}                                   # the repeats are as they were
    cli._refused_402_look(conn, None, at(183))
    name = conn.execute("SELECT name FROM account").fetchone()[0]
    assert told == [(chats.REFUSED_402_TEXT % name, True)]
    assert "нет подписки с API мессенджера на аккаунте %s — проверьте оплату" % name in told[0][0]
    cli._refused_402_look(conn, None, at(240))
    account = conn.execute("SELECT account_id FROM avito_chat WHERE id = ?", (chat_row,)).fetchone()[0]
    chats.flag_402(conn, account, at(300))                                                  # another refusal the same day: nothing new
    cli._refused_402_look(conn, None, at(300))
    assert len(told) == 1
    chats.flag_402(conn, account, "2026-10-14T09:00:00")                                    # the next day: told again
    cli._refused_402_look(conn, None, "2026-10-14T09:00:00")
    assert len(told) == 2
