"""One press of a money button — one record (the audit before the launch 2026-12-26, form_once): the form is read from its page as the browser
has it and sent twice as it is (a double press, a page sent again after a lost answer). The second one writes nothing and says so calmly;
a refused form can be corrected and sent; a form without the key (a tab opened before, another caller) works as before. Made-up data."""
from __future__ import annotations

import threading
from html.parser import HTMLParser

import pytest
from panel_helpers import login, post

from tires_sync import b2b_money as bm, b2b_referral as br, form_once, money_cash as mc, store, users
from test_b2b_money import make, order as b2b_order
from test_finance import app_of
from test_finance_split import setup
from test_point_income import TODAY, panel

NOW = "2026-12-07T12:00:00"
SAID = "Уже записано: повторное нажатие не учтено"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


class _Forms(HTMLParser):
    """Every form of a page: its attributes and what the browser would send of it."""
    def __init__(self):
        super().__init__()
        self.forms, self.form, self.select = [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.form = {"attrs": a, "data": {}}
            self.forms.append(self.form)
        elif self.form is None or (tag != "option" and not a.get("name")):
            return
        elif tag == "input" and a.get("type") != "file" and (a.get("type") not in ("checkbox", "radio") or "checked" in a):
            self.form["data"].setdefault(a["name"], []).append(a.get("value") or "")
        elif tag == "textarea":
            self.form["data"][a["name"]] = [""]
        elif tag == "select":
            self.select = a["name"]
        elif tag == "option" and self.select and (self.select not in self.form["data"] or "selected" in a):
            self.form["data"][self.select] = [a.get("value") or ""]

    def handle_endtag(self, tag):
        if tag == "form":
            self.form = None
        elif tag == "select":
            self.select = None


def form_of(html, action, **has):
    """The form of `action` on the page, with the hidden fields of `has`."""
    parser = _Forms()
    parser.feed(html)
    found = [f for f in parser.forms if f["attrs"].get("action") == action and all(f["data"].get(k) == [v] for k, v in has.items())]
    assert found, "no form %s" % action
    return found[0]


def press(client, form, **typed):
    return client.post(form["attrs"]["action"], data=dict(form["data"], **typed))


def twice(client, url, action, has=None, **typed):
    """The page opened, the form filled and sent twice as it is; returns the page after the second press."""
    form = form_of(client.get(url).get_data(as_text=True), action, **(has or {}))
    first, second = press(client, form, **typed), press(client, form, **typed)
    assert (first.status_code, second.status_code) == (302, 302) and first.headers["Location"] == second.headers["Location"]
    return client.get(second.headers["Location"]).get_data(as_text=True)


def rows(conn, table):
    return conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]


# ---- the money of a B2B client -----------------------------------------------------------------------------------------------------------

def b2b(tmp_path):
    app, buyer, conn = make(tmp_path)
    owner = app.test_client()
    login(owner)
    return owner, conn


def test_an_advance_once(tmp_path):
    owner, conn = b2b(tmp_path)
    said = twice(owner, "/b2b/c/buyer/money", "/b2b/c/buyer/money/deposit", amount="5000")
    assert bm.balance(conn, "buyer") == 5000 and rows(conn, "b2b_money") == 1 and SAID in said


def test_a_withdrawal_of_a_part_once(tmp_path):
    owner, conn = b2b(tmp_path)
    bm.deposit(conn, "buyer", {"amount": "5000"}, NOW, "owner")
    said = twice(owner, "/b2b/c/buyer/money", "/b2b/c/buyer/money/withdraw", amount="1000", comment="вернули")
    assert bm.balance(conn, "buyer") == 4000 and SAID in said


@pytest.mark.parametrize("source", ["manual", "balance"])
def test_a_part_of_an_order_paid_once(tmp_path, source):
    owner, conn = b2b(tmp_path)
    bm.deposit(conn, "buyer", {"amount": "5000"}, NOW, "owner")
    o = b2b_order(conn, 10000, role="done")
    said = twice(owner, "/b2b/c/buyer/money", "/b2b/c/buyer/money/pay/%d" % o, amount="2000", source=source)
    assert bm.order_pay(conn, o)["paid"] == 2000 and SAID in said


def test_waiting_for_payment_a_part_once_and_each_order_by_itself(tmp_path):
    owner, conn = b2b(tmp_path)
    a, b = b2b_order(conn, 10000, role="done"), b2b_order(conn, 8000, role="done")
    said = twice(owner, "/b2b/c/buyer/money", "/b2b/paid", one=str(a), **{"amount_%d" % a: "3000"})
    assert bm.order_pay(conn, a)["paid"] == 3000 and SAID in said
    form = form_of(owner.get("/b2b/c/buyer/money").get_data(as_text=True), "/b2b/paid")
    press(owner, form, one=str(a), **{"amount_%d" % a: "1000"})
    press(owner, form, one=str(b), **{"amount_%d" % b: "500"})                       # the other order of the same table: its own payment
    assert bm.order_pay(conn, a)["paid"] == 4000 and bm.order_pay(conn, b)["paid"] == 500
    form = form_of(owner.get("/b2b/c/buyer/money").get_data(as_text=True), "/b2b/paid")
    for _ in range(2):                                                               # «Отметить выбранные оплаченными»
        press(owner, form, many="1", pick=[str(a), str(b)], **{"amount_%d" % a: "100", "amount_%d" % b: "200"})
    assert bm.order_pay(conn, a)["paid"] == 4100 and bm.order_pay(conn, b)["paid"] == 700


@pytest.mark.parametrize("url", ["/b2b/c/buyer/money", "/finance/money"])
def test_the_cash_of_a_partner_received_once(tmp_path, monkeypatch, url):
    from test_b2b_income import _today, pickup
    from test_b2b_partner_cash import given_out
    from tires_sync import b2b_cash
    _today(monkeypatch)
    app, buyer, conn = make(tmp_path)
    given_out(buyer, conn, pickup(conn))
    setup(conn)
    owner = app.test_client()
    login(owner)
    said = twice(owner, url, "/b2b/cash/received", amount="5000")
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 15000 and rows(conn, "finance_op") == 1 and SAID in said


def test_a_payout_of_a_part_to_the_partner_once(tmp_path):
    from test_b2b_program import sell
    from test_b2b_referral import done, handed, ready
    app, buyer, conn = ready(tmp_path)
    o = br.make_order(conn, handed(conn), "owner", NOW)
    sell(conn, o, 4, "2026-12-10")
    done(conn, o)
    owner = app.test_client()
    login(owner)
    said = twice(owner, "/b2b/c/buyer/program", "/b2b/c/buyer/referral/pay", amount="100")
    assert br.totals(conn, "buyer")["paid"] == 100 and SAID in said


# ---- Касса -------------------------------------------------------------------------------------------------------------------------------

def anna(tmp_path):
    from test_finance_dds import order
    from test_money_cash import receipt
    app, conn = app_of(tmp_path)
    users.add_user(conn, "anna", "длинный-пароль-1", "2026-11-30T12:00:00", role="chats", display_name="Анна")
    conn.commit()
    order(conn, 5, code="cancel")
    receipt(conn, "anna", 500, day="2026-11-29", order_id=5)
    owner = app.test_client()
    login(owner)
    return owner, conn


def test_a_part_handed_over_to_kassa_once(tmp_path):
    owner, conn = anna(tmp_path)
    said = twice(owner, "/finance/money", "/finance/money/handover", {"receiver": "anna"}, amount="200")
    assert mc.owed_of(conn, "anna") == 300 and rows(conn, "money_handover") == 1 and SAID in said


def test_a_part_given_back_to_the_client_once(tmp_path):
    owner, conn = anna(tmp_path)
    first = form_of(owner.get("/finance/money/refund?order=5").get_data(as_text=True), "/finance/money/refund")
    window = form_of(press(owner, first, amount="200", day="2026-11-29").get_data(as_text=True), "/finance/money/refund", confirm="1")
    got = [press(owner, window) for _ in range(2)]
    assert [r.status_code for r in got] == [302, 302]
    assert mc.owed_of(conn, "anna") == 300 and rows(conn, "money_refund") == 1
    assert SAID in owner.get(got[1].headers["Location"]).get_data(as_text=True)


# ---- «Финансы» ---------------------------------------------------------------------------------------------------------------------------

def money(tmp_path):
    app, conn = app_of(tmp_path)
    ids = setup(conn)
    client = app.test_client()
    login(client)
    return client, conn, ids


def test_an_expense_once(tmp_path):
    client, conn, (a, b, v) = money(tmp_path)
    said = twice(client, "/finance", "/finance/expense", article="Домен", amount="300")
    assert rows(conn, "finance_expense") == 1 and SAID in said


def test_money_given_for_expenses_once(tmp_path):
    client, conn, (a, b, v) = money(tmp_path)
    said = twice(client, "/finance", "/finance/advance", giver=str(a), holder=str(b), amount="700")
    assert rows(conn, "finance_advance") == 1 and SAID in said


def test_a_transfer_to_a_card_once(tmp_path):
    client, conn, _ = money(tmp_path)
    said = twice(client, "/finance/money/card", "/finance/card", receiver="owner", amount="300")
    assert rows(conn, "finance_card_receipt") == 1 and SAID in said


def test_a_row_of_the_journal_once(tmp_path):
    client, conn, _ = money(tmp_path)
    said = twice(client, "/finance/ledger", "/finance/ledger", kind="income", article="Наличные на точке", amount="900", w_from="", w_to="points")
    assert rows(conn, "finance_op") == 1 and SAID in said


def test_many_rows_of_the_journal_once(tmp_path):
    client, conn, _ = money(tmp_path)
    said = twice(client, "/finance/ledger", "/finance/ledger/bulk", rows="06.11.2026;700;приход;Наличные на точке;;точки\n"
                                                                      "07.11.2026;800;приход;Наличные на точке;;точки")
    assert rows(conn, "finance_op") == 2 and SAID in said


def test_a_correction_of_the_split_once(tmp_path):
    client, conn, _ = money(tmp_path)
    said = twice(client, "/finance/split", "/finance/split/adjust", account="Акк-1", amount="-150", reason="сверка", day="2026-11-20")
    assert rows(conn, "finance_split_adjust") == 1 and SAID in said


def test_a_correction_of_the_points_once(tmp_path):
    app, owner, tok, conn, a, b = panel(tmp_path)
    said = twice(owner, "/points/payouts/adjust/preview?points=%d&mode=add&how=sum&amount=150&day=%s&reason_kind=bonus" % (a, TODAY),
                 "/points/payouts/adjust")
    assert rows(conn, "point_adjust") == 1 and SAID in said


def test_every_money_form_with_a_key_is_blocked_in_the_browser_too():
    """The key on the server and the button of app.js (data-once) go together; the forms of the audit have both."""
    import re
    from pathlib import Path
    from tires_sync import panel as pkg
    found = {}
    for path in sorted((Path(pkg.__file__).parent / "templates").rglob("*.html")):
        for tag, body in re.findall(r"(<form\b[^>]*>)(.*?)</form>", path.read_text(encoding="utf-8"), re.S):
            if "once_field()" in body:
                found[path.name] = found.get(path.name, 0) + 1
                assert re.search(r"\sdata-once\b", tag), (path.name, tag)
    assert found == {"_b2b_waiting.html": 2, "b2b_client_money.html": 3, "b2b_client_program.html": 1, "finance.html": 3, "finance_ledger.html": 2,
                     "finance_money.html": 3, "finance_money_refund.html": 1, "finance_split.html": 1, "points_payouts_adjust.html": 1}


# ---- the key itself ----------------------------------------------------------------------------------------------------------------------

def test_a_refused_form_is_not_spent(tmp_path):
    """Nothing was written — the same form corrected («Назад») is taken: the mark went back with the money."""
    owner, conn = b2b(tmp_path)
    form = form_of(owner.get("/b2b/c/buyer/money").get_data(as_text=True), "/b2b/c/buyer/money/deposit")
    press(owner, form, amount="много")
    assert rows(conn, "form_press") == 0
    press(owner, form, amount="5000")
    assert bm.balance(conn, "buyer") == 5000


def test_a_refused_form_of_finance_is_not_spent(tmp_path):
    client, conn, _ = money(tmp_path)
    form = form_of(client.get("/finance/ledger").get_data(as_text=True), "/finance/ledger/bulk")
    press(client, form, rows="06.11.2026;700;приход;Наличные на точке;;точки\nошибка")
    assert rows(conn, "finance_op") == 0 and rows(conn, "form_press") == 0
    press(client, form, rows="06.11.2026;700;приход;Наличные на точке;;точки")
    assert rows(conn, "finance_op") == 1


def test_two_opened_forms_are_two_records(tmp_path):
    owner, conn = b2b(tmp_path)
    pages = [form_of(owner.get("/b2b/c/buyer/money").get_data(as_text=True), "/b2b/c/buyer/money/deposit") for _ in range(2)]
    for form in pages:
        press(owner, form, amount="5000")
    assert bm.balance(conn, "buyer") == 10000


def test_without_a_key_as_before(tmp_path):
    owner, conn = b2b(tmp_path)
    for key in ({}, {"once_key": ""}, {"once_key": "x" * 500}):                       # none, empty, not ours: never refused
        assert post(owner, "/b2b/c/buyer/money/deposit", "tok", amount="1000", **key).status_code == 302
    assert bm.balance(conn, "buyer") == 3000 and rows(conn, "form_press") == 0


def test_two_presses_at_the_same_moment(tmp_path):
    """Two processes of the panel take the two presses together: one writes, the other finds the key taken."""
    owner, conn = b2b(tmp_path)
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    key, start, got = form_once.new_key(), threading.Barrier(2), []

    def work():
        mine = store.connect(path)
        try:
            start.wait()
            bm.deposit(mine, "buyer", {"amount": "5000", form_once.FIELD: key}, NOW, "owner")
            got.append("written")
        except form_once.Repeated:
            got.append("repeated")
        finally:
            mine.close()
    threads = [threading.Thread(target=work) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(got) == ["repeated", "written"] and bm.balance(conn, "buyer") == 5000


def test_the_old_keys_go_with_a_new_one(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    old, week, new = (form_once.new_key() for _ in range(3))
    form_once.take(conn, old, "2026-12-01T12:00:00")
    form_once.take(conn, week, "2026-12-05T12:00:00")
    form_once.take(conn, new, "2026-12-09T12:00:00")
    assert {r[0] for r in conn.execute("SELECT token FROM form_press")} == {week, new}
    with pytest.raises(form_once.Repeated):
        form_once.take(conn, new, "2026-12-09T12:00:01")
