"""«Защита-2» перед запуском (2026-12-26): the photos of /p/ and its limit, a photo the supplier does not give, the limit of the site's
requests, no formula in the files of the money, the old rows of the sign-ins, the warning about the proxy, the unsent replies of the chats.
Synthetic data only."""
from __future__ import annotations

import io
import json
import shutil
import subprocess
from datetime import datetime, timedelta

import openpyxl
import pytest

import test_site_api as ts
from panel_helpers import login, make_app, post
from test_account_photo import JPEG, setup as photo_setup
from test_chats_pages import _sendable_page
from test_client_share import _share, _token
from test_seamless_scroll import block
from test_shop import page
from test_shop_cart import keys, shop
from tires_sync import export_any, finance_split, price_history, site_api, site_orders, store, users, users_admin
from tires_sync.panel import chat_drafts, routes_client_share, routes_img, system_status

NOW = "2026-10-23T12:00:00"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    routes_client_share._hits.clear()
    yield
    routes_client_share._hits.clear()


# ---- 1. /p/ ---------------------------------------------------------------------------------------------------------------------------

def test_the_photos_of_a_link_do_not_eat_the_limit_of_its_page(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:1])
    token, buyer = _token(client), app.test_client()
    codes = {buyer.get("/p/%s/i/0" % token).status_code for _ in range(90)}                 # three openings of 30 positions
    assert 429 not in codes
    assert buyer.get("/p/" + token).status_code == 200


def test_guessing_tokens_by_photos_is_limited_as_by_pages(tmp_path):
    app, client, conn, tg, pid = shop(tmp_path)
    _share(client, keys(page(client))[:1])
    token, robot = _token(client), app.test_client()
    for n in range(30):
        assert robot.get("/p/%s/i/0" % ("%032d" % n)).status_code == 404
        assert robot.get("/p/%032d" % (n + 100)).status_code == 404
    assert robot.get("/p/%s/i/0" % ("z" * 32)).status_code == 429                            # 60 misses together
    assert robot.get("/p/%s/i/0" % token).status_code == 429 and robot.get("/p/" + token).status_code == 429   # a hit is not told either


# ---- 2. /img/ -------------------------------------------------------------------------------------------------------------------------

def test_a_broken_photo_is_not_asked_for_again_for_a_while(tmp_path):
    from tires_sync.share_photos import PhotoError
    calls, clock, works = [], {"now": datetime(2026, 10, 14, 12, 0)}, {"on": False}

    def fetch(url):
        calls.append(url)
        if not works["on"]:
            raise PhotoError("нет")
        return JPEG, "jpg"
    app, client, token = photo_setup(tmp_path, fetch)
    app.config["NOW"] = lambda: clock["now"]
    for _ in range(3):
        assert client.get("/img/%s/100.jpg" % token).status_code == 404
    assert len(calls) == 1
    works["on"] = True
    clock["now"] += routes_img.FAILED_FOR + timedelta(seconds=1)
    assert client.get("/img/%s/100.jpg" % token).data == JPEG and len(calls) == 2


def test_the_memory_of_broken_photos_does_not_grow_without_end(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        for n in range(routes_img.FAILED_MAX + 50):
            routes_img._note_failed(app, "https://example.com/%d.jpg" % n)
        assert len(app.extensions["img_failed"]) <= routes_img.FAILED_MAX
        assert routes_img._failed_lately(app, "https://example.com/%d.jpg" % (routes_img.FAILED_MAX + 49))


# ---- 3. the site ------------------------------------------------------------------------------------------------------------------------

def _callback(w, n, **kw):
    return ts.call(w, "POST", "/callbacks", ts.request_body(siteId="cb-%d" % n), **kw)


def test_the_requests_of_the_site_have_a_limit_an_hour_and_the_office_is_told_once(tmp_path):
    w = ts.world(tmp_path)
    store.set_state(w["conn"], site_api.LIMIT_HOUR_KEY, "2")
    assert [_callback(w, n).status_code for n in (1, 2)] == [200, 200]
    for n in (3, 4):
        r = _callback(w, n, idem="k-%d" % n)
        assert r.status_code == 429 and r.get_json()["error"] == "rate_limited" and "не больше 2 за час" in r.get_json()["message"]
        assert r.headers["Retry-After"] == "600"
    assert _callback(w, 1).status_code == 200                                              # a repeat of a known request is no new one
    lead = {"siteId": "l-1", "phone": "8 (900) 555-01-02", "formats": ["sell"], "createdAt": "2026-10-23T11:59:00+03:00"}
    assert ts.call(w, "POST", "/leads", lead).status_code == 429                            # one count for every kind
    assert w["conn"].execute("SELECT COUNT(*) FROM site_callback").fetchone()[0] == 2
    told = [d for (d,) in w["conn"].execute("SELECT detail FROM audit") if "слишком много заявок" in d]
    assert len(told) == 1
    store.set_state(w["conn"], site_api.LIMIT_HOUR_KEY, "10")
    assert _callback(w, 3, idem="k-3").status_code == 200                                   # the refusal was not kept under the key


def test_the_limit_of_a_day_and_the_window(tmp_path):
    w = ts.world(tmp_path)
    conn = w["conn"]
    store.set_state(conn, site_api.LIMIT_DAY_KEY, "2")
    for n, at in enumerate(("2026-10-22T13:00:00", "2026-10-22T11:00:00")):                # 23 hours ago and 25 hours ago
        conn.execute("INSERT INTO site_order (order_id, site_order_id, linked_at) VALUES (?,?,?)", (9000 + n, "s-%d" % n, at))
    conn.commit()
    site_api.check_limit(conn, NOW)
    conn.execute("UPDATE site_order SET linked_at = '2026-10-22T13:00:00'")
    conn.commit()
    with pytest.raises(site_api.ApiError) as err:
        site_api.check_limit(conn, NOW)
    assert err.value.status == 429 and "за сутки" in err.value.message
    site_api.check_limit(conn, NOW, test=True)                                              # test orders have a count of their own
    with pytest.raises(site_api.ApiError) as err:                                           # an order is stopped before anything is written
        site_orders.create(conn, {"site_order_id": "new", "test": False}, NOW)
    assert err.value.code == "rate_limited"


def test_the_limits_are_settings_of_the_page_of_the_site(tmp_path):
    w = ts.world(tmp_path)
    assert site_api.limits(w["conn"]) == (60, 300)
    html = w["owner"].get("/connections/site").get_data(as_text=True)
    assert 'name="limit_hour"' in html and 'name="limit_day"' in html
    tok = login(w["owner"])
    post(w["owner"], "/connections/site", tok, min_stock="2", callbacks="1", limit_hour="20", limit_day="90")
    assert site_api.limits(w["conn"]) == (20, 90)
    for bad in (("0", "90"), ("20", "10"), ("", "90"), ("x", "90")):
        post(w["owner"], "/connections/site", tok, min_stock="2", callbacks="1", limit_hour=bad[0], limit_day=bad[1])
        assert site_api.limits(w["conn"]) == (20, 90)
    post(w["owner"], "/connections/site", tok, min_stock="2", callbacks="1")               # a form of before: the limits stay
    assert site_api.limits(w["conn"]) == (20, 90)


# ---- 4. the files ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["=1+1", "+cmd|calc", "-SUM(A1)", "@SUM(A1)", "\t=1", "\r=1"])
def test_a_text_is_never_a_formula_in_the_files_of_the_money(text):
    for cell in (export_any.safe_text, finance_split._cell, price_history._cell):
        assert cell(text) == "'" + text


def test_numbers_phones_and_dates_are_not_touched():
    for value in (-5, 1500.5, None, "05.11.2026", "-5", "+7 (900) 555-01-01", "Домен"):
        assert finance_split._cell(value) == value


def test_the_names_of_the_wallets_in_the_dds_file_are_texts(tmp_path):
    from test_finance_ledger import app_of
    from tires_sync import finance_ledger as fl
    app, conn = app_of(tmp_path)
    found = fl.dds(conn, "2026-11-01", "2026-11-30")
    for col in found["report"]["cols"]:
        col["name"] = "=HYPERLINK(1)"
    for w in found["wallets"]:
        w["name"] = "@SUM(1)"
    book = openpyxl.load_workbook(io.BytesIO(fl.dds_xlsx(found)))
    assert not [c.coordinate for ws in book for row in ws.iter_rows() for c in row if c.data_type == "f"]
    assert "'=HYPERLINK(1)" in [c.value for c in book["Отчёт по статьям"][1]]


# ---- 5. the sign-ins ------------------------------------------------------------------------------------------------------------------

def test_old_sign_ins_and_sessions_go_and_the_last_ones_stay(tmp_path):
    conn = store.connect(tmp_path / "x.db")
    log = "INSERT INTO panel_login_log (at, login, ok) VALUES (?,?,?)"
    conn.executemany(log, [("2026-05-01T10:00:00", "anna", 1), ("2026-05-02T10:00:00", "anna", 1), ("2026-05-03T10:00:00", "anna", 0),
                           ("2026-09-01T10:00:00", "anna", 0)])
    row = "INSERT INTO panel_session (sid, login, started, seen, ended) VALUES (?,?,?,?,?)"
    conn.executemany(row, [("ended-old", "anna", "2026-05-01", "2026-05-01T11:00:00", "2026-05-01T12:00:00"),
                           ("ended-new", "anna", "2026-10-01", "2026-10-01T11:00:00", "2026-10-20T12:00:00"),
                           ("idle", "anna", "2026-05-01", "2026-05-01T11:00:00", ""), ("last", "anna", "2026-05-02", "2026-05-02T11:00:00", "")])
    store.write_audit(conn, "2026-01-01T10:00:00", "owner", "notice", {"text": "старое"})
    conn.commit()
    users_admin.signed_in(conn, "boris", "", "", NOW)
    assert [r[0] for r in conn.execute("SELECT at FROM panel_login_log WHERE login = 'anna' ORDER BY id")] == ["2026-05-02T10:00:00", "2026-09-01T10:00:00"]
    assert {r[0] for r in conn.execute("SELECT sid FROM panel_session WHERE login = 'anna'")} == {"ended-new", "last"}
    assert users_admin.last_seen(conn, NOW)["anna"]["at"] == "2026-05-02T11:00:00"
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'notice'").fetchone()[0] == 1       # the journal is not touched


def test_an_ended_session_never_opens_again_after_its_row_is_gone(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, "anna", "длинный-пароль-1", "2026-10-01T10:00:00", role="chats")
    client = app.test_client()
    client.get("/login")
    with client.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"], s["sid"] = "anna", store.get_session_epoch(conn, "anna"), "tok", "gone"
    assert client.get("/chats").status_code == 302
    assert users_admin.session_ended(conn, "gone") and not users_admin.session_ended(conn, "")


# ---- 6. the proxy ---------------------------------------------------------------------------------------------------------------------

def test_the_state_of_the_system_warns_about_a_proxy_that_is_not_trusted(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    client = make_app(tmp_path / "a").test_client()
    login(client)
    head = {"X-Forwarded-For": "203.0.113.5"}
    assert "PANEL_TRUST_PROXY=1" in client.get("/history/system", headers=head).get_data(as_text=True)
    assert "PANEL_TRUST_PROXY" not in client.get("/history/system").get_data(as_text=True)              # opened without a proxy
    trusted = make_app(tmp_path / "b", TRUST_PROXY=1).test_client()
    trusted.get("/login", headers=head)
    login(trusted)
    assert "PANEL_TRUST_PROXY" not in trusted.get("/history/system", headers=head).get_data(as_text=True)
    assert system_status.proxy_row(0, "203.0.113.9", head)["level"] == "ok"


# ---- 7. the unsent replies --------------------------------------------------------------------------------------------------------------

def test_the_text_of_a_refused_reply_is_not_in_the_cookie(tmp_path):
    app, client, tok, conn, tanya = _sendable_page(tmp_path, (403, {"error": {"message": "forbidden"}}))
    post(client, "/chats/%d/send" % tanya["id"], tok, text="Длинный ответ " * 100, reply_token="a" * 24)
    with client.session_transaction() as s:
        assert "Длинный ответ" not in json.dumps(dict(s), ensure_ascii=False, default=str) and s[chat_drafts.KEY] == [tanya["id"]]
    assert 'data-unsent="1"' in client.get("/chats/%d" % tanya["id"]).get_data(as_text=True)


def test_the_text_of_an_old_cookie_is_given_once(tmp_path):
    app, client, tok, conn, tanya = _sendable_page(tmp_path)
    with client.session_transaction() as s:
        s["draft_%d" % tanya["id"]] = "Черновик из cookie"
    first = client.get("/chats/%d" % tanya["id"]).get_data(as_text=True)
    assert "Черновик из cookie" in first and 'data-unsent="1"' in first
    second = client.get("/chats/%d" % tanya["id"]).get_data(as_text=True)
    assert "Черновик из cookie" not in second and 'data-unsent="1"' in second


def test_the_marks_of_unsent_replies_are_few(tmp_path):
    app = make_app(tmp_path)
    with app.test_request_context("/"):
        from flask import session
        for n in range(100):
            chat_drafts.keep(n)
        assert len(session[chat_drafts.KEY]) == chat_drafts.MAX and chat_drafts.of_chat(99)["unsent"] and not chat_drafts.of_chat(1)["unsent"]
        chat_drafts.forget(99)
        assert not chat_drafts.of_chat(99)["unsent"]


DRAFTS = r"""
const fs = require("fs");
const code = fs.readFileSync(process.argv[2], "utf8"), KEY = "tires.chat-unsent:/chats/7/send";
const box = data => ({getItem: k => (k in data ? data[k] : null), setItem: (k, v) => { data[k] = String(v); }, removeItem: k => { delete data[k]; }});
const local = {};
function open(mark, server) {                         // a page of the chat 7: the mark of the panel and the text it gave
  const doc = {}, area = {tagName: "TEXTAREA", name: "text", value: server || ""};
  const form = {matches: s => s === "form[data-photo-form]", elements: {text: area},
                getAttribute: k => (k === "action" ? "/chats/7/send" : k === "data-unsent" ? mark : null)};
  area.form = form;
  global.localStorage = box(local); global.sessionStorage = box({});
  global.document = {querySelectorAll: s => (s.includes("textarea") ? [area] : []), addEventListener: (n, fn) => { doc[n] = fn; }};
  eval(code);
  return {area, type: t => { area.value = t; doc.input({target: area}); }, send: () => doc.submit({target: form})};
}
const out = {};
let p = open(null); p.type("Первый ответ"); p.send(); out.stored = local[KEY];
p = open("1"); out.refused = p.area.value;
p = open("1"); out.again = p.area.value;
p.send(); p = open(null); out.gone = p.area.value; out.left = KEY in local;
p = open("1", "Из cookie"); out.old = p.area.value; p = open("1"); out.old_next = p.area.value;
p.type(""); p = open("1"); out.cleared = p.area.value;
console.log(JSON.stringify(out));
"""


def test_the_browser_brings_a_refused_reply_back_and_forgets_a_sent_one(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    (tmp_path / "part.js").write_text("// " + block("13f) Бесшовность", "13c) Карточка заказа").rsplit("//", 1)[0], encoding="utf-8")
    (tmp_path / "run.js").write_text(DRAFTS, encoding="utf-8")
    done = subprocess.run([node, str(tmp_path / "run.js"), str(tmp_path / "part.js")], capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(done.stdout) == {"stored": "Первый ответ", "refused": "Первый ответ", "again": "Первый ответ", "gone": "", "left": False,
                                       "old": "Из cookie", "old_next": "Из cookie", "cleared": ""}
