"""«Закрыть период по шагам» (the owner 2026-12-24; close_wizard.py): the steps, the button only when all are ✓, the server checks again
(an open «Повтор импорта», unrecounted sales, the owner's net not matching or empty — refused, the period stays open), the rights, the phone.
The names and the sums are made up."""
from __future__ import annotations

import re

import pytest
from panel_helpers import login, post

from tires_sync import close_wizard, finance_split as fs, import_link, terms_recount
from test_finance import app_of, as_user
from test_finance_split import do_import, setup

FROM, TO = "2026-10-23", "2026-11-20"          # the period of the checked file of test_finance_split: net 24 100 ₽


@pytest.fixture
def world(tmp_path, monkeypatch):
    app, conn = app_of(tmp_path)
    setup(conn)
    do_import(conn)
    monkeypatch.setattr(import_link, "links", lambda c: {"tied": {}, "open": [], "rows": {}})
    monkeypatch.setattr(terms_recount, "plan", lambda c: {"rows": []})
    client = app.test_client()
    login(client)
    return app, conn, client


def page(client, mine=""):
    return client.get("/finance/close?from=%s&to=%s&mine=%s" % (FROM, TO, mine)).get_data(as_text=True)


def ok_of(html):
    return dict(re.findall(r'data-step="(\w+)" data-ok="(\d)"', html))


def button_off(html):
    return re.search(r"<button[^>]*data-close-button", html).group(0).find("disabled") >= 0


def close(client, mine):
    return post(client, "/finance/close", "tok", **{"from": FROM, "to": TO, "mine": mine})


def test_all_steps_ok_closes_the_period(world):
    app, conn, client = world
    html = page(client, "24 100")
    assert ok_of(html) == {"period": "1", "import": "1", "recount": "1", "count": "1", "match": "1"}
    assert not button_off(html) and "Сходится ✓" in html and "Отменить закрытие нельзя" in html
    assert re.sub(r"\D", "", re.search(r"data-close-net>([^<]*)<", html).group(1)) == "24100"
    r = close(client, "24100,4")                                                  # within the rounding of 1 ₽
    assert r.status_code == 302 and "closed=" in r.headers["Location"]
    assert [(p["start"], p["end"]) for p in fs.periods(conn)] == [(FROM, TO)]
    export = client.get("/finance/split/export.xlsx?from=%s&to=%s" % (FROM, TO))            # the closed days: the act as it was closed
    assert export.status_code == 302 and export.headers["Location"].endswith("/finance/split/period/%d/act.xlsx" % fs.periods(conn)[0]["id"])
    assert client.get(export.headers["Location"]).status_code == 200
    done = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "data-close-act" in done and 'href="/points/payouts"' in done
    assert ok_of(done)["period"] == "0"                                           # closed already: never a second time
    assert close(client, "24100").status_code == 302 and len(fs.periods(conn)) == 1


@pytest.mark.parametrize("case", ["import", "recount", "mismatch", "empty"])
def test_a_step_not_done_disables_the_button_and_the_server_refuses(world, monkeypatch, case):
    app, conn, client = world
    mine = "24100"
    if case == "import":
        monkeypatch.setattr(import_link, "links", lambda c: {"tied": {}, "open": [{"row": {"day": "2026-11-01"}}], "rows": {}})
    elif case == "recount":
        monkeypatch.setattr(terms_recount, "plan", lambda c: {"rows": [{"day": "2026-11-05", "diff": 1500.0}]})
    elif case == "mismatch":
        mine = "23 000"
    else:
        mine = ""
    html = page(client, mine)
    assert button_off(html)
    bad = {k for k, v in ok_of(html).items() if v == "0"}
    assert bad == {"import": {"import"}, "recount": {"recount"}, "mismatch": {"match"}, "empty": {"match"}}[case]
    if case == "recount":
        assert "/settings/calc-terms/recount" in html and "1 продаж" in html
    if case == "import":
        assert 'href="/finance/split/repeats"' in html
    if case == "mismatch":
        assert "Не сходится: разница 1 100 ₽" in html
    r = close(client, mine)                                                       # a hand-made POST: the server checks again
    assert r.status_code == 302 and "closed=" not in r.headers["Location"]
    assert fs.periods(conn) == []


def test_a_sale_after_the_period_does_not_hold_it(world, monkeypatch):
    app, conn, client = world
    monkeypatch.setattr(terms_recount, "plan", lambda c: {"rows": [{"day": "2026-12-01", "diff": 10.0}]})
    assert ok_of(page(client, "24100"))["recount"] == "1"


def test_only_the_owner_and_the_partner(world):
    app, conn, client = world
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/finance/close").status_code == 200
    for login_name, role in (("chats1", "chats"), ("viewer1", "viewer")):
        other = as_user(app, conn, login_name, role)
        assert other.get("/finance/close").status_code == 403, role
        assert close(other, "24100").status_code == 403, role
    assert fs.periods(conn) == []


def test_the_page_on_a_phone_and_the_links(world):
    app, conn, client = world
    html = page(client, "24100")
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in html and re.search(r'<body class="[^"]*\bofc\b', html)
    for tag in re.findall(r'<(?:button|a) class="btn[^>]*>', html[html.index("data-close-form"):]):
        assert "min-height:44px" in tag, tag
    split = client.get("/finance/split?from=%s&to=%s" % (FROM, TO)).get_data(as_text=True)
    assert 'href="/finance/close?from=%s&to=%s"' % (FROM, TO) in split
    side = client.get("/orders").get_data(as_text=True)
    assert 'href="/finance/close"' in side[side.index('<aside class="sidebar"'):side.index("</aside>")]


def test_parse_mine():
    assert close_wizard.parse_mine("233 245") == 233245
    assert close_wizard.parse_mine("233\u00a0245,50 ₽") == 233245.5
    assert close_wizard.parse_mine("") is None and close_wizard.parse_mine("abc") is None
