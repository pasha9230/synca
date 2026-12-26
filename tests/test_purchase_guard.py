"""The guard of the sums (the audit before the launch and the owner's «скрывать эти цифры ВЕЗДЕ», 2026-12-26): every GET page and file of the
panel, opened by a role of the office made of the partner with «Видеть закупку / прибыль / бонус» switched off, by the same role without
«деньги», and by a point, names no purchase, no profit and no supplier's bonus. The base and the crawl are test_all_pages_no_500's.

Two nets. The numbers: the purchase, the profit and the bonus of the base, looked for as written («6143», «6 143», «6 143,00»). The twins: two
bases that differ in the purchase, the profit and the bonus only (the unload is the same: our prices are counted from it); a page that
reads differently in them shows one of the three, whatever it counted from it (a share, an order of the lines, a sum of a month).

A new page fails here? An order, the catalog: show the sum only with common.sees(kind). A page with the turnover beside («Деньги и отчёты»):
common.shows(kind). A page or a file that is nothing but such a sum: common.SUMS_PAGES. There are no exceptions."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

import test_all_pages_no_500 as pages_test
from test_all_pages_no_500 import NOW, addresses, build_world, client_of, no_network   # noqa: F401 (no_network: the fixture)
import test_finance_file
import test_finance_split
from tires_sync import b2b_program, calc_terms, finance_split, orders, purchase_alert, roles, store, users, webmim_cabinet

ORDERS, UNLOAD, TYPED = 4273, 4391, 4519         # the purchase of a tyre: in the orders and the sales, of the unload, typed by hand
SEE = {"see_purchase", "see_profit", "see_bonus"}

# the pages with a period of their own (by default it holds nothing of the base), the files with the fields chosen, a brand opened
_ALL = "from=2026-10-01&to=2026-12-31"
MORE = ["/economics?b=IKON%20TYRES", "/economics/brand?brand=IKON%20TYRES", "/economics/sales/new?goods_id=100", "/economics/sales?p=90&rev=1",
        "/dashboard?p=month", "/dashboard?p=custom&from=2026-10-20&to=2026-11-30", "/analytics?" + _ALL, "/orders/report?" + _ALL,
        "/finance/split?from=2026-10-20&to=2026-11-30", "/finance/split?from=2026-12-08&to=2026-12-17", "/finance/close?from=2026-12-08&to=2026-12-16",
        "/finance/report?kind=custom&from=2026-12-08&to=2026-12-16", "/finance/report?kind=month&from=2026-10-25", "/finance/ledger?" + _ALL,
        "/finance/money?" + _ALL, "/finance/money/dds?" + _ALL, "/finance/money/dds?v=report&" + _ALL, "/points/payouts?" + _ALL,
        "/finance/split/export.xlsx?from=2026-10-20&to=2026-11-30", "/finance/dds/export.xlsx?" + _ALL, "/finance/ledger/export.xlsx?xf=csv&" + _ALL,
        "/orders/report/export.csv?xf=csv&" + _ALL, "/orders/report/export.csv?" + _ALL, "/economics/sales/export.csv?xf=csv&p=90",
        "/economics/export?tb=brands&xf=csv", "/economics/export?tb=items&brand=IKON%20TYRES&xf=csv", "/economics/funnel/export?xf=csv",
        "/economics/ads/export?tb=table&xf=csv", "/economics/ads/export?tb=brands&xf=csv", "/orders/export?xf=csv&xc=id&xc=cost&xc=bonus&xc=profit",
        "/catalog/export?xf=csv&xc=name&xc=purchase&xc=markup", "/orders?b2bdue=1"]
MORE += ["/dashboard/export?p=month&xf=csv&tb=" + k for k in ("trend_day", "trend_week", "sizes", "brands", "points", "waterfall")]


def _pattern(numbers):
    """Any of the numbers written «4273», «4 273», «4 273,00»."""
    return re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join("%d[ \u00a0\u202f]?%03d" % divmod(n, 1000) for n in sorted(numbers)))


SUMS = _pattern({n * k for n in (ORDERS, UNLOAD, TYPED) for k in (1, 2, 4)})             # of one tyre or of a set


def _build(root, purchase, unload, bump, pct):
    """The base of test_all_pages_no_500 with this purchase, with `bump` more profit in the checked rows of «Раздел прибыли» and in the file of
    «Расчёт по файлу», and with a term of IKON (`pct` of the supplier): the bonus and ЕЖ of its orders."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
        pages_test._block_network(patch)
        row, line, more = test_finance_split.data_row, test_finance_file.line, pages_test._more_data
        patch.setattr(test_finance_split, "data_row", lambda day, acc, qty, sale, profit, *rest: row(day, acc, qty, sale, profit + bump if profit else 0, *rest))
        patch.setattr(test_finance_file, "line", lambda day, mark, qty, mim, sale, *a, **k: line(day, mark, qty, mim + bump, sale + 5000, *a, **k))

        def with_a_term(app, conn, ids, purchase=4000):
            calc_terms.add_term(conn, {"brand_key": "IKON TYRES", "season": "", "radius": "", "supplier_pct": pct, "our_pct": "3",
                                       "valid_from": "2026-11-27"}, NOW, "owner")
            return more(app, conn, ids, purchase)
        patch.setattr(pages_test, "_more_data", with_a_term)
        return build_world(root, purchase=purchase, unload_price=unload)


def _switch(app, ids, off):
    """The role of the office: the partner's rights without `off`."""
    conn = store.connect(app.config["DB_PATH"])
    key = "r%d" % ids["office_role"]
    roles.set_role(conn, key, {}, set(roles.role_perms(conn, "partner")["rights"]) - set(off), NOW, "owner")
    conn.commit()
    conn.close()


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
        pages_test._block_network(patch)
        app, ids = _build(tmp_path_factory.mktemp("guard"), ORDERS, UNLOAD, 137, "7.3")
        conn = store.connect(app.config["DB_PATH"])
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


def _all(app, ids):
    return [url for url, _endpoint in addresses(app, ids)[0] + _files(app)] + MORE


def _open(client, url):
    r = client.get(url)
    for _hop in range(3):
        where = r.headers.get("Location", "").replace("http://localhost", "")
        if r.status_code not in (301, 302, 303) or not where.startswith("/") or where.startswith(("//", "/login", "/logout")):
            break
        r = client.get(where.split("#")[0])
    return r


def _leaks(client, urls, sums=SUMS):
    """{address: the places around the sums}, and how many answered 200."""
    found, opened = {}, 0
    for url in urls:
        r = _open(client, url)
        opened += r.status_code == 200
        text = _text(r)
        places = [re.sub(r"\s+", " ", text[max(0, m.start() - 90):m.end() + 30]) for m in sums.finditer(text)]
        if places:
            found[url] = places[:3]
    return found, opened


def _words(found):
    return "\n".join("%s\n    %s" % (url, "\n    ".join(places)) for url, places in found.items())


def _kind_sums(app, ids):
    """{"profit" / "bonus": the pattern of its numbers in the base}: of every sale and of the split of the periods that hold sales. A number
    below 1000, or one that is a sum with the client too, tells nothing."""
    conn = store.connect(app.config["DB_PATH"])
    sales = conn.execute("SELECT pieces, sale_total, margin_total, bonus_total + monthly_total FROM sale WHERE reversed_at IS NULL").fetchall()
    checked = [r for (batch,) in conn.execute("SELECT id FROM finance_import WHERE deleted_at = ''").fetchall()
               for r in finance_split.verified_rows(conn, batch)]
    profit = [v for n, _sale, margin, _b in sales for v in (margin, margin / n)] + [r["profit"] for r in checked]
    for start, end in (("2026-10-20", "2026-11-30"), ("2026-12-08", "2026-12-17")):
        total = finance_split.compute(conn, start, end)["total"]
        profit += [total["profit"], total["net"]]
    bonus = [v for n, _sale, _m, both in sales for v in (both, both / n)]
    free = {round(v) for n, sale, _m, _b in sales for v in (sale, sale / n)} | {round(r["sum_sale"]) for r in checked}
    conn.close()
    pick = lambda values: {round(abs(v)) for v in values if abs(v) >= 1000} - free                   # noqa: E731
    assert pick(profit) and pick(bonus), "the base holds no profit or no bonus: the guard is blind"
    return {"profit": _pattern(pick(profit)), "bonus": _pattern(pick(bonus))}


@pytest.mark.parametrize("off, who", [(SEE, "office"), (SEE | {"money"}, "office"), (SEE, "point")], ids=["деньги без галочек", "без денег", "точка"])
def test_no_page_names_the_hidden_sums(world, off, who):
    app, ids = world
    _switch(app, ids, off)
    client, kinds = client_of(app, who, ids), _kind_sums(app, ids)
    for kind, sums in [("закупка", SUMS), ("прибыль", kinds["profit"]), ("бонус", kinds["bonus"])]:
        found, opened = _leaks(client, _all(app, ids), sums)
        assert not found, "%s:\n%s" % (kind, _words(found))
    assert opened >= (pages_test.OPENED_AT_LEAST["point"] if who == "point" else 150), opened        # the session is real, not a row of refusals


@pytest.mark.parametrize("kind", ["purchase", "profit", "bonus"])
def test_one_switch_off_hides_its_own_sums(world, kind):
    """One of the three is off, the two others on: its sums are nowhere (the others are where they were, tests/test_role_functions.py)."""
    app, ids = world
    _switch(app, ids, {"see_" + kind})
    sums = SUMS if kind == "purchase" else _kind_sums(app, ids)[kind]
    found, _opened = _leaks(client_of(app, "office", ids), _all(app, ids), sums)
    assert not found, _words(found)


def test_the_positions_below_the_floor_keep_the_purchase(world, monkeypatch):
    """«B2B → Программы», «Не показываются партнёрам» (it was the one exception of this guard): the position and our price only."""
    app, ids = world
    _switch(app, ids, SEE)
    monkeypatch.setattr(b2b_program.Pricer, "below_floor", lambda self, offer: {"rec": 9990, "floor": 9991})     # «Не показываются» is not empty
    page = _text(_open(client_of(app, "office", ids), "/b2b/programs"))
    assert "data-below-floor" in page and "Граница</th>" not in page and not SUMS.search(page)
    assert "Граница</th>" in _text(_open(client_of(app, "owner", ids), "/b2b/programs"))


def test_the_guard_sees_the_sums_where_they_are(world):
    """The numbers are in the base and the patterns find them: who may see them sees them on these pages."""
    app, ids = world
    owner, kinds = client_of(app, "owner", ids), _kind_sums(app, ids)
    seen = ["/orders/%d" % ids["mine"], "/orders/%d" % ids["orders"]["выдан"], "/history", "/catalog"]
    assert sorted(_leaks(owner, seen)[0]) == sorted(seen)
    seen = ["/economics/sales?p=90&rev=1", "/finance/split?from=2026-10-20&to=2026-11-30", "/dashboard?p=custom&from=2026-10-20&to=2026-11-30"]
    assert sorted(_leaks(owner, seen, kinds["profit"])[0]) == sorted(seen)
    seen = ["/economics/sales/export.csv?xf=csv&p=90"]
    assert sorted(_leaks(owner, seen, kinds["bonus"])[0]) == sorted(seen)


def _heads(page):
    """The heads of the tables of a page, one list a table."""
    return [[re.sub(r"<[^>]+>", "", th).strip() for th in re.findall(r"<th[^>]*>(.*?)</th>", head, re.S)]
            for head in re.findall(r"<thead>(.*?)</thead>", page, re.S)]


@pytest.mark.parametrize("who", ["owner", "office"])
def test_with_every_switch_on_the_pages_and_the_files_are_as_before(world, who):
    """The owner, and a role with the three switches on: the columns of before, in their order (the pages and the files of 2026-12-26)."""
    app, ids = world
    _switch(app, ids, ())
    get = lambda url: _text(_open(client_of(app, who, ids), url))                                           # noqa: E731
    report = ["Точка", "Заказов", "Шин", "Выручка", "Закупка", "Прибыль", "Выплата точке", "Чистая прибыль"]
    assert get("/orders/report/export.csv?" + _ALL).lstrip("\ufeff").splitlines()[0].split(";")[:8] == report
    assert get("/orders/report/export.csv?xf=csv&" + _ALL).lstrip("\ufeff").splitlines()[0].split(";")[:8] == report
    assert _heads(get("/orders/report?" + _ALL))[0][:8] == report
    sales = ["Дата", "Позиция", "Бренд", "Сезон", "Радиус", "Вид", "Шин", "Цена поставщика", "Выручка", "Закупка", "Бонус", "ЕЖ", "Комиссия",
             "Реклама", "Прибыль", "Аккаунт", "Точка", "Заметка", "Источник"]
    assert get("/economics/sales/export.csv?p=90").lstrip("\ufeff").splitlines()[0].split(";") == sales
    heads = _heads(get("/economics/sales?p=90&rev=1"))
    assert ["Период", "Продаж", "Шин", "Выручка", "Прибыль", "Маржа от прайса"] in heads
    assert ["Дата", "Позиция", "Вид", "Шин", "Выручка", "Прибыль", "Аккаунт", "Точка", "Заметка", ""] in heads
    page = get("/dashboard?p=custom&from=2026-10-20&to=2026-11-30")
    names = re.findall(r'data-kpi="([^"]+)"', page)
    assert names == ["revenue", "profit", "net", "pieces", "avg_order", "loss_pct", "avito_per_tyre", "accrued"], names
    assert re.search(r"Наценка, ₽ <span[^>]*Видно только с правом на деньги", page)          # the window «Выгрузить» marks the money as before
    split = get("/finance/split?from=2026-10-20&to=2026-11-30")
    assert "data-no-profit" not in split and "/finance/split/export.xlsx" in split and "data-split-shares" in split and "data-split-result" in split
    dds = get("/finance/dds/export.xlsx?" + _ALL)
    assert "Закупили (по проданным заказам)" in dds and "Чистая прибыль периода (раздел прибыли)" in dds


# ---- the twins --------------------------------------------------------------------------------------------------------------------------

B2B_MONEY = {"Долг", "Лимит", "Осталось", "Баланс", "Бонусы", "Долг, ₽", "Лимит, ₽", "Баланс, ₽", "Бонусы, ₽"}


@pytest.mark.parametrize("off, seen", [((), True), (("money",), False)], ids=["с деньгами", "без денег"])
def test_the_money_of_the_b2b_clients_is_the_right_money(world, off, seen):
    """The debts, the limits and the balances of the clients and of the companies: only with «деньги»; the lists stay open without it."""
    app, ids = world
    _switch(app, ids, off)
    client = client_of(app, "office", ids)
    for url in ("/b2b", "/b2b/companies", "/b2b/company/%d" % ids["company"], "/b2b/export?xf=csv", "/b2b/companies/export?xf=csv"):
        response = client.get(url)
        assert response.status_code == 200, url
        text = _text(response)
        heads = {h for head in _heads(text) for h in head} if "<thead>" in text else set(text.lstrip("\ufeff").splitlines()[0].split(";"))
        assert bool(heads & B2B_MONEY) is seen, (url, heads)
    for url in ("/b2b/c/buyer/money", "/b2b/analytics", "/b2b/waiting/export"):
        assert client.get(url).status_code == (200 if seen else 403), url
    page = client.get("/orders?b2bdue=1")                                             # the filter stays, «Ждут оплаты» with the sums does not
    assert page.status_code == 200 and ("data-b2b-waiting" in _text(page)) is seen
    for url in ("/b2b", "/b2b/company/%d" % ids["company"]):                          # a line over the whole table is as wide as its heads
        for table in re.findall(r"<table.*?</table>", _text(client.get(url)), re.S):
            wide = [int(n) for n in re.findall(r'<td colspan="(\d+)" style="background', table)]
            assert set(wide) <= {len(_heads(table)[0])}, (url, wide)


def test_the_period_is_closed_only_by_who_sees_the_profit(world):
    """«Закрыть период» of «Отчёт за период» fixes the split of the profit for good: without «Видеть прибыль» neither the button nor the form,
    as in the wizard; the marks of «Требует решения» stay. The supplier's payment under «Ушло» of the ДДС goes with the purchase."""
    app, ids = world
    report, dds = "/finance/report?kind=custom&from=2026-12-08&to=2026-12-16", "/finance/money/dds?" + _ALL
    body = {"kind": "custom", "from": "2026-12-08", "to": "2026-12-16"}
    marks = []
    for off in ((), ("see_profit",)):
        _switch(app, ids, off)
        client = client_of(app, "office", ids)
        page = _text(_open(client, report))
        assert ("data-report-close" in page) is (not off)
        marks.append(page.count('action="/finance/report/issue"'))
        assert "поставщику" in _text(_open(client, dds)).split("data-dds-total-end")[0].split("data-dds-tiles")[1] or off
    assert marks[0] == marks[1] > 0, marks
    with client.session_transaction() as session:
        body["csrf"] = session["csrf"]
    count = lambda: store.connect(app.config["DB_PATH"]).execute("SELECT COUNT(*) FROM finance_period").fetchone()[0]           # noqa: E731
    before = count()
    assert client.post("/finance/report/close", data=body).status_code == 403 and count() == before
    assert "поставщику" not in _text(_open(client, dds)).split("data-dds-total-end")[0].split("data-dds-tiles")[1]


@pytest.fixture(scope="module")
def twins(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
        pages_test._block_network(patch)
        made = [_build(tmp_path_factory.mktemp("twin"), *how) for how in ((ORDERS, UNLOAD, 137, "7.3"), (3947, UNLOAD, 311, "9.1"))]
        assert made[0][1] == made[1][1]                                # the same orders, clients and rows: only the sums differ
        yield made


def _plain(text):
    """Without the marks made anew for every base: the tokens of the forms, the keys of the files, the clock (the two are built one after the other)."""
    text = re.sub(r"[0-9a-f]{16,}|eyJ[\w.\-]+", "X", text)
    return re.sub(r"(?:\d\d\.\d\d(?:\.\d{4})? )?\d\d:\d\d(?::\d\d(?:\.\d+)?Z?)?", "T", text)


def _differ(twins, who, off):
    pages = _all(*twins[0])
    texts = []
    for app, ids in twins:
        _switch(app, ids, off)
        client = client_of(app, who, ids)
        texts.append([_plain(_text(_open(client, url))) for url in pages])
    found = {}
    for url, one, two in zip(pages, *texts):
        if one != two:
            a, b = one.split(">"), two.split(">")
            found[url] = ["%s | %s" % (x.strip()[:120], y.strip()[:120]) for x, y in zip(a, b) if x != y][:3] or ["%d | %d тегов" % (len(a), len(b))]
    return found


@pytest.mark.parametrize("off, who", [(SEE, "office"), (SEE | {"money"}, "office"), (SEE, "point")], ids=["деньги без галочек", "без денег", "точка"])
def test_no_page_changes_with_the_hidden_sums(twins, off, who):
    found = _differ(twins, who, off)
    assert not found, _words(found)


def test_the_twins_differ_for_who_may_see(twins):
    found = _differ(twins, "owner", ())
    assert {"/dashboard?p=month", "/finance/money/dds?" + _ALL, "/finance/dds/export.xlsx?" + _ALL, "/orders/report?" + _ALL} <= set(found)
