"""«Отменить пересчёт» (terms_recount.undo_plan / undo_apply, 2026-12-25): the sales of one recount go back to the money they had before it
— only the ones still exactly as the recount left it, not reversed, not in a closed period; a journal record without was/will (written
before) gives back only the rows of the general ЕЖ; each recount is undone once; the token of the list shown; the owner only."""
from __future__ import annotations

import json

import pytest

from tires_sync import store, terms_recount, users
from tires_sync.panel import texts
from test_calc_terms import as_user
from test_general_ezh import NOW, app_conn, close, money, sale  # noqa: F401  (the fixture)

LATER = "2026-12-25T10:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def old_sales(conn, days=("2026-12-10", "2026-12-12")):
    """Sales written before 24.12: no ЕЖ (sale − purchase) — the recount gives them the general ЕЖ (+1 000 each)."""
    out = []
    for day in days:
        sid = sale(conn, day)
        conn.execute("UPDATE sale SET monthly_total = 0, margin_total = 1000 WHERE id = ?", (sid,))
        out.append(sid)
    conn.commit()
    return out


def whole(conn, sid):
    return conn.execute("SELECT * FROM sale WHERE id = ?", (sid,)).fetchone()


def recount(conn):
    found = terms_recount.plan(conn)
    terms_recount.apply(conn, found["token"], NOW, "owner")
    return conn.execute("SELECT id FROM audit WHERE action = 'sales_terms_recount' ORDER BY id DESC").fetchone()[0]


def test_the_recount_journal_keeps_the_whole_money_and_the_undo_gives_it_back_byte_for_byte(app_conn):
    _app, conn = app_conn
    a, b = old_sales(conn)
    before = {s: whole(conn, s) for s in (a, b)}
    aid = recount(conn)
    detail = json.loads(conn.execute("SELECT detail FROM audit WHERE id = ?", (aid,)).fetchone()[0])
    row = [r for r in detail["rows"] if r["id"] == a][0]
    assert row["was"] == {"cost": 10000.0, "bonus": 0.0, "monthly": 0.0, "margin": 1000.0}
    assert row["will"] == {"cost": 10000.0, "bonus": 0.0, "monthly": 1000.0, "margin": 2000.0}
    assert terms_recount.recounts(conn)[0] == {"id": aid, "at": NOW, "author": "owner", "count": 2, "diff": 2000.0, "undone": False,
                                               "full": True}
    found = terms_recount.undo_plan(conn)                               # None: the last recount
    assert found["audit_id"] == aid and found["skipped"] == [] and found["diff"] == -2000.0
    assert {r["id"]: (r["was"]["margin"], r["will"]["margin"]) for r in found["rows"]} == {a: (2000.0, 1000.0), b: (2000.0, 1000.0)}
    done = terms_recount.undo_apply(conn, aid, found["token"], LATER, "owner")
    assert done["changed"] == 2 and done["diff"] == -2000.0
    assert {s: whole(conn, s) for s in (a, b)} == before
    assert terms_recount.recounts(conn)[0]["undone"] is True
    undo = json.loads(conn.execute("SELECT detail FROM audit WHERE action = 'sales_terms_recount_undo'").fetchone()[0])
    assert undo["audit_id"] == aid and len(undo["rows"]) == 2


def test_a_second_undo_of_the_same_recount_is_refused(app_conn):
    _app, conn = app_conn
    old_sales(conn)
    aid = recount(conn)
    found = terms_recount.undo_plan(conn, aid)
    terms_recount.undo_apply(conn, aid, found["token"], LATER, "owner")
    with pytest.raises(terms_recount.RecountError, match="уже отменён"):
        terms_recount.undo_plan(conn, aid)
    with pytest.raises(terms_recount.RecountError, match="уже отменён"):
        terms_recount.undo_apply(conn, aid, found["token"], LATER, "owner")


def test_an_old_journal_record_without_was_will_gives_back_only_the_general_ezh_rows(app_conn):
    _app, conn = app_conn
    a, b = old_sales(conn)
    before = money(conn, a)
    aid = recount(conn)
    detail = json.loads(conn.execute("SELECT detail FROM audit WHERE id = ?", (aid,)).fetchone()[0])
    for r in detail["rows"]:                                            # as the owner's recount of 24.12 wrote it: the profit only
        r.pop("was"), r.pop("will")
    conn.execute("UPDATE audit SET detail = ? WHERE id = ?", (json.dumps(detail, ensure_ascii=False), aid))
    conn.execute("UPDATE sale SET bonus_total = 500 WHERE id = ?", (b,))   # a bonus: not a row of the general ЕЖ, what it was is unknown
    conn.commit()
    assert terms_recount.recounts(conn)[0]["full"] is False
    found = terms_recount.undo_plan(conn, aid)
    assert [r["id"] for r in found["rows"]] == [a]
    assert found["rows"][0]["will"] == before                            # cost/bonus as they are, ЕЖ − 1 000, the profit as it was
    assert [(s["id"], s["reason"]) for s in found["skipped"]] == [(b, "нет полных данных в журнале")]
    terms_recount.undo_apply(conn, aid, found["token"], LATER, "owner")
    assert money(conn, a) == before and money(conn, b)["bonus"] == 500.0


def test_a_record_of_the_recount_of_03_12_and_a_sale_whose_ezh_is_not_the_general_are_skipped(app_conn):
    _app, conn = app_conn
    a, b = old_sales(conn)
    aid = recount(conn)
    detail = json.loads(conn.execute("SELECT detail FROM audit WHERE id = ?", (aid,)).fetchone()[0])
    for r in detail["rows"]:
        r.pop("was"), r.pop("will")
    conn.execute("UPDATE audit SET detail = ? WHERE id = ?", (json.dumps({k: v for k, v in detail.items() if k != "general_since"},
                 ensure_ascii=False), aid))   # as the recount of 03.12 wrote it
    conn.commit()
    found = terms_recount.undo_plan(conn, aid)
    assert found["rows"] == [] and {s["reason"] for s in found["skipped"]} == {"нет полных данных в журнале"}
    conn.execute("UPDATE audit SET detail = ? WHERE id = ?", (json.dumps(detail, ensure_ascii=False), aid))   # general_since back
    conn.execute("UPDATE sale SET monthly_total = 1200, cost_total = 9800 WHERE id = ?", (b,))   # ЕЖ ≠ 10 % × 10 000: not what the recount wrote
    conn.commit()
    found = terms_recount.undo_plan(conn, aid)
    assert [r["id"] for r in found["rows"]] == [a]
    assert [(s["id"], s["reason"]) for s in found["skipped"]] == [(b, "нет полных данных в журнале")]


def test_an_old_record_row_whose_ezh_would_go_below_zero_is_skipped(app_conn):
    _app, conn = app_conn
    (a,) = old_sales(conn, ("2026-12-10",))
    aid = recount(conn)
    detail = json.loads(conn.execute("SELECT detail FROM audit WHERE id = ?", (aid,)).fetchone()[0])
    detail["rows"] = [{"id": a, "заказ": "Заказ", "было": -500.0, "станет": 2000.0}]   # the profit went up by more than the ЕЖ is
    conn.execute("UPDATE audit SET detail = ? WHERE id = ?", (json.dumps(detail, ensure_ascii=False), aid))
    conn.commit()
    found = terms_recount.undo_plan(conn, aid)
    assert found["rows"] == [] and found["skipped"][0]["reason"] == "нет полных данных в журнале"


def test_a_sale_changed_after_the_recount_and_a_closed_period_are_skipped(app_conn):
    _app, conn = app_conn
    a, b, c = old_sales(conn, ("2026-12-03", "2026-12-10", "2026-12-12"))
    aid = recount(conn)
    conn.execute("UPDATE sale SET margin_total = 2100 WHERE id = ?", (b,))      # changed by hand after the recount
    conn.commit()
    close(conn, "2026-12-01", "2026-12-07")                                     # the 3rd is closed now
    after = {s: money(conn, s) for s in (a, b)}
    found = terms_recount.undo_plan(conn, aid)
    assert [r["id"] for r in found["rows"]] == [c]
    assert {s["id"]: s["reason"] for s in found["skipped"]} == {a: "закрытый период", b: "изменилась после пересчёта"}
    terms_recount.undo_apply(conn, aid, found["token"], LATER, "owner")
    assert {s: money(conn, s) for s in (a, b)} == after and money(conn, c)["margin"] == 1000.0


def test_a_reversed_sale_is_skipped(app_conn):
    _app, conn = app_conn
    a, b = old_sales(conn)
    aid = recount(conn)
    conn.execute("UPDATE sale SET reversed_at = ? WHERE id = ?", (LATER, a))
    conn.commit()
    found = terms_recount.undo_plan(conn, aid)
    assert [r["id"] for r in found["rows"]] == [b] and found["skipped"][0]["reason"] == "продажа сторнирована"


def test_a_changed_list_writes_nothing(app_conn):
    _app, conn = app_conn
    a, b = old_sales(conn)
    aid = recount(conn)
    found = terms_recount.undo_plan(conn, aid)
    conn.execute("UPDATE sale SET margin_total = 2100 WHERE id = ?", (b,))
    conn.commit()
    with pytest.raises(terms_recount.RecountError, match="изменился"):
        terms_recount.undo_apply(conn, aid, found["token"], LATER, "owner")
    assert money(conn, a)["margin"] == 2000.0
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'sales_terms_recount_undo'").fetchone()[0] == 0


def test_no_recount_yet(app_conn):
    _app, conn = app_conn
    with pytest.raises(terms_recount.RecountError, match="Пересчётов ещё не было"):
        terms_recount.undo_plan(conn)
    with pytest.raises(terms_recount.RecountError, match="нет в журнале"):
        terms_recount.undo_plan(conn, 999)


def test_the_owner_undoes_on_the_page_the_partner_cannot(app_conn):
    app, conn = app_conn
    a, _b = old_sales(conn)
    aid = recount(conn)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/settings/calc-terms/recount/%d/undo" % aid).status_code == 403
    assert partner.post("/settings/calc-terms/recount/%d/undo" % aid, data={"csrf": "tok", "confirm": "1", "token": "x"}).status_code == 403
    owner = as_user(app, conn, "owner1", "owner")
    page = owner.get("/settings/calc-terms/recount").get_data(as_text=True)
    assert "data-terms-recount-history" in page and "/settings/calc-terms/recount/%d/undo" % aid in page
    page = owner.get("/settings/calc-terms/recount/%d/undo" % aid).get_data(as_text=True)
    assert "data-terms-recount-undo-rows" in page and "data-confirm-title=\"Отменить пересчёт?\"" in page
    token = terms_recount.undo_plan(conn, aid)["token"]
    assert owner.post("/settings/calc-terms/recount/%d/undo" % aid, data={"csrf": "tok", "token": token}).status_code == 302   # no confirm
    assert money(conn, a)["margin"] == 2000.0
    assert owner.post("/settings/calc-terms/recount/%d/undo" % aid, data={"csrf": "tok", "confirm": "1", "token": token}).status_code == 302
    assert money(conn, a)["margin"] == 1000.0
    page = owner.get("/settings/calc-terms/recount").get_data(as_text=True)
    assert "Отменён" in page
    entry = [e for e in store.list_audit(conn) if e["action"] == "sales_terms_recount_undo"][0]
    assert texts.audit_text(entry).startswith("Отменён пересчёт продаж (запись журнала №%d): продаж 2" % aid)
