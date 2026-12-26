"""«Безопасность и входы» (the owner 2026-12-26): a sign-in lives the days of the setting without an action, the polls of an open tab are no
action; the limits of wrong passwords by address and login, by login, by address; the settings with their journal; no page of a signed-in
person stays in the browser."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pytest
from itsdangerous import URLSafeTimedSerializer

from panel_helpers import login, make_app, post
from tires_sync import store, users, users_admin

PASSWORD = "длинный-пароль-1"
START = datetime(2026, 10, 7, 12, 0, 0)
STATIC = Path(users.__file__).parent / "panel" / "static"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def world(tmp_path):
    """The panel with a clock of its own and the people «anna» (chats) and «boris» (viewer)."""
    clock = [START]
    app = make_app(tmp_path, TRUST_PROXY=1, NOW=lambda: clock[0])
    conn = store.connect(app.config["DB_PATH"])
    users.add_user(conn, "anna", PASSWORD, "2026-10-07T10:00:00", role="chats")
    users.add_user(conn, "boris", PASSWORD, "2026-10-07T10:00:00", role="viewer")
    return app, conn, clock


def csrf_of(client) -> str:
    return re.search(r'name="csrf" value="([0-9a-f]+)"', client.get("/login").get_data(as_text=True)).group(1)


def sign(app, name, password=PASSWORD, address="203.0.113.5", client=None):
    client = client or app.test_client()
    client.delete_cookie("session")                                       # signed out: the cookie of the device stays
    page = client.post("/login", data={"csrf": csrf_of(client), "login": name, "password": password}, headers={"X-Forwarded-For": address})
    return client, page


def owner_in(app, address="198.51.100.1"):
    client, page = sign(app, "", "pw", address)
    assert page.status_code == 302
    return client


def token_of(client) -> str:
    client.get("/")
    with client.session_transaction() as session:
        return session["csrf"]


# ---- how long a sign-in lives ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, password", [("", "pw"), ("anna", PASSWORD)])
def test_the_cookie_outlives_the_seven_days_of_the_server(world, name, password):
    app, _conn, _clock = world
    _client, page = sign(app, name, password)
    cookie = next(c for c in page.headers.getlist("Set-Cookie") if c.startswith("session="))
    left = parsedate_to_datetime(re.search(r"Expires=([^;]+)", cookie).group(1)) - datetime.now(timezone.utc)
    assert timedelta(days=36, hours=23) < left <= timedelta(days=37)      # the server ends the session itself and says why


@pytest.mark.parametrize("name, password", [("", "pw"), ("anna", PASSWORD)])
def test_a_session_without_an_action_for_the_term_is_over_with_a_word_why(world, name, password):
    app, conn, clock = world
    client, _page = sign(app, name, password)
    clock[0] += timedelta(days=6, hours=23)
    assert client.get("/chats").status_code == 200                      # an action: seven days more
    clock[0] += timedelta(days=6, hours=23)
    assert client.get("/chats").status_code == 200
    clock[0] += timedelta(days=7, minutes=10)
    answer = client.get("/chats")
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/login")
    assert "Вход завершён: прошло 7 дней без действий. Войдите снова." in client.get("/login").get_data(as_text=True)
    assert conn.execute("SELECT ended_by FROM panel_session").fetchall() == [("idle",)]
    _client, page = sign(app, name, password, client=client)
    assert page.status_code == 302 and client.get("/chats").status_code == 200


@pytest.mark.parametrize("url", ["/tasks/feed", "/alerts/feed"])
def test_the_polls_of_an_open_tab_do_not_prolong_the_sign_in(world, url):
    app, _conn, clock = world
    client = owner_in(app)
    assert client.get("/").status_code == 200
    for _ in range(6):
        clock[0] += timedelta(days=1)
        assert client.get(url).status_code == 200
    clock[0] += timedelta(days=1, minutes=10)
    assert client.get(url).status_code == 302                            # the poll itself is turned away...
    assert client.get("/login").status_code == 200                       # ...and its fetch reads the sign-in page: the word stays for the person
    assert "без действий" in client.get("/login").get_data(as_text=True)


def test_the_poll_of_the_chats_and_what_scripts_read_are_no_action(world):
    app, _conn, clock = world
    client, _page = sign(app, "anna")
    assert client.get("/chats").status_code == 200
    tok = token_of(client)
    for _ in range(6):
        clock[0] += timedelta(days=1)
        assert client.post("/chats/refresh", data={"csrf": tok, "chat": ""}).status_code == 200
        assert client.get("/chats", headers={"X-Requested-With": "fetch"}).status_code == 200
        assert client.get("/chats", headers={"Sec-Fetch-Dest": "empty"}).status_code == 200
    clock[0] += timedelta(days=1, minutes=10)
    assert client.get("/chats").status_code == 302


def test_every_timer_of_the_scripts_asks_a_known_poll(world):
    """A new poll must be named in common.POLLS, else a forgotten tab keeps its sign-in for good."""
    from tires_sync.panel import common
    app, _conn, _clock = world
    assert common.POLLS <= {rule.endpoint for rule in app.url_map.iter_rules()}
    timers = {path.name for path in STATIC.glob("*.js") if "setInterval(" in path.read_text(encoding="utf-8")}
    assert timers == {"app.js", "bell.js", "messenger.js", "notify.js", "team.js"}
    # a script that sets its own timer again is a poll too: every named function given to setTimeout, with what it does
    again = {(path.name, *found) for path in STATIC.glob("*.js")
             for found in re.findall(r"setTimeout\((\w+), *(\w+)\)", path.read_text(encoding="utf-8"))}
    assert again == {
        ("app.js", "ask", "EVERY"),                                       # the cabinet of MIM: order_webmim_cabinet
        ("app.js", "ask", "250"), ("nav_search.js", "ask", "250"),        # after a letter typed in a search
        ("office_catalog.js", "load", "DELAY"), ("shop_v2.js", "load", "DELAY"), ("app.js", "save", "2000"),     # after a field changed
        ("notify.js", "tryRefresh", "WAIT"),                              # «Рабочее место» reloading itself: AUTO_RELOAD
        ("app.js", "run", "60"), ("app.js", "close", "150"), ("app.js", "go", "0"), ("messenger.js", "ok", "200"), ("team.js", "ok", "200")}
    with app.test_request_context("/orders/1/webmim/cabinet", method="POST"):
        assert not common.person_acts()
    notify = (STATIC / "notify.js").read_text(encoding="utf-8")
    assert common.AUTO_RELOAD + "=" in notify and notify.index("auto(true)") < notify.index("window.location.replace(url)")


STOPS = r"""
const fs = require("fs"), [file, before] = process.argv.slice(2), timers = {}, onDoc = {}, urls = [];
let ids = 0;
const el = (own) => new Proxy(Object.assign(function () {}, {own: own || {}}), {
  get: (t, k) => k in t.own ? t.own[k] : k === "length" ? 0 : k === Symbol.iterator ? [][Symbol.iterator] : k === Symbol.toPrimitive ? () => "" : k === "forEach" ? () => {} :
    k === "getAttribute" ? (n) => (t.own.attrs || {})[n] ?? null : k === "hasAttribute" ? (n) => n in (t.own.attrs || {}) : k === "querySelector" ? () => el() : k === "querySelectorAll" ? () => [] : el(),
  set: (t, k, v) => { t.own[k] = v; return true; }, apply: () => el()});
const page = {
  "app.js": {id: {"chats-live": el({dataset: {sig: "1", csrf: "t"}}), "chats-offline": el({dataset: {}})}},
  "bell.js": {id: {"bell-btn": el(), "bell-pop": el({hidden: true}), "bell-list": el(), "bell-badge": el(), "bell-close": el(), "bell": el()}},
  "notify.js": {},
  "team.js": {q: {"[data-team-chat]": el({attrs: {"data-team-chat": "1", "data-live": "1"}})}},
  "messenger.js": {q: {".page [data-msgr], #mg-chat [data-msgr]": el({attrs: {"data-msgr": "/m"}}),
    "[data-msgr-dock]": el({attrs: {"data-msgr-dock": "/m"}}), "[data-msgr-pop]": el({hidden: true})}},
}[file.split(/[\\/]/).pop()];
global.document = {addEventListener: (k, f) => (onDoc[k] = onDoc[k] || []).push(f), removeEventListener() {}, dispatchEvent() {}, querySelector: (s) => (page.q || {})[s] || null, querySelectorAll: () => [],
  getElementById: (i) => (page.id || {})[i] || null, createElement: () => el(), body: el(), documentElement: el(), hidden: false, visibilityState: "visible", cookie: "", title: "", currentScript: null, hasFocus: () => true};
global.window = global;
Object.assign(global, {addEventListener() {}, removeEventListener() {}, location: {href: "https://panel.example/x", pathname: "/x", hash: ""}, matchMedia: () => ({matches: false, addEventListener() {}}), scrollTo() {},
  localStorage: {getItem: () => null, setItem() {}, removeItem() {}}, sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}}, FormData: function () { this.append = () => {}; }, DOMParser: function () {},
  MutationObserver: function () { return {observe() {}}; },
  setInterval: (f) => { timers[++ids] = f; return ids; }, clearInterval: (i) => { delete timers[i]; }, setTimeout: () => 0, clearTimeout() {},
  fetch: (url) => { urls.push(url); return Promise.resolve({ok: true, status: 200, redirected: true, url: "https://panel.example/login?out=1", json: () => Promise.reject(new Error("html")), text: () => Promise.resolve("")}); }});
if (before) global.tiresSignedOut = true;
try { eval(fs.readFileSync(file, "utf8")); } catch (e) { if (!/app\.js$/.test(file)) throw e; }
const calm = () => new Promise((ok) => setImmediate(() => setImmediate(ok)));
(async () => {
  const had = Object.keys(timers).length;
  await calm();
  for (let i = 0; i < 5; i++) { for (const f of Object.values(timers)) { f(); await calm(); } }
  (onDoc.visibilitychange || []).forEach((f) => f());
  await calm();
  console.log(JSON.stringify({had, left: Object.keys(timers).length, asked: urls.length}));
})();
"""


@pytest.mark.parametrize("name", ["app.js", "bell.js", "messenger.js", "notify.js", "team.js"])
def test_a_poll_stops_for_good_once_the_sign_in_is_over(tmp_path, name):
    """Each question of a forgotten tab went on to /login, where nginx takes ten a minute from an address: the tabs kept people out."""
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    harness = tmp_path / "stops.js"
    harness.write_text(STOPS, encoding="utf-8")

    def run(*more):
        done = subprocess.run([node, str(harness), str(STATIC / name), *more], capture_output=True, text=True, timeout=30)
        assert done.returncode == 0, done.stderr[-800:]
        return json.loads(done.stdout.strip().splitlines()[-1])

    alone = run()
    assert alone["had"] >= 1 and alone["asked"] == 1 and alone["left"] == 0         # asked once, told to sign in, silent
    told = run("signed-out")
    assert told["asked"] == 0                                                       # another script of the page has learned it already
    if name != "messenger.js":
        assert told["left"] == 0


def test_the_page_of_a_point_reloading_itself_is_no_action(world):
    from tires_sync.panel import common
    app, _conn, _clock = world
    with app.test_request_context("/my-point", headers={"Cookie": "tires_auto=1"}):
        assert not common.person_acts()
    with app.test_request_context("/my-point"):
        assert common.person_acts()


def test_the_sign_ins_open_before_the_change_live_on_from_their_last_request(world):
    app, conn, clock = world
    client, _page = sign(app, "anna")
    conn.execute("INSERT INTO panel_session (sid, login, started, seen) VALUES ('old', 'anna', '2026-10-01T12:00:00', '2026-10-07T12:00:00')")
    conn.commit()
    with client.session_transaction() as session:                        # the cookie and the row the former code made
        session["sid"], session["seen"] = "old", "2026-10-07T12:00:00"
        session.pop("acted", None)
    clock[0] += timedelta(days=6)
    assert client.get("/alerts/feed").status_code == 200                 # a poll: «в сети», the last action stays where it was
    row = "SELECT seen, acted FROM panel_session WHERE sid = 'old'"
    assert conn.execute(row).fetchone() == ("2026-10-13T12:00:00", "2026-10-07T12:00:00")
    assert client.get("/chats").status_code == 200
    clock[0] += timedelta(days=6)
    assert client.get("/chats").status_code == 200


def test_a_session_without_a_mark_ends_too(world):
    app, _conn, clock = world
    client = app.test_client()
    login(client)                                                        # no sid: as before 2026-12-17
    assert client.get("/alerts/feed").status_code == 200
    clock[0] += timedelta(days=7, minutes=10)
    assert client.get("/").status_code == 302


def test_two_requests_of_one_tab_at_once_keep_the_word_why(world):
    app, _conn, clock = world
    client, _page = sign(app, "anna")
    client.get("/chats")
    with client.session_transaction() as session:
        same = dict(session)
    clock[0] += timedelta(days=8)
    assert client.get("/alerts/feed").status_code == 302
    with client.session_transaction() as session:                        # the other request went with the cookie of before
        session.clear()
        session.update(same)
    assert client.get("/chats").status_code == 302
    assert "без действий" in client.get("/login").get_data(as_text=True)


def test_a_button_of_a_tab_that_is_over_leads_to_the_sign_in_not_to_a_bare_error(world):
    app, _conn, clock = world
    client = owner_in(app)
    tok = token_of(client)
    clock[0] += timedelta(days=8)
    client.get("/alerts/feed")
    answer = post(client, "/users/main-name", tok, name="Х")
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/login")
    client.get("/login")
    assert client.post("/login", data={"login": "", "password": "pw"}).status_code == 400          # the sign-in form still needs its token


@pytest.mark.parametrize("headers", [{}, {"X-Requested-With": "fetch"}])
@pytest.mark.parametrize("url", ["/users/main-name", "/chats/refresh", "/login"])
def test_a_form_sent_without_any_cookie_is_told_to_sign_in(world, url, headers):
    """The cookie is gone (the laptop slept for weeks): no bare «400 Bad Request»; the scripts know the redirect to /login."""
    app, conn, _clock = world
    client = app.test_client()
    answer = client.post(url, data={"csrf": "of-that-time", "name": "Х"}, headers=headers)
    assert answer.status_code == 302 and answer.headers["Location"].endswith("/login?out=1")
    assert "Set-Cookie" not in answer.headers                              # a form of another site never replaces the session of the person
    assert "Вход завершён. Войдите снова — и повторите действие." in client.get("/login?out=1").get_data(as_text=True)
    assert users.main_name(conn) != "Х"


def test_a_wrong_token_of_a_signed_in_person_is_still_refused(world):
    app, _conn, _clock = world
    client = owner_in(app)
    token_of(client)
    assert client.post("/users/main-name", data={"csrf": "wrong", "name": "Х"}).status_code == 400
    assert app.test_client().post("/no-such-page", data={}).status_code == 400


def test_the_scripts_say_the_sign_in_is_over_not_the_connection():
    for name in ("app.js", "bell.js", "messenger.js", "team.js", "templates.js"):
        assert re.search("[Вв]ход завершён: обновите страницу и войдите снова", (STATIC / name).read_text(encoding="utf-8")), name


def test_a_session_that_is_over_leaves_the_list_of_open_ones(world):
    app, conn, _clock = world
    sign(app, "anna")
    assert len(users_admin.sessions(conn, "anna", "2026-10-14T11:00:00")) == 1
    assert users_admin.sessions(conn, "anna", "2026-10-14T13:00:00") == []


# ---- the settings ------------------------------------------------------------------------------------------------------------------------

def test_the_owner_changes_the_term_with_a_journal_and_it_works_at_once(world):
    app, conn, clock = world
    owner, anna = owner_in(app), sign(app, "anna")[0]
    page = owner.get("/users/security").get_data(as_text=True)
    assert "Сколько держать вход открытым" in page and "Если человек не открывал панель столько дней, она попросит войти снова" in page
    saved = post(owner, "/users/security/save", token_of(owner), group="idle", days="2")
    assert saved.status_code == 302 and saved.headers["Location"].endswith("/users/security")
    page = owner.get("/users/security").get_data(as_text=True)
    assert 'name="days" required min="1" max="90" value="2"' in page and "Вход открыт без действий, дней: 7 → 2" in page
    [(who, detail)] = conn.execute("SELECT author, detail FROM audit WHERE action = 'login_policy'").fetchall()
    assert who == "owner" and json.loads(detail) == {"changes": [{"key": "days", "from": 7, "to": 2}]}
    assert "Вход открыт без действий, дней: 7 → 2" in owner.get("/history").get_data(as_text=True)
    clock[0] += timedelta(days=2, minutes=10)
    assert anna.get("/chats").status_code == 302
    assert "прошло 2 дня без действий" in anna.get("/login").get_data(as_text=True)


@pytest.mark.parametrize("group, data", [("idle", {"days": "0"}), ("idle", {"days": "91"}), ("idle", {"days": "семь"}), ("idle", {}), ("other", {"days": "9"}),
                                         ("limits", {"pair": "12", "login": "10", "address": "20", "minutes": "15"}),
                                         ("limits", {"pair": "5", "login": "10", "address": "20", "minutes": "0"})])
def test_a_bad_number_changes_nothing(world, group, data):
    app, conn, _clock = world
    owner = owner_in(app)
    post(owner, "/users/security/save", token_of(owner), group=group, **data)
    assert store.get_state(conn, "login_policy") is None
    assert "flash--err" in owner.get("/users/security").get_data(as_text=True)


@pytest.mark.parametrize("role", ["partner", "chats", "viewer"])
def test_only_the_owner_changes_them(world, role):
    app, conn, _clock = world
    users.add_user(conn, "vera", PASSWORD, "2026-10-07T10:00:00", role=role)
    client, _page = sign(app, "vera")
    assert post(client, "/users/security/save", token_of(client), group="idle", days="30").status_code == 403
    page = client.get("/users/security")
    assert page.status_code in (200, 403) and "/users/security/save" not in page.get_data(as_text=True)


# ---- wrong passwords ---------------------------------------------------------------------------------------------------------------------

def test_five_mistakes_close_the_address_for_this_login_only(world):
    app, _conn, clock = world
    for _ in range(5):
        assert sign(app, "anna", "неверный-пароль")[1].status_code == 401
    closed = sign(app, "anna")[1]
    assert closed.status_code == 429 and "Слишком много попыток" in closed.get_data(as_text=True)
    assert sign(app, "boris")[1].status_code == 302                      # another person of the same address
    assert sign(app, "", "pw")[1].status_code == 302
    assert sign(app, "anna", address="203.0.113.77")[1].status_code == 302
    clock[0] += timedelta(minutes=15, seconds=1)
    assert sign(app, "anna")[1].status_code == 302


def test_guessing_many_logins_closes_the_address(world):
    app, _conn, _clock = world
    for n in range(20):
        assert sign(app, "nobody%d" % n, "неверный-пароль")[1].status_code == 401
    assert sign(app, "boris")[1].status_code == 429
    assert sign(app, "boris", address="203.0.113.77")[1].status_code == 302


@pytest.mark.parametrize("name, password", [("", "pw"), ("anna", PASSWORD)])
def test_guessing_one_login_from_many_addresses_closes_it_for_strangers_only(world, name, password):
    app, _conn, clock = world
    assert sign(app, name, password, address="198.51.100.1")[1].status_code == 302      # the person's own address
    clock[0] += timedelta(days=29)
    for n in range(10):
        assert sign(app, name, "неверный-пароль", address="203.0.113.%d" % (100 + n))[1].status_code == 401
    first = sign(app, name, "неверный-пароль", address="203.0.113.200")[1]                # one try of a new address: read, wrong...
    again = sign(app, name, password, address="203.0.113.200")[1]                         # ...and no more, right or not, with the same words
    assert (first.status_code, again.status_code) == (429, 429)
    words = "Слишком много попыток. Подождите 15 минут или войдите с устройства, с которого уже входили."
    assert words in first.get_data(as_text=True) and words in again.get_data(as_text=True)
    assert sign(app, name, password, address="198.51.100.1")[1].status_code == 302
    clock[0] += timedelta(minutes=15, seconds=1)
    assert sign(app, name, password, address="203.0.113.200")[1].status_code == 302       # what was turned away does not prolong it


def hour_of_guessing(app, clock, name, addresses=4):
    """An hour of guessing: every minute each of the addresses sends a wrong password."""
    guessers = [app.test_client() for _ in range(addresses)]
    tokens = [csrf_of(c) for c in guessers]
    for _minute in range(60):
        clock[0] += timedelta(minutes=1)
        for n, (client, tok) in enumerate(zip(guessers, tokens)):
            client.post("/login", data={"csrf": tok, "login": name, "password": "неверный-пароль"},
                        headers={"X-Forwarded-For": "203.0.113.%d" % (100 + n)})


@pytest.mark.parametrize("name, password", [("", "pw"), ("anna", PASSWORD)])
def test_the_person_signs_in_from_a_new_address_while_the_guessing_goes_on(world, name, password):
    app, conn, clock = world
    hour_of_guessing(app, clock, name)
    assert store.count_login_failures(conn, None, (clock[0] - timedelta(minutes=15)).isoformat(), name or "owner") >= 10
    for n in range(3):                                                    # three new phones, each at its first go
        assert sign(app, name, password, address="192.0.2.%d" % (n + 1))[1].status_code == 302
    left = conn.execute("SELECT COUNT(*) FROM login_attempt WHERE ip LIKE '192.0.2.%'").fetchone()[0]
    assert left == 0                                                      # the right password is no failure


def test_a_known_device_signs_in_whatever_the_guessing(world):
    app, _conn, clock = world
    phone, page = sign(app, "anna", address="198.51.100.1")
    cookie = next(c for c in page.headers.getlist("Set-Cookie") if c.startswith("tires_device="))
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Max-Age=15552000" in cookie
    marks = URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="tires-device").loads(cookie.split("=", 1)[1].split(";")[0])
    assert len(marks) == 1 and re.fullmatch("[0-9a-f]{64}", marks[0])     # no login to read in it
    client, _page = sign(app, "boris", address="198.51.100.1", client=phone)            # a shared computer: both are known
    hour_of_guessing(app, clock, "anna")
    assert sign(app, "anna", "неверный-пароль", "192.0.2.9", client)[1].status_code == 401     # a slip of the finger...
    assert sign(app, "anna", PASSWORD, "192.0.2.9", client)[1].status_code == 302              # ...and in, from any address
    for _ in range(4):
        sign(app, "anna", "неверный-пароль", "192.0.2.9", client)
    assert sign(app, "anna", PASSWORD, "192.0.2.9", client)[1].status_code == 429              # the limit of the pair stays


def test_the_cookie_of_a_device_is_of_its_login_and_cannot_be_made_up(world):
    app, _conn, clock = world
    boris, _page = sign(app, "boris", address="198.51.100.1")
    forged = app.test_client()
    forged.set_cookie("tires_device", '["anna"]')
    hour_of_guessing(app, clock, "anna")
    for n, client in enumerate((boris, forged)):
        assert sign(app, "anna", "неверный-пароль", "192.0.2.%d" % (n + 1), client)[1].status_code == 429
        assert sign(app, "anna", PASSWORD, "192.0.2.%d" % (n + 1), client)[1].status_code == 429
    assert forged.get("/chats").status_code == 302                        # and it signs nobody in


def test_many_addresses_get_one_password_each(world):
    app, conn, _clock = world
    for n in range(10):
        sign(app, "anna", "неверный-пароль", address="203.0.113.%d" % (100 + n))
    for n in range(5):
        for _ in range(4):
            assert sign(app, "anna", "неверный-пароль", address="192.0.2.%d" % (n + 1))[1].status_code == 429
    read = conn.execute("SELECT COUNT(*) FROM login_attempt WHERE ip LIKE '192.0.2.%' AND refused = 0").fetchone()[0]
    assert read == 5
    at = "2026-10-07T12:00:00"
    assert store.claim_login_try(conn, "192.0.2.77", at, "anna", at) and store.claim_login_try(conn, "192.0.2.77", at, "anna", at) is None


def test_an_address_of_long_ago_is_a_stranger(world):
    app, _conn, clock = world
    assert sign(app, "anna", address="198.51.100.1")[1].status_code == 302
    clock[0] += timedelta(days=31)
    for n in range(10):
        sign(app, "anna", "неверный-пароль", address="203.0.113.%d" % (100 + n))
    sign(app, "anna", "неверный-пароль", address="198.51.100.1")                          # its one try
    assert sign(app, "anna", address="198.51.100.1")[1].status_code == 429


def test_the_answer_does_not_tell_whether_the_login_exists(world):
    app, _conn, _clock = world

    def answers(name):
        pages = [sign(app, name, "неверный-пароль", address="203.0.113.%d" % (100 + n))[1] for n in range(12)]
        return [(p.status_code, re.sub(r'value="[0-9a-f]+"', "", p.get_data(as_text=True))) for p in pages]
    real = answers("anna")
    assert [code for code, _text in real] == [401] * 10 + [429] * 2 and answers("nobody") == real


def test_the_limits_come_from_the_settings(world):
    app, _conn, _clock = world
    owner = owner_in(app)
    post(owner, "/users/security/save", token_of(owner), group="limits", pair="3", login="4", address="6", minutes="30")
    for _ in range(3):
        assert sign(app, "anna", "неверный-пароль")[1].status_code == 401
    assert sign(app, "anna")[1].status_code == 429
    sign(app, "anna", "неверный-пароль", address="203.0.113.77")
    assert sign(app, "anna", "неверный-пароль", address="203.0.113.78")[1].status_code == 429     # the fifth: over «4 to one login»
    assert sign(app, "anna", address="203.0.113.78")[1].status_code == 429


# ---- nothing stays in the browser ----------------------------------------------------------------------------------------------------------

def test_a_page_of_a_signed_in_person_is_never_kept(world):
    app, _conn, _clock = world
    owner = owner_in(app)
    for url in ("/", "/orders", "/users", "/no-such-page"):
        assert owner.get(url).headers["Cache-Control"] == "private, no-store", url
    static = owner.get("/static/app.js")
    assert "no-store" not in static.headers.get("Cache-Control", "") and "Set-Cookie" not in static.headers
    assert app.test_client().get("/login").headers.get("Cache-Control") is None
