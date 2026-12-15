"""Every page of the office on a phone (the owner 2026-12-01, «все страницы панели удобны со смартфона»): each key page of «Заказы», «Чаты»,
CRM, «Пункты выдачи», «Финансы», «Аналитика», «Настройки» and «История» gets the phone's width, the office frame (body.ofc, the «бургер»)
and office-mobile.css after the page's own styles. The rules of the phone stay in a @media for a narrow window (test_office_mobile)."""
from __future__ import annotations

import re
from pathlib import Path

from test_buttons_by_rights import cheap_hashes, world  # noqa: F401  (fixtures)

STATIC = Path(__file__).resolve().parents[1] / "src" / "tires_sync" / "panel" / "static"
PHONE = '<meta name="viewport" content="width=device-width, initial-scale=1">'
PAGES = ("/", "/orders", "/orders?view=list", "/chats", "/clients", "/tasks", "/oth", "/points/payouts", "/points/payouts/analytics",
         "/finance", "/finance/money", "/finance/money/dds", "/finance/money/card", "/finance/ledger", "/finance/split", "/finance/file", "/dashboard", "/analytics",
         "/settings", "/settings/notify", "/settings/calc-terms", "/history", "/history/points", "/catalog")


def _check(page: str, url: str) -> None:
    assert PHONE in page, url
    assert re.search(r'<body class="[^"]*\bofc\b', page), url
    assert 'class="mnav-btn" data-mnav' in page, url                                    # the menu folds into the «бургер»
    assert page.index("office-mobile.css") > page.index("panel.css"), url


def test_every_key_page_of_the_office_gets_the_phone_frame(world):
    app, people, pages, ids = world
    seen = 0
    for url in PAGES + ("/orders/%d" % ids["card"], "/chats/%d" % ids["chat"]):
        r = people["owner"].get(url)
        if r.status_code != 200:              # a page switched off in this test world: nothing to check, but most must open
            continue
        _check(r.get_data(as_text=True), url)
        seen += 1
    assert seen >= len(PAGES) - 4, seen
    for role in ("partner", "chats", "viewer"):
        r = people[role].get("/orders")
        if r.status_code == 200:
            _check(r.get_data(as_text=True), role)


def _css() -> str:
    return re.sub(r"\s", "", re.sub(r"/\*.*?\*/", "", (STATIC / "office-mobile.css").read_text(encoding="utf-8"), flags=re.S))


def test_the_phone_rules_of_the_later_pages():
    css = _css()
    assert "body.ofc.pageinput:not([type=checkbox]):not([type=radio]):not([type=hidden]):not([type=range]):not([type=color]){min-height:44px}" in css
    assert "body.ofc.ig{height:auto;min-height:44px}" in css                  # a field with a unit grows with its field
    assert "td>a:not(.badge):not(.btn),body.ofctable.m-cards.o2-crm-name{display:inline-block;padding-block:12px}" in css   # the link of a card
    assert "body.ofc.crumbsa,body.ofc.page.row>a:not(.badge):not(.btn){display:inline-block;padding-block:12px}" in css   # never flex: «<b>№</b> текст» keeps its space
    assert "body.ofc.pagedetails>summary{min-height:44px" in css            # «Дополнительно», «Ещё ⋯»: its display (the ▶) kept
    assert "body.ofctable.m-cards>tbody>tr>td.t-c{width:auto" in css        # CRM: the counts take the card's width, not 90 px
