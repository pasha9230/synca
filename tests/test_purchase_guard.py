"""The guard of the purchase (the audit before the launch, 2026-12-26): every GET page and file of the panel, opened by a role of the office
made of the partner with «деньги» and «Видеть закупку / прибыль / бонус» switched off, names no purchase. The base and the crawl are
test_all_pages_no_500's; the purchase of its orders and of the supplier's unload are numbers found nowhere else.

A new page fails here? Show the sum only with common.sees("purchase"). EXCEPTIONS is for the pages the owner decides on, each with its why."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

import test_all_pages_no_500 as pages_test
from test_all_pages_no_500 import NOW, addresses, build_world, client_of, no_network   # noqa: F401 (no_network: the fixture)
from tires_sync import b2b_program, orders, purchase_alert, roles, store, users, webmim_cabinet

ORDERS, UNLOAD, TYPED = 4273, 4391, 4519         # the purchase of a tyre: in the orders and the sales, of the unload, typed by hand
OFF = {"money", "see_purchase", "see_profit", "see_bonus"}

# the pages that show the purchase to such a role for now: address → why
EXCEPTIONS = {
    "/b2b/programs": "другой PR: «Скрытые позиции» программ B2B (находка 1 аудита)",
}


def _pattern():
    """Any of the numbers, of one tyre or of a set, written «4273», «4 273», «4 273,00»."""
    found = {n * k for n in (ORDERS, UNLOAD, TYPED) for k in (1, 2, 4)}
    return re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join("%d[ \u00a0\u202f]?%03d" % divmod(n, 1000) for n in sorted(found)))


SUMS = _pattern()


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
        pages_test._block_network(patch)
        app, ids = build_world(tmp_path_factory.mktemp("guard"), purchase=ORDERS, unload_price=UNLOAD)
        conn = store.connect(app.config["DB_PATH"])
        key = "r%d" % ids["office_role"]
        roles.set_role(conn, key, {}, set(roles.role_perms(conn, key)["rights"]) - OFF, NOW, "owner")
        # the records that name the purchase: the last ones, the journal shows the newest
        mine = ids["orders"]["в работе"]
        item = orders.list_items(conn, mine)[0]
        orders.update_item(conn, item["id"], item["qty"], item["sale_unit"], NOW, "office2", supplier_price=str(TYPED))
        orders.add_event(conn, mine, NOW, "MIM", "webmim", webmim_cabinet.SUM_DIFFERS % (UNLOAD * 4, ORDERS * 4, "ПР-1"), "yellow")
        store.write_audit(conn, NOW, "system", "alert", {"text": purchase_alert.text(
            [{"name": "IKON", "was": ORDERS, "price": UNLOAD, "pct": 2.8, "ours": None}], "")})
        conn.commit()
        conn.close()
        ids["mine"] = mine
    yield app, ids


def _text(response) -> str:
    data = response.get_data()
    if data[:2] == b"PK":                                              # xlsx: the sheets and the strings
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return "\n".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8")) for n in z.namelist() if n.endswith(".xml"))
    text = data.decode("utf-8", "replace")
    return text.replace("\\u00a0", "\u00a0").replace("&nbsp;", "\u00a0").replace("&#160;", "\u00a0")


def _files(app):
    """The files without a parameter («Выгрузить»), as they are by default; test_all_pages_no_500 opens the pages only."""
    return [(r.rule, r.endpoint) for r in app.url_map.iter_rules() if "GET" in r.methods and not r.arguments
            and r.rule.endswith(pages_test.SKIP_SUFFIXES) and not r.rule.startswith(tuple(pages_test.SKIP_PREFIXES))]


def _leaks(client, pages):
    """{address: the places around the sums}, and how many answered 200."""
    found, opened = {}, 0
    for url, _endpoint in pages:
        r = client.get(url)
        for _hop in range(3):
            where = r.headers.get("Location", "").replace("http://localhost", "")
            if r.status_code not in (301, 302, 303) or not where.startswith("/") or where.startswith(("//", "/login", "/logout")):
                break
            r = client.get(where.split("#")[0])
        opened += r.status_code == 200
        text = _text(r)
        places = [re.sub(r"\s+", " ", text[max(0, m.start() - 90):m.end() + 30]) for m in SUMS.finditer(text)]
        if places:
            found[url] = places[:3]
    return found, opened


def test_no_page_names_the_purchase_to_a_role_without_the_money(world):
    app, ids = world
    pages, _skipped = addresses(app, ids)
    found, opened = _leaks(client_of(app, "office", ids), pages + _files(app))
    bad = {url: places for url, places in found.items() if url.split("?")[0] not in EXCEPTIONS}
    assert not bad, "\n".join("%s\n    %s" % (url, "\n    ".join(places)) for url, places in bad.items())
    assert opened >= 150, opened                                       # the session is real, not a row of refusals


def test_no_page_names_the_purchase_to_a_point(world):
    app, ids = world
    pages, _skipped = addresses(app, ids)
    found, opened = _leaks(client_of(app, "point", ids), pages + _files(app))
    assert not found, "\n".join("%s\n    %s" % (url, "\n    ".join(places)) for url, places in found.items())
    assert opened >= pages_test.OPENED_AT_LEAST["point"], opened


def test_the_exceptions_are_still_needed(world, monkeypatch):
    """A page of EXCEPTIONS that names the purchase no more must leave the list, or it would hide the next leak of that page."""
    app, ids = world
    monkeypatch.setattr(b2b_program.Pricer, "below_floor", lambda self, offer: {"rec": 9990, "floor": 9991})     # «Не показываются» is not empty
    found, _opened = _leaks(client_of(app, "office", ids), [(url, "") for url in EXCEPTIONS])
    assert sorted(found) == sorted(EXCEPTIONS), "уберите из EXCEPTIONS: %s" % ", ".join(sorted(set(EXCEPTIONS) - set(found)))


def test_the_guard_sees_the_purchase_where_it_is(world):
    """The numbers are in the base and the pattern finds them: who may see the purchase sees it on these pages."""
    app, ids = world
    seen = ["/orders/%d" % ids["mine"], "/orders/%d" % ids["orders"]["выдан"], "/history", "/catalog"]
    found, _opened = _leaks(client_of(app, "owner", ids), [(url, "") for url in seen])
    assert sorted(found) == sorted(seen)
