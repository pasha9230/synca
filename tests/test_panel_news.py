"""«Команда → Новости для панелей» (panel_news, routes_panel_news; the owner 2026-12-27): whom a news reaches, the days, the cross kept by the
login, «кто увидел», the right on the server, the text escaped, no author for who reads, «Работать как …» leaves no mark, one news a press."""
from __future__ import annotations

import json
import re
from datetime import datetime

import pytest

from panel_helpers import login, make_app, post
from tires_sync import b2b_groups, form_once, functions, panel_news as pn, roles, store, users

NOW = "2026-12-27T12:00:00"
TODAY = "2026-12-27"
PASSWORD = "пароль-для-теста-1"
CLOCK = {"now": datetime(2026, 12, 27, 9, 0, 0)}              # UTC: noon of Moscow


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    CLOCK["now"] = datetime(2026, 12, 27, 9, 0, 0)


@pytest.fixture
def w(tmp_path):
    """Two points of ours, a B2B company of one point and its manager, a client by oneself, a driver, a partner, an operator of the chats."""
    app = make_app(tmp_path, NOW=lambda: CLOCK["now"])
    owner = app.test_client()
    tok = login(owner)
    conn = store.connect(app.config["DB_PATH"])
    a = conn.execute("INSERT INTO point (name) VALUES ('Альфа')").lastrowid
    b = conn.execute("INSERT INTO point (name) VALUES ('Бета')").lastrowid
    for who, role, point, name in (("pa", "point", a, "Анна"), ("pb", "point", b, "Борис"), ("solo", "client", None, "Клиент Один"),
                                   ("net1", "client", None, "Сеть Точка 1"), ("dr", "driver", None, "Водитель"), ("part", "partner", None, "Партнёр"),
                                   ("chat", "chats", None, "Оператор")):
        users.add_user(conn, who, PASSWORD, NOW, role=role, point_id=point, display_name=name)
    conn.commit()
    cid = b2b_groups.create_company(conn, {"name": "Сеть"}, NOW, "owner")
    b2b_groups.join(conn, "net1", cid, NOW, "owner")
    b2b_groups.add_member(conn, cid, {"login": "man", "password": PASSWORD, "name": "Менеджер Сети", "kind": "point", "point": "net1"}, NOW, "owner")
    conn.commit()
    return {"app": app, "owner": owner, "tok": tok, "conn": conn, "a": a, "b": b, "cid": cid}


def as_user(w, who):
    other = w["app"].test_client()
    with other.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = who, store.get_session_epoch(w["conn"], who), "tok"
    return other


def form(**over):
    return dict({"title": "График в праздники", "subtitle": "Работаем до 18:00", "body": "Первая строка\nВторая", "date_from": TODAY, "date_to": "2027-01-03",
                 "to": ["all"]}, **over)


def send(w, client=None, **over):
    """As a person sends: the form, «Проверьте», its button. Returns the id."""
    client, data = client or w["owner"], form(**over)
    if data.get("news_id"):
        data.setdefault("ver", re.search(r'name="ver" value="([^"]*)"', client.get("/team/news/%s/edit" % data["news_id"]).get_data(as_text=True)).group(1))
    page = client.post("/team/news/check", data=dict(data, csrf="tok"))
    assert page.status_code == 200, page.get_data(as_text=True)[-2000:]
    html = page.get_data(as_text=True)
    data[form_once.FIELD] = re.search(r'name="%s" value="([^"]+)"' % form_once.FIELD, html).group(1)
    data["people"] = re.search(r'name="people" value="([^"]+)"', html).group(1)
    data["ver"] = (re.findall(r'name="ver" value="([^"]*)"', html) or [""])[0]
    resp = client.post("/team/news/save", data=dict(data, csrf="tok"))
    assert resp.status_code == 302, resp.get_data(as_text=True)[-2000:]
    w["last_form"] = data
    return int(resp.headers["Location"].rsplit("/", 1)[1])


HOME = {"pa": "/my-point", "pb": "/my-point", "solo": "/shop", "net1": "/shop", "man": "/shop", "dr": "/driver"}


def shown(w, who, client=None):
    """{id: fresh} of the window on the first page of the person."""
    resp = (client or as_user(w, who)).get(HOME[who])
    assert resp.status_code == 200, (who, resp.status_code)
    return {int(i): f == "1" for i, f in re.findall(r'data-pn="(\d+)" data-round="\d+" data-fresh="(\d)"', resp.get_data(as_text=True))}


def audits(w, action):
    return [(a, json.loads(d)) for a, d in w["conn"].execute("SELECT author, detail FROM audit WHERE action = ? ORDER BY id", (action,))]


def logins(w, *to):
    people = pn.audience(w["conn"])
    return {p["login"] for p in pn.who(pn.clean_targets(to, people), people)}


# ---- whom --------------------------------------------------------------------------------------------------------------------------------

def test_groups_company_and_persons(w):
    assert logins(w, "all") == {"pa", "pb", "solo", "net1", "man", "dr"}
    assert logins(w, "points") == {"pa", "pb"} and logins(w, "drivers") == {"dr"}
    assert logins(w, "b2b") == {"solo", "net1", "man"} and logins(w, "company:%d" % w["cid"]) == {"net1", "man"}
    assert logins(w, "login:pa", "login:dr") == {"pa", "dr"}
    assert logins(w, "login:part", "login:owner", "login:nobody", "company:999", "junk") == set()      # the office never, nor who is not there
    people = pn.audience(w["conn"])
    assert pn.clean_targets(["points", "login:pa", "login:dr"], people) == [("points", 0, ""), ("login", 0, "dr")]      # nobody twice
    assert pn.clean_targets(["b2b", "company:%d" % w["cid"]], people) == [("b2b", 0, "")]


def test_the_switched_off_and_the_deleted_are_neither_shown_nor_counted(w):
    nid = send(w)
    users.set_active(w["conn"], "pb", False, NOW, "owner")
    w["conn"].execute("UPDATE panel_user_role SET deleted_at = ? WHERE login = 'solo'", (NOW,))
    b2b_groups.set_member_active(w["conn"], w["cid"], "man", False, NOW, "owner")
    w["conn"].commit()
    assert logins(w, "all") == {"pa", "net1", "dr"}
    html = w["owner"].get("/team/news/new").get_data(as_text=True)
    assert "login:pa" in html and not any("login:" + who + '"' in html for who in ("pb", "solo", "man", "part", "chat", "owner"))
    assert [r["total"] for r in pn.listing(w["conn"], TODAY) if r["id"] == nid] == [3]


def test_a_new_person_of_a_group_sees_it_a_new_person_beside_the_chosen_does_not(w):
    group, one = send(w, to=["points"]), send(w, to=["login:pa"])
    users.add_user(w["conn"], "pc", PASSWORD, NOW, role="point", point_id=w["a"], display_name="Вера")
    w["conn"].commit()
    HOME["pc"] = "/my-point"
    assert shown(w, "pa") == {one: True, group: True}
    assert shown(w, "pc") == {group: True} and shown(w, "pb") == {group: True}
    assert shown(w, "solo") == shown(w, "dr") == {}


def test_a_company_reaches_its_point_and_its_people(w):
    nid = send(w, to=["company:%d" % w["cid"]])
    assert shown(w, "net1") == shown(w, "man") == {nid: True} and shown(w, "solo") == {}


# ---- the days ------------------------------------------------------------------------------------------------------------------------------

def test_the_days_are_of_moscow_and_the_last_one_is_included(w):
    nid = send(w, date_from="2026-12-29", date_to="2026-12-30")
    assert shown(w, "pa") == {} and [r["status"] for r in pn.listing(w["conn"], TODAY)] == ["planned"]
    CLOCK["now"] = datetime(2026, 12, 28, 20, 59, 0)                  # 23:59 of the 28th in Moscow
    assert shown(w, "pa") == {}
    CLOCK["now"] = datetime(2026, 12, 28, 21, 1, 0)                   # 00:01 of the 29th: by itself
    assert shown(w, "pa") == {nid: True}
    CLOCK["now"] = datetime(2026, 12, 30, 20, 59, 0)                  # the last minute of the last day
    client = as_user(w, "pa")
    assert shown(w, "pa", client) == {nid: True} and post(client, "/panel-news/%d/close" % nid, "tok", round=1).status_code == 302
    assert shown(w, "pa", client) == {nid: False}
    CLOCK["now"] = datetime(2026, 12, 30, 21, 1, 0)                   # past: neither the window nor the bell
    assert shown(w, "pa", client) == {} and not [i for i in client.get("/alerts/feed").get_json()["items"] if i.get("news")]
    assert post(client, "/panel-news/%d/seen" % nid, "tok").status_code == 404


# ---- the cross, the bell, who saw ------------------------------------------------------------------------------------------------------------

def test_the_cross_is_of_the_login_and_the_news_stays_in_the_bell(w):
    nid = send(w)
    client = as_user(w, "pa")
    feed = client.get("/alerts/feed").get_json()
    assert [i["news"] for i in feed["items"] if i.get("news")] == [nid]
    before = feed["count"]
    assert post(client, "/panel-news/%d/seen" % nid, "tok", round=1).status_code == 302
    assert shown(w, "pa", client) == {nid: True}                                               # seen is not closed
    assert client.post("/panel-news/%d/close" % nid, data={"csrf": "tok", "round": 1}, headers={"X-Requested-With": "fetch"}).get_json() == {"ok": True}
    assert shown(w, "pa") == {nid: False}                                                      # another browser of the same person
    feed = client.get("/alerts/feed").get_json()
    assert [i["news"] for i in feed["items"] if i.get("news")] == [nid] and feed["count"] == before - 1
    assert shown(w, "pb") == {nid: True}                                                       # a person's own cross only
    for who in ("solo", "man", "dr"):
        html = as_user(w, who).get(HOME[who]).get_data(as_text=True)
        assert "data-pn-bell" in html and 'data-news-open="%d"' % nid in html
    html = client.get("/my-point/notices").get_data(as_text=True)
    assert "data-pn-list" in html and 'data-news-open="%d"' % nid in html                       # a phone of a point has no top bar
    rows = {r["login"]: r for r in pn.report(w["conn"], pn.get(w["conn"], nid))}
    assert rows["pa"]["state"] == "closed" and rows["pa"]["seen_at"] == rows["pa"]["closed_at"] == NOW and rows["pb"]["state"] == "none"
    card = w["owner"].get("/team/news/%d" % nid).get_data(as_text=True)
    assert card.count('data-report="closed"') == 1 and card.count('data-report="none"') == 5


def test_a_person_of_a_company_marks_oneself_not_the_point(w):
    nid = send(w)
    post(as_user(w, "man"), "/panel-news/%d/close" % nid, "tok", round=1)
    assert shown(w, "man") == {nid: False} and shown(w, "net1") == {nid: True}
    assert [r[0] for r in w["conn"].execute("SELECT login FROM panel_news_mark")] == ["man"]


def test_somebody_elses_news_is_not_opened_nor_closed_by_its_number(w):
    nid = send(w, to=["login:pa"])
    for who in ("pb", "solo", "man", "dr"):
        client = as_user(w, who)
        for what in ("seen", "close"):
            assert post(client, "/panel-news/%d/%s" % (nid, what), "tok", round=1).status_code == 404
        assert "График в праздники" not in client.get("/panel-news").get_data(as_text=True)
    assert post(w["owner"], "/panel-news/%d/close" % nid, "tok").status_code == 404
    assert as_user(w, "pa").post("/panel-news/%d/close" % nid, data={"round": 1}).status_code in (302, 400, 403)      # no CSRF key
    assert w["conn"].execute("SELECT COUNT(*) FROM panel_news_mark").fetchone()[0] == 0
    assert "График в праздники" in as_user(w, "pa").get("/panel-news").get_data(as_text=True)


# ---- «Работать как …» ------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key, value, home", [("as_point", "a", "/my-point"), ("as_client", "solo", "/shop"), ("as_driver", "dr", "/driver")])
def test_working_as_somebody_shows_the_news_and_leaves_no_mark(w, key, value, home):
    nid = send(w)
    client = as_user(w, "part")
    with client.session_transaction() as session:
        session[key] = w["a"] if value == "a" else value
    html = client.get(home).get_data(as_text=True)
    assert 'data-pn="%d"' % nid in html and 'data-marks="0"' in html
    for what in ("seen", "close"):
        post(client, "/panel-news/%d/%s" % (nid, what), "tok", round=1)
    assert w["conn"].execute("SELECT COUNT(*) FROM panel_news_mark").fetchone()[0] == 0
    assert client.get("/team/news").status_code in (302, 403)                                  # nor sends as somebody
    assert shown(w, value if value != "a" else "pa") == {nid: True}


def test_the_office_itself_has_no_window(w):
    send(w)
    assert "data-panel-news" not in w["owner"].get("/team").get_data(as_text=True)


# ---- the text, the author ----------------------------------------------------------------------------------------------------------------------

def test_the_text_is_escaped_and_the_author_is_never_told(w):
    nid = send(w, title="<b>Важно</b>", subtitle="<img src=x onerror=alert(1)>", body="<script>alert(1)</script>\r\n\r\nстрока 2")
    w["conn"].execute("UPDATE panel_news SET created_by = 'part', updated_by = 'part' WHERE id = ?", (nid,))
    w["conn"].commit()
    for who in ("pa", "solo", "man", "dr"):
        client = as_user(w, who)
        for url in (HOME[who], "/panel-news"):
            html = client.get(url).get_data(as_text=True)
            assert "&lt;b&gt;Важно&lt;/b&gt;" in html and "&lt;script&gt;alert(1)&lt;/script&gt;\n\nстрока 2" in html
            assert "<b>Важно" not in html and "<img src=x" not in html and "<script>alert" not in html
            assert "Партнёр" not in html and "part" not in re.search(r"<dialog.*?</dialog>", html, re.S).group(0)
    assert "Партнёр" not in as_user(w, "pa").get("/alerts/feed").get_data(as_text=True)
    assert "Партнёр" in w["owner"].get("/team/news/%d" % nid).get_data(as_text=True)


def test_the_script_is_let_in_by_the_policy_of_a_clients_page(w):
    send(w)
    resp = as_user(w, "solo").get("/shop")
    nonce = re.search(r'panel_news\.js[^"]*" nonce="([^"]+)"', resp.get_data(as_text=True)).group(1)
    assert "'nonce-%s'" % nonce in resp.headers["Content-Security-Policy"] and "connect-src 'self'" in resp.headers["Content-Security-Policy"]


# ---- who may send ------------------------------------------------------------------------------------------------------------------------------

def test_only_the_administrator_until_the_function_is_given(w):
    nid = send(w)
    for who in ("part", "chat", "pa", "solo", "dr"):
        client = as_user(w, who)
        for url in ("/team/news", "/team/news/new", "/team/news/%d" % nid, "/team/news/%d/edit" % nid, "/team/news/export", "/team/news/%d/export" % nid):
            assert client.get(url).status_code == 403, (who, url)
        for url in ("/team/news/check", "/team/news/save", "/team/news/bulk"):
            assert post(client, url, "tok", ids=[nid], how="delete", **{k: v for k, v in form().items()}).status_code == 403, (who, url)
    assert "data-news-tab" not in as_user(w, "part").get("/team").get_data(as_text=True)
    assert "data-news-tab" in w["owner"].get("/team").get_data(as_text=True)
    assert len(pn.listing(w["conn"], TODAY)) == 1
    for base in ("partner", "chats", "viewer"):
        assert not functions.default(functions.BY_KEY["panel_news"], base, {"team": 2}, ())


def test_no_csrf_no_news(w):
    assert w["owner"].post("/team/news/save", data=form()).status_code in (302, 400, 403)
    assert pn.listing(w["conn"], TODAY) == []


# ---- sending -----------------------------------------------------------------------------------------------------------------------------------

def test_the_check_page_writes_nothing_and_a_double_press_is_one_news(w):
    page = w["owner"].post("/team/news/check", data=dict(form(), csrf="tok")).get_data(as_text=True)
    assert pn.listing(w["conn"], TODAY) == [] and 'data-news-people>6<' in page and "Анна" in page and "На телефоне" in page and "На компьютере" in page
    back = w["owner"].post("/team/news/check", data=dict(form(to=["points", "login:dr"]), csrf="tok", how="back")).get_data(as_text=True)
    assert 'value="График в праздники"' in back and re.search(r'value="points" data-pick-whole checked', back) and re.search(r'value="login:dr" data-pick-one checked', back)
    send(w)
    again = w["owner"].post("/team/news/save", data=dict(w["last_form"], csrf="tok"))
    assert again.status_code == 302 and len(pn.listing(w["conn"], TODAY)) == 1 == len(audits(w, "panel_news_sent"))
    assert audits(w, "panel_news_sent")[0][0] == "owner" and audits(w, "panel_news_sent")[0][1]["people"] == 6


def test_the_number_moved_since_the_check_asks_again(w):
    resp = w["owner"].post("/team/news/save", data=dict(form(), csrf="tok", people=5))
    assert resp.status_code == 200 and "Список получателей изменился" in resp.get_data(as_text=True) and pn.listing(w["conn"], TODAY) == []


@pytest.mark.parametrize("over, words", [
    ({"title": "  "}, "Заголовок: впишите"), ({"title": "я" * 121}, "не длиннее 120"), ({"body": "я" * 4001}, "не длиннее 4000"),
    ({"date_to": "2026-12-26", "date_from": "2026-12-20"}, "уже прошла"), ({"date_from": "2027-01-05"}, "раньше даты"), ({"date_to": "2029-01-01"}, "не больше года"),
    ({"date_from": "завтра"}, "выберите дату"), ({"to": []}, "Выберите, кому"), ({"to": ["login:owner"]}, "Выберите, кому")])
def test_a_wrong_form_is_shown_again_with_what_was_typed(w, over, words):
    for url in ("/team/news/check", "/team/news/save"):
        resp = w["owner"].post(url, data=dict(form(**over), csrf="tok", people=6))
        html = resp.get_data(as_text=True)
        assert resp.status_code == 400 and words in html
        assert "body" in over or "Вторая" in html
    assert pn.listing(w["conn"], TODAY) == []


# ---- the changes -------------------------------------------------------------------------------------------------------------------------------

def test_an_edit_does_not_pop_up_again_unless_asked(w):
    nid = send(w)
    client = as_user(w, "pa")
    post(client, "/panel-news/%d/close" % nid, "tok", round=1)
    assert send(w, news_id=nid, title="Новый заголовок") == nid
    assert shown(w, "pa") == {nid: False} and "Новый заголовок" in client.get("/panel-news").get_data(as_text=True)
    assert send(w, news_id=nid, title="Новый заголовок", again="1") == nid
    assert shown(w, "pa") == {nid: True}
    post(client, "/panel-news/%d/close" % nid, "tok", round=1)                                  # a page opened before: not the new showing
    assert shown(w, "pa") == {nid: True}
    post(client, "/panel-news/%d/close" % nid, "tok", round=2)
    assert shown(w, "pa") == {nid: False}
    post(client, "/panel-news/%d/close" % nid, "tok", round=99)
    assert w["conn"].execute("SELECT closed_round FROM panel_news_mark").fetchone()[0] == 2
    assert [d["again"] for _a, d in audits(w, "panel_news_saved")] == [False, True]


def test_stop_resume_extend_delete_and_copy(w):
    n = [send(w, title="Новость %d" % i) for i in range(3)]
    bulk = lambda how, ids, **more: w["owner"].post("/team/news/bulk", data=dict(csrf="tok", how=how, ids=ids, **more))
    assert bulk("stop", n[:2]).status_code == 302
    assert shown(w, "pa") == {n[2]: True} and [r["status"] for r in pn.listing(w["conn"], TODAY)] == ["active", "stopped", "stopped"]
    bulk("resume", n)
    assert shown(w, "pa") == {i: True for i in n}
    bulk("extend", n[:1], date_to="2027-01-20")
    assert pn.get(w["conn"], n[0])["date_to"] == "2027-01-20"
    bulk("extend", n[:1], date_to="2027-01-02")                                                 # never shorter by «Продлить»
    bulk("extend", n[:1], date_to="")
    assert pn.get(w["conn"], n[0])["date_to"] == "2027-01-20" and len(audits(w, "panel_news_extended")) == 1
    bulk("delete", n[:2])
    bulk("junk", n)
    assert shown(w, "pa") == {n[2]: True} and [r["id"] for r in pn.listing(w["conn"], TODAY)] == [n[2]]
    assert w["owner"].get("/team/news/%d" % n[0]).status_code == 404
    html = w["owner"].get("/team/news/new?copy=%d" % n[2]).get_data(as_text=True)
    assert 'value="Новость 2"' in html and re.search(r'value="all" data-pick-all checked', html) and 'value="2027-01-03"' in html
    assert len(pn.listing(w["conn"], TODAY)) == 1                                               # a copy is only a form
    for action in ("panel_news_stopped", "panel_news_resumed", "panel_news_deleted"):
        assert audits(w, action)


def test_the_pages_and_the_files_of_the_office_open(w):
    nid = send(w)
    send(w, date_from="2026-12-30", title="Потом")
    post(as_user(w, "pa"), "/panel-news/%d/close" % nid, "tok", round=1)
    for url in ("/team/news", "/team/news?tab=planned", "/team/news?tab=past", "/team/news?tab=junk", "/team/news/%d" % nid, "/team/news/%d?s=closed" % nid,
                "/team/news/%d/edit" % nid, "/history"):
        assert w["owner"].get(url, follow_redirects=True).status_code == 200, url
    csv = w["owner"].get("/team/news/export?xf=csv&x=1")
    assert csv.status_code == 200 and "График в праздники" in csv.get_data().decode("utf-8-sig") and "Потом" not in csv.get_data().decode("utf-8-sig")
    csv = w["owner"].get("/team/news/%d/export?xf=csv&x=1&s=closed" % nid).get_data().decode("utf-8-sig")
    assert "Анна" in csv and "Борис" not in csv


def test_a_removed_login_takes_its_marks_along(w):
    nid = send(w, to=["login:dr", "login:pa"])
    post(as_user(w, "dr"), "/panel-news/%d/close" % nid, "tok", round=1)
    users.remove_user(w["conn"], "dr", NOW)
    w["conn"].commit()
    assert w["conn"].execute("SELECT COUNT(*) FROM panel_news_mark").fetchone()[0] == 0
    assert [t[2] for t in pn.targets_of(w["conn"], [nid])[nid]] == ["pa"]


def test_a_failure_of_the_news_never_breaks_a_page(w, monkeypatch):
    send(w)
    monkeypatch.setattr(pn, "for_people", lambda *a, **k: 1 / 0)
    for who in ("pa", "solo", "dr"):
        assert shown(w, who) == {}


# ---- what the review found (2026-12-27) --------------------------------------------------------------------------------------------------------

def test_an_edit_keeps_who_is_away_for_now(w):
    nid = send(w, to=["login:pa", "login:pb", "drivers"])
    for who in ("pb", "dr"):
        users.set_active(w["conn"], who, False, NOW, "owner")
    w["conn"].commit()
    html = w["owner"].get("/team/news/%d/edit" % nid).get_data(as_text=True)
    assert "data-pick-away" in html and 'value="login:pb" checked' in html and 'value="drivers" checked' in html
    page = w["owner"].post("/team/news/check", data=dict(form(to=["login:pa", "login:pb", "drivers"]), news_id=nid, csrf="tok")).get_data(as_text=True)
    assert "data-news-away" in page and 'data-news-people>1<' in page
    send(w, news_id=nid, title="Без опечатки", to=["login:pa", "login:pb", "drivers"])
    for who in ("pb", "dr"):
        users.set_active(w["conn"], who, True, NOW, "owner")
    w["conn"].commit()
    assert shown(w, "pb") == shown(w, "dr") == shown(w, "pa") == {nid: True}
    send(w, news_id=nid, title="Без опечатки", to=["login:pa"])                                 # unticked by hand: gone
    assert shown(w, "pb") == {}


def test_a_taken_down_news_is_never_called_shown(w):
    nid = send(w)
    w["owner"].post("/team/news/bulk", data=dict(csrf="tok", how="stop", ids=[nid]))
    page = w["owner"].post("/team/news/check", data=dict(form(again="1"), news_id=nid, csrf="tok")).get_data(as_text=True)
    assert "data-news-hidden" in page and "Снова всплывёт" not in page
    send(w, news_id=nid, again="1")
    html = w["owner"].get("/team/news/%d" % nid).get_data(as_text=True)
    assert "снова увидят" not in html and "Она снята" in html and shown(w, "pa") == {}
    w["owner"].post("/team/news/bulk", data=dict(csrf="tok", how="extend", ids=[nid], card=nid, date_to="2027-02-01"))
    assert "по-прежнему не показываются" in w["owner"].get("/team/news/%d" % nid).get_data(as_text=True)
    CLOCK["now"] = datetime(2027, 3, 1, 9, 0, 0)                                               # past, its own old end date kept
    w["conn"].execute("UPDATE panel_news SET stopped_at = ''")
    w["conn"].commit()
    login(w["owner"])                                                                          # two months later: the sign-in of 7 days is over
    send(w, news_id=nid, date_to="2027-02-01", again="1")
    assert "срок закончился" in w["owner"].get("/team/news/%d" % nid).get_data(as_text=True)


def test_two_editors_and_a_deleted_news(w):
    nid = send(w)
    send(w, news_id=nid, title="Первый")
    old = dict(w["last_form"], title="Второй", ver="")                                          # opened before the first one saved
    old[form_once.FIELD] = "another-key"
    w["owner"].post("/team/news/save", data=dict(old, csrf="tok"))
    assert pn.get(w["conn"], nid)["title"] == "Первый" and "Ваша правка не сохранена" in w["owner"].get("/team/news").get_data(as_text=True)


def test_another_person_in_place_of_one_is_checked_again(w):
    page = w["owner"].post("/team/news/check", data=dict(form(to=["points"]), csrf="tok")).get_data(as_text=True)
    mark = re.search(r'name="people" value="([^"]+)"', page).group(1)
    users.set_active(w["conn"], "pb", False, NOW, "owner")
    users.add_user(w["conn"], "pc", PASSWORD, NOW, role="point", point_id=w["b"], display_name="Вера")
    w["conn"].commit()
    resp = w["owner"].post("/team/news/save", data=dict(form(to=["points"]), csrf="tok", people=mark))
    assert "Список получателей изменился" in resp.get_data(as_text=True) and pn.listing(w["conn"], TODAY) == []


def test_junk_numbers_are_no_error(w):
    huge = "9" * 25
    for ids in (["²"], [huge], ["-1"]):
        assert w["owner"].post("/team/news/bulk", data=dict(csrf="tok", how="stop", ids=ids)).status_code == 302
    for url in ("/team/news/" + huge, "/team/news/%s/edit" % huge, "/team/news/new?copy=" + huge):
        assert w["owner"].get(url).status_code == 404
    assert post(as_user(w, "pa"), "/panel-news/%s/close" % huge, "tok").status_code == 404


def test_a_role_given_the_function_sends(w):
    part = as_user(w, "part")
    assert part.get("/team/news").status_code == 403
    roles.set_role(w["conn"], "partner", {}, set(roles.role_perms(w["conn"], "partner")["rights"]) | {"panel_news"}, NOW, "owner")
    assert part.get("/team/news").status_code == 200 and "data-news-tab" in part.get("/team").get_data(as_text=True)
    nid = send(w, part)
    assert shown(w, "pa") == {nid: True} and audits(w, "panel_news_sent")[0][0] == "part"


def test_a_busy_base_answers_503_and_a_renamed_login_keeps_its_cross(w, monkeypatch):
    import sqlite3
    nid = send(w, to=["login:pa"])
    client = as_user(w, "pa")
    real = pn.mark

    def busy(*args):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(pn, "mark", busy)
    assert post(client, "/panel-news/%d/close" % nid, "tok", round=1).status_code == 503
    monkeypatch.setattr(pn, "mark", real)
    post(client, "/panel-news/%d/close" % nid, "tok", round=1)
    users.rename_login(w["conn"], "pa", "pa-new")
    w["conn"].commit()
    HOME["pa-new"] = "/my-point"
    assert shown(w, "pa-new") == {nid: False}
