"""The owner 2026-12-04 (the card of a record of storage, «Согласование возврата»):
1. the kind of the task of the return read «Вернуть» beside the date — a button that did nothing: it is «Возврат поставщику», a label;
2. a refusal keeps the client and the Avito chat in the client's cancelled order until the tyres are sold from «На ОТХ» or given back to
   the supplier; the record shows who refused (the look only), nothing goes to that client, the new buyer never gets the old chat;
3. «Ещё ⋯» of the card: «Отмена заказа…», «Невыкуп…», «Возврат поставщику…» in groups, one window with a tab each — the same moves as before."""
from __future__ import annotations

from panel_helpers import post
from test_order_reserve import card_at, chat_of, db, stage
from test_roles import sign_in
from test_oth_sale import new_order, panel, take
from test_oth_storage import LATER, MOVED, at_point, record, split
from tires_sync import order_autosend, order_manager as mgr, order_oth, orders, oth_storage, tasks, users

OTH_SPLIT = True                       # conftest: the records of storage are made (as in test_oth_storage)


def chats_of(conn, cid):
    return [r[0] for r in conn.execute("SELECT id FROM avito_chat WHERE order_id = ? ORDER BY id", (cid,))]


def card_page(client, cid):
    return client.get("/orders/%d" % cid).get_data(as_text=True)


# ---- 1. the kind of the task of the return -------------------------------------------------------------------------------------------

def test_the_return_task_is_labelled_as_a_kind_not_a_button(tmp_path):
    app, owner, tok, conn = panel(tmp_path)
    cid, x = split(conn)
    order_oth._ensure_task(conn, x, LATER, "o")
    conn.commit()
    [task] = [tasks.get(conn, r[0]) for r in conn.execute("SELECT id FROM callback_task WHERE order_id = ?", (x,))]
    assert task["kind"] == "return" and task["kind_label"] == "Возврат поставщику" and task["title"] == order_oth.RETURN_TASK
    page = card_page(owner, x)
    row = page[page.index('data-task="%d"' % task["id"]):]
    row = row[:row.index("</div>")]
    assert '<span class="kind-mark kind--' in row and 'title="Вид задачи">Возврат поставщику</span>' in row
    assert ">Вернуть<" not in row and "badge" not in row.split("ml-auto")[0]                # no button-like badge, the actions are «Выполнено»/«Отменить»
    assert "Выполнено</button>" in row and "Отменить</button>" in row


# ---- 2. the refused client stays with the order, the record shows them -----------------------------------------------------------

def test_the_split_keeps_the_client_and_the_chat_in_the_cancelled_order(tmp_path):
    conn = db(tmp_path)
    cid = at_point(conn)
    chat = chat_of(conn, cid)
    assert orders.move_card(conn, cid, stage(conn, "oth"), MOVED, "o", changes={"cancel_reason": "не выкупил"})
    x = record(conn, cid)
    a = orders.get_card(conn, cid)
    assert (a["client_name"], a["client_phone"]) == ("Иван", "+7 900 111 22 33") and chats_of(conn, cid) == [chat]
    assert chats_of(conn, x) == [] and orders.get_card(conn, x)["avito_chat"] == ""             # nothing of the client is copied into the record
    shown = oth_storage.refused_client(conn, orders.get_card(conn, x))
    assert shown == {"order": cid, "name": "Иван", "phone": "+7 900 111 22 33", "chats": [{"id": chat, "name": "без имени"}]}
    assert oth_storage.refused_client(conn, a) is None                                          # the order itself is no record


def test_no_autosend_reaches_the_refused_client(tmp_path):
    conn = db(tmp_path)
    cid = at_point(conn)
    chat_of(conn, cid)
    order_autosend.add(conn, cid, "deal", "2026-10-22T12:00", "Напоминаем о заказе", MOVED, "o")
    assert orders.move_card(conn, cid, stage(conn, "oth"), MOVED, "o", changes={"cancel_reason": "отказ"})
    sent = []
    order_autosend.run(conn, "2026-10-22T12:00:30", lambda row, text, token: sent.append((row, text)))
    assert sent == []                                                                           # the cancelled order: its autosend is cancelled
    assert chats_of(conn, record(conn, cid)) == []                                              # the record has no chat to write to


def test_the_new_buyer_never_gets_the_old_chat_and_the_record_stops_showing_the_client(tmp_path):
    conn = db(tmp_path)
    cid = at_point(conn)
    chat = chat_of(conn, cid)
    orders.move_card(conn, cid, stage(conn, "oth"), MOVED, "o", changes={"cancel_reason": "отказ"})
    x = record(conn, cid)
    b = new_order(conn, qty=4)
    assert take(conn, b, now=LATER) == 4
    assert chat not in chats_of(conn, b) and chats_of(conn, cid) == [chat]                     # the old chat stays with the old order
    assert orders.get_card(conn, b)["client_name"] == "Пётр"
    assert oth_storage.refused_client(conn, orders.get_card(conn, x)) is None                  # sold from «На ОТХ»: the record no longer shows them


def test_the_return_to_the_supplier_ends_the_link(tmp_path):
    conn = db(tmp_path)
    cid = at_point(conn)
    chat_of(conn, cid)
    orders.move_card(conn, cid, stage(conn, "oth"), MOVED, "o", changes={"cancel_reason": "отказ"})
    x = record(conn, cid)
    assert orders.move_card(conn, x, stage(conn, orders.RETURN_AGREE), LATER, "o")
    assert oth_storage.refused_client(conn, orders.get_card(conn, x))["order"] == cid         # still the tyres of that refusal
    assert orders.move_card(conn, x, stage(conn, "return"), "2026-10-22T10:00:00", "o", return_exception="тест",
                           changes={"return_kind": "supplier", "return_reason": "не продали", "return_amount": "16000"})
    assert oth_storage.refused_client(conn, orders.get_card(conn, x)) is None                  # given back: the record names only the order


def test_the_card_of_the_record_shows_who_refused(tmp_path):
    app, owner, tok, conn = panel(tmp_path)
    cid = at_point(conn)
    chat = chat_of(conn, cid)
    orders.move_card(conn, cid, stage(conn, "oth"), MOVED, "o", changes={"cancel_reason": "отказ"})
    x = record(conn, cid)
    page = card_page(owner, x)
    block = page[page.index("data-refused-client"):]
    block = block[:block.index("</span>")]
    assert "Иван" in block and 'href="/chats/%d"' % chat in block and 'href="/orders/%d"' % cid in block
    assert "data-refused-client" not in card_page(owner, cid)                                    # the order itself shows its own client as before


# ---- 3. «Ещё ⋯»: «Отмена», «Невыкуп», «Возврат поставщику» ---------------------------------------------------------------------------

def menu_of(page):
    start = page.index('<details class="menu owin-menu">')
    return page[start:page.index("</details>", start)]


def test_the_menu_has_groups_and_the_three_items_open_their_tab(tmp_path):
    app, owner, tok, conn = panel(tmp_path)
    cid = at_point(conn)
    page = card_page(owner, cid)
    menu = menu_of(page)
    assert menu.index("Возврат и отмена") < menu.index("Опасные действия")
    for part, name in (("cancel", "Отмена заказа…"), ("refuse", "Невыкуп…"), ("return", "Возврат поставщику…")):
        assert 'data-open-modal="finish-window" data-finish-part="%s">%s' % (part, name) in menu
    assert menu.index("Опасные действия") < menu.index('form="ow-delete"')
    win = page[page.index('id="finish-window"'):]
    for part in ("cancel", "refuse", "return"):
        assert 'data-finish-tab' in win and 'value="%s" data-finish-tab' % part in win and 'data-finish-part="%s"' % part in win
    assert "«О»" in win and "«Н»" in win


def test_refuse_from_the_menu_goes_the_existing_way_to_oth(tmp_path):
    app, owner, tok, conn = panel(tmp_path)
    cid = at_point(conn)
    cancel = stage(conn, "cancel")
    r = post(owner, "/orders/%d/move" % cid, tok, stage_id=str(cancel), cancel_kind="не выкупил", cancel_reason="")
    assert r.status_code == 302 and r.headers["Location"].endswith("#oth-offer")               # the question «Шины остаются на точке» as before
    assert orders.get_card(conn, cid)["stage"]["code"] == "at_point"
    post(owner, "/orders/%d/move" % cid, tok, stage_id=str(stage(conn, "oth")), oth_answer="yes", cancel_reason="не выкупил")
    a = orders.get_card(conn, cid)
    assert a["stage"]["code"] == "cancel" and a["cancel_reason"] == "отказ клиента: не выкупил" and oth_storage.record_of(conn, cid)


def test_cancel_from_the_menu_is_the_stage_with_its_reason(tmp_path):
    app, owner, tok, conn = panel(tmp_path)
    cid = new_order(conn, qty=4)
    post(owner, "/orders/%d/move" % cid, tok, stage_id=str(stage(conn, "cancel")), cancel_kind="отменил клиент", cancel_reason="передумал")
    a = orders.get_card(conn, cid)
    assert a["stage"]["code"] == "cancel" and a["cancel_reason"] == "отменил клиент: передумал"


def test_refuse_is_offered_wherever_cancel_is_and_the_point_can_give_such_an_order_back(tmp_path):
    """Review #173: «не выкупил» must stay reachable on every stage «Отмена» is (ОТХ, the return, «Выполнено»…): an order cancelled so is
    one the point closes by its «Возврат отдал» (order_manager._return_from)."""
    app, owner, tok, conn = panel(tmp_path)
    cid, x = split(conn)
    for card in (x, card_at(conn, "moving", MOVED)):
        page = card_page(owner, card)
        assert 'data-finish-part="refuse">Невыкуп…' in menu_of(page) and 'value="refuse" data-finish-tab' in page
    moving = card_at(conn, "moving", MOVED)
    post(owner, "/orders/%d/move" % moving, tok, stage_id=str(stage(conn, "cancel")), cancel_kind="не выкупил", cancel_reason="")
    card = orders.get_card(conn, moving)
    assert card["stage"]["code"] == "cancel" and card["cancel_reason"] == "не выкупил" and mgr._return_from(card)


def test_a_point_never_sees_who_refused(tmp_path):
    app, owner, tok, conn = panel(tmp_path)
    cid = at_point(conn)
    chat_of(conn, cid)
    orders.move_card(conn, cid, stage(conn, "oth"), MOVED, "o", changes={"cancel_reason": "отказ"})
    x = record(conn, cid)
    assert "data-refused-client" in card_page(owner, x)
    pid = orders.get_card(conn, x)["point_id"]
    users.add_user(conn, "beta", "пароль-для-точки-1", MOVED, role="point", point_id=pid)
    sign_in(owner, conn, "beta")
    page = card_page(owner, x)
    assert "data-refused-client" not in page and "Иван" not in page and "+7 900 111 22 33" not in page
