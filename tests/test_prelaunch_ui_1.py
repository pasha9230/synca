"""The check of the screens before the start (2026-12-26): the point's errors on a phone, deletes without a question,
«−0 ₽», «1 заказ(ов)», fields without a caption."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from test_all_pages_no_500 import build_world, client_of, no_network, _block_network   # noqa: F401 (the fixture)
from tires_sync import finance_dash_charts, order_templates, store, users

STATIC = Path(__file__).resolve().parents[1] / "src" / "tires_sync" / "panel" / "static"
PHONE = '<meta name="viewport" content="width=device-width, initial-scale=1'


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
        _block_network(patch)
        built = build_world(tmp_path_factory.mktemp("prelaunch"))
    yield built


def text_of(client, url: str, code: int = 200) -> str:
    answer = client.get(url)
    assert answer.status_code == code, url
    return answer.get_data(as_text=True)


@pytest.mark.parametrize("url,code", [("/no-such-page", 404), ("/finance", 403), ("/search?q=500101", 200)])
def test_a_point_reads_errors_and_the_search_on_a_phone(world, url, code):
    app, ids = world
    page = text_of(client_of(app, "point", ids), url, code)
    assert PHONE in page and "width=1280" not in page
    assert 'aria-label="Разделы' in page or "pt-nav" in page                                  # and a way back: the sections below


def test_the_work_place_of_a_point_keeps_its_page(world):
    app, ids = world
    page = text_of(client_of(app, "point", ids), "/my-point")
    assert PHONE in page
    assert page.count("data-notify-state") == 1                                               # inside «Уведомления», not a line that moves the list
    assert page.index("data-notify-state") < page.index("</header>")


def test_deletes_ask_first(world):
    app, ids = world
    conn = store.connect(app.config["DB_PATH"])
    order_templates.add_template(conn, "Клиенту: проверка", "client", "Здравствуйте!")
    conn.close()
    owner = client_of(app, "owner", ids)
    page = text_of(owner, "/orders/templates")
    found = re.findall(r'<button [^>]*formaction="/orders/templates/\d+/delete"[^>]*>', page)
    assert found and all("data-confirm=" in b and "удалится" in b for b in found)
    page = text_of(owner, "/finance/money/dds?v=opens")
    found = re.findall(r'<form [^>]*action="/finance/dds/open/\d+/delete"[^>]*>', page)
    assert found and all("data-confirm=" in f for f in found)
    page = text_of(owner, "/accounts/%d/description" % ids["account"])
    assert "data-confirm=" in re.search(r'<button name="action" value="reset"[^>]*>', page).group(0)
    assert "data-confirm=" not in re.search(r'<button[^>]*value="save"[^>]*>|<button[^>]*>Сохранить', page).group(0)
    page = text_of(owner, "/catalog")
    found = re.findall(r'<form method="post" action="/catalog/cancel"[^>]*>', page)
    assert found and all("Правок: " in f and "data-pend-ask=" in f for f in found)


def test_no_minus_before_a_zero(world):
    app, ids = world
    page = text_of(client_of(app, "owner", ids), "/finance/money")
    assert not re.search(r"[−-]0(?:[.,]0+)?[\s\u00a0\u202f]*₽", page)


def test_the_words_agree_with_the_numbers():
    assert [finance_dash_charts._orders(n) for n in (1, 2, 5, 11, 21)] == ["1 заказ", "2 заказа", "5 заказов", "11 заказов", "21 заказ"]
    src = Path(__file__).resolve().parents[1] / "src" / "tires_sync"
    for path in [*src.glob("finance_d*.py"), src / "panel" / "templates" / "analytics.html", src / "panel" / "templates" / "period_cards.html"]:
        words = path.read_text(encoding="utf-8")
        assert "заказ(ов)" not in words and "запис(ей)" not in words and "Лучшая день" not in words, path.name


@pytest.mark.parametrize("url", ["/history/points", "/finance/split/settings", "/orders/km?tab=schedule", "/orders/bulk", "/connections/webmim", "/economics"])
def test_every_field_has_a_name(world, url):
    """A field with neither a caption around it nor aria-label is read out as «поле ввода» only."""
    app, ids = world
    page = text_of(client_of(app, "owner", ids), url)
    main = re.sub(r"<label\b.*?</label>", "", page[page.index("<main"):], flags=re.S)
    linked = set(re.findall(r'<label[^>]* for="([^"]+)"', page))
    for tag in re.findall(r"<(?:input|select|textarea)\b[^>]*>", main):
        if re.search(r'type="(?:hidden|submit|button|file)"', tag):
            continue
        own = re.search(r' id="([^"]+)"', tag)
        assert "aria-label" in tag or "title=" in tag or (own and own.group(1) in linked), tag


def test_the_driver_does_not_ask_for_the_tasks(world):
    app, ids = world
    c = client_of(app, "driver", ids)
    assert "notify.js" not in c.get("/", follow_redirects=True).get_data(as_text=True)


def test_the_arrow_of_a_list_is_a_file():
    """The client's pages forbid data: pictures: the arrow of a list was not drawn there."""
    css = (STATIC / "panel.css").read_text(encoding="utf-8")
    assert 'url("select-arrow.svg")' in css and "data:image" not in css and (STATIC / "select-arrow.svg").is_file()


# --- the scripts, without a browser -------------------------------------------------------------------------------------------------------

def run_node(tmp_path, code: str, *args):
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    harness = tmp_path / "harness.js"
    harness.write_text(code, encoding="utf-8")
    out = subprocess.run([node, str(harness), *map(str, args)], capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


SOUND = r"""
const vm = require("vm"), fs = require("fs");
const [file, permission, press] = process.argv.slice(2);
let tick = null, step = 0; const on = {};
const el = () => { const a = {}, c = new Set(); return {textContent: "", title: "", hidden: false, a, c, setAttribute(k, v) { a[k] = v; }, removeAttribute(k) { delete a[k]; },
  getAttribute: k => a[k], addEventListener() {}, appendChild() {}, insertBefore() {}, classList: {add: x => c.add(x), remove: x => c.delete(x), contains: x => c.has(x)}}; };
const summary = el(), state = el(), bell = el();
state.closest = () => ({querySelector: () => summary});
const waiting = [2, 0];
function Note() {} Note.permission = permission;
let pressed = false;                                       // as in a browser: no sound before a press
function Audio() { this.state = pressed ? "running" : "suspended"; this.resume = () => { if (pressed) this.state = "running"; return Promise.resolve(); }; }
const ctx = {console, JSON, Math, Number, String, Object, Date, Array, Promise, Notification: Note, AudioContext: Audio, FormData: function () {},
  document: {title: "x", querySelector: s => s === "[data-notify-state]" ? state : null, querySelectorAll: () => [], getElementById: id => id === "bell-btn" ? bell : null, readyState: "complete",
             addEventListener: (n, f) => { (on[n] = on[n] || []).push(f); }, currentScript: {getAttribute: () => null}, createElement: el, body: el()},
  localStorage: {getItem: () => null, setItem() {}}, sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}}, location: {pathname: "/x", href: "https://example.com/x"},
  fetch: () => Promise.resolve({ok: true, redirected: false, json: () => Promise.resolve({who: "p", items: [], hot: {handovers: waiting[step++] || 0}})}),
  setInterval: f => { tick = f; }, setTimeout: () => 0, clearTimeout() {}, addEventListener() {}, focus() {}};
ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(file, "utf8"), ctx);
const settle = () => new Promise(r => setImmediate(r));
(async () => {
  if (press === "press") { pressed = true; on.click.forEach(f => f({})); }
  for (let i = 0; i < 4; i++) await settle();
  const out = {note: "data-note" in summary.a, first: bell.c.has("is-mute")};
  tick(); for (let i = 0; i < 4; i++) await settle();
  out.none_waits = bell.c.has("is-mute");
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.parametrize("permission, press, note", [("granted", "press", False), ("granted", "-", True), ("denied", "press", True), ("default", "press", False)])
def test_the_mark_of_the_notifications_means_that_something_is_off(tmp_path, permission, press, note):
    assert run_node(tmp_path, SOUND, STATIC / "notify.js", permission, press)["note"] is note


def test_the_bell_is_not_crossed_out_when_nothing_waits(tmp_path):
    out = run_node(tmp_path, SOUND, STATIC / "notify.js", "granted", "-")
    assert out["first"] is True and out["none_waits"] is False


SEND = r"""
const fs = require("fs"), js = fs.readFileSync(process.argv[2], "utf8");
const from = js.indexOf("function sendAs("), code = js.slice(from, js.indexOf("function askConfirm("));
global.document = {createElement: () => ({})};
const run = (button) => { const form = {action: "/save", added: [], appendChild(n) { this.added.push([n.type, n.name, n.value]); }, submit() { this.sent = this.action; }};
  eval("(" + code.trim() + ")")(form, button); return [form.sent, form.added]; };
const button = (address, name, value) => ({name, value, formAction: address || "/page", hasAttribute: (k) => k === "formaction" && !!address});
console.log(JSON.stringify([run(button("/delete", "", "")), run(button("", "action", "reset")), run(null)]));
"""


def test_an_old_browser_sends_the_pressed_button_after_yes(tmp_path):
    """Without requestSubmit (iOS 15) a delete must not turn into «Сохранить» of the same form."""
    assert run_node(tmp_path, SEND, STATIC / "app.js") == [["/delete", []], ["/save", [["hidden", "action", "reset"]]], ["/save", []]]
    assert "else sendAs(form, submitter);" in (STATIC / "app.js").read_text(encoding="utf-8")
