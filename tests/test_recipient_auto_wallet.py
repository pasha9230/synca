"""«Получатели денег»: the wallet by the kind of the receiver (the owner 2026-12-14) — a point and a B2B partner «Пункт выдачи» go into
the cash wallet of the points by themselves, a binding by hand stays first, «Не указан» only where the kind tells nothing; the rows of
before are counted by the rule (none rewritten), a day of a closed period as before; ДДС: only «Не указан» → the cash of the points."""
from __future__ import annotations

import json
from datetime import datetime

from panel_helpers import login, make_app, post

from tires_sync import finance, finance_dds, finance_ledger as fl, finance_recipients as fr, finance_split, orders, store, users

NOW = "2026-12-14T12:00:00"
MAIN = "owner"
DAYS = ("2026-12-01", "2026-12-31")


def db(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    orders.ensure_pipeline(conn, NOW)
    return conn


def setup(conn):
    """Пётр (participant), Анна (operator, no participant), point Юнона with its manager «yunona», point Янино without a login, B2B partner."""
    users.add_user(conn, "petr", "длинный-пароль-1", NOW, role="owner", display_name="Пётр")
    users.add_user(conn, "anna", "длинный-пароль-1", NOW, role="chats", display_name="Анна")
    for name in ("Юнона", "Янино", "B2B: Шиномонтаж"):
        conn.execute("INSERT INTO point (name) VALUES (?)", (name,))
    ids = {r[1]: r[0] for r in conn.execute("SELECT id, name FROM point")}
    users.add_user(conn, "yunona", "длинный-пароль-1", NOW, role="point", point_id=ids["Юнона"], display_name="Ольга")
    conn.execute("INSERT INTO b2b_point (login, point_id, created_at, author) VALUES ('shop1', ?, ?, 't')", (ids["B2B: Шиномонтаж"], NOW))
    mid = finance_split.add_member(conn, "Пётр", "partner", NOW, "t")
    conn.execute("UPDATE split_member SET logins = ? WHERE id = ?", (json.dumps(["petr"]), mid))
    conn.commit()
    keys = {"yunona": "yunona", "yanino": "point:%d" % ids["Янино"], "b2b": "point:%d" % ids["B2B: Шиномонтаж"], "anna": "anna",
            "petr": "petr"}
    return ids, mid, keys


def receipts(conn, keys, day="2026-12-05"):
    names = fr.label_fn(conn, MAIN)
    staff = set(keys.values())
    for n, key in enumerate(keys.values(), 1):
        finance.add_receipt(conn, day, key, str(100 * n), "", "", NOW, "t", staff, names)
    conn.commit()


def to_wallet(conn):
    return {r["receiver"]: r["to"] for r in fl.entries(conn, *DAYS) if r["src"] == "receipt"}


def test_each_kind_gets_its_wallet_and_a_binding_by_hand_stays_first(tmp_path):
    conn = db(tmp_path)
    _ids, mid, keys = setup(conn)
    receipts(conn, keys)
    assert to_wallet(conn) == {"yunona": fl.POINTS, keys["yanino"]: fl.POINTS, keys["b2b"]: fl.POINTS,       # points, B2B → cash of points
                               "anna": fl.NONE, "petr": "m:%d" % mid}                                         # unknown kind: «Не указан»
    effect = fr.effective(conn, MAIN)
    assert effect[keys["b2b"]] == {"wallet": fl.POINTS, "how": "kind"} and effect["anna"]["how"] == "none"
    assert effect["petr"] == {"wallet": "m:%d" % mid, "how": "hand"}
    fr.save(conn, [{"key": keys["b2b"], "wallet": fl.COMMON}, {"key": "yunona", "wallet": "m:%d" % mid}], MAIN, NOW, "t")
    conn.commit()
    got = to_wallet(conn)
    assert got[keys["b2b"]] == fl.COMMON and got["yunona"] == "m:%d" % mid and got[keys["yanino"]] == fl.POINTS
    fr.save(conn, [{"key": keys["b2b"], "wallet": ""}], MAIN, NOW, "t")                                       # back to «Сам по типу»
    assert to_wallet(conn)[keys["b2b"]] == fl.POINTS
    assert any("Сам по типу получателя" in e["text"] for e in finance.list_events(conn) if e["kind"] == "recipient")
    # an own receiver and a deleted login tell no kind: «Не указан»
    own = fr.add(conn, "Карта Ивана", "", NOW, "t")
    assert fr.effective(conn, MAIN)[own]["how"] == "none"


def test_the_cash_wallet_follows_the_settings_of_dds(tmp_path):
    conn = db(tmp_path)
    _ids, mid, keys = setup(conn)
    receipts(conn, keys)
    finance_dds.save_settings(conn, {"auto_from": "2026-12-01", "cash_wallet": fl.COMMON, "tk_wallet": "none", "prepay_wallet": "none",
                                     "cash_days": "3", "supplier_auto": "1"}, NOW, "t")
    conn.commit()
    assert finance_dds.settings(conn)["cash_wallet"] == fl.COMMON
    assert to_wallet(conn)[keys["yanino"]] == fl.COMMON


def test_a_new_point_gets_its_wallet_at_once(tmp_path):
    conn = db(tmp_path)
    setup(conn)
    conn.execute("INSERT INTO point (name) VALUES ('Новая точка')")
    pid = conn.execute("SELECT id FROM point WHERE name = 'Новая точка'").fetchone()[0]
    conn.commit()
    assert fr.effective(conn, MAIN)["point:%d" % pid] == {"wallet": fl.POINTS, "how": "kind"}


def test_dds_before_after_only_none_moves_to_the_cash_of_the_points(tmp_path, monkeypatch):
    """Было: деньги точек и B2B-партнёра в «Не указан». Стало: в «Наличные у точек». Итог денег, приход, остальные кошельки — те же;
    строки «Получено на карту» не переписаны."""
    conn = db(tmp_path)
    _ids, mid, keys = setup(conn)
    receipts(conn, keys)
    stored = [tuple(r) for r in conn.execute("SELECT id, receiver, amount, day FROM finance_card_receipt ORDER BY id")]
    after = fl.dds(conn, *DAYS, "month", NOW)
    real = fr.context
    monkeypatch.setattr(fr, "context", lambda conn, main_login="owner": dict(real(conn, main_login), auto={}))      # the rule of before
    before = fl.dds(conn, *DAYS, "month", NOW)
    monkeypatch.setattr(fr, "context", real)
    w_before = {w["key"]: w["end"] for w in before["wallets"]}
    w_after = {w["key"]: w["end"] for w in after["wallets"]}
    moved = 100 + 200 + 300                                                       # yunona, Янино, B2B
    assert round(w_before.get(fl.NONE, 0) - w_after.get(fl.NONE, 0), 2) == moved
    assert round(w_after.get(fl.POINTS, 0) - w_before.get(fl.POINTS, 0), 2) == moved
    assert {k: v for k, v in w_before.items() if k not in (fl.NONE, fl.POINTS)} == \
        {k: v for k, v in w_after.items() if k not in (fl.NONE, fl.POINTS)}
    assert before["total"] == after["total"] and before["income"] == after["income"]
    assert stored == [tuple(r) for r in conn.execute("SELECT id, receiver, amount, day FROM finance_card_receipt ORDER BY id")]


def test_a_day_of_a_closed_period_is_counted_as_before(tmp_path):
    conn = db(tmp_path)
    _ids, _mid, keys = setup(conn)
    receipts(conn, {"yanino": keys["yanino"]}, day="2026-12-03")
    conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at) VALUES ('2026-12-01', '2026-12-07', '{}', ?)", (NOW,))
    conn.commit()
    names = fr.label_fn(conn, MAIN)
    finance.add_receipt(conn, "2026-12-09", keys["yanino"], "50", "", "", NOW, "t", {keys["yanino"]}, names)
    conn.commit()
    got = sorted((r["day"], r["to"]) for r in fl.entries(conn, *DAYS) if r["src"] == "receipt")
    assert got == [("2026-12-03", fl.NONE), ("2026-12-09", fl.POINTS)]


def test_hand_of_the_split_is_the_same_and_the_points_are_not_unbound(tmp_path):
    conn = db(tmp_path)
    _ids, mid, keys = setup(conn)
    receipts(conn, keys)
    data = finance_split.compute(conn, *DAYS)
    petr = next(p for p in data["people"] if p["id"] == mid)
    assert petr["hand"] == 500.0                                                  # only his own receipt: the points are on nobody's hands
    note = next(n for n in data["notes"] if "не привязанными" in n)
    assert "400" in note                                                          # Анна only (the 4th: 400 ₽), not the points and B2B


# --- the page ------------------------------------------------------------------------------------------------------------------------

def test_the_block_lives_in_the_wallets_of_dds(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 14, 9, 0, 0))
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, NOW)
    _ids, _mid, keys = setup(conn)
    client = app.test_client()
    tok = login(client)
    card = client.get("/finance/money/card").get_data(as_text=True)
    assert "data-recipients-link" in card and "data-recipient-rows" not in card
    html = client.get("/finance/money/dds?v=opens").get_data(as_text=True)
    assert ">Кошельки</a>" in html and "data-recipient-rows" in html
    row = html.split('data-recipient="%s"' % keys["yanino"])[1].split("</tr>")[0]
    assert "Сам по типу: Наличные у точек" in row and "data-recipient-unset" not in row
    anna = html.split('data-recipient="anna"')[1].split("</tr>")[0]
    assert "Выберите кошелёк" in anna and "— выберите кошелёк —" in anna
    assert "data-recipient-unset-count" in html
    r = post(client, "/finance/card/recipients/add", tok, name="Карта Ивана", wallet="", v="opens")
    assert r.status_code == 302 and "/finance/money/dds?" in r.headers["Location"] and "v=opens" in r.headers["Location"]
