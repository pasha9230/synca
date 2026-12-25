"""«B2B → Программы (KPI)» (b2b_kpi, the owner 2026-12-25): the constructor (versions with «Действует с», the history, «Отменить»), «купил
за период» as b2b_program.counts, the rewards (a bonus to the bonus balance — never money: not in ДДС, not in b2b_money; an extra discount
of the next period under the guard; a level up for a client of «Продаёт»), the office's «Начислить» / «Отказать» / «Отменить», the automatic
giving once, «Проверить на прошлом месяце» writing nothing, off = as before, the cabinet, the rights."""
from __future__ import annotations

import json

import pytest

from panel_helpers import login, post
from test_shop import make_shop, page, prices
from test_b2b_clients import as_user
from test_b2b_program import FORM_ON, shop_order
from tires_sync import b2b_kpi as kpi, b2b_money, b2b_program as bp, store, users
from tires_sync.panel import shop_photos

NOW = "2026-10-07T12:00:00"          # the app's clock of the tests (panel_helpers): the last finished month is 2026-09
TODAY = NOW[:10]

BASE = dict(name="Объём месяца", period="month", since="2026-09-01", who="all", c_tyres="8", c_sum="", c_orders="", mode="all", season="",
            method="bonus", bonus_kind="fix", bonus="1000", pct="", steps="1", accrue="office", on="1")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def sell(conn, order_id, pieces, day, total=0.0, brand="IKON TYRES", season="winter"):
    cur = conn.execute("INSERT INTO sale (day, goods_id, brand_key, season, diameter, name, ad_kind, pieces, price_total, sale_total, cost_total, "
                       "bonus_total, monthly_total, fee_total, promo_total, margin_total, created, author) VALUES "
                       "(?, 'g', ?, ?, 16, 'x', 'single', ?, 0, ?, 0, 0, 0, 0, 0, 0, ?, 't')", (day, brand, season, pieces, total, NOW))
    ids = json.loads(conn.execute("SELECT sale_ids FROM order_card WHERE id = ?", (order_id,)).fetchone()[0] or "[]")
    conn.execute("UPDATE order_card SET sale_ids = ? WHERE id = ?", (json.dumps(ids + [cur.lastrowid]), order_id))
    conn.commit()
    return cur.lastrowid


def bought(conn, pieces=10, total=50000.0, day="2026-09-15", **kw):
    o = shop_order(conn, created=day + "T10:00:00", program=False)
    sell(conn, o, pieces, day, total, **kw)
    return o


def unpaid(conn, total=20000.0, pieces=4):
    """An order of the client's catalog not paid: `total` ₽ due (b2b_money)."""
    store.set_state(conn, b2b_money.SINCE_KEY, "2026-10-01")                       # «Считать с» of the money of B2B
    o = shop_order(conn, created=NOW, program=False)
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (?, 'g', 'x', ?, ?, 1)",
                 (o, pieces, total / pieces))
    conn.commit()
    return o


def close(conn, start, end):
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?, ?, '{}', ?, 'owner')",
                 (start, end, NOW))
    conn.commit()


def snapshot(conn):
    return {t: conn.execute("SELECT * FROM %s ORDER BY 1" % t).fetchall()
            for t in ("b2b_money", "b2b_program_month", "b2b_credit", "app_state")}


# ---- the periods -----------------------------------------------------------------------------------------------------------------

def test_the_periods():
    assert kpi.bounds("2026-12") == ("2026-12-01", "2026-12-31") and kpi.bounds("2026-Q4") == ("2026-10-01", "2026-12-31")
    assert kpi.period_of("quarter", "2026-11-05") == "2026-Q4" and kpi.next_period("2026-Q4") == "2027-Q1"
    assert kpi.prev_period("2027-01") == "2026-12" and kpi.prev_period("2026-Q1") == "2025-Q4"
    assert kpi.bounds("2028-02")[1] == "2028-02-29" and kpi.period_words("2026-Q4") == "4 кв. 2026"


# ---- off: as before ---------------------------------------------------------------------------------------------------------------

def test_programs_off_or_without_awards_change_nothing(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    page(buyer)
    shop_photos.drain()                                                 # the photos are fetched after the first page: then it stays
    before_page, before_db = page(buyer, "/shop"), snapshot(conn)
    kpi.create(conn, dict(BASE, on=""), TODAY, NOW, "owner")                        # off
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")                               # on, nobody met anything
    assert page(buyer, "/shop") == before_page
    after = snapshot(conn)
    assert {k: v for k, v in after.items() if k != "app_state"} == {k: v for k, v in before_db.items() if k != "app_state"}
    assert kpi.cabinet(conn, "buyer", TODAY) is not None                           # the program acts: the block is shown (progress 0)
    profile = page(buyer, "/shop/profile")
    assert "data-shop-kpi" in profile and "Объём месяца" in profile


def test_no_acting_program_no_cabinet_block(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    kpi.create(conn, dict(BASE, on=""), TODAY, NOW, "owner")
    assert kpi.cabinet(conn, "buyer", TODAY) is None and "data-shop-kpi" not in page(buyer, "/shop/profile")


# ---- the constructor -----------------------------------------------------------------------------------------------------------

def test_the_form_is_checked(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    for bad, field in ((dict(name=""), "name"), (dict(c_tyres=""), "c_tyres"), (dict(c_tyres="1.5"), "c_tyres"), (dict(method="x"), "method"),
                       (dict(bonus=""), "bonus"), (dict(who="tiers"), "who"), (dict(method="terms", pct="50"), "pct"),
                       (dict(since="2026-13-01"), "since")):
        with pytest.raises(kpi.KpiError) as err:
            kpi.create(conn, dict(BASE, **bad), TODAY, NOW, "owner")
        assert err.value.field == field, bad
    assert conn.execute("SELECT COUNT(*) FROM b2b_kpi_program").fetchone()[0] == 0


def test_versions_act_from_the_first_day_of_a_period_history_and_undo(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    bought(conn, pieces=10)
    assert kpi.results(conn, pid, "2026-09")["rows"][0]["met"]
    # a new version from the middle of September: September goes on by the version of its first day
    assert kpi.save(conn, pid, dict(BASE, c_tyres="20", since="2026-09-10"), TODAY, NOW, "owner")
    assert kpi.results(conn, pid, "2026-09")["rows"][0]["met"]
    # from the first day: it acts for September
    assert kpi.save(conn, pid, dict(BASE, c_tyres="20", since="2026-09-01"), TODAY, NOW, "owner")
    assert not kpi.results(conn, pid, "2026-09")["rows"][0]["met"]
    assert not kpi.save(conn, pid, dict(BASE, c_tyres="20", since="2026-09-01"), TODAY, NOW, "owner")       # nothing changed
    last = kpi.program(conn, pid, TODAY)["versions"][0]
    kpi.undo_version(conn, pid, last["id"], NOW, "owner")
    assert kpi.results(conn, pid, "2026-09")["rows"][0]["met"]                       # the version before acts again
    assert [a for (a,) in conn.execute("SELECT action FROM audit WHERE action LIKE 'b2b_kpi_version%' ORDER BY id")] == \
        ["b2b_kpi_version", "b2b_kpi_version", "b2b_kpi_version", "b2b_kpi_version_undo"]
    with pytest.raises(kpi.KpiError):                                                # the only live versions: never all undone
        for v in kpi.program(conn, pid, TODAY)["versions"]:
            if v["state"] != "undone":
                kpi.undo_version(conn, pid, v["id"], NOW, "owner")


def test_bought_counts_as_the_levels_and_the_filters(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    o = bought(conn, pieces=6, total=30000)
    sell(conn, o, 4, "2026-09-20", 20000, brand="LAUFENN", season="summer")
    reversed_ = sell(conn, o, 3, "2026-09-21", 9000)
    conn.execute("UPDATE sale SET reversed_at = ? WHERE id = ?", (NOW, reversed_))
    sell(conn, bought(conn, pieces=2, total=1, day="2026-08-30"), 2, "2026-08-30")   # August: not September
    got = kpi.facts(conn, "buyer", "2026-09-01", "2026-09-30")
    assert got == {"tyres": 10, "sum": 50000.0, "orders": 1}
    assert got["tyres"] == bp.counts(conn, "buyer", "2026-09")[1] and got["orders"] == bp.counts(conn, "buyer", "2026-09")[0]
    assert kpi.facts(conn, "buyer", "2026-09-01", "2026-09-30", ["laufenn"])["tyres"] == 4
    assert kpi.facts(conn, "buyer", "2026-09-01", "2026-09-30", (), "winter") == {"tyres": 6, "sum": 30000.0, "orders": 1}


def test_any_or_all_and_who(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    users.add_user(conn, "other", "длинный-пароль-1", NOW, role="client")
    bought(conn, pieces=5, total=60000)
    data = kpi._normal(kpi.clean(conn, dict(BASE, c_tyres="8", c_sum="50000", mode="any")))
    assert kpi.met(data, {"tyres": 5, "sum": 60000, "orders": 1})
    assert not kpi.met(dict(data, mode="all"), {"tyres": 5, "sum": 60000, "orders": 1})
    pid = kpi.create(conn, dict(BASE, who="clients", clients=["other"]), TODAY, NOW, "owner")
    assert [r["login"] for r in kpi.results(conn, pid, "2026-09")["rows"]] == ["other"]


# ---- the bonus ------------------------------------------------------------------------------------------------------------------

def test_the_bonus_goes_to_the_bonus_balance_never_to_money_or_dds(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn, pieces=10, total=50000)
    pid = kpi.create(conn, dict(BASE, bonus_kind="pct", bonus="2"), TODAY, NOW, "owner")
    money_before = conn.execute("SELECT * FROM b2b_money").fetchall()
    with pytest.raises(kpi.KpiError):                                                # the period has not ended
        kpi.give(conn, pid, "2026-10", ["buyer"], TODAY, NOW, "owner")
    assert kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner") == ["buyer"]
    assert kpi.bonus_balance(conn, "buyer") == 1000.0                                # 2 % of 50 000
    assert kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner") == []       # never twice
    assert conn.execute("SELECT * FROM b2b_money").fetchall() == money_before
    assert b2b_money.balance(conn, "buyer") == 0 and b2b_money.dds_rows(conn, "2000-01-01") == {}
    o = unpaid(conn)
    with pytest.raises(kpi.KpiError):
        kpi.writeoff(conn, "buyer", {"amount": "1500", "order": str(o)}, TODAY, NOW, "owner")
    with pytest.raises(kpi.KpiError):                                                # the bonus pays an order: its number is needed
        kpi.writeoff(conn, "buyer", {"amount": "400", "comment": "заказ"}, TODAY, NOW, "owner")
    kpi.writeoff(conn, "buyer", {"amount": "400", "comment": "зачтён в заказ", "order": str(o)}, TODAY, NOW, "owner")
    assert kpi.bonus_balance(conn, "buyer") == 600.0
    [aid] = [a["id"] for a in kpi.awards(conn, "buyer")]
    with pytest.raises(kpi.KpiError):                                                # written off: the award is not undone below 0
        kpi.undo_award(conn, aid, "ошибка", NOW, "owner")
    [wid] = [e["id"] for e in kpi.bonus_entries(conn, "buyer") if e["kind"] == "writeoff"]
    kpi.undo_writeoff(conn, "buyer", wid, "ошибка", NOW, "owner")
    kpi.undo_award(conn, aid, "ошибка", NOW, "owner")
    assert kpi.bonus_balance(conn, "buyer") == 0
    assert conn.execute("SELECT COUNT(*) FROM b2b_kpi_award").fetchone()[0] == 1 and kpi.award(conn, aid)["undone_at"]
    assert kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner") == ["buyer"]    # undone: may be given again by the office


def test_refuse_and_bring_back(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    with pytest.raises(kpi.KpiError):
        kpi.refuse(conn, pid, "2026-09", "buyer", "", TODAY, NOW, "owner")
    kpi.refuse(conn, pid, "2026-09", "buyer", "долг", TODAY, NOW, "owner")
    assert kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner") == [] and kpi.bonus_balance(conn, "buyer") == 0
    kpi.undo_award(conn, kpi.awards(conn, "buyer")[0]["id"], "передумали", NOW, "owner")
    assert kpi.to_give(conn, TODAY)[0]["waiting"][0]["login"] == "buyer"


def test_automatic_giving_once(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    pid = kpi.create(conn, dict(BASE, accrue="auto"), TODAY, NOW, "owner")
    assert kpi.auto_give(conn, TODAY, NOW) == [(pid, "2026-09", ["buyer"])] and kpi.bonus_balance(conn, "buyer") == 1000
    kpi.undo_award(conn, kpi.awards(conn, "buyer")[0]["id"], "ошибка", NOW, "owner")
    assert kpi.auto_give(conn, TODAY, NOW) == [] and kpi.bonus_balance(conn, "buyer") == 0      # undone stays undone
    office = kpi.create(conn, dict(BASE, name="Офис"), TODAY, NOW, "owner")
    assert all(p != office for p, _per, _l in kpi.auto_give(conn, TODAY, NOW))


def test_check_on_the_last_month_writes_nothing(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn, total=50000)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    before = snapshot(conn), conn.execute("SELECT COUNT(*) FROM b2b_kpi_award").fetchone()[0], conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    got = kpi.check(conn, pid, TODAY)
    assert got["period"] == "2026-09" and got["met"] == 1 and got["bonus_total"] == 1000
    assert (snapshot(conn), conn.execute("SELECT COUNT(*) FROM b2b_kpi_award").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0]) == before


# ---- the discount of the next period ----------------------------------------------------------------------------------------------

def test_the_discount_of_the_next_period_in_the_catalog_under_the_guard(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    assert sorted(prices(page(buyer))) == sorted([13580, 65190, 3670])
    bought(conn)
    pid = kpi.create(conn, dict(BASE, method="terms", pct="5"), TODAY, NOW, "owner")
    kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner")
    a = kpi.awards(conn, "buyer")[0]
    assert (a["valid_from"], a["valid_to"]) == (TODAY, "2026-10-31")                 # given late: from today to the end of October
    # − 5 %, up to tens: 13580 → 12910, 65190 → 61940, 3670 → 3490 (all above the guard: purchase × 1.03)
    assert sorted(prices(page(buyer))) == sorted([12910, 61940, 3490])
    kpi.undo_award(conn, a["id"], "ошибка", NOW, "owner")
    assert sorted(prices(page(buyer))) == sorted([13580, 65190, 3670])
    pid2 = kpi.create(conn, dict(BASE, name="Большая", method="terms", pct="15", pct_brands=["laufenn"]), TODAY, NOW, "owner")
    kpi.give(conn, pid2, "2026-09", ["buyer"], TODAY, NOW, "owner")
    # only LAUFENN (3333 → 3670): −15 % = 3120, the guard 3333 × 1.03 = 3432.99 → 3440; IKON as before
    assert sorted(prices(page(buyer))) == sorted([13580, 65190, 3440])


# ---- the level up --------------------------------------------------------------------------------------------------------------

def test_the_level_up_for_a_seller_and_its_undo(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bp.save_settings(conn, FORM_ON, "2026-09-01T10:00:00", "owner")
    bp.set_models(conn, "buyer", {"sells": "1"}, "2026-09-01T10:00:00", "owner")      # first month September: «Партнёр»
    o = shop_order(conn, created="2026-09-15T10:00:00")                                 # priced by the program
    sell(conn, o, 10, "2026-09-15", 50000)
    assert bp.tier_of(conn, "buyer", "2026-10")["code"] == "start"                     # 10 < 12: one step down
    pid = kpi.create(conn, dict(BASE, method="tier", steps="1"), TODAY, NOW, "owner")
    assert kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner") == ["buyer"]
    t = bp.tier_of(conn, "buyer", "2026-10")
    assert (t["code"], t["source"]) == ("partner", "kpi")                              # one step above what the rule gives
    kpi.undo_award(conn, kpi.awards(conn, "buyer")[0]["id"], "ошибка", NOW, "owner")
    assert bp.tier_of(conn, "buyer", "2026-10")["code"] == "start"


def test_the_level_up_skips_a_client_without_sells(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    pid = kpi.create(conn, dict(BASE, method="tier"), TODAY, NOW, "owner")
    row = kpi.results(conn, pid, "2026-09")["rows"][0]
    assert row["met"] and row["reward"]["skip"]
    assert kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner") == []
    assert conn.execute("SELECT COUNT(*) FROM b2b_program_month").fetchone()[0] == 0


# ---- the pages and the rights ---------------------------------------------------------------------------------------------------

def test_the_office_pages_and_actions(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    owner = app.test_client()
    tok = login(owner)
    for url in ("/b2b/kpi", "/b2b/kpi/new", "/b2b/programs"):
        assert owner.get(url).status_code == 200, url
    assert post(owner, "/b2b/kpi/new", tok, **BASE).status_code == 302
    [pid] = [r[0] for r in conn.execute("SELECT id FROM b2b_kpi_program")]
    html = page(owner, "/b2b/kpi")
    assert "Объём месяца" in html and "data-kpi-give-btn" in html and "data-kpi-progress" in html
    assert "data-check-client" in page(owner, "/b2b/kpi/%d?check=1" % pid)
    assert post(owner, "/b2b/kpi/%d/give" % pid, tok, period="2026-09", login="buyer").status_code == 302
    assert kpi.bonus_balance(conn, "buyer") == 1000
    card = page(owner, "/b2b/c/buyer/program")
    assert "data-kpi-card" in card and "data-kpi-writeoff" in card
    o = unpaid(conn)
    assert post(owner, "/b2b/c/buyer/kpi/writeoff", tok, amount="100", comment="зачтён", order=str(o)).status_code == 302
    assert kpi.bonus_balance(conn, "buyer") == 900
    journal = page(owner, "/b2b/c/buyer/journal")
    assert "программа KPI «Объём месяца»" in journal and "списан бонус" in journal
    assert post(owner, "/b2b/kpi/%d" % pid, tok, **dict(BASE, name="Новое имя", since="2026-11-01")).status_code == 302
    assert "data-version" in page(owner, "/b2b/kpi/%d" % pid)
    profile = page(buyer, "/shop/profile")
    assert "data-shop-kpi" in profile and "900" in profile


@pytest.mark.parametrize("role", ["partner", "chats", "client"])
def test_the_partner_looks_nobody_else(tmp_path, role):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    if role != "client":
        users.add_user(conn, "who", "длинный-пароль-1", NOW, role=role)
    other = as_user(app, conn, "buyer" if role == "client" else "who")
    pages = ("/b2b/kpi", "/b2b/kpi/new", "/b2b/kpi/%d" % pid, "/b2b/kpi/%d?check=1" % pid)
    assert [other.get(u).status_code for u in pages] == ([200] * len(pages) if role == "partner" else [403] * len(pages))
    for url, data in (("/b2b/kpi/new", BASE), ("/b2b/kpi/%d" % pid, BASE), ("/b2b/kpi/%d/give" % pid, dict(period="2026-09", login="buyer")),
                      ("/b2b/c/buyer/kpi/writeoff", dict(amount="1", comment="x"))):
        assert other.post(url, data=dict(data, csrf="tok")).status_code == 403, url
    assert kpi.bonus_balance(conn, "buyer") == 0 and conn.execute("SELECT COUNT(*) FROM b2b_kpi_program").fetchone()[0] == 1
    if role == "partner":
        html = page(other, "/b2b/kpi") + page(other, "/b2b/kpi/%d" % pid)
        assert "ro-form" in html and "data-kpi-give-btn" not in html and 'action="/b2b/kpi/%d"' % pid not in html


def test_a_bonus_given_is_the_expense_of_the_profit_on_its_day_never_dds(tmp_path):
    from tires_sync import finance_split
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    inside = lambda day: None                                                      # noqa: E731 - no import
    before = finance_split.period_expenses(conn, "2026-10-01", "2026-10-31", inside)["rows"]
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    assert finance_split.period_expenses(conn, "2026-10-01", "2026-10-31", inside)["rows"] == before      # nothing given: as before
    kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner")
    rows = finance_split.period_expenses(conn, "2026-10-01", "2026-10-31", inside)["rows"]
    [line] = [r for r in rows if r["article"] == "Бонусы B2B-клиентам"]
    assert (line["day"], line["amount"], line["auto"]) == (TODAY, 1000.0, True)
    assert finance_split.target(line, finance_split.settings(conn))[0] == "common"
    assert finance_split.period_expenses(conn, "2026-09-01", "2026-09-30", inside)["rows"] == \
        [r for r in finance_split.period_expenses(conn, "2026-09-01", "2026-09-30", inside)["rows"] if r["article"] != "Бонусы B2B-клиентам"]
    assert b2b_money.dds_rows(conn, "2000-01-01") == {}
    kpi.undo_award(conn, kpi.awards(conn, "buyer")[0]["id"], "ошибка", NOW, "owner")
    assert finance_split.period_expenses(conn, "2026-10-01", "2026-10-31", inside)["rows"] == before


def test_the_bonus_written_off_pays_the_order_never_money_never_a_second_expense(tmp_path):
    """The review 2026-12-25, «было → станет»: debt 20 000, bonus 1 000 → debt 19 000; ДДС as it was; the profit: the expense 1 000 only on
    the day it was given."""
    from tires_sync import finance_split
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    o = unpaid(conn, 20000)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    kpi.give(conn, pid, "2026-09", ["buyer"], "2026-10-05", "2026-10-05T10:00:00", "owner")      # given on 05.10
    inside = lambda day: None                                                      # noqa: E731 - no import
    expenses = lambda: [(r["day"], r["amount"]) for r in finance_split.period_expenses(conn, "2026-10-01", "2026-10-31", inside)["rows"]  # noqa: E731
                        if r["article"] == "Бонусы B2B-клиентам"]
    assert b2b_money.order_pay(conn, o)["due"] == 20000 and expenses() == [("2026-10-05", 1000.0)]
    dds = b2b_money.dds_rows(conn, "2000-01-01")
    with pytest.raises(kpi.KpiError):                                              # never more than the order has left to pay
        kpi.writeoff(conn, "buyer", {"amount": "1000", "order": str(unpaid(conn, 500))}, TODAY, NOW, "owner")
    assert kpi.writeoff(conn, "buyer", {"amount": "1000", "order": str(o)}, TODAY, NOW, "owner") == 1000
    pay = b2b_money.order_pay(conn, o)
    assert (pay["due"], pay["paid"], pay["pay"]) == (19000, 1000, "partial") and kpi.bonus_balance(conn, "buyer") == 0
    assert b2b_money.dds_rows(conn, "2000-01-01") == dds and b2b_money.balance(conn, "buyer") == 0
    assert expenses() == [("2026-10-05", 1000.0)]                                  # once, on the day given: the write-off adds nothing
    with pytest.raises(kpi.KpiError):                                              # a second press: the bonus balance never below 0
        kpi.writeoff(conn, "buyer", {"amount": "1000", "order": str(o)}, TODAY, NOW, "owner")
    [money] = conn.execute("SELECT id FROM b2b_money WHERE kind = 'bonus_pay'").fetchall()
    with pytest.raises(b2b_money.MoneyError):                                      # undone only with its write-off
        b2b_money.undo(conn, "buyer", money[0], "ошибка", NOW, "owner")
    [wid] = [e["id"] for e in kpi.bonus_entries(conn, "buyer") if e["kind"] == "writeoff"]
    kpi.undo_writeoff(conn, "buyer", wid, "ошибка", NOW, "owner")
    assert b2b_money.order_pay(conn, o)["due"] == 20000 and kpi.bonus_balance(conn, "buyer") == 1000
    assert conn.execute("SELECT COUNT(*) FROM b2b_money WHERE kind = 'bonus_pay' AND undone_at != ''").fetchone()[0] == 1


def test_a_closed_period_keeps_the_bonus_and_refuses_its_changes(tmp_path):
    from tires_sync import finance_split
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    o = unpaid(conn)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    kpi.give(conn, pid, "2026-09", ["buyer"], "2026-10-02", "2026-10-02T10:00:00", "owner")
    kpi.writeoff(conn, "buyer", {"amount": "300", "order": str(o)}, "2026-10-02", "2026-10-02T11:00:00", "owner")
    close(conn, "2026-10-01", "2026-10-03")
    for inside in (lambda day: None, lambda day: 1):                               # a closed day, a day of an import: the row stays
        rows = finance_split.period_expenses(conn, "2026-10-01", "2026-10-31", inside)["rows"]
        assert [(r["day"], r["amount"]) for r in rows if r["article"] == "Бонусы B2B-клиентам"] == [("2026-10-02", 1000.0)]
    with pytest.raises(kpi.KpiError, match="закрыт"):
        kpi.undo_award(conn, kpi.awards(conn, "buyer")[0]["id"], "ошибка", NOW, "owner")
    [wid] = [e["id"] for e in kpi.bonus_entries(conn, "buyer") if e["kind"] == "writeoff"]
    with pytest.raises(kpi.KpiError, match="закрыт"):
        kpi.undo_writeoff(conn, "buyer", wid, "ошибка", NOW, "owner")
    with pytest.raises(kpi.KpiError, match="закрыт"):
        kpi.writeoff(conn, "buyer", {"amount": "100", "order": str(o)}, "2026-10-03", NOW, "owner")
    pid2 = kpi.create(conn, dict(BASE, name="Ещё"), TODAY, NOW, "owner")
    with pytest.raises(kpi.KpiError, match="закрыт"):
        kpi.give(conn, pid2, "2026-09", ["buyer"], "2026-10-03", NOW, "owner")
    assert kpi.bonus_balance(conn, "buyer") == 700


def test_a_second_give_at_once_is_a_clear_refusal(tmp_path, monkeypatch):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    stale = kpi.results(conn, pid, "2026-09")                                      # the page of the second tab, read before the first press
    kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner")
    monkeypatch.setattr(kpi, "results", lambda *a, **k: stale)
    with pytest.raises(kpi.KpiError, match="уже записано"):
        kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner")
    assert kpi.bonus_balance(conn, "buyer") == 1000


def _cancel(conn, order_id):
    stage = conn.execute("SELECT id FROM order_stage WHERE role = 'cancel' ORDER BY id LIMIT 1").fetchone()
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage[0], order_id))
    conn.commit()


def test_an_order_paid_by_the_bonus_cancelled_gives_the_bonus_back_never_money(tmp_path):
    """The check of the fixes 2026-12-25: a cancelled order paid by the bonus — the bonus back to the bonus balance, the money balance 0,
    nothing to withdraw; paid by money and the bonus — the money to the money balance, the bonus to the bonus balance."""
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner")
    o = unpaid(conn, 20000)
    kpi.writeoff(conn, "buyer", {"amount": "1000", "order": str(o)}, TODAY, NOW, "owner")
    _cancel(conn, o)
    b2b_money.settle(conn, "buyer", NOW, "system", TODAY)                              # the hourly step
    assert kpi.bonus_balance(conn, "buyer") == 1000 and b2b_money.balance(conn, "buyer") == 0
    with pytest.raises(b2b_money.MoneyError):
        b2b_money.withdraw(conn, "buyer", {"amount": "1000", "comment": "наличными"}, NOW, "owner", TODAY)
    assert b2b_money.dds_rows(conn, "2000-01-01") == {}
    # mixed: 5 000 of money + 600 of the bonus, then cancelled by hand («Вернуть на баланс»)
    m = unpaid(conn, 8000)
    b2b_money.pay(conn, "buyer", m, {"amount": "5000", "source": "manual"}, NOW, "owner", TODAY)
    kpi.writeoff(conn, "buyer", {"amount": "600", "order": str(m)}, TODAY, NOW, "owner")
    assert kpi.bonus_balance(conn, "buyer") == 400
    _cancel(conn, m)
    assert b2b_money.refund(conn, "buyer", m, NOW, "owner", TODAY) == 5600
    assert kpi.bonus_balance(conn, "buyer") == 1000 and b2b_money.balance(conn, "buyer") == 5000
    assert b2b_money.order_pay(conn, m)["over"] == 0


def test_a_part_of_the_bonus_payment_comes_back_the_rest_still_pays(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    bought(conn)
    pid = kpi.create(conn, BASE, TODAY, NOW, "owner")
    kpi.give(conn, pid, "2026-09", ["buyer"], TODAY, NOW, "owner")
    o = unpaid(conn, 2000, pieces=2)
    b2b_money.pay(conn, "buyer", o, {"amount": "1500", "source": "manual"}, NOW, "owner", TODAY)
    kpi.writeoff(conn, "buyer", {"amount": "500", "order": str(o)}, TODAY, NOW, "owner")
    conn.execute("UPDATE order_item SET qty = 1 WHERE order_id = ?", (o,))               # one tyre left: 1 000, paid 2 000
    conn.commit()
    b2b_money.settle(conn, "buyer", NOW, "system", TODAY)
    assert kpi.bonus_balance(conn, "buyer") == 1000 and b2b_money.balance(conn, "buyer") == 500    # the bonus back first, then money
    assert b2b_money.order_pay(conn, o)["due"] == 0 and b2b_money.order_pay(conn, o)["over"] == 0
