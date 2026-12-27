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
    assert close(client, "24100").status_code == 302 and len(fs.periods(conn)) == 1   # closed already: never a second time


def test_a_closed_period_shows_the_saved_numbers_and_no_cross(world, monkeypatch):
    """The coordinator for the owner 2026-12-26: right after the closing the page counted the period anew (another net, «точкам 0 ₽»)
    under ✗. A closed period shows the numbers saved at the closing — whatever a new count would give — with no ✗ and no button."""
    app, conn, client = world
    r = close(client, "24100")
    assert r.status_code == 302 and "closed=" in r.headers["Location"]
    saved = fs.get_period(conn, fs.periods(conn)[0]["id"])["result"]["total"]
    real = fs.compute

    def other(c, start, end):                      # what a count after the closing may give: another net, nothing for the points
        result = real(c, start, end)
        result["total"] = dict(result["total"], net=result["total"]["net"] + 14975, points=0)
        return result
    monkeypatch.setattr(fs, "compute", other)
    for html in (client.get(r.headers["Location"]).get_data(as_text=True), page(client), page(client, "1")):
        assert ok_of(html) == {"period": "1"} and "✗" not in html
        assert "data-close-button" not in html and "data-close-saved" in html and "уже закрыт" in html
        assert re.sub(r"\D", "", re.search(r"data-close-net>([^<]*)<", html).group(1)) == "%d" % round(saved["net"])
        assert re.sub(r"\D", "", re.search(r"data-close-points>([^<]*)<", html).group(1)) == "%d" % round(saved["points"])
        assert "/finance/split/period/" in html and "/finance/split?from=" not in html and "data-close-mine" not in html
        assert re.search(r"data-close-sold>([^<]*)<", html).group(1).strip() == str(saved["sold"])
    again = close(client, "24100")                 # a hand-made POST: refused with its own words, still one period
    assert again.status_code == 302 and "closed=" not in again.headers["Location"] and len(fs.periods(conn)) == 1
    assert "уже закрыт" in client.get(again.headers["Location"]).get_data(as_text=True)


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


def test_a_period_not_over_yet_is_refused_by_the_page_and_the_server(world):
    """The review 2026-12-26: «По» = today or later is never closed (what the points earn on the day after the closing would lie in the
    profit of no period); the day after — as before."""
    from datetime import datetime
    app, conn, client = world
    for hour, closes in ((12, False), (20, False)):                                # 20:00 UTC of the 19th: the 20th in Moscow already
        day = 20 if hour == 12 else 19
        app.config["NOW"] = lambda d=day, h=hour: datetime(2026, 11, d, h, 0, 0)
        html = page(client, "24100")
        assert ok_of(html)["period"] == "0" and button_off(html) and "Период ещё не закончился" in html and "19.11" in html
        r = close(client, "24100")
        assert r.status_code == 302 and "closed=" not in r.headers["Location"] and fs.periods(conn) == []
    app.config["NOW"] = lambda: datetime(2026, 11, 21, 6, 0, 0)                    # the day after: closed
    assert ok_of(page(client, "24100"))["period"] == "1"
    assert "closed=" in close(client, "24100").headers["Location"] and len(fs.periods(conn)) == 1


def test_the_very_days_of_a_closed_period_open_its_saved_count_and_the_act_needs_the_export(world):
    from tires_sync import roles
    app, conn, client = world
    assert "closed=" in close(client, "24100").headers["Location"]
    pid = fs.periods(conn)[0]["id"]
    r = client.get("/finance/split?from=%s&to=%s" % (FROM, TO))
    assert r.status_code == 302 and r.headers["Location"].endswith("/finance/split/period/%d" % pid)
    assert client.get("/finance/split?from=%s&to=2026-11-19" % FROM).status_code == 200      # other days: the count, as before
    saved = client.get(r.headers["Location"]).get_data(as_text=True)
    assert 'href="/finance/split" data-split-back' in saved and 'href="/finance/split#split-records"' in saved
    assert "/finance/split?from=%s" % FROM not in saved                              # no link back onto the page itself
    assert "data-act-link" in saved and client.get("/finance/split/period/%d/act.xlsx" % pid).status_code == 200
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/finance/split/period/%d/act.xlsx" % pid).status_code == 200
    roles.set_role(conn, "partner", {}, set(roles.role_perms(conn, "partner")["rights"]) - {"export_finance"}, "2026-11-30T12:00:00", "owner")
    conn.commit()
    assert partner.get("/finance/split/period/%d/act.xlsx" % pid).status_code == 403
    page_ = partner.get("/finance/split/period/%d" % pid)
    assert page_.status_code == 200 and "act.xlsx" not in page_.get_data(as_text=True)
    done = partner.get("/finance/close?from=%s&to=%s&closed=%d" % (FROM, TO, pid)).get_data(as_text=True)
    assert "data-close-done" in done and "data-close-act" not in done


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
