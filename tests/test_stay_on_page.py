"""After an action the page stays where it was (panel/stay.py; the owner 2026-12-25: «Удалить» in the card of a B2B client opened from
«Пользователи → Клиенты B2B» went to «Пользователи» without the tab — «исключи подобное» everywhere) and a deleted B2B client is gone
from the lists of now (B2B, «Программы», KPI), its past money untouched.

1. the rule itself: the tab, the filters, the search, the page of the list come back; one-off keys never; the route's own choice wins;
2. the card → the list it was opened from (the case of the owner);
3. EVERY form of every page of the crawl base (tests/test_all_pages_no_500.py): a redirect back to the same page keeps the view;
4. a deleted B2B client is in no list of now."""
from __future__ import annotations

import pytest

from panel_helpers import login, make_app
from tires_sync import b2b_kpi, b2b_program, store, users, users_admin

NOW = "2026-10-07T12:00:00"
PASSWORD = "длинный-пароль-1"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def owner_client(app):
    client = app.test_client()
    login(client)
    return client


def _client(conn, login_, name):
    users.add_user(conn, login_, PASSWORD, NOW, role="client", display_name=name)
    conn.execute("INSERT INTO b2b_client (login) VALUES (?)", (login_,))
    conn.commit()


# --------------------------------------------------------------------------------------------------------------------------------------
# 1–2. the rule and the case of the owner
# --------------------------------------------------------------------------------------------------------------------------------------

def test_delete_in_the_card_goes_back_to_the_tab_the_card_was_opened_from(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    _client(conn, "shop1", "Шиномонтаж Один")
    owner = owner_client(app)
    assert owner.get("/users?tab=clients").status_code == 200
    assert owner.get("/users/u/shop1", headers={"Referer": "http://localhost/users?tab=clients"}).status_code == 200
    r = owner.post("/users/shop1/delete", data={"csrf": "tok", "heir": "owner"}, headers={"Referer": "http://localhost/users/u/shop1"})
    assert users_admin.deleted_at(conn, "shop1")
    assert r.status_code == 302 and r.headers["Location"].endswith("/users?tab=clients"), r.headers["Location"]


def test_the_view_of_the_same_page_comes_back_one_off_keys_never_and_the_routes_choice_wins(tmp_path):
    app = make_app(tmp_path)
    from tires_sync.panel import stay
    ref = "http://localhost/users?tab=clients&q=%D0%B8%D0%B2%D0%B0%D0%BD&page=3&edit=7#row-5"
    with app.test_request_context("/x", method="POST", headers={"Referer": ref}):
        assert stay.with_view("/users") == "/users?tab=clients&q=%D0%B8%D0%B2%D0%B0%D0%BD&page=3"     # no «edit» (an open editor)
        assert stay.with_view("/users#levels") == "/users?tab=clients&q=%D0%B8%D0%B2%D0%B0%D0%BD&page=3#levels"
        assert stay.with_view("/users?tab=clients") == "/users?tab=clients&q=%D0%B8%D0%B2%D0%B0%D0%BD&page=3"
        assert stay.with_view("/users?tab=deleted") == "/users?tab=deleted"             # another tab chosen by the route: its own
        assert stay.with_view("/users?ok=1") == "/users?ok=1&tab=clients&q=%D0%B8%D0%B2%D0%B0%D0%BD&page=3"
        assert stay.with_view("/orders") == "/orders"                                   # another page: nothing of this one
        assert stay.with_view("https://example.com/users") == "https://example.com/users"
        assert stay.with_view("/login") == "/login"
    with app.test_request_context("/x", method="POST", headers={"Referer": "https://example.com/users?tab=clients"}):
        assert stay.with_view("/users") == "/users"                                     # a Referer of another host: nothing


def test_a_scripts_request_and_a_guest_are_never_touched(tmp_path):
    app = make_app(tmp_path)
    owner = owner_client(app)
    ref = {"Referer": "http://localhost/users?tab=clients"}
    r = owner.post("/users/nobody/delete", data={"csrf": "tok"}, headers=dict(ref, **{"X-Requested-With": "fetch"}))
    assert "tab=clients" not in r.headers.get("Location", "")
    guest = app.test_client()
    r = guest.post("/users/nobody/delete", data={"csrf": "tok"}, headers=ref)
    assert "tab=clients" not in r.headers.get("Location", "")


def test_the_trail_keeps_only_the_view_and_forgets_a_bare_page(tmp_path):
    app = make_app(tmp_path)
    owner = owner_client(app)
    owner.get("/users?tab=clients&edit=3")
    with owner.session_transaction() as session:
        assert session["stay"]["/users"] == "tab=clients"
    owner.get("/users?tab=staff", headers={"Referer": "http://localhost/users?tab=clients"})
    with owner.session_transaction() as session:
        assert session["stay"]["/users"] == "tab=staff"


# --------------------------------------------------------------------------------------------------------------------------------------
# 3. every form of the crawl base
# --------------------------------------------------------------------------------------------------------------------------------------

PROBE = ("q", "zzstay")


@pytest.mark.parametrize("role", ["owner", "point", "client"])
def test_every_form_sent_from_a_page_comes_back_to_its_view(role, request):
    """Each form of each page of the role, sent as is with the page's address + a search («q») as the Referer: a redirect back to the same
    page keeps the search (and the page's own tab/filters), unless the route chose another value of one of them itself."""
    from urllib.parse import parse_qsl, urlsplit

    from test_all_pages_no_500 import client_of
    from test_forms_keep_values import Base, page_forms, payload, target
    app, ids = request.getfixturevalue("world")
    found = page_forms(app, role, ids)
    base = Base(app.config["DB_PATH"])
    back, lost = 0, []
    try:
        for (akey, _names), (url, form) in sorted(found.items()):
            page = urlsplit(url)
            if any(k == PROBE[0] for k, _ in parse_qsl(page.query)):
                continue
            ref = "http://localhost" + page.path + "?" + "&".join(filter(None, [page.query, "%s=%s" % PROBE]))
            base.restore()
            client = client_of(app, role, ids)
            try:
                r = client.post(target(form, url), data=payload(form, form["fields"]), headers={"Referer": ref})
            except Exception:                                   # tests/test_forms_keep_values.py reports a form that falls
                continue
            if r.status_code not in (301, 302, 303):
                continue
            where = urlsplit(r.headers.get("Location", ""))
            if where.netloc not in ("", "localhost") or where.path != page.path:
                continue
            got = parse_qsl(where.query, keep_blank_values=True)
            if any(k in dict(parse_qsl(page.query)) and dict(parse_qsl(page.query))[k] != v for k, v in got):
                continue                                        # the route chose another tab / filter: its own view
            back += 1
            marks = [str(f["value"] or "") for f in form["fields"] if f["name"] in ("next", "back", "return_to") and f["value"]]
            if any(not m.startswith("/") for m in marks):     # a word the route reads («main», «duplicates»): its own way back
                continue
            own = [m for m in marks if "?" in m]
            if own:                                             # the form carries the page's own view (rendered from `url`): that view
                if not set(parse_qsl(page.query)) <= set(got):
                    lost.append("%s (from %s) → %s" % (akey, url, r.headers.get("Location")))
                continue
            if PROBE not in got:
                lost.append("%s (from %s) → %s" % (akey, url, r.headers.get("Location")))
    finally:
        base.restore()
    assert back >= {"owner": 40, "point": 3, "client": 2}[role], (role, back)          # the crawl is real
    assert not lost, "role %s, the view lost after the action:\n" % role + "\n".join(lost[:40])


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    from test_all_pages_no_500 import build_world, _block_network
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
        _block_network(patch)
        built = build_world(tmp_path_factory.mktemp("stay"))
    yield built


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    from test_all_pages_no_500 import _block_network
    _block_network(monkeypatch)


# --------------------------------------------------------------------------------------------------------------------------------------
# 4. a deleted B2B client
# --------------------------------------------------------------------------------------------------------------------------------------

def test_a_deleted_b2b_client_is_in_no_list_of_now_and_its_name_stays_for_the_past(tmp_path):
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    _client(conn, "shop1", "Шиномонтаж Один")
    _client(conn, "shop2", "Шиномонтаж Два")
    for who in ("shop1", "shop2"):
        conn.execute("INSERT INTO b2b_program_client (login, sells, pin_tier) VALUES (?, 1, 'partner')", (who,))
    conn.commit()
    owner = owner_client(app)
    assert "Шиномонтаж Один" in owner.get("/b2b").get_data(as_text=True)
    users_admin.delete(conn, "shop1", "owner", NOW, "owner")
    page = owner.get("/b2b").get_data(as_text=True)
    assert "Шиномонтаж Один" not in page and "Шиномонтаж Два" in page
    assert [c["login"] for c in b2b_kpi.clients(conn)] == ["shop2"]
    assert {c["login"] for c in b2b_kpi.clients(conn, with_deleted=True)} == {"shop1", "shop2"}      # the names of the awards given
    assert b2b_program.sellers(conn) == ["shop2"]
    assert [r["login"] for r in b2b_program.clients_table(conn, NOW)] == ["shop2"]
    assert all("shop1" not in who for who in b2b_program.in_use(conn, NOW).values())
    programs = owner.get("/b2b/programs").get_data(as_text=True)
    assert "Шиномонтаж Один" not in programs
    users_admin.restore(conn, "shop1", NOW, "owner")                         # «Восстановить»: back in the lists
    assert "Шиномонтаж Один" in owner.get("/b2b").get_data(as_text=True)


def test_a_deleted_client_who_owes_stays_in_the_list_marked_and_with_the_debtors(tmp_path, monkeypatch):
    from tires_sync import b2b_money
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    _client(conn, "shop1", "Шиномонтаж Один")
    _client(conn, "shop2", "Шиномонтаж Два")
    _client(conn, "shop3", "Шиномонтаж Три")
    real = b2b_money.figures

    def owes(conn_, logins, month):
        out = real(conn_, logins, month)
        if "shop1" in out:
            out["shop1"] = dict(out["shop1"], debt=1500.0)
        return out
    monkeypatch.setattr(b2b_money, "figures", owes)
    users_admin.delete(conn, "shop1", "owner", NOW, "owner")
    users_admin.delete(conn, "shop2", "owner", NOW, "owner")
    owner = owner_client(app)
    page = owner.get("/b2b").get_data(as_text=True)
    assert 'data-client="shop1"' in page and "удалён, есть долг" in page    # owes: the debt is not lost
    assert 'data-client="shop2"' not in page and 'data-client="shop3"' in page
    debtors = owner.get("/b2b?debt=1").get_data(as_text=True)
    assert 'data-client="shop1"' in debtors and 'data-client="shop3"' not in debtors


def test_the_older_messages_of_a_chat_are_not_a_view_to_come_back_to(tmp_path):
    app = make_app(tmp_path)
    from tires_sync.panel import stay
    with app.test_request_context("/x", method="POST", headers={"Referer": "http://localhost/team/3?before=120&limit=5&cursor=9"}):
        assert stay.with_view("/team/3#m7") == "/team/3#m7"


def test_the_trail_stays_small_whatever_the_searches(tmp_path):
    app = make_app(tmp_path)
    owner = owner_client(app)
    for n in range(12):
        owner.get("/users?tab=clients&q=" + "иван" * 60 + str(n))
        owner.get("/b2b?q=" + "ш" * 250 + str(n))
    with owner.session_transaction() as session:
        trail = session["stay"]
    assert sum(len(k) + len(v) for k, v in trail.items()) <= 1500
