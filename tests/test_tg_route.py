"""The way to Telegram (tg_route.py, «Подключения → Боты → Связь с Telegram», 2026-12-09): a relay instead of api.telegram.org and/or an
HTTP(S) proxy, kept encrypted; the bot and the notifications (notify.py) both go along it; SOCKS refused; an empty field keeps, «Убрать»
removes; the journal never has the values; the page shows the hosts only; «Проверить связь». Synthetic addresses only; nothing leaves."""
from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet

from tires_sync import bot_telegram, notify, store, tg_route
from tires_sync.secretbox import SecretBox
from tires_sync.transport import urllib_transport

RELAY = "https://relay-test.example.com/secret-path"
PROXY = "http://" + ":".join(("user", "pw-test")) + "@proxy.example.com:3128"     # built: no credential-looking literal
TOKEN = "123456789:" + "A" * 35


class Fake:
    def __init__(self):
        self.urls = []
        self.headers = []

    def __call__(self, method, url, headers, body):
        self.urls.append(url)
        self.headers.append(dict(headers))
        result = [] if "/getUpdates" in url else {"username": "route_test_bot"}
        return 200, {}, json.dumps({"ok": True, "result": result}).encode("utf-8")


@pytest.fixture
def base(tmp_path):
    box = SecretBox(Fernet.generate_key())
    db = tmp_path / "t.db"
    conn = store.connect(db)
    tg_route.bind(db, lambda: box)
    yield conn, box
    tg_route.bind(None, lambda: None)
    conn.close()


def test_the_values_are_checked():
    assert tg_route.clean_base(" https://relay-test.example.com/x/ ") == "https://relay-test.example.com/x"
    assert tg_route.clean_base("https://api.telegram.org") == "" and tg_route.clean_base("") == ""
    for bad in ("http://relay-test.example.com", "https://relay-test.example.com/?a=1", "https://" + "u:p" + "@relay-test.example.com", "relay"):
        with pytest.raises(ValueError):
            tg_route.clean_base(bad)
    assert tg_route.clean_proxy(PROXY) == PROXY
    with pytest.raises(ValueError, match="SOCKS"):
        tg_route.clean_proxy("socks5://proxy.example.com:1080")
    for bad in ("https://proxy.example.com:8443", "http://proxy.example.com", "ftp://proxy.example.com:21", "http://proxy.example.com:3128/x"):
        with pytest.raises(ValueError):
            tg_route.clean_proxy(bad)


def test_save_keeps_clears_and_never_journals_the_values(base):
    conn, box = base
    tg_route.save(conn, box, RELAY, PROXY, "2026-12-09T10:00:00", "owner")
    assert tg_route.settings(conn, box) == {"base": RELAY, "proxy": PROXY}
    raw = json.dumps(conn.execute("SELECT ciphertext FROM secret WHERE kind = 'tg_route'").fetchall())
    assert "relay-test" not in raw and "pw-test" not in raw                       # encrypted
    tg_route.save(conn, box, None, None, "2026-12-09T10:01:00", "owner")               # empty fields: kept
    assert tg_route.settings(conn, box) == {"base": RELAY, "proxy": PROXY}
    tg_route.save(conn, box, None, "", "2026-12-09T10:02:00", "owner")                 # «Убрать прокси»
    assert tg_route.settings(conn, box) == {"base": RELAY, "proxy": ""}
    audit = json.dumps(conn.execute("SELECT detail FROM audit WHERE action = 'tg_route'").fetchall(), ensure_ascii=False)
    assert "relay-test" not in audit and "pw-test" not in audit and "proxy" in audit


def test_the_bot_and_the_notifications_go_through_the_relay(base):
    conn, box = base
    fake = Fake()
    notify.send_message(TOKEN, "42", "проверка", http=fake)
    assert fake.urls[-1] == "https://api.telegram.org/bot%s/sendMessage" % TOKEN       # nothing set: directly, as before
    tg_route.save(conn, box, RELAY, None, "2026-12-09T10:00:00", "owner")
    notify.send_message(TOKEN, "42", "проверка", http=fake)
    assert fake.urls[-1] == RELAY + "/bot%s/sendMessage" % TOKEN
    bot_telegram.call(fake, TOKEN, "getMe")
    assert fake.urls[-1] == RELAY + "/bot%s/getMe" % TOKEN


def test_the_proxy_is_used_by_the_real_transport_only(base, monkeypatch):
    conn, box = base
    tg_route.save(conn, box, None, PROXY, "2026-12-09T10:00:00", "owner")
    seen = []
    monkeypatch.setattr(tg_route, "_proxied", lambda proxy: (lambda m, u, h, b: seen.append((proxy, u)) or (200, {}, b'{"ok": true}')))
    tg_route.call(urllib_transport, "POST", "bot%s/sendMessage" % TOKEN, {}, b"{}")
    assert seen == [(PROXY, "https://api.telegram.org/bot%s/sendMessage" % TOKEN)]
    fake = Fake()
    tg_route.call(fake, "POST", "bot%s/getMe" % TOKEN, {}, b"{}")                      # a test's transport: kept
    assert len(seen) == 1 and fake.urls


def test_the_page_saves_shows_hosts_only_and_checks(tmp_path):
    from test_bot import world
    w = world(tmp_path)
    tg_route.bind(w["app"].config["DB_PATH"], lambda: w["app"].config["SECRET_BOX"])
    try:
        r = w["owner"].post("/connections/bots/telegram/route", data={"csrf": "tok", "base": "socks5://proxy.example.com:1080"})
        assert r.status_code == 302 and tg_route.settings(w["conn"], w["app"].config["SECRET_BOX"])["base"] == ""
        w["owner"].post("/connections/bots/telegram/route", data={"csrf": "tok", "base": RELAY, "proxy": PROXY})
        page = w["owner"].get("/connections/bots").get_data(as_text=True)
        assert "relay-test.example.com" in page and "secret-path" not in page and "pw-test" not in page and "Cloudflare" in page
        w["owner"].post("/connections/bots/telegram/token", data={"csrf": "tok", "token": TOKEN})
        tg_route._cache = (10 ** 9, {"base": "", "proxy": ""})        # another worker still holds «напрямую»: the check reads anew
        seen = Fake()
        w["app"].config["BOT_HTTP"] = seen
        w["owner"].post("/connections/bots/telegram/check", data={"csrf": "tok"})
        assert seen.urls == [RELAY + "/bot%s/getMe" % TOKEN] and "Telegram отвечает" in w["owner"].get("/connections/bots").get_data(as_text=True)
        w["owner"].post("/connections/bots/telegram/route", data={"csrf": "tok", "clear_base": "1", "clear_proxy": "1"})
        assert tg_route.settings(w["conn"], w["app"].config["SECRET_BOX"]) == {"base": "", "proxy": ""}
    finally:
        tg_route.bind(None, lambda: None)


def test_every_call_has_its_own_user_agent_and_the_relay_no_double_slash(base):
    """Cloudflare refuses «Python-urllib/3.x» (403); a relay saved with «/» at the end gave «//bot…» (404)."""
    conn, box = base
    tg_route.save(conn, box, "https://relay-test.example.com/", None, "2026-12-09T10:00:00", "owner")
    assert tg_route.settings(conn, box)["base"] == "https://relay-test.example.com"
    fake = Fake()
    notify.send_message(TOKEN, "42", "проверка", http=fake)
    bot_telegram.call(fake, TOKEN, "getMe")
    notify.read_inbox(TOKEN, "42", http=fake)
    assert all(u.startswith("https://relay-test.example.com/bot") and "//bot" not in u for u in fake.urls)
    assert fake.headers and all(h.get("User-Agent") == tg_route.USER_AGENT for h in fake.headers)
    assert tg_route.url("bot1/getMe", {"base": "https://relay-test.example.com//", "proxy": ""}) == "https://relay-test.example.com/bot1/getMe"
