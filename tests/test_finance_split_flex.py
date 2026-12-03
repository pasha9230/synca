"""«Раздел прибыли» гибко (the owner 2026-12-03): the channels of sales (added, renamed, hidden; «Сайт» by «Откуда» of the order), any
number of participants (added, «выключен»), the shares of a channel by «Действует с» (a change inside a period splits it by the days),
the move of the old settings 1:1, a closed period never counted again. The names and the sums are made up."""
from __future__ import annotations

import json

import pytest
from panel_helpers import login, post

from tires_sync import finance, finance_split as fs, orders
from test_finance import app_of
from test_finance_split import NOW, db, setup


def fake_panel(monkeypatch, accounts):
    """panel_data of the period: {label: [(day, sold, pay, profit)]}."""
    def panel_data(conn, start, end, skip):
        out = {}
        for label, rows in accounts.items():
            got = out.setdefault(label, {"sold": 0, "pay": 0, "revenue": 0.0, "profit": 0.0, "by_day": {}})
            for day, sold, pay, profit in rows:
                if start <= day <= end and not skip(day):
                    got["sold"] += sold
                    got["pay"] += pay
                    got["revenue"] += profit * 5
                    got["profit"] += profit
                    got["by_day"][day] = got["by_day"].get(day, 0.0) + profit
        return {"accounts": out, "points": {}}
    monkeypatch.setattr(fs, "panel_data", panel_data)


def channel(conn, label) -> dict:
    return next(c for c in fs.settings(conn)["channels"] if c["label"] == label)


def people(r) -> dict:
    return {p["name"]: p["share"] for p in r["people"]}


def test_the_old_settings_move_to_the_tables_one_to_one(tmp_path):
    """Было: app_state с участниками (id 3, 5, 9 — есть в расходах) и аккаунтами с долями. Стало: те же id, имена, роли, логины; каналы
    «Авито» с подписями и одной версией долей «с начала»; канал «Сайт» без долей; app_state не тронут."""
    conn = db(tmp_path)
    old = {"members": [{"id": 3, "name": "Партнёр А", "role": "holder", "logins": []},
                       {"id": 5, "name": "Партнёр Б", "role": "partner", "logins": ["anna"]},
                       {"id": 9, "name": "Партнёр В", "role": "partner", "logins": []}],
           "accounts": [{"label": "Акк-1", "aliases": ["Первый"], "shares": {"3": 50, "5": 30, "9": 20}},
                        {"label": "Акк-2", "aliases": [], "shares": {"3": 50, "9": 50}}],
           "rules": {"Подписка": "Акк-2"}, "next_id": 12}
    for table in ("split_member", "split_channel", "split_share"):
        conn.execute("DELETE FROM %s" % table)
    conn.execute("DELETE FROM app_state WHERE key IN (?, ?)", (fs.SETTINGS_KEY, fs.MOVED_KEY))
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?)", (fs.SETTINGS_KEY, json.dumps(old, ensure_ascii=False)))
    conn.commit()
    fs.move_settings(conn, NOW)
    fs.move_settings(conn, NOW)                                                  # once only
    data = fs.settings(conn)
    assert [(m["id"], m["name"], m["role"], m["logins"], m["active"]) for m in data["members"]] == [
        (3, "Партнёр А", "holder", [], True), (5, "Партнёр Б", "partner", ["anna"], True), (9, "Партнёр В", "partner", [], True)]
    assert [(c["label"], c["kind"], c["aliases"], c["shares"], [v["from"] for v in c["versions"]]) for c in data["channels"]] == [
        ("Акк-1", "avito", ["Первый"], {3: 50.0, 5: 30.0, 9: 20.0}, [""]), ("Акк-2", "avito", [], {3: 50.0, 9: 50.0}, [""]),
        ("Сайт", "site", [], {}, [])]
    assert [a["label"] for a in data["accounts"]] == ["Акк-1", "Акк-2"]
    assert data["rules"] == {"Подписка": "Акк-2"} and data["next_id"] == 12
    assert json.loads(conn.execute("SELECT value FROM app_state WHERE key = ?", (fs.SETTINGS_KEY,)).fetchone()[0]) == old   # the way back
    assert fs.add_member(conn, "Партнёр Г", "partner", NOW, "owner") == 12


def test_shares_changed_inside_the_period_split_it_by_the_days(tmp_path, monkeypatch):
    """Акк-1: прибыль 10 000 (05.11) и 20 000 (20.11), общий расход 3 000 (01.11). Доли А 50 / Б 30 / В 20, с 15.11 — А 50 / Б 50.
    До 15.11: 10 000 − 3 000 = 7 000 → А 3 500, Б 2 100, В 1 400; с 15.11: 20 000 → А 10 000, Б 10 000.
    Итого А 13 500, Б 12 100, В 1 400 = 27 000 (чистая прибыль)."""
    conn = db(tmp_path)
    a, b, v = setup(conn)
    fake_panel(monkeypatch, {"Акк-1": [("2026-11-05", 2, 2, 10000.0), ("2026-11-20", 4, 4, 20000.0)]})
    finance.add_expense(conn, "2026-11-01", "Домен", "3000", "", NOW, "owner")
    fs.save_share_version(conn, channel(conn, "Акк-1")["id"], "2026-11-15", {a: "50", b: "50"}, NOW, "owner")
    conn.commit()
    r = fs.compute(conn, "2026-11-01", "2026-11-30")
    assert {x["label"]: x["net"] for x in r["accounts"]} == {"Акк-1": 27000, "Акк-2": 0}
    assert people(r) == {"Партнёр А": 13500, "Партнёр Б": 12100, "Партнёр В": 1400}
    assert r["check"] == 0 and not r["problems"]
    one = r["accounts"][0]
    assert [(x["from"], x["net"]) for x in one["versions"]] == [("", 7000), ("2026-11-15", 20000)]
    assert any("Доли поменялись" in n for n in r["notes"])
    # the period before the change: the old shares only
    before = fs.compute(conn, "2026-11-01", "2026-11-14")
    assert people(before) == {"Партнёр А": 3500, "Партнёр Б": 2100, "Партнёр В": 1400} and not before["accounts"][0]["versions"]
    # a version replaced on its own day; a sum other than 100 refused
    with pytest.raises(fs.SplitError, match="100"):
        fs.save_share_version(conn, channel(conn, "Акк-1")["id"], "2026-11-15", {a: "50", b: "40"}, NOW, "owner")
    fs.save_share_version(conn, channel(conn, "Акк-1")["id"], "2026-11-15", {a: "100"}, NOW, "owner")
    assert [x["from"] for x in channel(conn, "Акк-1")["versions"]] == ["", "2026-11-15"]
    assert people(fs.compute(conn, "2026-11-01", "2026-11-30"))["Партнёр А"] == 23500
    with pytest.raises(fs.SplitError, match="единственная"):
        fs.delete_share_version(conn, channel(conn, "Акк-2")["versions"][0]["id"], NOW, "owner")
    fs.delete_share_version(conn, channel(conn, "Акк-1")["versions"][1]["id"], NOW, "owner")
    assert people(fs.compute(conn, "2026-11-01", "2026-11-30")) == {"Партнёр А": 13500, "Партнёр Б": 8100, "Партнёр В": 5400}


def test_a_new_channel_and_more_participants(tmp_path, monkeypatch):
    """Новый участник Г и свой канал «Опт» (А 25 / Б 25 / В 25 / Г 25): прибыль «Опт» 8 000 → по 2 000 каждому; «Сайт» берёт заказы
    с «Откуда» = «Каталог клиента»; выключенный участник не получает новых долей."""
    conn = db(tmp_path)
    a, b, v = setup(conn)
    g = fs.add_member(conn, "Партнёр Г", "partner", NOW, "owner")
    opt = fs.add_channel(conn, "Опт", "own", NOW, "owner")
    with pytest.raises(fs.SplitError, match="двух каналов"):
        fs.add_channel(conn, "первый", "avito", NOW, "owner")
    fs.save_share_version(conn, opt, "", {a: "25", b: "25", v: "25", g: "25"}, NOW, "owner")
    fake_panel(monkeypatch, {"Опт": [("2026-11-10", 4, 4, 8000.0)], "Акк-2": [("2026-11-10", 2, 2, 2000.0)]})
    r = fs.compute(conn, "2026-11-01", "2026-11-30")
    assert [x["label"] for x in r["accounts"]] == ["Акк-1", "Акк-2", "Опт"]
    assert people(r) == {"Партнёр А": 3000, "Партнёр Б": 2000, "Партнёр В": 3000, "Партнёр Г": 2000}
    assert r["check"] == 0 and not r["problems"]
    # «Сайт» by «Откуда» of the order; the others by the account, as before
    site = channel(conn, "Сайт")
    fs.save_channels(conn, [{"id": site["id"], "label": "Сайт", "aliases": "", "source": "shop", "hidden": False}], NOW, "owner")
    with pytest.raises(fs.SplitError, match="у двух каналов"):
        fs.save_channels(conn, [{"id": opt, "label": "Опт", "aliases": "", "source": "shop", "hidden": False}], NOW, "owner")
    with pytest.raises(fs.SplitError, match="только у сайта"):
        fs.save_channels(conn, [{"id": channel(conn, "Акк-1")["id"], "label": "Акк-1", "aliases": "Первый", "source": "pvz"}], NOW, "owner")
    shop = orders.create_card(conn, {"client_name": "Клиент", "client_phone": "+79990000001", "source": "shop"}, NOW, "owner")
    other = orders.create_card(conn, {"client_name": "Клиент 2", "client_phone": "+79990000002", "source": "avito"}, NOW, "owner")
    labels = fs._order_labels(conn, [shop, other])
    assert labels[shop] == "Сайт" and labels[other] == ""
    # a participant «выключен»: no new shares; nothing of his in the period — not in the result
    rows = [dict(m, active=m["id"] != g) for m in fs.settings(conn)["members"]]
    with pytest.raises(fs.SplitError, match="выключить"):
        fs.save_members(conn, [m for m in rows if m["id"] != g], NOW, "owner")
    fs.save_members(conn, rows, NOW, "owner")
    with pytest.raises(fs.SplitError, match="выключен"):
        fs.save_share_version(conn, opt, "2026-11-20", {a: "50", g: "50"}, NOW, "owner")
    fs.save_share_version(conn, opt, "2026-11-20", {a: "50", b: "50"}, NOW, "owner")
    fake_panel(monkeypatch, {"Опт": [("2026-11-25", 4, 4, 8000.0)]})
    r = fs.compute(conn, "2026-11-21", "2026-11-30")
    assert people(r) == {"Партнёр А": 4000, "Партнёр Б": 4000, "Партнёр В": 0}


def test_a_renamed_channel_keeps_its_rows_and_rules(tmp_path, monkeypatch):
    """«Акк-2» → «Авито-2»: расход «Чей расход: Акк-2», корректировка и правило статьи по-прежнему его; старое имя — в «других подписях»."""
    conn = db(tmp_path)
    a, b, v = setup(conn)
    fs.save_rules(conn, [("Подписка", "Акк-2")], NOW, "owner")
    finance.add_expense(conn, "2026-11-02", "Авито", "500", "", NOW, "owner", split_to="acc:Акк-2")
    finance.add_expense(conn, "2026-11-03", "Подписка", "100", "", NOW, "owner")
    fs.add_adjust(conn, "2026-11-04", "Акк-2", "1000", "ошибка", "", NOW, "owner")
    fake_panel(monkeypatch, {"Акк-2": [("2026-11-10", 2, 2, 4000.0)]})
    was = fs.compute(conn, "2026-11-01", "2026-11-30")
    c = channel(conn, "Акк-2")
    fs.save_channels(conn, [{"id": c["id"], "label": "Авито-2", "aliases": "", "source": "", "hidden": False}], NOW, "owner")
    data = fs.settings(conn)
    assert channel(conn, "Авито-2")["aliases"] == ["Акк-2"] and data["rules"] == {"Подписка": "Авито-2"}
    now = fs.compute(conn, "2026-11-01", "2026-11-30")
    assert {x["label"]: x["net"] for x in now["accounts"]} == {"Акк-1": 0, "Авито-2": 4400}
    assert [p["share"] for p in now["people"]] == [p["share"] for p in was["people"]]
    # hidden and nothing in the period: not shown
    fs.save_channels(conn, [{"id": channel(conn, "Акк-1")["id"], "label": "Акк-1", "aliases": "Первый", "hidden": True}], NOW, "owner")
    assert [x["label"] for x in fs.compute(conn, "2026-11-01", "2026-11-30")["accounts"]] == ["Авито-2"]


def test_a_closed_period_is_never_counted_again(tmp_path, monkeypatch):
    """Закрыт 01.11–15.11. Версия долей с датой внутри него или раньше — отказ; с 16.11 — можно; снимок закрытого не меняется."""
    conn = db(tmp_path)
    a, b, v = setup(conn)
    fake_panel(monkeypatch, {"Акк-1": [("2026-11-05", 2, 2, 10000.0), ("2026-11-20", 2, 2, 10000.0)]})
    pid = fs.close_period(conn, "2026-11-01", "2026-11-15", NOW, "owner")
    kept = fs.get_period(conn, pid)["result"]
    acc1 = channel(conn, "Акк-1")["id"]
    for day in ("2026-11-10", "2026-10-01"):
        with pytest.raises(fs.SplitError, match="после последнего закрытого"):
            fs.save_share_version(conn, acc1, day, {a: "100"}, NOW, "owner")
    with pytest.raises(fs.SplitError, match="укажите дату"):
        fs.save_share_version(conn, acc1, "", {a: "100"}, NOW, "owner")
    with pytest.raises(fs.SplitError, match="после последнего закрытого"):         # a channel without shares yet: no «с начала» either
        fs.save_share_version(conn, fs.add_channel(conn, "Опт", "own", NOW, "owner"), "", {a: "100"}, NOW, "owner")
    with pytest.raises(fs.SplitError, match="после последнего закрытого"):
        fs.save_accounts(conn, [{"label": "Акк-1", "aliases": "", "shares": {a: "100"}}], NOW, "owner")
    with pytest.raises(fs.SplitError, match="после последнего закрытого"):
        fs.delete_share_version(conn, channel(conn, "Акк-1")["versions"][0]["id"], NOW, "owner")
    fs.save_share_version(conn, acc1, "2026-11-16", {a: "100"}, NOW, "owner")
    assert fs.get_period(conn, pid)["result"] == kept
    assert {p["name"]: p["share"] for p in kept["people"]} == {"Партнёр А": 5000, "Партнёр Б": 3000, "Партнёр В": 2000}
    assert people(fs.compute(conn, "2026-11-16", "2026-11-30")) == {"Партнёр А": 10000, "Партнёр Б": 0, "Партнёр В": 0}


def test_the_pages_of_the_settings_and_the_steps(tmp_path):
    app, conn = app_of(tmp_path)
    client = app.test_client()
    login(client)
    a, b, v = setup(conn)
    html = client.get("/finance/split/settings").get_data(as_text=True)
    assert "Каналы продаж" in html and "Сайт" in html and "+ Добавить участника" in html and "Доли по каналам" in html
    assert post(client, "/finance/split/settings", "tok", part="member_add", name="Партнёр Г", role="partner").status_code == 302
    assert post(client, "/finance/split/settings", "tok", part="channel_add", label="Опт", kind="own").status_code == 302
    data = fs.settings(conn)
    g = max(m["id"] for m in data["members"])
    opt = channel(conn, "Опт")["id"]
    assert post(client, "/finance/split/settings", "tok", part="share", channel_id=str(opt), valid_from="",
                **{"share_%d" % a: "60", "share_%d" % g: "40"}).status_code == 302
    assert channel(conn, "Опт")["shares"] == {a: 60.0, g: 40.0}
    form = {"part": "members", "m_id": [str(m["id"]) for m in data["members"]], "m_name": [m["name"] for m in data["members"]],
            "m_role": [m["role"] for m in data["members"]], "m_off_3": "1"}
    client.post("/finance/split/settings", data=dict(form, csrf="tok"))
    assert [m["active"] for m in fs.settings(conn)["members"]] == [True, True, True, False]
    chans = fs.settings(conn)["channels"]
    client.post("/finance/split/settings", data={"csrf": "tok", "part": "channels", "c_id": [str(c["id"]) for c in chans],
                                                 "c_label": [c["label"] if c["label"] != "Опт" else "Опт-2" for c in chans],
                                                 "c_aliases": [", ".join(c["aliases"]) for c in chans], "c_source": [c["source"] for c in chans],
                                                 "c_hidden_%d" % opt: "1"})
    assert channel(conn, "Опт-2")["hidden"] and channel(conn, "Опт-2")["aliases"] == ["Опт"]
    page = client.get("/finance/split?from=2026-11-01&to=2026-11-30").get_data(as_text=True)
    for mark in ("data-split-people", "data-split-accounts", "data-split-costs", "data-split-shares", "data-split-back", "data-split-hand",
                 "data-split-result", "Корректировки и импорт"):
        assert mark in page


def test_a_channel_with_shares_from_a_later_day(tmp_path, monkeypatch):
    """«Опт» добавлен с долями с 15.11 (А 100): общий расход 3 000 от 01.11 ложится и на него по проданным шинам — дни до 15.11 делятся
    по первой версии (никому не потеряно, закрыть можно). Период, который кончился до первой версии, без прибыли «Опт» — закрывается."""
    conn = db(tmp_path)
    a, b, v = setup(conn)
    opt = fs.add_channel(conn, "Опт", "own", NOW, "owner")
    fs.save_share_version(conn, opt, "2026-11-15", {a: "100"}, NOW, "owner")
    fake_panel(monkeypatch, {"Опт": [("2026-11-20", 2, 2, 4000.0)], "Акк-1": [("2026-11-05", 2, 2, 6000.0)]})
    finance.add_expense(conn, "2026-11-01", "Домен", "3000", "", NOW, "owner")
    r = fs.compute(conn, "2026-11-01", "2026-11-30")
    assert not r["problems"] and r["check"] == 0
    assert {x["label"]: x["net"] for x in r["accounts"]} == {"Акк-1": 4500, "Акк-2": 0, "Опт": 2500}
    assert people(r) == {"Партнёр А": 4750, "Партнёр Б": 1350, "Партнёр В": 900}
    fake_panel(monkeypatch, {"Акк-1": [("2026-11-05", 2, 2, 6000.0)]})
    with_zero = fs.compute(conn, "2026-11-01", "2026-11-10")
    assert not with_zero["problems"]
    fs.close_period(conn, "2026-11-01", "2026-11-10", NOW, "owner")
