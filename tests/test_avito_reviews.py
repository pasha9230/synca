"""«Отзывы» (avito_reviews, routes_reviews; the owner 2026-12-01): the four calls of Avito's ratings API, the load and its keeping, the guess
«возможно» of the order, the answers (only for an account whose «Отвечать на отзывы» is on), the switches per account and the rights.
Avito is a fake transport or a fake client: no request leaves the test."""
from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet

from panel_helpers import login, make_app
from test_chats_sync import FakeClient, chat, db, msg
from tires_sync import avito_reviews as reviews, chats, connections, order_points as points, orders, store, users
from tires_sync.avito import AvitoClient, AvitoError, WriteDisabled
from tires_sync.secretbox import SecretBox

NOW = "2026-12-01T12:00:00"
TS = 1796115600                                      # 2026-12-01 09:00 UTC = 12:00 Moscow


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def raw(review_id, score=5, text="Всё хорошо", name="Татьяна", item=111, answer=None, can=True):
    found = {"id": review_id, "score": score, "text": text, "createdAt": TS, "sender": {"name": name}, "item": {"id": item, "title": "Ikon 185/65 R15"},
             "stage": "done", "canAnswer": can, "usedInScore": True}
    if answer:
        found["answer"] = answer
    return found


class FakeRatings:
    """A client of the ratings: info, pages of reviews, answers (allow_write as the real one)."""
    REVIEWS_PAGE = 50

    def __init__(self, items=(), score=4.8, error=None, allow_write=False):
        self.items, self.score, self.error, self.allow_write = list(items), score, error, allow_write
        self.calls = []

    def rating_info(self):
        self.calls.append(("info",))
        if self.error:
            raise self.error
        return {"isEnabled": True, "rating": {"score": self.score, "reviewsCount": len(self.items), "reviewsWithScoreCount": len(self.items)}}

    def reviews(self, offset=0, limit=50):
        self.calls.append(("reviews", offset, limit))
        return {"total": len(self.items), "reviews": self.items[offset:offset + limit]}

    def answer_review(self, review_id, message):
        if not self.allow_write:
            raise WriteDisabled("read-only")
        self.calls.append(("answer", review_id, message))
        return {"id": 900 + review_id, "createdAt": TS + 60}

    def delete_review_answer(self, answer_id):
        if not self.allow_write:
            raise WriteDisabled("read-only")
        self.calls.append(("delete", answer_id))
        return {"success": True}


# ---- the client of Avito ------------------------------------------------------------------------------------------------------------

class Http:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url.split("avito.ru", 1)[1], json.loads(body.decode()) if body and "/token/" not in url else None))
        if "/token/" in url:
            return 200, {}, b'{"access_token": "t", "expires_in": 3600}'
        status, data = self.answers.pop(0)
        return status, {}, json.dumps(data).encode()


def test_the_client_reads_the_rating_and_pages_of_at_most_50_with_get():
    http = Http((200, {"isEnabled": True, "rating": {"score": 4.9}}), (200, {"total": 0, "reviews": []}))
    client = AvitoClient("cid", "secret", http=http, now=lambda: 0.0)
    assert client.rating_info()["rating"]["score"] == 4.9
    client.reviews(offset=100, limit=500)
    assert [(m, p) for m, p, _b in http.calls[1:]] == [("GET", "/ratings/v1/info"), ("GET", "/ratings/v1/reviews?offset=100&limit=50")]


def test_the_answer_and_its_deletion_are_writes_of_their_own_paths():
    with pytest.raises(WriteDisabled):
        AvitoClient("cid", "secret", http=Http(), now=lambda: 0.0).answer_review(5, "Спасибо")
    with pytest.raises(WriteDisabled):
        AvitoClient("cid", "secret", http=Http(), now=lambda: 0.0).delete_review_answer(7)
    http = Http((200, {"id": 77, "createdAt": TS}), (200, {"success": True}))
    client = AvitoClient("cid", "secret", http=http, now=lambda: 0.0, allow_write=True)
    assert client.answer_review(5, "Спасибо")["id"] == 77
    client.delete_review_answer(77)
    assert http.calls[1:] == [("POST", "/ratings/v1/answers", {"message": "Спасибо", "reviewId": 5}), ("DELETE", "/ratings/v1/answers/77", None)]


# ---- the load -------------------------------------------------------------------------------------------------------------------

def test_the_load_keeps_the_rating_and_the_reviews_and_updates_them(tmp_path):
    conn, account = db(tmp_path)
    got = reviews.sync_account(conn, FakeRatings([raw(1), raw(2, score=3, text="Долго")]), account, NOW)
    assert got == {"reviews": 2, "error": ""}
    rating = reviews.rating(conn, account)
    assert rating["score"] == 4.8 and rating["reviews_count"] == 2 and rating["fetched_at"] == NOW
    listed = {r["review_id"]: r for r in reviews.list_reviews(conn, account)}
    assert listed[2]["score"] == 3 and listed[2]["sender_name"] == "Татьяна" and listed[2]["created_at"] == "2026-12-01T12:00:00"
    reviews.sync_account(conn, FakeRatings([raw(2, score=3, answer={"id": 50, "text": "Извините", "status": "published", "canRemove": True})]),
                         account, "2026-12-01T13:00:00")
    again = {r["review_id"]: r for r in reviews.list_reviews(conn, account)}
    assert len(again) == 2 and again[2]["answer_id"] == 50 and again[2]["answer_text"] == "Извините"


def test_many_reviews_are_read_page_by_page(tmp_path):
    conn, account = db(tmp_path)
    client = FakeRatings([raw(i) for i in range(1, 121)])
    assert reviews.sync_account(conn, client, account, NOW)["reviews"] == 120
    assert [c for c in client.calls if c[0] == "reviews"] == [("reviews", 0, 50), ("reviews", 50, 50), ("reviews", 100, 50)]


def test_an_account_without_access_keeps_the_error_and_the_old_numbers(tmp_path):
    conn, account = db(tmp_path)
    reviews.sync_account(conn, FakeRatings([raw(1)]), account, NOW)
    got = reviews.sync_account(conn, FakeRatings(error=AvitoError(403, None, "forbidden")), account, "2026-12-01T13:00:00")
    assert "нет доступа" in got["error"]
    rating = reviews.rating(conn, account)
    assert rating["score"] == 4.8 and rating["error"] == got["error"] and len(reviews.list_reviews(conn, account)) == 1


def test_the_load_is_due_once_an_hour(tmp_path):
    conn, account = db(tmp_path)
    assert reviews.due(conn, account, NOW)
    reviews.sync_account(conn, FakeRatings(error=OSError("down")), account, NOW)          # a failed try waits the hour too
    assert not reviews.due(conn, account, "2026-12-01T12:59:00")
    assert reviews.due(conn, account, "2026-12-01T13:00:00")


def _chat_with_order(conn, account):
    orders.ensure_pipeline(conn, NOW)
    chats.sync_account(conn, FakeClient([[chat("c1", item=111)]], {"c1": [msg("m1", "Здравствуйте", read=1)]}), account, NOW)
    card = orders.create_card(conn, {"client_name": "Татьяна"}, NOW, "w")
    conn.execute("UPDATE avito_chat SET order_id = ?", (card,))
    conn.commit()
    return card


def test_the_guess_is_one_order_of_the_same_ad_and_name_and_never_overrides_a_person(tmp_path):
    conn, account = db(tmp_path)
    card = _chat_with_order(conn, account)
    reviews.sync_account(conn, FakeRatings([raw(1), raw(2, name="Пётр"), raw(3, item=222)]), account, NOW)
    linked = {r["review_id"]: (r["order_id"], r["link_kind"]) for r in reviews.list_reviews(conn, account)}
    assert linked == {1: (card, "possible"), 2: (None, ""), 3: (None, "")}
    other = orders.create_card(conn, {"client_name": "Пётр"}, NOW, "w")
    row = next(r["id"] for r in reviews.list_reviews(conn, account) if r["review_id"] == 1)
    reviews.link(conn, row, other, NOW, "owner")
    reviews.sync_account(conn, FakeRatings([raw(1)]), account, "2026-12-01T13:00:00")
    assert reviews.get_review(conn, row)["order_id"] == other and reviews.get_review(conn, row)["link_kind"] == "manual"
    with pytest.raises(reviews.ReviewError):
        reviews.link(conn, row, 99999, NOW, "owner")


def test_an_answer_needs_the_switch_of_the_account(tmp_path):
    conn, account = db(tmp_path)
    reviews.sync_account(conn, FakeRatings([raw(1)]), account, NOW)
    row = reviews.list_reviews(conn, account)[0]["id"]
    client = FakeRatings(allow_write=True)
    with pytest.raises(reviews.ReviewError, match="выключены"):
        reviews.answer(conn, client, row, "Спасибо!", NOW, "owner")
    assert client.calls == []
    reviews.set_account_flags(conn, account, True, True, False, NOW, "owner")
    assert reviews.answer(conn, client, row, "Спасибо!", NOW, "owner") == 901
    shown = reviews.get_review(conn, row)
    assert shown["answer_id"] == 901 and shown["answer_text"] == "Спасибо!" and client.calls == [("answer", 1, "Спасибо!")]
    with pytest.raises(reviews.ReviewError, match="уже есть ответ"):
        reviews.answer(conn, client, row, "Ещё", NOW, "owner")
    reviews.delete_answer(conn, client, row, NOW, "owner")
    assert client.calls[-1] == ("delete", 901) and reviews.get_review(conn, row)["answer_id"] is None
    reviews.set_account_flags(conn, account, True, False, False, NOW, "owner")
    with pytest.raises(reviews.ReviewError, match="выключены"):
        reviews.answer(conn, client, row, "Спасибо!", NOW, "owner")
    actions = [r[0] for r in conn.execute("SELECT action FROM audit ORDER BY id")]
    assert reviews.AUDIT_ANSWER in actions and reviews.AUDIT_ANSWER_DELETE in actions


def test_the_switches_are_per_account_and_off_by_default(tmp_path):
    conn, account = db(tmp_path)
    second = connections.create_account(conn, "Второй", NOW, "o")
    assert reviews.account_flags(conn, account) == {"load_on": False, "answer_on": False, "ask_on": False, "ask_since": ""}
    reviews.set_account_flags(conn, second, True, False, True, NOW, "owner")
    assert reviews.load_accounts(conn) == [second] and reviews.ask_accounts(conn) == {second: NOW}
    reviews.set_account_flags(conn, second, True, True, True, "2026-12-02T10:00:00", "owner")
    assert reviews.ask_accounts(conn) == {second: NOW}                  # still on: the moment it was turned on stays


def test_the_templates_of_answers(tmp_path):
    conn, _account = db(tmp_path)
    first = reviews.save_template(conn, None, "Спасибо за отзыв!", NOW, "owner")
    reviews.save_template(conn, first, "Спасибо!", NOW, "owner")
    second = reviews.save_template(conn, None, "Нам жаль", NOW, "owner")
    reviews.delete_template(conn, second, NOW, "owner")
    assert reviews.templates(conn) == [{"id": first, "body": "Спасибо!"}]
    with pytest.raises(reviews.ReviewError):
        reviews.save_template(conn, None, "  ", NOW, "owner")


# ---- the page ---------------------------------------------------------------------------------------------------------------------

class FakeAvito:
    """The transport of the panel's client: the token, the reviews, the answers."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body):
        path = url.split("avito.ru", 1)[1].split("?", 1)[0]
        self.calls.append((method, path))
        if path == "/token/":
            return 200, {}, b'{"access_token": "t", "expires_in": 3600}'
        if path == "/ratings/v1/info":
            return 200, {}, json.dumps({"rating": {"score": 4.5, "reviewsCount": 1}}).encode()
        if path == "/ratings/v1/reviews":
            return 200, {}, json.dumps({"total": 1, "reviews": [raw(1, text="Отличный магазин")]}).encode()
        if path == "/ratings/v1/answers" and method == "POST":
            return 200, {}, json.dumps({"id": 501, "createdAt": TS}).encode()
        if path.startswith("/ratings/v1/answers/") and method == "DELETE":
            return 200, {}, b'{"success": true}'
        return 404, {}, b"{}"

    def writes(self):
        return [c for c in self.calls if c[0] in ("POST", "DELETE") and c[1] != "/token/"]


def setup(tmp_path):
    http = FakeAvito()
    box = SecretBox(Fernet.generate_key())
    app = make_app(tmp_path, SECRET_BOX=box, AVITO_HTTP=http)
    conn = store.connect(app.config["DB_PATH"])
    account = connections.create_account(conn, "Основной", NOW, "o")
    for name in ("client_id", "client_secret"):
        connections.set_secret(conn, box, "avito", account, name, "x", NOW, "o")
    return app, conn, http, account


def as_user(app, conn, login_name, role, point_id=None):
    users.add_user(conn, login_name, "длинный-пароль-1", NOW, role=role, point_id=point_id)
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = login_name, store.get_session_epoch(conn, login_name), "tok"
    return client


def test_the_owner_turns_the_load_on_refreshes_and_sees_the_reviews(tmp_path):
    app, conn, http, account = setup(tmp_path)
    owner = app.test_client()
    login(owner)
    page = owner.get("/reviews").get_data(as_text=True)
    assert "Загрузка отзывов выключена" in page and 'href="/reviews"' in page
    owner.post("/reviews/refresh", data={"csrf": "tok"})
    assert http.calls == []                                             # the load off: the account is not read
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "load_on": "1"})
    owner.post("/reviews/refresh", data={"csrf": "tok"})
    page = owner.get("/reviews").get_data(as_text=True)
    assert "Отличный магазин" in page and "4.5" in page
    assert "Ответить" not in page and http.writes() == []               # answers off: no form


def test_an_answer_through_the_page_only_with_the_switch(tmp_path):
    app, conn, http, account = setup(tmp_path)
    owner = app.test_client()
    login(owner)
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "load_on": "1"})
    owner.post("/reviews/refresh", data={"csrf": "tok"})
    row = reviews.list_reviews(conn, account)[0]["id"]
    owner.post("/reviews/%d/answer" % row, data={"csrf": "tok", "text": "Спасибо!"})
    assert http.writes() == [] and reviews.get_review(conn, row)["answer_id"] is None
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "load_on": "1", "answer_on": "1"})
    template = reviews.save_template(conn, None, "Спасибо за отзыв!", NOW, "owner")
    owner.post("/reviews/%d/answer" % row, data={"csrf": "tok", "text": "", "template": str(template)})
    assert http.writes() == [("POST", "/ratings/v1/answers")] and reviews.get_review(conn, row)["answer_text"] == "Спасибо за отзыв!"
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "load_on": "1"})
    owner.post("/reviews/%d/answer/delete" % row, data={"csrf": "tok"})
    assert http.writes() == [("POST", "/ratings/v1/answers")]           # answers off again: the deletion is refused on the server
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "load_on": "1", "answer_on": "1"})
    owner.post("/reviews/%d/answer/delete" % row, data={"csrf": "tok"})
    assert http.writes()[-1] == ("DELETE", "/ratings/v1/answers/501")


def test_the_partner_works_with_reviews_but_only_the_owner_switches_the_auto_request(tmp_path):
    app, conn, http, account = setup(tmp_path)
    partner = as_user(app, conn, "partner1", "partner")
    assert partner.get("/reviews").status_code == 200
    assert partner.post("/reviews/account/%d" % account, data={"csrf": "tok", "load_on": "1"}).status_code == 302
    assert reviews.account_flags(conn, account)["load_on"]
    assert partner.post("/reviews/ask/auto", data={"csrf": "tok", "on": "1"}).status_code == 403
    owner = app.test_client()
    login(owner)
    assert owner.post("/reviews/ask/auto", data={"csrf": "tok", "on": "1"}).status_code == 302
    from tires_sync import review_ask
    assert review_ask.auto_on(conn)


@pytest.mark.parametrize("role", ["viewer", "chats", "point"])
def test_the_others_get_403(tmp_path, role):
    app, conn, http, account = setup(tmp_path)
    point_id = points.save_point(conn, {"name": "Точка А", "manager_name": "А", "channel": "panel"}) if role == "point" else None
    other = as_user(app, conn, "u" + role, role, point_id)
    assert other.get("/reviews").status_code == 403
    for path in ("/reviews/refresh", "/reviews/account/%d" % account, "/reviews/accounts", "/reviews/templates", "/reviews/ask", "/reviews/ask/auto"):
        assert other.post(path, data={"csrf": "tok", "load_on": "1", "body": "x", "on": "1", "ids": str(account),
                                      "load_on-%d" % account: "1"}).status_code == 403
    assert not reviews.account_flags(conn, account)["load_on"] and reviews.templates(conn) == [] and http.calls == []
    assert 'href="/reviews"' not in other.get("/whats-new").get_data(as_text=True)


def test_the_minute_sync_loads_only_the_accounts_with_the_load_on_and_once_an_hour(tmp_path):
    from tires_sync import cli
    conn, _account = db(tmp_path)
    box = SecretBox(Fernet.generate_key())
    on, off = connections.create_account(conn, "Первый", NOW, "o"), connections.create_account(conn, "Второй", NOW, "o")
    for account in (on, off):
        for name in ("client_id", "client_secret"):
            connections.set_secret(conn, box, "avito", account, name, "x", NOW, "o")
    reviews.set_account_flags(conn, on, True, False, False, NOW, "owner")
    http = FakeAvito()
    cli._reviews_look(conn, box, NOW, reviews_http=http)
    assert [r["review_id"] for r in reviews.list_reviews(conn, on)] == [1] and reviews.list_reviews(conn, off) == []
    assert http.writes() == []
    reads = len(http.calls)
    cli._reviews_look(conn, box, "2026-12-01T12:30:00", reviews_http=http)
    assert len(http.calls) == reads                                     # the hour has not passed


def test_asking_needs_the_load_and_the_page_says_so(tmp_path):
    app, conn, http, account = setup(tmp_path)
    owner = app.test_client()
    login(owner)
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "ask_on": "1"})
    assert reviews.account_flags(conn, account)["ask_on"] and reviews.ask_accounts(conn) == {}
    page = owner.get("/reviews").get_data(as_text=True)
    assert "data-ask-needs-load" in page and "не работает без «Загружать отзывы»" in page
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "ask_on": "1", "load_on": "1"})
    assert list(reviews.ask_accounts(conn)) == [account]


def test_a_network_miss_on_an_answer_is_a_message_not_a_500(tmp_path):
    app, conn, http, account = setup(tmp_path)
    owner = app.test_client()
    login(owner)
    owner.post("/reviews/account/%d" % account, data={"csrf": "tok", "load_on": "1", "answer_on": "1"})
    owner.post("/reviews/refresh", data={"csrf": "tok"})
    row = reviews.list_reviews(conn, account)[0]["id"]
    real = http.__call__

    def broken(method, url, headers, body):
        if "/ratings/v1/answers" in url:
            raise TimeoutError("timed out")
        return real(method, url, headers, body)
    app.config["AVITO_HTTP"] = broken
    answered = owner.post("/reviews/%d/answer" % row, data={"csrf": "tok", "text": "Спасибо!"})
    assert answered.status_code == 302
    assert "Не удалось проверить" in owner.get("/reviews").get_data(as_text=True)


def test_the_table_of_accounts_saves_at_once_and_a_column_for_all(tmp_path):
    """The owner 2026-12-04: no «Сохранить» in every row — a tick saves itself (fetch → JSON), «всем»/«никому» set a column."""
    app, conn, http, account = setup(tmp_path)
    second = connections.create_account(conn, "Второй", NOW, "o")
    owner = app.test_client()
    login(owner)
    page = owner.get("/reviews?tab=settings").get_data(as_text=True)
    assert 'action="/reviews/accounts"' in page and 'name="load_on-%d"' % second in page and 'value="ask_on:1"' in page
    assert 'action="/reviews/account/' not in page                      # no form per row any more
    ids = [("ids", str(account)), ("ids", str(second))]
    got = owner.post("/reviews/accounts", data=dict(ids + [("csrf", "tok"), ("ask_on-%d" % second, "1")]),
                     headers={"X-Requested-With": "fetch"})
    assert got.status_code == 200 and got.get_json()["needs_load"] == [second] and got.get_json()["changed"] == 1
    assert reviews.account_flags(conn, second)["ask_on"] and not reviews.account_flags(conn, account)["ask_on"]
    from werkzeug.datastructures import MultiDict
    form = MultiDict(ids + [("csrf", "tok"), ("ask_on-%d" % second, "1"), ("all", "load_on:1")])
    assert owner.post("/reviews/accounts", data=form).status_code == 302
    assert all(reviews.account_flags(conn, a)["load_on"] for a in (account, second))
    assert reviews.account_flags(conn, second)["ask_on"] and not reviews.account_flags(conn, account)["answer_on"]
    form = MultiDict(ids + [("csrf", "tok"), ("load_on-%d" % account, "1"), ("load_on-%d" % second, "1"), ("all", "load_on:0")])
    owner.post("/reviews/accounts", data=form)
    assert not any(reviews.account_flags(conn, a)["load_on"] for a in (account, second))
    assert reviews.account_flags(conn, second)["ask_on"]               # a column for all keeps the other columns as saved
    owner.post("/reviews/accounts", data=MultiDict([("csrf", "tok"), ("ids", str(account)), ("answer_on-%d" % account, "1")]),
               headers={"X-Requested-With": "fetch"})                  # the script sends one row: the other account is not touched
    assert reviews.account_flags(conn, account)["answer_on"] and reviews.account_flags(conn, second)["ask_on"]
    owner.post("/reviews/accounts", data=MultiDict([("csrf", "tok"), ("ids", "999"), ("load_on-999", "1")]))
    assert conn.execute("SELECT COUNT(*) FROM review_account WHERE account_id = 999").fetchone()[0] == 0
