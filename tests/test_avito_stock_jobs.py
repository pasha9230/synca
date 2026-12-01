"""«Остатки на Авито» in the panel (the owner 2026-12-01): the check (reads only), the preview «было → станет», the chosen ads, the jobs the
buttons start, several accounts, one pass at a time per account, Avito's answers in either spelling (a fake transport, no network)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from panel_helpers import login, make_app, post
from test_avito_stock import (NOW, NOW_ISO, Avito, _keys, ads, cfg, client, cmd, feed, no_real_pause, result, unload,  # noqa: F401
                              world)
from tires_sync import avito_stock, connections, store
from tires_sync.cli import main
from tires_sync.secretbox import SecretBox


class Popen:
    """subprocess.Popen as price_push.start calls it: the commands are kept, nothing runs."""

    def __init__(self, fail=False):
        self.started, self.fail = [], fail

    def __call__(self, args, **kw):
        if self.fail:
            raise OSError("no")
        self.started.append(list(args))
        return SimpleNamespace(pid=4242, poll=lambda: 0)


def app_cfg(w):
    return {"FEED_ROOT": str(w.root), "DB_PATH": str(w.tmp / "t.db"), "UNLOAD_PATH": str(w.tmp / "unload.xml")}


# ---- the check -------------------------------------------------------------------------------------------------------------------------------

def test_the_check_reads_every_ad_beside_ours_keeps_it_for_the_page_and_writes_nothing(world):
    feed(world, "101", "102", "103")
    ads(world, **{"101": 1, "102": 2, "103": 3})
    avito_stock.save_config(world.conn, world.account["id"], "all", "", "", NOW_ISO, "owner", exclude_text="103")
    fake = Avito(stock={1: 4, 2: 50, 3: 1})
    got = avito_stock.check(world.conn, client(fake, write=False), world.account, unload({"101": 7, "102": 30, "103": 9}), world.root, now=NOW)
    rows = {row["ad_id"]: row for row in got["rows"]}
    assert (rows["101"]["ours"], rows["101"]["avito"], rows["101"]["differ"]) == (4, 4, False)
    assert (rows["102"]["ours"], rows["102"]["avito"], rows["102"]["differ"]) == (8, 50, True)       # 30 in stock: more than 8 → 8
    assert rows["103"]["note"] == avito_stock.SKIP_EXCLUDED                                          # shown, never sent
    assert got["differ"] == 2 and fake.writes() == []
    assert avito_stock.last_check(world.conn, world.account["id"])["differ"] == 2
    assert world.conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'avito_stock_check'").fetchone()[0] == 1


def test_avitos_answer_is_read_in_either_spelling(world):
    feed(world, "101")
    ads(world, **{"101": 1})

    def http(method, url, headers, body):
        if url.endswith("/token/"):
            return 200, {}, json.dumps({"access_token": "t", "expires_in": 3600}).encode()
        return 200, {}, json.dumps({"stocks": [{"itemId": 1, "quantity": 9, "isUnlimited": False, "isMultiple": True}]}).encode()
    from tires_sync.avito import AvitoClient
    c = AvitoClient("id", "secret", http=http, now=lambda: 0.0, sleep=lambda s: None)
    got = avito_stock.check(world.conn, c, world.account, unload({"101": 5}), world.root, now=NOW)
    assert (got["rows"][0]["avito"], got["rows"][0]["error"]) == (9, "")
    assert avito_stock._item_id({"item_id": 3}) == 3 and avito_stock._item_id({"itemId": "4"}) == 4 and avito_stock._item_id({"item_id": True}) is None


# ---- the preview -----------------------------------------------------------------------------------------------------------------------------

def test_the_preview_shows_was_and_will_be_without_a_request_and_as_all_while_switched_off(world):
    feed(world, "101", "102", "103")
    ads(world, **{"101": 1, "102": 2})                                      # 103: its Avito number is not in the base yet
    fake = Avito(stock={1: 1, 2: 1})
    avito_stock.save_config(world.conn, world.account["id"], "all", "", "", NOW_ISO, "owner")
    p = avito_stock.plan(world.conn, world.account, unload({"101": 7, "102": 30}), world.root, avito_stock.config(world.conn, 1), now=NOW)
    avito_stock.push(world.conn, client(fake), world.account, p.lines, NOW)  # sent: 101 → 4, 102 → 8
    avito_stock.save_config(world.conn, world.account["id"], "off", "", "", NOW_ISO, "owner")
    calls = len(fake.calls)
    got = avito_stock.preview(world.conn, world.account, unload({"101": 7, "102": 3, "103": 20}), world.root, now=NOW)
    rows = {row["ad_id"]: row for row in got["rows"]}
    assert set(rows) == {"102", "103"} and got["same"] == 1                 # 101 stays 4
    assert (rows["102"]["last"], rows["102"]["target"]) == (8, 4)      # 3 in stock (kept by hand): the first step, never 3
    assert rows["103"]["no_item"] and rows["103"]["target"] == 8
    assert got["cfg"]["mode"] == "off" and len(fake.calls) == calls


def test_only_the_chosen_ids_go(world):
    feed(world, "101", "102")
    ads(world, **{"101": 1, "102": 2})
    p = avito_stock.plan(world.conn, world.account, unload({"101": 7, "102": 30}), world.root, cfg(), now=NOW)
    avito_stock.keep_chosen(p.lines, ["102", "999"])
    fake = Avito(stock={1: 1, 2: 1})
    avito_stock.push(world.conn, client(fake), world.account, p.lines, NOW)
    assert fake.puts == [[(2, 30)]]


# ---- the jobs --------------------------------------------------------------------------------------------------------------------------------

def test_a_send_is_refused_while_switched_off_unpublished_or_with_nothing_chosen_the_check_is_not(world):
    popen = Popen()
    account = world.account
    said = avito_stock.start_job(world.conn, app_cfg(world), account, "push", "owner", NOW, ad_ids=["101"], popen=popen)
    assert "выключены" in said and popen.started == []
    avito_stock.save_config(world.conn, account["id"], "all", "", "", NOW_ISO, "owner")
    assert "не выбрано" in avito_stock.start_job(world.conn, app_cfg(world), account, "push", "owner", NOW, ad_ids=[], popen=popen)
    assert "публикация" in avito_stock.start_job(world.conn, app_cfg(world), dict(account, live=False), "push_all", "owner", NOW, popen=popen)
    assert popen.started == []
    avito_stock.save_config(world.conn, account["id"], "off", "", "", NOW_ISO, "owner")
    assert "проверка запущена" in avito_stock.start_job(world.conn, app_cfg(world), account, "check", "owner", NOW, popen=popen)
    assert "--check-all" in popen.started[0] and "--confirm" not in popen.started[0] and "--job" in popen.started[0]
    assert avito_stock.job_state(world.conn, account["id"], now=NOW)["kind"] == "check"


def test_a_send_of_the_chosen_keeps_the_choice_for_its_own_account_only(world):
    popen = Popen()
    other_id = connections.create_account(world.conn, "Второй", NOW_ISO, "owner")
    avito_stock.save_config(world.conn, world.account["id"], "all", "", "", NOW_ISO, "owner")
    said = avito_stock.start_job(world.conn, app_cfg(world), world.account, "push", "owner", NOW, ad_ids=["102", "101", "101"], popen=popen)
    assert "отправка запущена" in said
    args = popen.started[0]
    assert "--confirm" in args and "--selected" in args and args[args.index("--account") + 1] == str(world.account["id"])
    assert avito_stock.chosen_ids(world.conn, world.account["id"]) == ["101", "102"]
    assert avito_stock.chosen_ids(world.conn, other_id) == []


def test_a_job_is_refused_while_another_pass_of_the_account_runs(world, monkeypatch):
    popen = Popen()
    monkeypatch.setattr(avito_stock, "busy", lambda root, account_id: True)
    assert "уже идёт" in avito_stock.start_job(world.conn, app_cfg(world), world.account, "check", "owner", NOW, popen=popen)
    assert popen.started == []


def test_a_process_that_does_not_start_leaves_the_job_ended_with_why(world):
    said = avito_stock.start_job(world.conn, app_cfg(world), world.account, "check", "owner", NOW, popen=Popen(fail=True))
    assert "не запустился" in said
    assert avito_stock.job_state(world.conn, world.account["id"], now=NOW)["state"] == "done"


def test_the_cycles_pass_skips_an_account_whose_button_pass_runs(world, monkeypatch, capsys):
    box, _ = _keys(world)
    feed(world, "101")
    ads(world, **{"101": 1})
    avito_stock.save_config(world.conn, world.account["id"], "all", "", "", NOW_ISO, "owner")
    monkeypatch.setattr(avito_stock, "lock", lambda root, account_id, wait=0.0: None)
    fake = Avito(stock={1: 1})
    avito_stock.after_cycle(world.conn, box, world.root, unload({"101": 7}), [result(world)], http=fake, now=NOW, sleep=lambda s: None)
    assert fake.calls == [] and "кнопки панели" in capsys.readouterr().out


# ---- the command the jobs run ----------------------------------------------------------------------------------------------------------------

def _start(cmd, kind, ad_ids=None):
    conn = store.connect(cmd.world.tmp / "t.db")
    avito_stock.start_job(conn, app_cfg(cmd.world), connections.get_account(conn, cmd.world.account["id"]), kind, "owner", NOW,
                          ad_ids=ad_ids, popen=Popen())
    conn.close()


def _job(cmd):
    conn = store.connect(cmd.world.tmp / "t.db")
    try:
        return avito_stock.job_state(conn, cmd.world.account["id"], now=NOW)
    finally:
        conn.close()


def test_the_command_checks_everything_writes_nothing_and_ends_the_job(cmd, capsys):
    _start(cmd, "check")
    assert main(cmd.base + ["--check-all", "--job"]) == 0
    assert cmd.fake.writes() == []
    job = _job(cmd)
    assert job["state"] == "done" and "проверено объявлений 2" in job["result"]


def test_the_command_sends_only_the_chosen_ids_and_forgets_the_choice(cmd, capsys):
    conn = store.connect(cmd.world.tmp / "t.db")
    avito_stock.save_config(conn, cmd.world.account["id"], "all", "", "", NOW_ISO, "owner")
    conn.commit()
    conn.close()
    _start(cmd, "push", ["101"])
    assert main(cmd.base + ["--confirm", "--selected", "--job"]) == 0
    assert cmd.fake.puts == [[(2, 4)]]                                        # 101: 5 in stock, the step 4; 100 not chosen
    job = _job(cmd)
    assert job["state"] == "done" and "принято 1" in job["result"]
    conn = store.connect(cmd.world.tmp / "t.db")
    assert avito_stock.chosen_ids(conn, cmd.world.account["id"]) == []
    conn.close()


def test_the_command_of_a_job_sends_nothing_while_switched_off_and_says_why(cmd, capsys):
    assert main(cmd.base + ["--confirm", "--job"]) == 3
    assert cmd.fake.writes() == [] and "выключены" in _job(cmd)["result"]


def test_the_command_refuses_while_another_pass_of_the_account_runs(cmd, monkeypatch, capsys):
    monkeypatch.setattr(avito_stock, "lock", lambda root, account_id, wait=0.0: None)
    assert main(cmd.base + ["--check-all"]) == 4
    assert cmd.fake.calls == []
    _start(cmd, "check")                                                     # a button's job whose process found the lock taken ends with why
    assert main(cmd.base + ["--check-all", "--job"]) == 4
    assert _job(cmd)["state"] == "done" and "не запущено" in _job(cmd)["result"]


def test_a_second_press_before_the_first_job_took_the_lock_is_refused_and_a_stopped_job_is_not_running(world):
    popen = Popen()
    assert "проверка запущена" in avito_stock.start_job(world.conn, app_cfg(world), world.account, "check", "owner", NOW, popen=popen)
    assert avito_stock.job_state(world.conn, world.account["id"], now=NOW)["running"]
    assert "уже идёт" in avito_stock.start_job(world.conn, app_cfg(world), world.account, "check", "owner", NOW, popen=popen)
    assert len(popen.started) == 1
    later = NOW + avito_stock.JOB_STALE
    assert not avito_stock.job_state(world.conn, world.account["id"], now=later)["running"]
    assert "проверка запущена" in avito_stock.start_job(world.conn, app_cfg(world), world.account, "check", "owner", later, popen=popen)


def test_the_lock_is_given_back_when_the_pass_fails(world, monkeypatch):
    box, _ = _keys(world)
    feed(world, "101")
    ads(world, **{"101": 1})
    avito_stock.save_config(world.conn, world.account["id"], "all", "", "", NOW_ISO, "owner")
    closed = []
    monkeypatch.setattr(avito_stock, "lock", lambda root, account_id, wait=0.0: SimpleNamespace(close=lambda: closed.append(account_id)))
    monkeypatch.setattr(avito_stock, "push", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    avito_stock.after_cycle(world.conn, box, world.root, unload({"101": 7}), [result(world)], http=Avito(stock={1: 1}), now=NOW, sleep=lambda s: None)
    assert closed == [world.account["id"]]


# ---- the page --------------------------------------------------------------------------------------------------------------------------------

def panel(tmp_path):
    popen = Popen()
    app = make_app(tmp_path, SECRET_BOX=SecretBox(Fernet.generate_key()), FEED_ROOT=str(tmp_path / "feed"), POPEN=popen)
    c = app.test_client()
    tok = login(c)
    post(c, "/connections/accounts", tok, name="Основной")
    post(c, "/connections/accounts", tok, name="Второй")
    conn = store.connect(tmp_path / "t.db")
    connections.set_live(conn, 1, True, NOW_ISO, "owner")
    conn.commit()
    account = connections.get_account(conn, 1)
    (tmp_path / "feed" / account["feed_token"]).mkdir(parents=True)
    (tmp_path / "feed" / account["feed_token"] / "avito_feed.xml").write_text(
        '<Ads formatVersion="3"><Ad><Id>100</Id></Ad><Ad><Id>101</Id></Ad></Ads>', encoding="utf-8")
    conn.close()
    return app, c, tok, popen


def test_the_page_shows_the_preview_the_check_the_journal_and_the_accounts(tmp_path):
    _, c, tok, _ = panel(tmp_path)
    html = c.get("/connections/avito/1/stock").get_data(as_text=True)
    assert "Остатки на Авито" in html and "Предпросмотр: было → станет" in html and "Проверить остатки на Авито" in html
    assert 'name="ad" value="100"' in html and "номер на Авито узнаем при отправке" in html
    assert "Остатки у аккаунта выключены" in html and "Передать выбранные" in html
    assert "Несколько аккаунтов сразу" in html and "Журнал отправок" in html
    assert "Мастер-ключ недоступен" not in html                             # the key is there: no false alarm on this page
    card = c.get("/connections/avito/1").get_data(as_text=True)
    assert 'name="steps" value="0:4, 8:8, 30:12, 48:16, 62:20"' in card and 'href="/connections/avito/1/stock"' in card


def test_the_buttons_start_the_jobs(tmp_path):
    _, c, tok, popen = panel(tmp_path)
    post(c, "/connections/accounts/1/stock", tok, mode="all", codes="", cap="", steps="0:4, 8:8, 30:12, 48:16, 62:20", exclude="")
    assert post(c, "/connections/avito/1/stock/check", tok).status_code == 302
    assert "--check-all" in popen.started[-1]
    post(c, "/connections/avito/1/stock/push", tok, ad=["100"])
    assert "--selected" not in popen.started[-1]                            # the check has not ended: a second job is refused
    conn = store.connect(tmp_path / "t.db")
    avito_stock.finish_job(conn, 1, "проверено")
    conn.close()
    post(c, "/connections/avito/1/stock/push", tok, ad=["100", "../x", "1²"])
    assert "--selected" in popen.started[-1]
    conn = store.connect(tmp_path / "t.db")
    assert avito_stock.chosen_ids(conn, 1) == ["100"]                       # what is not an Id never goes in
    avito_stock.finish_job(conn, 1, "отправлено")
    conn.close()
    count = len(popen.started)
    post(c, "/connections/avito-stock/accounts", tok, account=["1", "2"], action="push")
    assert len(popen.started) == count + 1                                  # «Второй» is switched off: refused
    html = c.get("/connections/avito/1/stock").get_data(as_text=True)
    assert "Второй: остатки на Авито выключены" in html


def test_the_steps_and_the_exclusions_are_saved_from_the_card(tmp_path):
    _, c, tok, _ = panel(tmp_path)
    post(c, "/connections/accounts/1/stock", tok, mode="all", codes="", cap="", steps="30:12, 0:4\n8 → 8", exclude="101\n100-x4")
    conn = store.connect(tmp_path / "t.db")
    assert avito_stock.config(conn, 1)["steps"] == [[0, 4], [8, 8], [30, 12]] and avito_stock.config(conn, 1)["exclude"] == ["101", "100-x4"]
    conn.close()
    post(c, "/connections/accounts/1/stock", tok, mode="all", codes="", cap="", steps="", exclude="")
    assert "точный остаток на Авито не уходит" in c.get("/connections/avito/1").get_data(as_text=True)


def test_the_buttons_need_the_right_to_publish():
    from tires_sync.panel import common
    for endpoint in ("connections_stock_check", "connections_stock_push", "connections_stock_accounts"):
        assert common.NEEDS[endpoint] == "publish" and common.SECTION_OF[endpoint] == "setup"
