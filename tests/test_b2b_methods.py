"""«Как работает клиент» of a B2B client (b2b_methods, the owner 2026-12-10): the three switches kept in the old columns, the client's point
of «Пункт выдачи» with its own fee (empty — nothing), never offered to the clients nor the site; «Ждут оплаты» with «Оплачено» (one
logic: b2b_money.pay) from the list, the card, «Заказы» and «Финансы»; the confirmed addresses; the rights."""
from __future__ import annotations

import pytest

from panel_helpers import login, post
from test_shop import page
from test_b2b_clients import as_user
from test_b2b_money import make, order
from tires_sync import b2b_clients as bc, b2b_methods as bmeth, b2b_money as bm, b2b_program as bp, order_report, site_catalog, users

NOW = "2026-12-10T12:00:00"
TODAY = NOW[:10]


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def _fee_of(conn, point_id, day, pieces=4):
    rates, by_point = order_report.list_rates(conn), order_report._by_point(order_report.list_point_rates(conn))
    return order_report.issue_fee(rates, by_point, ("id", point_id), day, pieces)[0]


# ---- the switches and the point ------------------------------------------------------------------------------------------------------

def test_the_old_ticks_are_the_switches_and_nothing_is_lost(tmp_path):
    app, buyer, conn = make(tmp_path)
    bp.set_models(conn, "buyer", {"sells": "1", "hands": "1"}, NOW, "owner")          # set before, on the tab «Программа»
    s = bmeth.state(conn, "buyer", TODAY)
    assert (s["sells"], s["issues"], s["hands"], s["point_id"]) == (True, False, True, None)
    owner = app.test_client()
    login(owner)
    html = page(owner, "/b2b/c/buyer")
    assert "Как работает клиент" in html and "Цены клиента" in html and "Заметки о сотрудничестве" in html
    assert html.count('class="toggle"') >= 3


def test_the_pickup_point_is_made_once_and_pays_only_its_own_fee(tmp_path):
    app, buyer, conn = make(tmp_path)
    general = _fee_of(conn, 0, TODAY)                                        # the general fee of our points (75 ₽ a tyre)
    got = bmeth.save(conn, "buyer", {"issues": "1", "fee": ""}, TODAY, NOW, "owner")
    pid = bmeth.point_of(conn, "buyer")
    assert got["made"] and pid is not None and bp.models(conn, "buyer")["issues"]
    assert _fee_of(conn, pid, TODAY) == 0 and general > 0                    # empty: nothing, never the general 75 ₽
    assert _fee_of(conn, pid, "2026-11-01") == 0                             # nor on a day before
    bmeth.save(conn, "buyer", {"issues": "1", "fee": "120"}, TODAY, NOW, "owner")
    assert _fee_of(conn, pid, TODAY) == 480 and _fee_of(conn, pid, "2026-12-09") == 0      # from today, a tyre × the fee
    assert bmeth.fee(conn, "buyer", TODAY) == 120
    for rate in ("handoff_fee", "oth_sale_fee", "kpi_bonus"):                # the other money of our points: 0 for it
        assert order_report.own_rate(order_report.list_point_rates(conn, pid), rate, TODAY) == 0
    bmeth.save(conn, "buyer", {"issues": "", "fee": "120"}, TODAY, NOW, "owner")
    bmeth.save(conn, "buyer", {"issues": "1"}, TODAY, NOW, "owner")
    assert bmeth.point_of(conn, "buyer") == pid and conn.execute("SELECT COUNT(*) FROM b2b_point").fetchone()[0] == 1
    with pytest.raises(bmeth.MethodError):
        bmeth.save(conn, "buyer", {"issues": "1", "fee": "сто"}, TODAY, NOW, "owner")
    assert {"b2b_point_made", "point_rate", "b2b_program_models"} <= {r[0] for r in conn.execute("SELECT action FROM audit")}


def test_a_fee_without_the_pickup_point_is_refused_not_dropped(tmp_path):
    """The audit of 2026-12-25: the fee typed while «Пункт B2B-партнёра» is off was lost under «Сохранено.» — it is the rate of the client's
    point, there is none yet. Now the save says so and changes nothing; with the switch on it is kept and shown again."""
    app, buyer, conn = make(tmp_path)
    with pytest.raises(bmeth.MethodError) as err:
        bmeth.save(conn, "buyer", {"sells": "1", "issues": "", "fee": "100"}, TODAY, NOW, "owner")
    assert err.value.args[0].startswith("Вознаграждение") and bmeth.point_of(conn, "buyer") is None
    assert not bp.models(conn, "buyer")["sells"]                              # nothing half-saved
    bmeth.save(conn, "buyer", {"issues": "", "fee": ""}, TODAY, NOW, "owner")  # empty: nothing to say
    owner = app.test_client()
    tok = login(owner)
    r = post(owner, "/b2b/c/buyer/methods", tok, issues="", fee="100")
    assert r.status_code == 302 and "Пункт B2B-партнёра" in page(owner, "/b2b/c/buyer")
    post(owner, "/b2b/c/buyer/methods", tok, issues="1", fee="100")
    assert bmeth.fee(conn, "buyer", TODAY) == 100
    assert 'name="fee" inputmode="decimal" size="8" value="100"' in page(owner, "/b2b/c/buyer")      # saved → reopened → there


def test_the_clients_point_is_never_offered(tmp_path):
    app, buyer, conn = make(tmp_path)
    bmeth.save(conn, "buyer", {"issues": "1"}, TODAY, NOW, "owner")
    pid = bmeth.point_of(conn, "buyer")
    assert all(p["id"] != pid for p in site_catalog.points(conn))
    html = page(buyer, "/shop/cart") + page(buyer, "/shop/profile")
    assert "B2B: " not in html and "Бета" in html


# ---- «Ждут оплаты» ------------------------------------------------------------------------------------------------------------------

def test_waiting_and_the_mark_paid_is_the_same_payment(tmp_path):
    app, buyer, conn = make(tmp_path)
    done, part, work = order(conn, 10000, role="done"), order(conn, 8000, role="done"), order(conn, 5000, role="new")
    bm.pay(conn, "buyer", part, {"amount": "3000", "source": "manual"}, NOW, "owner")
    rows = bm.waiting(conn)
    assert [(r["id"], r["due"], r["login"]) for r in rows] == [(done, 10000, "buyer"), (part, 5000, "buyer")]       # not the order in work
    got = bm.mark_paid(conn, [done, part, work], {done: "", part: "2000"}, "", NOW, "owner", TODAY)
    assert sorted(got["paid"]) == sorted([(done, 10000.0), (part, 2000.0)]) and [i for i, _t in got["failed"]] == [work]
    assert bm.order_pay(conn, done)["pay"] == "paid" and bm.order_pay(conn, part)["due"] == 3000
    again = bm.mark_paid(conn, [done], {}, "", NOW, "owner", TODAY)          # never paid twice
    assert again["paid"] == [] and again["failed"]
    assert conn.execute("SELECT COUNT(*) FROM b2b_money WHERE kind = 'pay'").fetchone()[0] == 3


def test_the_pages_show_waiting_and_mark_it(tmp_path):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 10000, role="done")
    owner = app.test_client()
    tok = login(owner)
    for url in ("/b2b", "/b2b/settings", "/b2b/c/buyer/money", "/b2b/c/buyer/orders"):
        html = page(owner, url)
        assert "Ждут оплаты" in html and 'data-waiting="%d"' % o in html and "/b2b/paid" in html, url
    assert "Оплаченные" in page(owner, "/b2b/c/buyer/orders?g=waiting")
    assert 'data-waiting="%d"' % o in page(owner, "/orders?b2bdue=1")
    assert "Долг B2B-клиентов" in page(owner, "/finance/money/dds")
    r = post(owner, "/b2b/paid", tok, one=str(o), **{"amount_%d" % o: "10000", "back": "/b2b/c/buyer/money"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/b2b/c/buyer/money")
    assert bm.order_pay(conn, o)["pay"] == "paid" and bm.waiting(conn) == []
    r = post(owner, "/b2b/paid", tok, pick=str(o), back="https://evil.example.com/")
    assert r.headers["Location"].endswith("/b2b")


@pytest.mark.parametrize("role", ["partner", "chats", "client"])
def test_only_the_owner_marks_and_switches(tmp_path, role):
    app, buyer, conn = make(tmp_path)
    o = order(conn, 10000, role="done")
    if role != "client":
        users.add_user(conn, "who", "длинный-пароль-1", NOW, role=role)
    other = as_user(app, conn, "buyer" if role == "client" else "who")
    for url, data in (("/b2b/paid", {"one": str(o)}), ("/b2b/c/buyer/methods", {"issues": "1", "fee": "100"})):
        assert other.post(url, data=dict(data, csrf="tok")).status_code == 403, url
    assert bm.order_pay(conn, o)["pay"] == "unpaid" and bmeth.point_of(conn, "buyer") is None
    if role == "partner":
        html = page(other, "/b2b/c/buyer") + page(other, "/b2b/c/buyer/money")
        assert "ro-form" in html and 'action="/b2b/paid"' not in html and 'action="/b2b/c/buyer/methods"' not in html


# ---- the addresses ------------------------------------------------------------------------------------------------------------------

ADDR = {"city": "Город", "street": "Шинная", "house": "1", "label": "Склад"}


def test_only_a_confirmed_address_is_offered(tmp_path):
    app, buyer, conn = make(tmp_path)
    old = bc.save_address(conn, "buyer", "", ADDR, NOW, "owner")              # a form without the field: confirmed, as before
    new = bc.save_address(conn, "buyer", "", dict(ADDR, house="2", confirmed_field="1"), NOW, "owner")     # unticked: not confirmed
    assert [a["id"] for a in bc.addresses(conn, "buyer", confirmed_only=True)] == [old]
    assert bc.delivery_of(conn, "buyer", new, "", "") is None and bc.delivery_of(conn, "buyer", old, "", "") is not None
    owner = app.test_client()
    tok = login(owner)
    assert "не подтверждён" in page(owner, "/b2b/c/buyer/addresses")
    assert post(owner, "/b2b/c/buyer/addresses/%d/confirm" % new, tok, on="1").status_code == 302
    assert len(bc.addresses(conn, "buyer", confirmed_only=True)) == 2
    bc.set_confirmed(conn, "buyer", old, False, NOW, "owner")
    assert [a["id"] for a in bc.addresses(conn, "buyer", confirmed_only=True)] == [new]
    assert "подтверждение снято" in page(owner, "/b2b/c/buyer/journal")
