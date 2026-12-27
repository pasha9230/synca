"""«Деньги и отчёты» on a phone (the owner 2026-12-26, the mockup 2): one row of tabs, the period in one button, the sums at once. Only the
look under 760 px: the forms, the addresses and the sums are the same. The data are made up."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from panel_helpers import login, make_app, post
from test_money_rights import switch_off
from test_roles import person
from tires_sync import finance, store, users

STATIC = Path(__file__).resolve().parents[1] / "src/tires_sync/panel/static"
NOW = "2026-12-14T12:00:00"
PERIOD = "from=2026-12-01&to=2026-12-17"


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    finance.add_expense(conn, "2026-12-05", "Бензин", 800, "тест", NOW, "owner")
    finance.add_receipt(conn, "2026-12-06", "owner", 5500, "", "тест", NOW, "owner", {"owner"}, lambda key: key)
    conn.commit()
    conn.close()
    c = app.test_client()
    login(c)
    return c


def html(c, url):
    answer = c.get(url)
    assert answer.status_code == 200, url
    return answer.get_data(as_text=True)


@pytest.mark.parametrize("url", ["/finance/money", "/finance/money/dds", "/finance/money/card", "/finance", "/finance/ledger", "/finance/split",
                                 "/finance/report?kind=custom", "/dashboard?p=custom", "/points/payouts", "/points/payouts/analytics", "/orders/report", "/analytics"])
def test_the_period_is_one_button_right_over_its_form(owner, url):
    page = html(owner, url + ("&" if "?" in url else "?") + PERIOD)
    found = re.findall(r'<details class="fin-period" data-period-btn>(.*?)</details>\s*(<\w+[^>]*>)', page, re.S)
    assert len(found) == 1, url
    button, form = found[0]
    assert "1–17 декабря" in button and "выбрать период" in button
    assert form.startswith('<form method="get"')                       # the CSS hides what follows the button: only the form of the period
    body = page[page.index(form):]
    body = body[:body.index("</form>")]
    assert re.search(r'name="from" value="2026-12-01"', body) and re.search(r'name="to" value="2026-12-17"', body)


def test_the_kassa_keeps_the_presets_and_shows_its_sums(owner):
    page = html(owner, "/finance/money?" + PERIOD)
    form = page[page.index("data-money-period"):]
    form = form[:form.index("</form>")]
    for name in ("Сегодня", "Неделя", "Месяц", "Прошлый месяц"):
        assert ">%s</a>" % name in form, name
    tiles = page[page.index("data-money-tiles"):page.index('<div class="money-grid">')]
    assert tiles.count('class="money-tile') == 5 and tiles.count("fin-ph") == 1
    after = re.search(r"data-kassa-after>([^<]+)<", tiles).group(1)
    assert re.search(r'fin-ph" href="#money-kassa".*?class="v">([^<]+)<', tiles, re.S).group(1) == after
    assert 'id="money-kassa"' in page


def test_a_chosen_slice_is_told_on_the_closed_button(owner):
    assert "data-period-on" not in html(owner, "/finance?" + PERIOD)
    assert "data-period-on" in html(owner, "/finance?a=%D0%91%D0%B5%D0%BD%D0%B7%D0%B8%D0%BD&" + PERIOD)


@pytest.mark.parametrize("url,box", [("/finance", "data-expense-form"), ("/finance/ledger", "data-ledger-form"), ("/finance/money/card", "data-card-form")])
def test_the_entry_form_is_folded_but_open_when_a_row_is_changed(owner, url, box):
    fold = r'<details class="fin-period fin-period--add" data-form-btn( open)?>.*?</details>\s*<section [^>]*' + box
    assert re.search(fold, html(owner, url), re.S).group(1) is None
    edit = {"/finance": "/finance?edit=1", "/finance/ledger": "/finance/ledger?edit=expense:1", "/finance/money/card": "/finance/card?edit=1"}[url]
    page = owner.get(edit, follow_redirects=True).get_data(as_text=True)
    assert re.search(fold, page, re.S).group(1) == " open"


def test_an_order_being_chosen_keeps_the_card_form_open(owner):
    assert 'data-form-btn open' in html(owner, "/finance/money/card?q=500101")


@pytest.mark.parametrize("url,data", [
    ("/finance/expense", {"day": "2026-12-05", "article": "Бензин", "amount": "ноль"}),
    ("/finance/ledger", {"day": "2026-12-05", "kind": "expense", "article": "Бензин", "amount": "ноль"}),
    ("/finance/card", {"day": "2026-12-05", "receiver": "owner", "amount": "100", "order": "999999"})])
def test_a_refused_new_row_comes_back_with_its_form_open(owner, url, data):
    with owner.session_transaction() as s:
        tok = s["csrf"]
    answer = post(owner, url, tok, **data, **{"from": "2026-12-01", "to": "2026-12-17"})
    assert answer.status_code == 302 and "add=1" in answer.headers["Location"] and "edit=" not in answer.headers["Location"]
    page = owner.get(answer.headers["Location"], follow_redirects=True).get_data(as_text=True)
    assert "data-form-btn open" in page and "1–17 декабря" in page


def test_without_the_purchase_right_the_kassa_has_one_tile_less(owner):
    partner, _ = person(owner.application, "partner")
    tiles = lambda: len(re.findall(r'class="money-tile[ "]', html(partner, "/finance/money")))   # noqa: E731
    assert tiles() == 5
    conn = store.connect(owner.application.config["DB_PATH"])
    switch_off(conn, {"see_purchase"})
    conn.close()
    page = html(partner, "/finance/money")
    assert tiles() == 4 and "data-kassa-link" in page and ">Поставщик</div>" not in page


def test_the_export_of_the_dds_is_outside_the_folded_period(owner):
    page = html(owner, "/finance/money/dds?" + PERIOD)
    form = page[page.index("data-period-btn"):]
    form, rest = form.split("</form>", 1)
    assert "data-dds-export>" in form and re.search(r'class="btn btn--secondary fin-ph" href="/finance/dds/export.xlsx\?[^"]*" data-dds-export-phone', rest)


def test_one_row_of_tabs_only_on_a_phone(owner):
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "office-mobile.css").read_text(encoding="utf-8"), flags=re.S)
    start = css.rindex("@media (max-width:760px)", 0, css.index("[data-finance-tabs]"))
    block = css[start:]
    assert "flex-wrap:nowrap" in block and "overflow-x:auto" in block
    assert "[data-finance-tabs]:has(~ [data-money-tabs])" in block and ".fin-period:not([open])+*{display:none}" in block
    assert re.search(r"\.fin-period>summary\{[^}]*min-height:44px", block)
    assert ".tabs--sub" not in block and "[data-money-kassa]{scroll-margin-top:72px}" in block     # the tabs of other sections stay as they were
    dash = (STATIC / "finance_dash.css").read_text(encoding="utf-8")
    assert '.dash[data-theme="dark"] .fin-period>summary{background:var(--d-card)' in dash
    assert ".fin-period,.fin-ph{display:none}" in (STATIC / "panel.css").read_text(encoding="utf-8")     # a computer sees neither
    page = html(owner, "/finance/money")
    assert "data-finance-tabs" in page and "data-money-tabs" in page
    assert page.index("data-money-tabs") < page.index("finance_phone.js") < page.index("data-money-period")    # before the first paint


def test_the_period_in_words(owner):
    label = owner.application.jinja_env.globals["period_label"]
    year = date.today().year
    with owner.application.app_context():
        assert label("%d-12-01" % year, "%d-12-17" % year) == "1–17 декабря"
        assert label("%d-12-17" % year, "%d-12-17" % year) == "17 декабря"
        assert label("%d-11-27" % year, "%d-12-24" % year) == "27 ноября – 24 декабря"
        assert label("2024-12-29", "2025-01-04") == "29 декабря 2024 – 4 января 2025"
        assert label("", "") == "Период: — — —"
