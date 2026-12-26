"""How big a request may be (panel/body_limits, the audit 2026-12-26: A3, A4): 2 MB for every page but those that take a bigger file, each
with its own limit; nginx lets through what the page takes; the photo of a receipt is made smaller by the browser."""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from panel_helpers import login, make_app
from tires_sync import finance_ledger, store, team_chat, users
from tires_sync.panel import body_limits
from tires_sync.panel.routes_market import MAX_BODY as MARKET_BODY

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "tires_sync" / "panel" / "static"
MB = 1024 * 1024
NOW = "2026-10-07T12:00:00"
PNG = b"\x89PNG\r\n\x1a\n"
PDF = b"%PDF-1.4\n"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def owner(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    return app, client, login(client), store.connect(app.config["DB_PATH"])


def as_user(app, conn, name):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(user=name, epoch=store.get_session_epoch(conn, name), csrf="tok")
    return client


def upload(client, path, tok, size, field="file", head=PDF, name="чек.pdf", headers=None, **data):
    return client.post(path, data=dict({"csrf": tok, field: (io.BytesIO(head + b"0" * (size - len(head))), name)}, **data),
                       content_type="multipart/form-data", headers=headers)


def test_the_panel_has_a_limit_and_a_given_one_is_kept(tmp_path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    assert make_app(tmp_path / "a").config["MAX_CONTENT_LENGTH"] == 2 * MB
    assert make_app(tmp_path / "b", MAX_CONTENT_LENGTH=5000).config["MAX_CONTENT_LENGTH"] == 5000


def test_a_body_of_3_mb_to_an_ordinary_page_gets_a_plain_page(tmp_path):
    app, client, tok, _conn = owner(tmp_path)
    page = upload(client, "/users/main-name", tok, 3 * MB)
    assert page.status_code == 413 and "слишком большой" in page.get_data(as_text=True)
    asked = upload(client, "/users/main-name", tok, 3 * MB, headers={"X-Requested-With": "fetch"})       # a form sent without a reload
    assert asked.status_code == 413 and "слишком большой" in asked.get_json()["error"]


def test_a_stranger_never_gets_the_bigger_limit(tmp_path):
    app = make_app(tmp_path)
    for path in ("/login", "/driver/expense", "/finance/file/upload", "/team/1/send"):
        page = upload(app.test_client(), path, "x", 3 * MB)
        assert page.status_code == 413 and "слишком большой" in page.get_data(as_text=True), path


def test_a_file_of_4_mb_goes_to_the_chats(tmp_path):
    app, client, tok, conn = owner(tmp_path)
    users.add_user(conn, "anna", "длинный-пароль-1", NOW, role="chats")
    users.add_user(conn, "shop1", "длинный-пароль-1", NOW, role="client", display_name="Мастерская")
    chat = team_chat.create_group(conn, "Смена", ["anna"], False, "owner", "owner", NOW)
    assert upload(client, "/team/%d/send" % chat, tok, 4 * MB, head=PNG, name="фото.png", body="").status_code == 302
    assert conn.execute("SELECT size FROM team_file").fetchall() == [(4 * MB,)]
    buyer = as_user(app, conn, "shop1")
    page = upload(buyer, "/shop/messenger/send", "tok", 4 * MB, head=PNG, name="фото.png", body="")
    assert page.status_code == 302 and conn.execute("SELECT COUNT(*) FROM team_file").fetchone()[0] == 2


def test_a_receipt_of_4_mb_is_taken_from_the_driver_and_in_the_ledger(tmp_path):
    app, client, tok, conn = owner(tmp_path)
    users.add_user(conn, "drv1", "длинный-пароль-1", NOW, role="driver", display_name="Водитель")
    driver = as_user(app, conn, "drv1")
    mark = re.search(r'name="token" value="([^"]+)"', driver.get("/driver/money").get_data(as_text=True)).group(1)
    page = upload(driver, "/driver/expense", "tok", 4 * MB, field="photo", token=mark, amount="500", article="parking", source="own")
    assert page.status_code == 302 and conn.execute("SELECT COUNT(*) FROM finance_expense WHERE file_id IS NOT NULL").fetchone()[0] == 1
    page = upload(client, "/finance/ledger", tok, 4 * MB, day="2026-10-06", kind="expense", amount="700", article="Прочее", w_from="", w_to="",
                  account="", order="", comment="")
    assert page.status_code == 302 and conn.execute("SELECT COUNT(*) FROM finance_expense WHERE file_id IS NOT NULL").fetchone()[0] == 2


def test_a_refused_body_of_the_driver_is_a_page_too(tmp_path):
    app, _client, _tok, conn = owner(tmp_path)
    users.add_user(conn, "drv1", "длинный-пароль-1", NOW, role="driver", display_name="Водитель")
    page = upload(as_user(app, conn, "drv1"), "/driver/expense", "tok", 7 * MB, field="photo")
    assert page.status_code == 413 and "слишком большой" in page.get_data(as_text=True)


# --- nginx in front of the panel ----------------------------------------------------------------------------------------------

def nginx_limit(path: str) -> int:
    """client_max_body_size (MB) of the location that takes `path`: the regexes in their order, else the server's own."""
    conf = (ROOT / "deploy" / "nginx-panel.conf").read_text(encoding="utf-8")
    for rx, body in re.findall(r'\n    location ~ "?(\^\S+?)"? \{\n(.*?)\n    \}', conf, re.S):
        if re.search(rx, path):
            size = re.search(r"client_max_body_size (\d+)m;", body)
            assert size and "proxy_pass http://127.0.0.1:8000;" in body and "tires-proxy.conf" in body, path
            return int(size.group(1))
    return int(re.search(r"\n    client_max_body_size (\d+)m;", conf).group(1))


BIG = ("/driver/expense", "/finance/ledger", "/finance/file/upload", "/finance/file/calc", "/finance/file/save", "/finance/split/import",
       "/finance/split/import/apply", "/team/5/send", "/chats/m/5/send", "/my-point/messenger/send", "/shop/messenger/send",
       "/orders/km/answer", "/orders/km/edited", "/prices/bulk/preview", "/prices/bulk/apply", "/prices/sale/preview", "/prices/sale/apply")


@pytest.mark.parametrize("path", BIG)
def test_nginx_lets_through_what_the_page_takes(path):
    limit, _roles = body_limits.limit_for(path)
    assert limit and nginx_limit(path) * MB >= limit


def test_nginx_the_rest(tmp_path):
    for path in ("/orders/5/labels", "/oth/return-act", "/oth/return-act/orders"):               # PDF up to 1,9 MB
        assert nginx_limit(path) * MB >= 2 * MB and body_limits.limit_for(path) == (None, None)
    assert nginx_limit("/api/market-snapshots") * MB >= MARKET_BODY
    assert nginx_limit("/login") == nginx_limit("/orders/5") == nginx_limit("/finance/split") == nginx_limit("/driver/expense/x") == 1


def test_every_roomy_page_exists_and_takes_a_post(tmp_path):
    app = make_app(tmp_path)
    urls = app.url_map.bind("x")
    for path in BIG + ("/chats/5/send", "/chats/5/send-image"):
        assert body_limits.limit_for(path)[0] and urls.match(path, method="POST"), path
    for path in ("/chats/send", "/team/5/members/add", "/finance/ledger/bulk", "/prices/sale", "/orders/km/files/5"):
        assert body_limits.limit_for(path) == (None, None), path


# --- the photo of a receipt is made smaller by the browser -------------------------------------------------------------------------

HARNESS = r"""
const fs = require("fs"), handlers = {};
global.window = global;
global.document = {addEventListener: (t, f, capture) => (handlers[t] = handlers[t] || []).push(f),
  createElement: () => ({getContext: () => ({fillRect() {}, drawImage() {}}), toBlob: (cb, type, q) => cb({size: 700 * 1024, type})})};
global.FileReader = function () { this.readAsDataURL = (f) => { this.result = f; setTimeout(() => this.onload(), 5); }; };
global.Image = function () { Object.defineProperty(this, "src", {set: (f) => { this.naturalWidth = 4000; this.naturalHeight = 3000;
  setTimeout(() => f.broken ? this.onerror() : this.onload(), 5); }}); };
global.File = function (parts, name, o) { this.size = parts[0].size; this.name = name; this.type = o.type; };
global.DataTransfer = function () { this.files = []; this.items = {add: (f) => this.files.push(f)}; };
eval(fs.readFileSync(process.argv[2], "utf8"));
const note = {textContent: ""}, sent = [];
const input = {matches: (s) => s.includes("data-shrink-photo"), files: []};
const form = {querySelector: (s) => s.includes("note") ? note : input, requestSubmit() { submit(); }};
input.form = form;
const submit = () => { const e = {target: form, stopped: false, preventDefault() {}, stopImmediatePropagation() { this.stopped = true; }};
  handlers.submit.forEach((f) => f(e)); if (!e.stopped) sent.push(input.files[0].name + ":" + input.files[0].size); return e; };
const choose = (f) => { input.files = [f]; handlers.change.forEach((h) => h({target: input})); };
const wait = () => new Promise((ok) => setTimeout(ok, 60));
(async () => {
  const out = {};
  choose({name: "IMG_1.heic.png", type: "image/png", size: 5e6});
  out.waits = submit().stopped && submit().stopped && sent.length === 0;              // pressed twice before the photo is ready
  await wait();
  out.photo = sent.splice(0);
  choose({name: "a.pdf", type: "application/pdf", size: 3e6}); submit(); out.pdf = sent.splice(0);
  choose({name: "b.jpg", type: "image/jpeg", size: 1000}); submit(); out.small = sent.splice(0);
  choose({name: "c.jpg", type: "image/jpeg", size: 3e6, broken: true}); submit(); await wait(); out.broken = sent.splice(0);
  out.note = /JPEG/.test(note.textContent);
  console.log(JSON.stringify(out));
})();
"""


def test_the_browser_makes_the_photo_smaller_before_the_form_goes(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    done = subprocess.run([node, str(harness), str(STATIC / "photo-shrink.js")], capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(done.stdout.strip().splitlines()[-1]) == {
        "waits": True, "photo": ["IMG_1.heic.jpg:716800"], "pdf": ["a.pdf:3000000"], "small": ["b.jpg:1000"], "broken": ["c.jpg:3000000"],
        "note": True}


def test_both_forms_of_a_receipt_use_it_and_the_chat_too(tmp_path):
    app, client, _tok, conn = owner(tmp_path)
    users.add_user(conn, "drv1", "длинный-пароль-1", NOW, role="driver", display_name="Водитель")
    driver = as_user(app, conn, "drv1").get("/driver/money").get_data(as_text=True)
    ledger = client.get("/finance/ledger").get_data(as_text=True)
    for page in (driver, ledger):
        assert re.search(r'<input[^>]+type="file"[^>]+data-shrink-photo', page) and "data-shrink-note" in page and "photo-shrink.js" in page
    assert ledger.index("photo-shrink.js") < ledger.index("/app.js")                          # part 7 of app.js uses it
    assert "tiresPhoto" in (STATIC / "app.js").read_text(encoding="utf-8")
    assert finance_ledger.BODY_MAX > 5 * MB
