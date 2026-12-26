"""One press of a money button — one record (the audit before the launch 2026-12-26, form_once): the form is read from its page as the browser
has it and sent twice as it is (a double press, a page sent again after a lost answer). The second one writes nothing and says so calmly;
a refused form can be corrected and sent; a form without the key (a tab opened before, another caller) works as before. Made-up data."""
from __future__ import annotations

import io
import re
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
LOST = "Первая отправка этой формы уже записана — с прежними данными. Новые данные НЕ записаны."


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
    from pathlib import Path
    from tires_sync import panel as pkg
    found = {}
    for path in sorted((Path(pkg.__file__).parent / "templates").rglob("*.html")):
        for tag, body in re.findall(r"(<form\b[^>]*>)(.*?)</form>", path.read_text(encoding="utf-8"), re.S):
            if "once_field()" in body:
                found[path.name] = found.get(path.name, 0) + 1
                assert re.search(r"\sdata-once\b", tag), (path.name, tag)
    assert found == {"_b2b_waiting.html": 2, "_mypoint_income.html": 1, "b2b_client_money.html": 3, "b2b_client_program.html": 1, "finance.html": 3, "finance_dds.html": 1,
                     "finance_file.html": 1, "finance_ledger.html": 2,
                     "finance_money.html": 3, "finance_money_refund.html": 1, "finance_split.html": 1, "finance_split_import.html": 1,
                     "period_report.html": 1, "points_payouts_adjust.html": 1, "shop_income.html": 1}


BACK_HARNESS = r"""
const attrs = () => { const a = {"aria-busy": "true"}; return {setAttribute: (k, v) => (a[k] = v), removeAttribute: (k) => delete a[k], has: (k) => k in a}; };
const formOf = (key) => { const b = attrs(); return {b, dataset: {}, matches: (s) => s === "form[data-once]", querySelector: (s) => key && s === 'input[name="once_key"]' ? {} : null,
  querySelectorAll: (s) => s.indexOf("button") === 0 ? [b] : []}; };
const out = {};
[true, false].forEach((persisted) => {
  const keyed = formOf(true), plain = formOf(false);
  ALL = [keyed, plain];
  ALL.forEach((form) => (handlers.doc.submit || []).forEach((f) => f({target: form, defaultPrevented: false, preventDefault() {}})));
  const sent = ALL.every((f) => f.dataset.sent === "1" && f.b.has("aria-busy"));
  (handlers.win.pageshow || []).forEach((f) => f({persisted}));
  out[persisted] = [sent, !keyed.dataset.sent && !keyed.b.has("aria-busy"), plain.dataset.sent === "1" && plain.b.has("aria-busy")];
});
console.log(JSON.stringify(out));
"""


def test_back_releases_only_a_form_with_the_key(tmp_path):
    """app.js after «Назад»: a form with the key of the server works again, one without it stays blocked (a repeat would write twice)."""
    import json
    import shutil
    import subprocess
    from pathlib import Path
    from test_m2_tails import CHAT_SEND_HARNESS
    from tires_sync import panel as pkg
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    browser = CHAT_SEND_HARNESS[:CHAT_SEND_HARNESS.index("const attrs")]
    needle = 's === "form[data-photo-form]" && global.FORM ? [global.FORM] : []'
    assert needle in browser
    harness = tmp_path / "harness.js"
    harness.write_text("let ALL = [];" + browser.replace(needle, 's === "form[data-once]" ? ALL : []') + BACK_HARNESS, encoding="utf-8")
    app_js = Path(pkg.__file__).parent / "static" / "app.js"
    got = subprocess.run([node, str(harness), str(app_js)], capture_output=True, text=True, timeout=30, check=True).stdout
    assert json.loads(got.strip().splitlines()[-1]) == {"true": [True, True, True], "false": [True, True, True]}


def test_an_opening_balance_once(tmp_path):
    client, conn, _ = money(tmp_path)
    said = twice(client, "/finance/money/dds?v=opens", "/finance/dds/open", wallet="supplier", day="2026-11-01", amount="-500")
    assert rows(conn, "finance_wallet_open") == 1 and SAID in said


def test_a_count_of_a_file_saved_once(tmp_path):
    from test_finance_file import book, line, upload
    client, conn, _ = money(tmp_path)
    shown = upload(client, book([line("2026-11-10", "M-A", 4, 32000, 40000, "Точка-1", "Выполнено", "Р")])).get_data(as_text=True)
    form = form_of(shown, "/finance/file/calc")
    data = dict(form["data"], pick=["1"], title="Ноябрь", **{"from": "2026-11-01", "to": "2026-11-30"})
    got = [client.post("/finance/file/save", data=data) for _ in range(2)]
    assert [r.status_code for r in got] == [302, 302] and rows(conn, "finance_file_calc") == 1
    assert SAID in client.get(got[1].headers["Location"]).get_data(as_text=True)


def test_an_import_applied_once(tmp_path):
    from test_finance_split import checked_file
    client, conn, _ = money(tmp_path)
    shown = client.post("/finance/split/import", data={"csrf": "tok", "file": (io.BytesIO(checked_file()), "check.xlsx")},
                        content_type="multipart/form-data").get_data(as_text=True)
    form = form_of(shown, "/finance/split/import/apply")
    got = [press(client, form, acc_0="Акк-2", acc_1="Акк-1", **{"from": "2026-10-23", "to": "2026-11-20"}) for _ in range(2)]
    assert [r.status_code for r in got] == [302, 302] and rows(conn, "finance_import") == 1
    assert SAID in client.get(got[1].headers["Location"]).get_data(as_text=True)


def test_an_import_waits_for_the_lock_before_it_looks_for_another(tmp_path, monkeypatch):
    """Without a key too: the check «Уже есть импорт» is made under the write lock."""
    from tires_sync import finance_split as fs
    client, conn, _ = money(tmp_path)
    seen = []
    monkeypatch.setattr(fs, "_apply_import", lambda conn, *args: seen.append(conn.in_transaction) or 1)
    fs.apply_import(conn, {}, {}, "", "", NOW, "owner")
    conn.rollback()
    assert seen == [True]


def test_a_withdrawal_of_a_point_once(tmp_path):
    from tires_sync import point_cash
    app, owner, tok, conn, a, b = panel(tmp_path)
    key = form_once.new_key()
    sent = {form_once.FIELD: key, "day": TODAY, "amount": "100"}
    point_cash.add(conn, a, TODAY, 100, "", NOW, "a", today=TODAY, once=form_once.of(sent))
    with pytest.raises(form_once.Repeated) as err:
        point_cash.add(conn, a, TODAY, 100, "", NOW, "a", today=TODAY, once=form_once.of(sent))
    assert not err.value.changed and rows(conn, "point_cash") == 1
    with pytest.raises(form_once.Repeated) as err:
        point_cash.add(conn, a, TODAY, 200, "", NOW, "a", today=TODAY, once=form_once.of(dict(sent, amount="200")))
    assert err.value.changed and rows(conn, "point_cash") == 1


@pytest.mark.parametrize("amount", ["400", "20000"])
def test_the_partner_keeps_its_fee_once(tmp_path, monkeypatch, amount):
    """A part, and all the cash: the repeat of the whole sum is «Уже записано», not «Больше, чем наличных»."""
    from test_b2b_income import _today, pickup
    from test_b2b_partner_cash import given_out
    from tires_sync import b2b_cash, point_cash
    _today(monkeypatch)
    monkeypatch.setattr(point_cash, "room", lambda conn, pid, today: {"total": 50000, "limit": 0, "available": 50000})
    app, buyer, conn = make(tmp_path)
    given_out(buyer, conn, pickup(conn))
    said = twice(buyer, "/shop/income?tab=income", "/shop/income/cash", day="2026-12-10", amount=amount)
    assert b2b_cash.owed_of(conn, "buyer")["due"] == 20000 - int(amount) and SAID in said


# ---- «Назад» and other data: never lost quietly ---------------------------------------------------------------------------------------

def _changed(client, conn, url, action, count, first, second, has=None):
    """The form written, then sent again with other data: refused as an error; the new form is clean (what was typed
    is not put back: one more press would write it on top of the first record) and has its own key."""
    form = form_of(client.get(url).get_data(as_text=True), action, **(has or {}))
    assert press(client, form, **first).status_code == 302
    was = count()
    answer = press(client, form, **second)
    page = client.get(answer.headers["Location"]).get_data(as_text=True)
    assert count() == was and LOST in page and SAID not in page
    assert re.search(r'flash--err"[^>]*>(?:(?!class="flash ).)*' + LOST, page, re.S)
    new = form_of(page, action, **(has or {}))
    assert "data-once-typed" not in page and second["amount"] not in sum(new["data"].values(), []) and second["amount"] not in answer.headers["Location"]
    assert new["data"][form_once.FIELD] != form["data"][form_once.FIELD]
    return new


def test_an_advance_of_another_sum_with_the_old_form(tmp_path):
    owner, conn = b2b(tmp_path)
    new = _changed(owner, conn, "/b2b/c/buyer/money", "/b2b/c/buyer/money/deposit", lambda: bm.balance(conn, "buyer"),
                   {"amount": "5000"}, {"amount": "7000"})
    press(owner, new, amount="7000")
    assert bm.balance(conn, "buyer") == 12000


def test_waiting_for_payment_another_sum_with_the_old_form(tmp_path):
    owner, conn = b2b(tmp_path)
    a = b2b_order(conn, 10000, role="done")
    form = form_of(owner.get("/b2b/c/buyer/money").get_data(as_text=True), "/b2b/paid")
    press(owner, form, one=str(a), **{"amount_%d" % a: "3000"})
    page = owner.get(press(owner, form, one=str(a), **{"amount_%d" % a: "1000"}).headers["Location"]).get_data(as_text=True)
    assert bm.order_pay(conn, a)["paid"] == 3000 and LOST in page and SAID not in page


def test_chosen_ones_paid_sent_again_with_one_changed(tmp_path):
    """«Отметить выбранные оплаченными», «Назад», the sum of A corrected: A is refused as an error, B (the same) is not paid a second time —
    also after a press of the clean table that follows."""
    owner, conn = b2b(tmp_path)
    a, b = b2b_order(conn, 10000, role="done"), b2b_order(conn, 8000, role="done")
    form = form_of(owner.get("/b2b/c/buyer/money").get_data(as_text=True), "/b2b/paid")
    chosen = {"many": "1", "pick": [str(a), str(b)], "amount_%d" % b: "200"}
    press(owner, form, **dict(chosen, **{"amount_%d" % a: "100"}))
    page = owner.get(press(owner, form, **dict(chosen, **{"amount_%d" % a: "150"})).headers["Location"]).get_data(as_text=True)
    assert bm.order_pay(conn, a)["paid"] == 100 and bm.order_pay(conn, b)["paid"] == 200
    assert "Заказ №%d: %s" % (a, LOST) in page and "Заказ №%d: %s" % (b, LOST) not in page and SAID in page
    new = form_of(page, "/b2b/paid")["data"]
    assert "pick" not in new and "150" not in new["amount_%d" % a] and "200" not in new["amount_%d" % b]


def test_paid_sent_again_after_midnight_is_the_same_form(tmp_path):
    """The day is the panel's, not the person's: it makes no «other data»."""
    owner, conn = b2b(tmp_path)
    a, key = b2b_order(conn, 10000, role="done"), form_once.new_key()
    got = [bm.mark_paid(conn, [a], {a: "3000"}, "", NOW, "owner", day, once=key) for day in ("2026-12-07", "2026-12-08")]
    assert got[0]["paid"] == [(a, 3000)] and (got[1]["repeated"], got[1]["paid"], got[1]["failed"]) == (1, [], [])
    assert bm.order_pay(conn, a)["paid"] == 3000


def test_a_part_paid_to_a_participant_once(tmp_path):
    """«Кто кому сколько» → «Выплачено» of a closed period: two presses — one transfer; another sum with the old form — an error."""
    from test_finance_split import do_import
    from tires_sync import period_report as pr
    client, conn, _ = money(tmp_path)
    do_import(conn)
    for i in pr.issues(conn, "2026-10-23", "2026-11-20"):
        pr.set_done(conn, i["key"], i["title"], True, NOW, "owner")
    rid = pr.close(conn, "custom", "2026-10-23", "2026-11-20", NOW, "owner")
    conn.commit()
    line = next(l for l in pr.settlements(conn, [pr.get(conn, rid)["period_id"]]) if l["left"] > 1000)
    url, action, has = "/finance/report/%d" % rid, "/finance/report/settle", {"member": str(line["member"])}
    said = twice(client, url, action, has, amount="100", day="2026-11-29")
    assert rows(conn, "period_settle") == 1 and rows(conn, "finance_op") == 1 and SAID in said
    _changed(client, conn, url, action, lambda: rows(conn, "finance_op"), {"amount": "111", "day": "2026-11-29"},
             {"amount": "222", "day": "2026-11-29"}, has=has)
    assert rows(conn, "period_settle") == 2


def test_a_part_to_kassa_of_another_sum_with_the_old_form(tmp_path):
    owner, conn = anna(tmp_path)
    new = _changed(owner, conn, "/finance/money", "/finance/money/handover", lambda: mc.owed_of(conn, "anna"),
                   {"amount": "200"}, {"amount": "150"}, has={"receiver": "anna"})
    press(owner, new, amount="150")
    assert mc.owed_of(conn, "anna") == 150


@pytest.mark.parametrize("url, action, table, typed", [
    ("/finance", "/finance/expense", "finance_expense", {"article": "Домен"}),
    ("/finance/money/card", "/finance/card", "finance_card_receipt", {"receiver": "owner"}),
    ("/finance/ledger", "/finance/ledger", "finance_op", {"kind": "income", "article": "Наличные на точке", "w_from": "", "w_to": "points"})])
def test_a_row_of_finance_changed_with_the_old_form_stays_open(tmp_path, url, action, table, typed):
    """A change of a row sent again with another sum: not saved, said so, and the row is still open for the change (never a new row)."""
    client, conn, _ = money(tmp_path)
    press(client, form_of(client.get(url).get_data(as_text=True), action), amount="300", **typed)
    edit = "op:1" if table == "finance_op" else "1"
    new = _changed(client, conn, "%s?from=2026-11-01&to=2026-11-30&edit=%s" % (url, edit), action,
                   lambda: conn.execute("SELECT amount FROM %s" % table).fetchall(), dict(typed, amount="444"), dict(typed, amount="555"))
    assert new["data"]["id"] == ["1"]
    press(client, new, amount="555", **typed)
    assert conn.execute("SELECT amount FROM %s" % table).fetchall() == [(555.0,)]


def test_another_file_is_other_data():
    from werkzeug.datastructures import FileStorage, MultiDict
    form = MultiDict([(form_once.FIELD, form_once.new_key()), ("a", "1"), ("csrf", "x")])
    one, two = (FileStorage(io.BytesIO(data), "чек.png") for data in (b"1", b"2"))
    assert form_once.of(form, [one]) == form_once.of(form, [one]) != form_once.of(form, [two])
    assert one.read() == b"1"                                                         # read again by the one who keeps it


# ---- all or nothing ----------------------------------------------------------------------------------------------------------------------

def test_a_correction_of_several_points_is_one_write(tmp_path, monkeypatch):
    """The second point fails: nothing of the first, no audit, the key is not spent — the same form sent again writes both."""
    from tires_sync import point_payouts
    app, owner, tok, conn, a, b = panel(tmp_path)
    url = "/points/payouts/adjust/preview?points=%d&points=%d&mode=add&how=sum&amount=150&day=%s&reason_kind=bonus" % (a, b, TODAY)
    form, real = form_of(owner.get(url).get_data(as_text=True), "/points/payouts/adjust"), point_payouts.adjust

    def broken(conn, point_id, *args, **kwargs):
        if point_id == b:
            raise point_payouts.PayoutError("сбой")
        return real(conn, point_id, *args, **kwargs)
    monkeypatch.setattr(point_payouts, "adjust", broken)
    press(owner, form)
    assert rows(conn, "point_adjust") == 0 and rows(conn, "form_press") == 0
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'point_adjust'").fetchone()[0] == 0
    monkeypatch.setattr(point_payouts, "adjust", real)
    press(owner, form)
    press(owner, form)
    assert conn.execute("SELECT point_id, amount FROM point_adjust ORDER BY point_id").fetchall() == [(a, 150), (b, 150)]
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'point_adjust'").fetchone()[0] == 2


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
