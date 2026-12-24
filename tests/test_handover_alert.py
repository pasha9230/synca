"""«Переданные клиенты» light the menu again (the owner 2026-12-24): since the menu of seven sections an item can stand in a folded section,
so its section's title shows the red sum too (nav_hot); /tasks/feed gives notify.js the counters (the live refresh of the menu and the tab's
title) and one item per client handed over — a short sound once, quiet when the person switched «Переданные клиенты» off."""
from __future__ import annotations

import re

import pytest

from panel_helpers import post
from test_handover_requests import _request, w  # noqa: F401 - the fixture
from tires_sync import chat_handover, office_notify, users

LATER = "2026-12-05T11:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    from tires_sync.panel import routes_mypoint
    monkeypatch.setattr(routes_mypoint, "HANDED_DAYS", 100000)


def _section_badge(page: str, sec: str):
    found = re.search(r'data-sec="%s".*?<button[^>]*class="sb-fold".*?</button>' % sec, page, re.S)
    assert found, sec
    mark = re.search(r'data-hot="sec-%s"[^>]*>(\d+)<' % sec, found.group(0))
    return int(mark.group(1)) if mark else 0


def test_a_new_handover_lights_its_item_and_its_sections_title(w):
    page = w["boss"].get("/orders").get_data(as_text=True)
    assert _section_badge(page, "sales") == 0 and 'data-hot="handovers"' not in page
    rid = _request(w)
    for who in ("boss", "oper"):
        page = w[who].get("/orders").get_data(as_text=True)                    # a page of another section: «Продажи и клиенты» may be folded
        assert re.search(r'data-hot-link="handovers"[^>]*>.*?<span data-hot="handovers" class="sb-count sb-count--red"[^>]*>1<', page, re.S)
        assert _section_badge(page, "sales") >= 1
    chat_handover.take_id(w["conn"], rid, "boss", LATER)
    w["conn"].commit()
    page = w["boss"].get("/orders").get_data(as_text=True)
    assert 'data-hot="handovers"' not in page and _section_badge(page, "sales") == 0


def test_the_feed_gives_the_counters_and_one_item_per_handover(w):
    rid = _request(w)
    got = w["boss"].get("/tasks/feed").get_json()
    assert got["hot"]["handovers"] == 1 and got["hot_sec"]["sales"] >= 1 and got["sound"] is True
    items = [i for i in got["items"] if i["key"] == "handover-%d" % rid]
    assert len(items) == 1 and items[0]["href"] == "/handovers" and not items[0].get("quiet")
    assert "Точка передала клиента" in items[0]["title"]
    manager = w["manager"].get("/tasks/feed").get_json() if w["manager"].get("/tasks/feed").status_code == 200 else {}
    assert not any(str(i.get("key", "")).startswith("handover-") for i in manager.get("items", []))   # never a point


def test_the_sound_of_the_handed_clients_is_the_persons_switch(w):
    rid = _request(w)
    conn = w["conn"]
    assert office_notify.hot_sound(conn, "boss") is True                       # the default: on
    page = w["boss"].get("/settings/notify").get_data(as_text=True)
    assert "data-hot-sound" in page and re.search(r'name="hot" value="1" checked', page)
    tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    post(w["boss"], "/settings/notify/mine", tok, sound="1", hot_form="1")      # «Переданные клиенты» unticked
    assert office_notify.hot_sound(conn, "boss") is False and office_notify.get(conn, "boss") == {"sound": True}
    got = w["boss"].get("/tasks/feed").get_json()
    item = next(i for i in got["items"] if i["key"] == "handover-%d" % rid)
    assert item["quiet"] is True and got["sound"] is False
    post(w["boss"], "/settings/notify/mine", tok, sound="0")                    # a form of before (no hot_form): the switch stays
    assert office_notify.hot_sound(conn, "boss") is False and office_notify.get(conn, "boss") == {"sound": False}
    post(w["boss"], "/settings/notify/mine", tok, sound="1", hot_form="1", hot="1")
    assert office_notify.hot_sound(conn, "boss") is True
