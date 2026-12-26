"""The head of an order's card in «Новый вид» (the owner's mockup 2026-12-26): the strip of the stages — every stage of the funnel is a button of the
window's form that moves the order by one press, no question (the server checks the stage's needs) — and «Ещё», which holds the rare actions."""
from __future__ import annotations

import re

import pytest

from test_office_orders_new_view import cheap_hashes, client_of, csrf, flag, html, w  # noqa: F401  (the fixtures of the same world)
from tires_sync import orders


def head(text: str) -> str:
    return text[text.index("data-order-head"):text.index('class="o2c-body"')]


def stage_buttons(part: str) -> dict:
    """{stage id: tag} of the strip and of its folded list."""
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
    assert len(re.findall(r'aria-current="step"', part[part.index("ohead-flow"):])) == (2 if code == "oth" else 1)     # «На ОТХ»: the folded list and its item
    assert 'class="owin-stages"' not in text                                       # no second strip in the window


def test_the_stages_of_oth_and_the_return_fold_into_the_list(w):  # noqa: F811
    flag(w, "all")
    part = head(html(client_of(w, "owner"), "/orders/%d" % w["ids"]["a"]))
    side = part[part.index("ohead-side"):]
    by_code = {s["code"]: s for s in orders.list_stages(w["conn"])}
    for code in orders.RETURN_STAGES:
        assert by_code[code]["name"] in side, code
    steps = part[part.index("data-steps"):part.index("ohead-side")]
    assert not any(">%s<" % by_code[c]["name"] in steps for c in orders.RETURN_STAGES) and by_code["done"]["name"] in steps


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
