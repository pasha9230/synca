"""The head of an order's card in «Новый вид» (the owner's mockup 2026-12-26): the strip of the stages — every stage of the funnel is a button of the
window's form that moves the order by one press, no question (the server checks the stage's needs) — and «Ещё», which holds the rare actions."""
from __future__ import annotations

import re

import pytest

from test_office_orders_new_view import NOW, cheap_hashes, client_of, csrf, flag, html, w  # noqa: F401  (the fixtures of the same world)
from tires_sync import money_cash, order_channel, order_merge, orders


def head(text: str) -> str:
    return text[text.index("data-order-head"):text.index('class="o2c-body"')]


def stage_buttons(part: str) -> dict:
    """{stage id: tag} of the strip."""
    flow = part[part.index('class="ohead-flow"'):]
    return {int(re.search(r'value="(\d+)"', tag).group(1)): tag for tag in re.findall(r"<button[^>]*>", flow)}


def put(w, cid, code):  # noqa: F811
    stage = next(s for s in orders.list_stages(w["conn"]) if s["code"] == code)
    w["conn"].execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage["id"], cid))
    w["conn"].commit()
    return stage


@pytest.mark.parametrize("code", ["new", "placed", "shipped", "oth", "done", "cancel"])
def test_every_stage_of_the_funnel_is_one_press_of_the_windows_form(w, code):  # noqa: F811
    flag(w, "all")
    cid = w["ids"]["a"]
    w["conn"].execute("INSERT INTO order_stage (code, name, color, position, kind) VALUES ('', 'Свой этап владельца', '#98A2B3', 99, 'open')")
    now = put(w, cid, code)
    text = html(client_of(w, "owner"), "/orders/%d" % cid)
    part = head(text)
    flow = [s for s in orders.list_stages(w["conn"]) if s["kind"] in ("open", "won") and (s["code"] != "shipped" or code == "shipped")]      # «Отправлен»: another city only, or the order is on it
    buttons = stage_buttons(part)
    assert set(buttons) == {s["id"] for s in flow} - {now["id"]}
    for tag in buttons.values():
        assert 'form="ow-main"' in tag and 'formaction="/orders/%d/save"' % cid in tag and 'name="stage_id"' in tag
        assert "data-confirm" not in tag and 'title="Перенести на этап «' in tag
    form = re.search(r'<form id="ow-main"[^>]*>', text).group(0)
    assert "data-confirm" not in form and 'method="post"' in form
    assert len(re.findall(r'aria-current="step"', part[part.index("ohead-flow"):])) == 1
    assert 'class="owin-stages"' not in text                                       # no second strip in the window


def test_the_stages_of_oth_and_the_return_are_buttons_of_the_strip_not_of_a_list(w):  # noqa: F811
    """One press for every stage (the owner 2026-12-26): last in the same strip, behind a line, never in a folded <details>."""
    flag(w, "all")
    part = head(html(client_of(w, "owner"), "/orders/%d" % w["ids"]["a"]))
    flow = part[part.index("data-steps"):]
    assert "<details" not in flow and "<summary" not in flow
    by_code = {s["code"]: s for s in orders.list_stages(w["conn"])}
    buttons = stage_buttons(part)
    side = [buttons[by_code[code]["id"]] for code in orders.RETURN_STAGES]
    assert all("is-side" in tag for tag in side) and sum("is-side-first" in tag for tag in side) == 1
    assert sum("is-side" in tag for tag in buttons.values()) == len(side)
    assert max(flow.index(tag) for tag in buttons.values() if "is-side" not in tag) < min(flow.index(tag) for tag in side)


def test_since_when_the_stage_is_on_the_chip_of_the_phone_too(w):  # noqa: F811
    flag(w, "all")
    for code in ("placed", "oth", "cancel"):
        put(w, w["ids"]["a"], code)
        part = head(html(client_of(w, "owner"), "/orders/%d" % w["ids"]["a"]))
        since = re.search(r"data-stage-since>([^<]+)</dd>", part).group(1)
        chip = part[part.index('aria-current="step"'):]
        assert '<small class="ohead-since" aria-hidden="true"> · %s</small>' % since in chip[:chip.index("</small>") + 8], code


def test_an_order_of_b2b_shows_the_stages_of_its_own_funnel(w):  # noqa: F811
    flag(w, "all")
    conn, cid, client = w["conn"], w["ids"]["a"], client_of(w, "owner")
    pid = order_channel.ensure_b2b(conn, NOW)
    r = client.post("/orders/%d/pipeline" % cid, data={"csrf": csrf(client), "f": str(pid)})
    assert r.status_code == 302 and orders.get_card(conn, cid)["stage"]["pipeline_id"] == pid
    part = head(html(client, "/orders/%d" % cid))
    own = {s["id"] for s in orders.list_stages(conn, pid) if s["kind"] in ("open", "won") and s["code"] != "shipped"}
    assert set(stage_buttons(part)) == own - {orders.get_card(conn, cid)["stage_id"]}
    assert order_channel.B2B_NEW in part and "data-to-funnel" in part                # «Перенести в воронку …»: back to the first one


def test_a_merged_order_keeps_its_blocks(w):  # noqa: F811
    flag(w, "all")
    conn, ids = w["conn"], [w["ids"]["a"], w["ids"]["b"]]
    for cid in ids:
        orders.update_card(conn, cid, dict(point_id=str(w["pid"]), delivery_date="2026-10-10"), NOW, "o")
        put(w, cid, "placed")
    stage = next(s for s in orders.list_stages(conn) if s["code"] == "placed")
    new = order_merge.merge(conn, ids, stage["id"], NOW, "o", client_from=ids[0])
    conn.commit()
    client = client_of(w, "owner")
    text = html(client, "/orders/%d" % new)
    assert "Заказ № %d" % new in head(text) and stage_buttons(head(text)) and "Разъединить" in text
    source = html(client, "/orders/%d" % ids[0])
    assert "data-merged-into" in source and '/orders/%d"' % new in source and "is-stopped" in head(source)


def test_the_money_owed_to_the_client_and_the_mark_of_the_point_stay(w):  # noqa: F811
    flag(w, "all")
    conn, cid = w["conn"], w["ids"]["a"]
    put(w, cid, "cancel")
    day = money_cash.settings(conn)["start"] + "T10:00:00"                          # an order made before the counting of the money has no debt
    conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = 2000, point_id = ?, created_at = ?, entered_at = ? WHERE id = ?", (w["pid"], day, day, cid))
    conn.execute("INSERT INTO order_prepay (order_id, way, full, updated_at, updated_by) VALUES (?, 'cash', 1, ?, 't')", (cid, NOW))
    conn.execute("INSERT INTO order_handoff (order_id, message_id, point_id, created_at) VALUES (?, 'm1', ?, ?)", (cid, w["pid"], NOW))
    conn.commit()
    text = html(client_of(w, "owner"), "/orders/%d" % cid)
    assert "data-refund-due" in text and "Клиент платил" in text
    assert "data-handed-order" in text and "data-handed-mark" in text and stage_buttons(head(text))


def test_a_press_moves_forward_back_and_over_a_stage(w):  # noqa: F811
    flag(w, "all")
    client, cid = client_of(w, "owner"), w["ids"]["a"]
    by_code = {s["code"]: s["id"] for s in orders.list_stages(w["conn"])}
    client.post("/orders/%d/save" % cid, data={"csrf": csrf(client), "stage_id": str(by_code["moving"])})
    assert orders.get_card(w["conn"], cid)["stage"]["code"] == "new"                 # no point, no date of delivery: the server refuses, as before
    orders.update_card(w["conn"], cid, dict(point_id=str(w["pid"]), transfer_number="26R-1234567", delivery_date="2026-10-10"), "2026-10-07T12:00:00", "o")
    w["conn"].commit()
    assert orders.gaps_to_place(w["conn"], orders.get_card(w["conn"], cid)) == []
    for code in ("talk", "moving", "talk", "new"):
        assert by_code[code] in stage_buttons(head(html(client, "/orders/%d" % cid)))
        r = client.post("/orders/%d/save" % cid, data={"csrf": csrf(client), "stage_id": str(by_code[code])})
        assert r.status_code == 302 and r.headers["Location"].endswith("/orders/%d" % cid)
        assert orders.get_card(w["conn"], cid)["stage"]["code"] == code


def test_enter_in_a_field_saves_and_never_moves(w):  # noqa: F811
    """The browser presses the form's first button in the page: «Сохранить» stands before the buttons of the head."""
    flag(w, "all")
    text = html(client_of(w, "owner"), "/orders/%d" % w["ids"]["a"])
    first = re.search(r'<button[^>]*form="ow-main"[^>]*>', text).group(0)
    assert text.index(first) < text.index('<form id="ow-main"') and "sr-only" in first and "stage_id" not in first and "formaction" not in first


def test_the_rare_actions_are_in_more_by_the_same_rights(w):  # noqa: F811
    cid = w["ids"]["a"]
    put(w, cid, "at_point")
    marks = ("data-partial-open", "data-merge-open", "data-chain-again", 'data-finish-part="cancel"', 'form="ow-delete"')
    for who in ("owner", "zaman", "chat1", "view1"):
        client = client_of(w, who)
        flag(w, "off")
        before = html(client, "/orders/%d" % cid)
        flag(w, "all")
        text = html(client, "/orders/%d" % cid)
        part = head(text)
        menu = part[part.index("owin-menu"):part.index('class="ohead-flow"')] if "owin-menu" in part else ""
        for mark in marks:
            assert (mark in menu) == (mark in before), (who, mark)
            assert (mark in text) == (mark in menu), (who, mark)                 # nowhere else
    assert "data-merge-open" not in text and not stage_buttons(part) and "owin-next" not in part       # the viewer sees the stages and presses nothing
    owner = html(client_of(w, "owner"), "/orders/%d" % cid)
    assert all(mark in owner for mark in ("data-merge-open", "data-chain-again", 'form="ow-delete"')) and 'id="ow-again"' in owner
