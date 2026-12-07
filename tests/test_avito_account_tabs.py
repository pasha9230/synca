"""«Подключения → Авито → аккаунт» in tabs (the owner 2026-12-04): only the blocks moved. Every form posts to the same address with the
same fields, the values on the page are the same, every block is in a tab, a link to a block (#stock after «Сохранить») still finds it."""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser

from panel_helpers import login, make_app
from tires_sync import connections, store, users

NOW = "2026-10-07T12:00:00"

# The forms of the page before the tabs (master 2026-12-04, conn_account.html + _addresses_form.html, an account without addresses):
# address -> the names of its fields, each with its value as the page showed it. A change here is a change of what the page sends.
BEFORE = {
    "/accounts/1/addresses": None,                                        # the addresses form: its own tests (test_panel_addresses)
    "/accounts/1/addresses/split": [("csrf", "tok"), ("on", "1")],        # «Не повторять адрес на других аккаунтах» (2026-12-05): new on «Адреса»
    "/connections/accounts": [("csrf", "tok"), ("name", "")],
    "/connections/accounts/1/brand-pricing": [("brands", ""), ("csrf", "tok")],
    "/connections/accounts/1/brands/preview": None,                       # «Бренды» (2026-12-07): new tab, checkboxes checked below by name
    "/connections/accounts/1/contact-name": [("contact_name", ""), ("csrf", "tok")],
    "/connections/accounts/1/exclude-types": None,                        # checkboxes: checked below by name
    "/connections/accounts/1/keys": [("client_id", ""), ("client_secret", ""), ("csrf", "tok")],
    "/connections/accounts/1/modes": None,
    "/connections/accounts/1/own-photos": [("csrf", "tok"), ("on", "0")],
    "/connections/accounts/1/photo-base": [("base", ""), ("csrf", "tok")],
    "/connections/accounts/1/photo-style": [("border", ""), ("corner", "bottom-right"), ("crop", ""), ("csrf", "tok"), ("label", ""), ("quality", "")],
    "/connections/accounts/1/price-push": None,
    "/connections/accounts/1/pricing": [("csrf", "tok"), ("delta", "0.0"), ("min_stock", "")],
    "/connections/accounts/1/problems-to": [("csrf", "tok"), ("problems_to", "")],
    "/connections/accounts/1/responsible": [("csrf", "tok"), ("responsible", "")],
    "/connections/accounts/1/sheet-label": [("csrf", "tok"), ("sheet_label", "")],
    "/connections/accounts/1/stock": None,
    "/connections/accounts/1/title": [("csrf", "tok"), ("template", "")],
}
NAMES = {                                                                 # the forms with radios/checkboxes: the names of their fields
    "/connections/accounts/1/exclude-types": {"csrf", "exclude_types"},
    "/connections/accounts/1/brands/preview": {"csrf", "on"},
    "/connections/accounts/1/modes": {"csrf", "feed_enabled", "chats_enabled", "chats_send"},
    "/connections/accounts/1/price-push": {"csrf", "mode"},
    "/connections/accounts/1/stock": {"csrf", "mode", "codes", "cap", "steps", "exclude"},
}
BLOCKS = {"exclude-types": "ads", "responsible": "main", "problems-to": "main", "contact-name": "ads", "sheet-label": "main",
          "phones": "conn", "own-photos": "ads", "stock": "stock", "price-push": "price"}


class Forms(HTMLParser):
    """The forms of a page: action -> [(name, value)] as a browser would send them unchanged (selects: the selected option)."""

    def __init__(self):
        super().__init__()
        self.forms, self.action, self.select, self.textarea = {}, None, None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.action = a.get("action")
            self.forms.setdefault(self.action, [])
        elif self.action is None:
            return
        elif tag == "input" and a.get("name") and a.get("type") not in ("checkbox", "radio") or tag == "input" and "checked" in a and a.get("name"):
            self.forms[self.action].append((a["name"], a.get("value", "")))
        elif tag == "input" and a.get("name"):
            self.forms[self.action].append((a["name"], None))           # an unchecked box: its name only
        elif tag == "select":
            self.select = [a.get("name"), None, None]
        elif tag == "option" and self.select is not None:
            if self.select[2] is None:
                self.select[2] = a.get("value", "")
            if "selected" in a:
                self.select[1] = a.get("value", "")
        elif tag == "textarea":
            self.textarea = [a.get("name"), ""]

    def handle_data(self, data):
        if self.textarea is not None:
            self.textarea[1] += data

    def handle_endtag(self, tag):
        if tag == "form":
            self.action = None
        elif tag == "select" and self.select is not None:
            if self.action is not None:
                self.forms[self.action].append((self.select[0], self.select[1] if self.select[1] is not None else self.select[2]))
            self.select = None
        elif tag == "textarea" and self.textarea is not None:
            if self.action is not None:
                self.forms[self.action].append((self.textarea[0], self.textarea[1].strip()))
            self.textarea = None


def forms_of(html):
    parser = Forms()
    parser.feed(html)
    return {action: fields for action, fields in parser.forms.items()            # the forms of the account (not the menu's: logout, tour)
            if action and (action.startswith("/connections/accounts") or action.startswith("/accounts/1/"))}


def setup(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    conn.commit()
    client = app.test_client()
    login(client)
    return app, conn, client


def test_every_form_posts_to_the_same_address_with_the_same_fields_and_values(tmp_path):
    app, conn, client = setup(tmp_path)
    page = client.get("/connections/avito/1").get_data(as_text=True)
    forms = forms_of(page)
    assert set(forms) == set(BEFORE)
    for action, fields in BEFORE.items():
        if fields is not None:
            assert sorted((n, v) for n, v in forms[action] if v is not None) == fields, action
    for action, names in NAMES.items():
        assert {n for n, _ in forms[action]} == names, action
    assert 'formaction="/connections/accounts/1/check"' in page                     # «Проверить подключение» of the keys form
    assert 'href="/connections/accounts/1/live"' in page and 'href="/accounts/1/description"' in page


def test_each_form_saves_as_before(tmp_path):
    app, conn, client = setup(tmp_path)
    page = client.get("/connections/avito/1").get_data(as_text=True)
    for action, fields in forms_of(page).items():
        if action in ("/connections/accounts", "/accounts/1/addresses"):           # a new account; the addresses: their own tests
            continue
        data = {}
        for name, value in fields:
            if value is not None:
                data.setdefault(name, value)
        if action.endswith("/keys"):
            data.update(client_id="", client_secret="")                               # empty: the keys stay as they are
        reply = client.post(action, data=data)
        if action.endswith("/brands/preview"):                                         # «Бренды»: a window «было → станет», nothing saved yet
            assert reply.status_code in (200, 302) and not conn.execute("SELECT 1 FROM account_brand_off").fetchone(), action
            continue
        assert reply.status_code == 302, action
        assert reply.headers["Location"].startswith("/connections/avito/1") or reply.headers["Location"].startswith("/accounts/1/"), action
    after = forms_of(client.get("/connections/avito/1").get_data(as_text=True))
    assert after["/connections/accounts/1/pricing"] == forms_of(page)["/connections/accounts/1/pricing"]    # saved unchanged: the same values
    assert connections.get_contact_name(conn, 1) == "" and connections.get_sheet_label(conn, 1) == ""


def test_the_tabs_and_every_block_in_its_tab(tmp_path):
    app, conn, client = setup(tmp_path)
    page = client.get("/connections/avito/1").get_data(as_text=True)
    tabs = re.findall(r'data-acc-tab="([a-z]+)"', page)
    assert tabs == ["main", "ads", "brands", "addr", "price", "stock", "conn"]     # «Бренды» (2026-12-07): new
    panes = {m.group(1): m.start() for m in re.finditer(r'<div class="acc-pane" id="pane-([a-z]+)"', page)}
    assert list(panes) == tabs
    order = sorted(panes.items(), key=lambda kv: kv[1])

    def pane_of(pos):
        return [name for name, start in order if start < pos][-1]

    for block, tab in BLOCKS.items():
        assert pane_of(page.index('id="%s"' % block)) == tab, block
    assert pane_of(page.index("/accounts/1/addresses")) == "addr"
    add = page.index('<section class="card" id="add">')
    assert add > max(panes.values()) and page.rindex("</div>", 0, add) > page.rindex('class="acc-pane"', 0, add)   # «Добавить аккаунт»: under all the tabs
    assert '<details class="acc-fold" id="price-push-fold">' in page and '<details class="acc-fold" id="photo-more">' in page
    assert "avito_account.js" in page and "data-acc-search" in page


def test_the_top_card_shows_the_last_report_of_avito(tmp_path):
    app, conn, client = setup(tmp_path)
    assert "отчёта ещё нет" in client.get("/connections/avito/1").get_data(as_text=True)
    store.set_state(conn, "avito_report:1", json.dumps({"at": "2026-12-04T08:00:00", "counts": {"active": 120, "blocked": 4}, "total": 124,
                                                        "groups": [{"text": "аванс", "kind": "payment", "count": 1, "examples": []},
                                                                   {"text": "ошибка", "kind": "error", "count": 3, "examples": []}]}))
    conn.commit()
    page = client.get("/connections/avito/1").get_data(as_text=True)
    assert re.search(r"04\.12(\.2026)? 08:00 МСК", page) and "активно 120 из 124" in page and "не принято 3" in page and "ждут аванса 1" in page
    assert "ещё не проверялось" in page and "не добавлены" in page


def test_the_partner_sees_the_tabs_and_every_form_read_only(tmp_path):
    app, conn, client = setup(tmp_path)
    users.add_user(conn, "partner1", "длинный-пароль-1", NOW, role="partner")        # «Настройка»: смотреть, не менять
    conn.commit()
    other = app.test_client()
    with other.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "partner1", store.get_session_epoch(conn, "partner1"), "tok"
    reply = other.get("/connections/avito/1")
    assert reply.status_code == 200
    page = reply.get_data(as_text=True)
    tabs = page.split("data-acc-page", 1)[1].split('id="add"', 1)[0]
    assert "data-acc-tabs" in page and 'method="post"' not in tabs and tabs.count('<fieldset disabled class="ro-form"') >= 15
    assert 'id="feed-url"' not in page                                                   # the feed address: with the right «connections» only
