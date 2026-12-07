"""«Оформить в WebMIM» (webmim_create): an order of the panel made in WebMIM by a button — the checks before, no doubles, a part made, the test server only,
the rights, and a test order kept away from the live reconciliation. A fake WebMIM only: no request leaves the tests."""
from __future__ import annotations

import json
import re
import socket
import urllib.error
import urllib.parse
from datetime import date

import pytest
from cryptography.fernet import Fernet

from panel_helpers import make_app, post, shared_mark_of
from order_fixtures import free_phone
from tires_sync import connections, order_points as points, order_report, orders, store, users, webmim_create, webmim_match, webmim_orders
from tires_sync.secretbox import SecretBox

NOW = "2026-10-23T12:00:00"
TODAY = date(2026, 10, 23)
TERRITORY = "85858701785"
PASSWORD = "длинный-пароль-1"


class FakeWebmim:
    """WebMIM's orders API as far as the button uses it. `fail[(method, path)]` is a list of what the next such calls do instead:
    "timeout" (nothing made, the network failed), "made-then-timeout" (made, the answer lost), "500", or a 422 text."""

    def __init__(self, payment_types=None, terms=None, shipments=None, addresses=None):
        self.payment_types = {"3": "безнал", "2": "физ.лицо"} if payment_types is None else payment_types
        self.terms = {"1": "Предоплата", "2": "Отсрочка"} if terms is None else terms
        self.shipments = {"1": "Доставка", "2": "Самовывоз"} if shipments is None else shipments
        self.addresses = [{"id": "77", "address": "СПб, Гамма"}, {"id": "78", "address": "СПб, Парнас"}] if addresses is None else addresses
        self.orders, self.items, self.fail, self.calls = [], {}, {}, []
        self.cabinet = None              # the rows of GET /api/v3/orders (webmim_cabinet); None: the login does not see the list (404)
        self.sessions = 0                # the v3 sessions open now (the login +1, the logout −1)
        self.stock = None                # the rows of POST /api/v2/assessment/goods-pack («Проценка»); None: the method is not there (404)

    def add_order(self, external, created="23.10.26 11:00:00"):
        order = {"id": 1000 + len(self.orders) + 1, "number": 5000 + len(self.orders) + 1, "externalNumber": external, "createDate": created,
                 "statusCode": "0", "statusDescription": "создано"}
        self.orders.append(order)
        self.items[str(order["id"])] = []
        return order

    def __call__(self, method, url, headers, body):
        parts = urllib.parse.urlsplit(url)
        path, query = parts.path, dict(urllib.parse.parse_qsl(parts.query))
        payload = json.loads(body.decode("utf-8")) if body else None
        self.calls.append((method, path, payload))
        key = (method, "/api/v2/orders/{id}/items" if path.startswith("/api/v2/orders/") and path.endswith("/items") else path)
        action = self.fail.get(key, []).pop(0) if self.fail.get(key) else None
        if action == "timeout":
            raise OSError("timed out")
        if action == "500":
            return 500, {}, b"{}"
        if action == "not-a-list":                                                  # 200, but the rows wrapped in an object
            status, data, extra = self._answer(method, path, query, payload)
            return status, extra, json.dumps({"items": data}, ensure_ascii=False).encode("utf-8")
        if action and action != "made-then-timeout":
            return 422, {}, json.dumps({"field": "checkMessage", "message": action}, ensure_ascii=False).encode("utf-8")
        status, data, extra = self._answer(method, path, query, payload)
        if action == "made-then-timeout":
            raise OSError("timed out")
        return status, extra, json.dumps(data, ensure_ascii=False).encode("utf-8")

    def _answer(self, method, path, query, payload):
        if path == "/api/v2/token":
            return 200, {"accessToken": "TOKEN-1", "tokenType": "bearer"}, {}
        if path == "/api/v3/auth/login":
            self.sessions += 1
            return 200, {"result": True, "authKey": "AUTH-%d" % self.sessions}, {}
        if path == "/api/v3/auth/logout":
            self.sessions -= 1
            return 200, {"result": True}, {}
        if path == "/api/v3/orders":
            return (404, {"message": "not found"}, {}) if self.cabinet is None else (200, {"data": list(self.cabinet)}, {})
        if path == "/api/v2/account/payment-types":
            return 200, self.payment_types, {}
        if path == "/api/v2/account/payment-terms":
            return 200, self.terms, {}
        if path == "/api/v2/account/shipment-types":
            return 200, self.shipments, {}
        if path == "/api/v2/addresses":
            return 200, self.addresses, {}
        if path == "/api/v2/orders" and method == "GET":
            page, per = int(query.get("page", 1)), int(query.get("per-page", 50))
            rows = list(reversed(self.orders))                                        # the newest first
            pages = max(1, -(-len(rows) // per))
            return 200, rows[(page - 1) * per: page * per], {"X-Pagination-Page-Count": str(pages)}
        if path == "/api/v2/orders" and method == "POST":
            order = dict(self.add_order(payload.get("externalNumber"), "23.10.26 12:00:00"), **{k: v for k, v in payload.items()})
            self.orders[-1] = order
            return 201, order, {}
        if path == "/api/v2/assessment/goods-pack":
            return (404, {"message": "not found"}, {}) if self.stock is None else (200, list(self.stock), {})
        order_id = path.split("/")[4]
        if method == "GET" and not path.endswith("/items"):                         # the order itself (webmim_invoice.after_place)
            order = next((o for o in self.orders if str(o["id"]) == order_id), None)
            return (200, order, {}) if order is not None else (404, {"message": "not found"}, {})
        if method == "GET":
            return 200, self.items.get(order_id, []), {"X-Pagination-Page-Count": "1"}
        rows = self.items.setdefault(order_id, [])
        for row in rows:
            if row["goodsId"] == payload["goodsId"] and row["territoryId"] == payload["territoryId"]:
                row["quantity"] = int(row["quantity"]) + payload["quantity"]           # WebMIM: the same position again adds to it
                return 201, row, {}
        row = dict(payload, price=4000, sum=4000 * payload["quantity"], goodsName="Шина " + payload["goodsId"], orderId=int(order_id))
        rows.append(row)
        return 201, row, {}

    def posts(self, path_end=""):
        return [c for c in self.calls if c[0] == "POST" and c[1] != "/api/v2/token" and c[1].endswith(path_end)]

    def held(self, order_id):
        return {r["goodsId"]: r["quantity"] for r in self.items.get(str(order_id), [])}


def db(tmp_path, server="test"):
    conn = store.connect(tmp_path / "t.db")
    orders.ensure_pipeline(conn, NOW)
    connections.set_config(conn, "webmim_orders", 0, {"server": server, "login": "api-bot"}, NOW, "owner")
    conn.commit()
    return conn


def point(conn, **fields):
    data = dict({"name": "Гамма", "manager_name": "Алексей", "manager_phone": "8 911 222-33-44", "channel": "vk", "webmim_address_id": "77",
                 "default_time": "10:00-18:00"}, **fields)
    return points.save_point(conn, data)


def card(conn, goods=(("111", 4), ("222", 2)), territory=TERRITORY, brand="b", point_id="auto", **fields):
    if point_id == "auto":
        found = conn.execute("SELECT id FROM point WHERE name = 'Гамма'").fetchone()
        point_id = found[0] if found else point(conn)
    data = dict({"client_name": "Иван", "client_phone": free_phone(conn, "+7 (911) 111-22-33"), "delivery_date": "2026-10-24", "point_id": point_id, "tags": "тест"}, **fields)
    if point_id is None:
        data.pop("point_id")
    card_id = orders.create_card(conn, data, NOW, "owner")
    for goods_id, qty in goods:
        orders.add_item(conn, card_id, goods_id=goods_id, name="Шина " + goods_id, brand_key=brand, season="summer", diameter=16, territory=territory,
                        qty=qty, sale_unit=5000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, now=NOW, author="owner")
    conn.commit()
    return card_id


def client_of(fake):
    from tires_sync import webmim_orders
    return webmim_orders.OrdersClient("https://mimtest.example", "api-bot", "pw-SECRET-1", http=fake)


def found(conn, card_id, fake, now=NOW, author="owner", **typed):
    """«Заказ есть» as the card does it: the order typed is read from WebMIM and shown, then the person confirms that reading."""
    seen = webmim_create.check(conn, card_id, client_of(fake), now, sleep=lambda _s: None, **typed)
    return webmim_create.resolve(conn, card_id, True, now, author, client=client_of(fake), confirm=seen["token"], sleep=lambda _s: None, **typed)


def place(conn, card_id, fake, server="test", now=NOW, today=TODAY):
    return webmim_create.place(conn, card_id, client_of(fake), server, now, today, "owner", sleep=lambda _s: None)


def events(conn, card_id):
    return [e["text"] for e in orders.list_events(conn, card_id)]


# ---- the whole way ---------------------------------------------------------------------------------------------------------------------

def test_the_order_and_its_positions_are_made_and_written_to_the_order(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, goods=(("111", 4), ("222", 2), ("111", 1)))
    stage_before = orders._row(conn, mine)["stage_id"]
    fake = FakeWebmim()
    result = place(conn, mine, fake)
    assert result["state"] == "done" and result["ok"]
    sent = fake.posts("/api/v2/orders")[0][2]
    # the owner 2026-10-29, as he fills the form by hand: «безнал», «Отсрочка», «Доставка», contact «Админ», the point's phone; 2026-11-06:
    # the hours 10:00-17:00 (not the point's 10:00-18:00), «Собственный номер» empty (no externalNumber); 2026-11-10: the note for the supplier «Грузим на ОТХ», the note of the order empty; no data of the client
    assert sent == {"orderDate": "24.10.26", "paymentType": 3, "paymentTerms": 2, "shipmentType": 1, "deliveryAddressId": "77",
                    "deliveryTime": "10:00-17:00", "deliveryPerson": "Админ", "deliveryPhone": "+7(911)222-33-44",
                    "noteForSupplier": "Грузим на ОТХ", "noteForSelf": ""}
    assert "externalNumber" not in sent
    assert [c[2] for c in fake.posts("/items")] == [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 5},
                                                     {"goodsId": "222", "territoryId": TERRITORY, "stockType": 0, "quantity": 2}]
    row = orders._row(conn, mine)
    assert (row["webmim_id"], row["webmim_number"], row["webmim_status"]) == ("1001", "5001", "создано")
    assert orders.get_stage(conn, stage_before)["code"] == "new"
    assert orders.get_card(conn, mine)["stage"]["code"] == "placed"                    # the owner 2026-10-23: placed in WebMIM — «Заказ оформлен»
    assert not [c for c in fake.calls if "approve" in c[1]]
    assert all(c[1].startswith("/api/v2/") for c in fake.calls)
    text = " | ".join(events(conn, mine))
    assert "безнал (id 3)" in text and "Отсрочка (id 2)" in text and "№5001" in text and "тестовый" in text.lower()
    assert "безнал (id 3)" in result["text"] and "Отсрочка (id 2)" in result["text"]
    state = webmim_create.get_state(conn, mine)
    assert state["server"] == "test" and state["state"] == "done" and state["webmim_id"] == "1001"


def stage(conn, code):
    return next(st for st in orders.list_stages(conn) if st["code"] == code)


def put_on(conn, card_id, code):
    """The card on a stage without the checks of the move (the setup of a test)."""
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage(conn, code)["id"], card_id))
    conn.commit()


@pytest.mark.parametrize("code", ["new", "talk", "wait"])
def test_a_full_success_moves_an_earlier_order_to_placed_the_ordinary_way(tmp_path, code):
    conn = db(tmp_path)
    mine = card(conn)
    put_on(conn, mine, code)
    result = place(conn, mine, FakeWebmim())
    assert result["ok"] and orders.get_card(conn, mine)["stage"]["code"] == "placed"
    line = "Этап: «%s» → «Заказ оформлен»" % stage(conn, code)["name"]
    texts = [t for t in events(conn, mine) if not t.startswith("Поля ответа WebMIM (заказ по id")]   # the grey record of the read after the press
    assert line in result["text"] and line in texts[0]                                    # the move's own record, after the result's
    assert "Оформлен в WebMIM" in texts[1]


@pytest.mark.parametrize("code", ["placed", "moving", "at_point"])
def test_an_order_at_placed_or_later_keeps_its_stage(tmp_path, code):
    conn = db(tmp_path)
    mine = card(conn)
    put_on(conn, mine, code)
    result = place(conn, mine, FakeWebmim())
    assert result["ok"] and orders.get_card(conn, mine)["stage"]["code"] == code and "Этап" not in result["text"]
    assert not [e for e in events(conn, mine) if e.startswith("Этап") or e.startswith("Перевод")]


@pytest.mark.parametrize("code", ["done", "cancel", "return"])
def test_a_closed_order_is_refused_without_asking_webmim_and_has_no_button(tmp_path, code):
    """The client may cancel the own order while a manager has «Заказать в МИМ» open (the review of client-ui2, 2026-10-31): a closed
    order is never made in WebMIM; the check is _claim's, under its lock."""
    conn = db(tmp_path)
    mine = card(conn)
    put_on(conn, mine, code)
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError, match="Заказ закрыт"):
        place(conn, mine, fake)
    assert fake.calls == [] and webmim_create.get_state(conn, mine) is None
    assert orders.get_card(conn, mine)["stage"]["code"] == code
    assert webmim_create.button(conn, orders.get_card(conn, mine), "test") is None
    assert any("Заказ закрыт" in t for _k, t in webmim_create.checks(conn, orders.get_card(conn, mine), TODAY))


def test_a_move_the_stage_refuses_leaves_the_order_and_says_why(tmp_path):
    """WebMIM needs no client name, «Заказ оформлен» does: the WebMIM order is made, the card stays where it was."""
    conn = db(tmp_path)
    mine = card(conn, client_name="")
    result = place(conn, mine, FakeWebmim())
    assert result["ok"] and result["state"] == "done" and orders._row(conn, mine)["webmim_id"] == "1001"
    assert orders.get_card(conn, mine)["stage"]["code"] == "new"
    assert "Этап не сменился (остался «Новый заказ»)" in result["stage_error"] and "имя клиента" in result["stage_error"]
    assert "Этап не сменился" not in result["text"]                                           # хвост З4: apart from the green result
    assert any(e.startswith("Перевод не выполнен") and "имя клиента" in e for e in events(conn, mine))


def test_a_crash_of_the_move_never_breaks_the_press(tmp_path, monkeypatch):
    conn = db(tmp_path)
    mine = card(conn)

    def boom(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(orders, "move_card", boom)
    result = place(conn, mine, FakeWebmim())
    assert result["ok"] and "Этап не сменился" in result["stage_error"] and orders.get_card(conn, mine)["stage"]["code"] == "new"
    assert webmim_create.get_state(conn, mine)["state"] == "done"


def test_a_part_made_keeps_the_stage(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    assert place(conn, mine, fake)["state"] == "partial"
    assert orders.get_card(conn, mine)["stage"]["code"] == "new"
    assert place(conn, mine, fake, now="2026-10-23T12:05:00")["state"] == "done"                 # «Досоздать»: now it is the first full success
    assert orders.get_card(conn, mine)["stage"]["code"] == "placed"


def test_the_test_server_journals_the_names_of_webmims_fields_never_their_values(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    original = fake._answer

    def answer(method, path, query, payload):
        status, data, extra = original(method, path, query, payload)
        if method == "POST" and path == "/api/v2/orders":
            data = dict(data, transferDoc={"number": "26R-922352", "date": "23.10.26"},
                        deliveryRequests=[{"id": 7, "trackNumber": "TRACK-SECRET"}])
        return status, data, extra
    fake._answer = answer
    place(conn, mine, fake)
    [line] = [e for e in orders.list_events(conn, mine) if e["text"].startswith("Поля ответа WebMIM на создание заказа")]
    assert line["level"] == "grey"
    for name in ("id", "number", "externalNumber", "transferDoc", "transferDoc.number", "deliveryRequests[].trackNumber"):
        assert name in line["text"].split(": ", 1)[1].rstrip(".").split(", ")
    assert "26R-922352" not in line["text"] and "TRACK-SECRET" not in line["text"] and "Иван" not in line["text"] and "1001" not in line["text"]


def test_the_live_server_journals_no_field_names_of_the_creation_only_of_the_read_after(tmp_path, monkeypatch):
    conn = db(tmp_path, server="prod")
    mine = card(conn)
    monkeypatch.setattr(webmim_create, "CREATE_SERVERS", ("test", "prod"))
    place(conn, mine, FakeWebmim(), server="prod")
    assert not [t for t in events(conn, mine) if t.startswith("Поля ответа WebMIM на создание заказа")]
    # the read of the order after the press (webmim_invoice, the owner 2026-11-07) names its fields on every server: names only, once
    [line] = [t for t in events(conn, mine) if t.startswith("Поля ответа WebMIM (заказ по id")]
    assert "номера счёта нет" in line and "1001" not in line


def test_neither_the_order_time_nor_the_points_goes_to_webmim(tmp_path):
    """The owner 2026-11-06: WebMIM gets 10:00-17:00 for every point; the order's own time and the point's default stay as they are."""
    conn = db(tmp_path)
    mine = card(conn, delivery_time="после 15:00")
    fake = FakeWebmim()
    place(conn, mine, fake)
    assert fake.posts("/api/v2/orders")[0][2]["deliveryTime"] == "10:00-17:00"
    assert orders._row(conn, mine)["delivery_time"] == "после 15:00"
    assert points.get_point(conn, orders._row(conn, mine)["point_id"])["default_time"] == "10:00-18:00"


def test_a_single_payment_type_is_not_taken_unless_it_is_beznal(tmp_path):
    """The owner 2026-10-29: «безнал» only; the only type of the dictionary is no longer taken whatever its name."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim(payment_types={"44430634001": "Оплата со счёта"})
    result = place(conn, mine, fake)
    assert result["state"] == "refused" and "Оплата со счёта" in result["text"] and not fake.posts()
    fake = FakeWebmim(payment_types={"44430634001": "Безнал"})
    place(conn, mine, fake)
    assert fake.posts("/api/v2/orders")[0][2]["paymentType"] == 44430634001


def test_the_fields_of_webmim_are_the_same_for_every_point(tmp_path):
    conn = db(tmp_path)
    for name, default in (("Янино", "09:00-17:00"), ("Мурино", "")):                  # no default time of the point: no refusal either
        mine = card(conn, point_id=point(conn, name=name, default_time=default))
        assert webmim_create.problems(conn, orders.get_card(conn, mine), TODAY) == []
        data = webmim_create.fields(conn, orders.get_card(conn, mine))
        assert (data["time"], data["person"], data["phone"], data["note"], data["self_note"]) == (
            "10:00-17:00", "Админ", "+7(911)222-33-44", "Грузим на ОТХ", "")
        assert "external" not in data


@pytest.mark.parametrize("kind, value, words", [
    ("payment_types", {"2": "физ.лицо", "5": "наличные"}, "Вид оплаты"),
    ("payment_types", {"5": "наличные"}, "Вид оплаты"),
    ("terms", {"1": "Предоплата"}, "Признак оплаты"),
    ("terms", {"1": "Предоплата", "2": "Отсрочка платежа"}, "Признак оплаты"),
    ("shipments", {"2": "Самовывоз"}, "доставка"),
])
def test_a_dictionary_without_the_wanted_value_refuses_with_its_values(tmp_path, kind, value, words):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim(**{kind: value})
    result = place(conn, mine, fake)
    assert result["state"] == "refused" and not result["ok"] and words.lower() in result["text"].lower()
    assert all(name in result["text"] for name in value.values())                      # the values of the dictionary are listed: no guessing
    assert not fake.posts() and orders._row(conn, mine)["webmim_id"] == ""


def test_the_points_address_must_be_one_of_the_servers(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, point_id=point(conn, name="Мурино", webmim_address_id="999"))
    fake = FakeWebmim()
    result = place(conn, mine, fake)
    assert result["state"] == "refused" and "999" in result["text"] and "77" in result["text"] and "СПб, Гамма" in result["text"]
    assert not fake.posts()


def test_webmims_refusal_of_the_order_is_shown_as_it_is_and_a_new_press_tries_again(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["Нельзя создавать заказ задним числом."]
    result = place(conn, mine, fake)
    assert result["state"] == "refused" and "Нельзя создавать заказ задним числом." in result["text"]
    assert orders._row(conn, mine)["webmim_id"] == "" and not fake.orders
    assert any("задним числом" in t for t in events(conn, mine))
    assert place(conn, mine, fake)["state"] == "done" and len(fake.orders) == 1


# ---- no doubles ------------------------------------------------------------------------------------------------------------------------

def test_an_order_with_a_webmim_number_already_is_refused_without_asking_webmim(tmp_path):
    conn = db(tmp_path)
    for fields in ({"webmim_number": "777"}, {"webmim_id": "888"}):
        mine = card(conn, **fields)
        fake = FakeWebmim()
        with pytest.raises(orders.OrderError, match="уже есть номер WebMIM"):
            place(conn, mine, fake)
        assert fake.calls == []


def test_a_done_order_is_not_made_again(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    place(conn, mine, fake)
    calls = len(fake.calls)
    with pytest.raises(orders.OrderError, match="уже оформлен"):
        place(conn, mine, fake)
    assert len(fake.calls) == calls and len(fake.orders) == 1


def test_a_second_press_while_the_first_runs_is_refused_and_a_stale_mark_is_not(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    conn.execute("INSERT INTO webmim_create (order_id, server, state, first_at, started_at, author, updated_at) VALUES (?, 'test', 'running', ?, ?, 'partner1', ?)",
                 (mine, NOW, "2026-10-23T11:58:00", "2026-10-23T11:58:00"))
    conn.commit()
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError, match="уже оформляется"):
        place(conn, mine, fake)
    assert fake.calls == []
    with pytest.raises(orders.OrderError, match="неизвестен: заказ мог создаться"):        # 11 minutes later: a killed worker's mark —
        place(conn, mine, fake, now="2026-10-23T12:09:00")                               # it may have made the order: never pressed again blindly
    assert fake.calls == []
    webmim_create.resolve(conn, mine, False, "2026-10-23T12:10:00", "owner")             # the owner looked: no order in the cabinet
    result = place(conn, mine, fake, now="2026-10-23T12:11:00")
    assert result["state"] == "done" and len(fake.orders) == 1


def test_the_mark_is_taken_before_webmim_is_asked(tmp_path, monkeypatch):
    conn = db(tmp_path)
    mine = card(conn)
    seen = []
    fake = FakeWebmim()

    def spy(*args):
        if not seen:
            other = store.connect(tmp_path / "t.db")
            seen.append(other.execute("SELECT state FROM webmim_create WHERE order_id = ?", (mine,)).fetchone())
            other.close()
        return fake(*args)
    webmim_create.place(conn, mine, client_of(spy), "test", NOW, TODAY, "owner", sleep=lambda _s: None)
    assert seen == [("running",)]                                                      # another window sees «оформляется» at the first request
    assert webmim_create.get_state(conn, mine)["state"] == "done"


def test_a_lost_answer_shuts_the_button_and_a_second_press_buys_nothing(tmp_path):
    """No number of the panel goes to WebMIM (the owner 2026-11-06), so a lost answer is never looked for: the next press is refused before
    WebMIM is asked, and says what to look for in the cabinet."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    first = place(conn, mine, fake)
    assert first["state"] == "unknown" and "мог создаться" in first["text"] and "Не нажимайте снова" in first["text"]
    assert "24.10.2026" in first["text"] and "WebMIM 77" in first["text"] and orders._row(conn, mine)["webmim_id"] == ""
    calls = len(fake.calls)
    for minute in ("12:01", "12:30", "18:00"):
        with pytest.raises(orders.OrderError, match="Повторное нажатие заблокировано"):
            place(conn, mine, fake, now="2026-10-23T%s:00" % minute)
    assert len(fake.calls) == calls and len(fake.orders) == 1 and len(fake.posts("/api/v2/orders")) == 1
    shown = webmim_create.button(conn, orders.get_card(conn, mine), "test", "2026-10-23T12:01:00")
    assert shown["label"] == "" and "неизвестен" in shown["held"] and webmim_create.get_state(conn, mine)["state"] == "unknown"


@pytest.mark.parametrize("failure", ["timeout", "500"])
def test_no_answer_at_all_shuts_the_button_too(tmp_path, failure):
    """A timeout or a 500 to the order may have made it: the panel cannot tell, a person looks; «заказа нет» opens a new press."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = [failure]
    assert place(conn, mine, fake)["state"] == "unknown"
    with pytest.raises(orders.OrderError, match="заблокировано"):
        place(conn, mine, fake, now="2026-10-23T12:01:00")
    text = webmim_create.resolve(conn, mine, False, "2026-10-23T12:02:00", "partner1")
    assert "заказа нет" in text and "partner1" in text
    assert any(t.startswith("Отметка снята вручную (partner1)") for t in events(conn, mine))
    assert place(conn, mine, fake, now="2026-10-23T12:03:00")["state"] == "done"
    assert len(fake.orders) == 1 and len(fake.posts("/api/v2/orders")) == 2


def test_the_order_found_in_the_cabinet_is_finished_by_dosozdat(tmp_path):
    """The order was made, its answer lost (no positions in it yet): the person types its id, «Досоздать» adds only what lacks."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    place(conn, mine, fake)
    text = found(conn, mine, fake, "2026-10-23T12:05:00", webmim_id="1001")
    assert "id 1001" in text and "Досоздать" in text and orders._row(conn, mine)["webmim_id"] == "1001"
    state = webmim_create.get_state(conn, mine)
    assert (state["state"], state["webmim_id"]) == ("partial", "1001")
    assert webmim_create.button(conn, orders.get_card(conn, mine), "test")["label"] == "Досоздать в тестовом WebMIM"
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 4}]      # a part is there already
    result = place(conn, mine, fake, now="2026-10-23T12:06:00")
    assert result["state"] == "done" and len(fake.orders) == 1 and len(fake.posts("/api/v2/orders")) == 1
    assert fake.held(1001) == {"111": 4, "222": 2} and [c[2]["goodsId"] for c in fake.posts("/items")] == ["222"]


def test_the_number_of_the_cabinet_is_found_in_the_cabinet(tmp_path):
    """The number typed is looked for in WebMIM's cabinet itself (the snapshot may be an hour old): not there — nothing changes."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    place(conn, mine, fake)
    with pytest.raises(orders.OrderError, match="нет в кабинете"):
        found(conn, mine, fake, number="5009")
    assert webmim_create.get_state(conn, mine)["state"] == "unknown" and orders._row(conn, mine)["webmim_id"] == ""
    found(conn, mine, fake, number="5001")
    row = orders._row(conn, mine)
    assert (row["webmim_id"], row["webmim_number"]) == ("1001", "5001")


def test_the_way_out_refuses_what_does_not_fit(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    with pytest.raises(orders.OrderError, match="снимать нечего"):
        webmim_create.resolve(conn, mine, False, NOW, "owner")                         # never pressed: nothing to take off
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["timeout"]
    place(conn, mine, fake)
    fake.add_order(None)                                                                # 1001: somebody else's order of the cabinet
    other = card(conn, webmim_id="1001")
    for kwargs, words in (({"webmim_id": "12a"}, "только цифры"), ({"number": "1" * 21}, "только цифры"), ({}, "Впишите ID"),
                          ({"webmim_id": "1001"}, "уже у заказа №%d" % other)):
        with pytest.raises(orders.OrderError, match=words):
            found(conn, mine, fake, **kwargs)
    fake.add_order(None)                                                                # 1002 / №5002: typed by hand, without its id
    by_hand = card(conn, webmim_number="5002")
    for kwargs in ({"number": "5002"}, {"webmim_id": "1002"}):
        with pytest.raises(orders.OrderError, match="№5002 уже у заказа №%d" % by_hand):
            found(conn, mine, fake, **kwargs)
    orders.update_card(conn, mine, {"webmim_id": "3003"}, NOW, "owner")
    with pytest.raises(orders.OrderError, match="другой ID"):
        found(conn, mine, fake, webmim_id="1001")
    with pytest.raises(orders.OrderError, match="вписан номер WebMIM"):
        webmim_create.resolve(conn, mine, False, NOW, "owner")
    assert webmim_create.get_state(conn, mine)["state"] == "unknown" and fake.posts("/api/v2/orders") == fake.posts("/api/v2/orders")[:1]


def test_a_wrong_digit_never_takes_the_mark_off(tmp_path):
    """«Заказ есть» with an id of no order of the cabinet, an unread cabinet, a reading not confirmed or changed since: nothing changes,
    and «Досоздать» never opens on somebody else's order."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    place(conn, mine, fake)
    before = (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine))

    def unchanged():
        assert (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine)) == before
        assert "Досоздать" not in (webmim_create.button(conn, orders.get_card(conn, mine), "test")["label"])
    with pytest.raises(orders.OrderError, match="нет в кабинете"):
        found(conn, mine, fake, webmim_id="1011")                                      # one digit wrong
    unchanged()
    for where, action in ((("GET", "/api/v2/orders"), "500"), (("GET", "/api/v2/orders/{id}/items"), "not-a-list")):
        fake.fail[where] = [action, action]                                            # a reading fails: refused, the mark stays
        with pytest.raises(orders.OrderError, match="не прочитан"):
            found(conn, mine, fake, webmim_id="1001")
        fake.fail[where] = []
        unchanged()
    with pytest.raises(orders.OrderError, match="проверьте его снова"):
        webmim_create.resolve(conn, mine, True, NOW, "owner", webmim_id="1001", client=client_of(fake), sleep=lambda _s: None)   # not shown
    unchanged()
    with pytest.raises(orders.OrderError, match="не настроен"):
        webmim_create.check(conn, mine, None, NOW, webmim_id="1001")
    seen = webmim_create.check(conn, mine, client_of(fake), NOW, webmim_id="1001", sleep=lambda _s: None)
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 4}]          # changed after it was shown
    with pytest.raises(orders.OrderError, match="изменился"):
        webmim_create.resolve(conn, mine, True, NOW, "owner", webmim_id="1001", client=client_of(fake), confirm=seen["token"], sleep=lambda _s: None)
    unchanged()
    assert not fake.posts("/items") and len(fake.posts("/api/v2/orders")) == 1


def test_the_reading_shows_the_date_the_positions_and_what_dosozdat_adds(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    place(conn, mine, fake)
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 3, "goodsName": "Шина 111"}]
    seen = webmim_create.check(conn, mine, client_of(fake), NOW, webmim_id="1001", sleep=lambda _s: None)
    assert (seen["id"], seen["number"], seen["created"], seen["early"]) == ("1001", "5001", "2026-10-23 12:00", "")
    fake.add_order(None, created="20.10.26 09:00:00")                                   # an old order of the cabinet: a loud warning
    assert "раньше нажатия" in webmim_create.check(conn, mine, client_of(fake), NOW, webmim_id="1002", sleep=lambda _s: None)["early"]
    assert seen["positions"] == ["«Шина 111» — 3 шт"] and seen["add"] == ["«Шина 111» — 1 шт", "«Шина 222» — 2 шт"]
    assert not fake.posts("/items")                                                    # a reading only
    text = webmim_create.resolve(conn, mine, True, NOW, "owner", webmim_id="1001", client=client_of(fake), confirm=seen["token"], sleep=lambda _s: None)
    assert "создан 2026-10-23 12:00" in text and "«Досоздать» добавит: «Шина 111» — 1 шт; «Шина 222» — 2 шт" in text
    shown = webmim_create.button(conn, orders.get_card(conn, mine), "test")
    assert "id 1001" in shown["confirm"] and "№5001" in shown["confirm"] and "«Шина 111» до 4 шт; «Шина 222» до 2 шт" in shown["confirm"]
    assert "Новый заказ не создаётся" in shown["confirm"]
    assert place(conn, mine, fake, now="2026-10-23T12:06:00")["state"] == "done" and fake.held(1001) == {"111": 4, "222": 2}


def test_a_refusal_or_a_pause_of_webmim_does_not_shut_the_button(tmp_path, monkeypatch):
    """WebMIM said no (422), or the panel did not ask at all (the pause after failures): nothing was made, a new press is open."""
    from tires_sync import reliability
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["Нельзя создавать заказ задним числом."]
    assert place(conn, mine, fake)["state"] == "refused"
    paused = reliability.ServiceUnavailable("webmim", 1_791_900_900.0, "HTTP 503")
    monkeypatch.setattr(webmim_orders.OrdersClient, "create_order", lambda self, body: (_ for _ in ()).throw(paused))
    result = place(conn, mine, fake, now="2026-10-23T12:01:00")
    assert result["state"] == "refused" and "ничего не создано" in result["text"]
    assert webmim_create.held_back(conn, orders.get_card(conn, mine), webmim_create.get_state(conn, mine), NOW) == ""


def test_a_worker_killed_while_the_order_is_made_shuts_the_button(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()

    def killed(method, url, headers, body):
        answer = fake(method, url, headers, body)
        if method == "POST" and url.endswith("/api/v2/orders"):
            raise SystemExit("the worker is stopped")
        return answer
    with pytest.raises(SystemExit):
        webmim_create.place(conn, mine, client_of(killed), "test", NOW, TODAY, "owner", sleep=lambda _s: None)
    assert webmim_create.get_state(conn, mine)["state"] == "unknown"
    with pytest.raises(orders.OrderError, match="заблокировано"):
        place(conn, mine, fake, now="2026-10-23T12:01:00")
    assert len(fake.orders) == 1 and len(fake.posts("/api/v2/orders")) == 1                   # the killed press's only


def test_the_press_never_reads_the_list_of_orders(tmp_path):
    """No number to look for: the first press goes straight to the order (an order of WebMIM with the panel's number is not a reason to stop)."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.add_order(str(mine), "22.10.26 09:00:00")
    assert place(conn, mine, fake)["state"] == "done"
    assert not [c for c in fake.calls if c[0] == "GET" and c[1] == "/api/v2/orders"]


def test_a_number_typed_while_the_press_runs_stops_the_positions(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()

    def typed(method, url, headers, body):
        answer = fake(method, url, headers, body)
        if method == "POST" and url.endswith("/api/v2/orders"):
            other = store.connect(tmp_path / "t.db")
            other.execute("UPDATE order_card SET webmim_number = '777' WHERE id = ?", (mine,))
            other.commit()
            other.close()
        return answer
    result = webmim_create.place(conn, mine, client_of(typed), "test", NOW, TODAY, "owner", sleep=lambda _s: None)
    assert result["state"] == "partial" and "другой номер" in result["text"] and "№5001 (id 1001)" in result["text"]
    assert not fake.posts("/items") and orders._row(conn, mine)["webmim_number"] == "777" and orders._row(conn, mine)["webmim_id"] == ""
    with pytest.raises(orders.OrderError):
        place(conn, mine, fake, now="2026-10-23T12:05:00")


def test_cleared_webmim_fields_shut_the_button_until_a_person_says(tmp_path):
    """The button made an order and its id was cleared from the card: a new press would buy twice (no number to find the old one by)."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    place(conn, mine, fake)
    orders.update_card(conn, mine, {"webmim_id": "", "webmim_number": "", "webmim_status": ""}, NOW, "owner")     # the rollback: fields cleared
    assert "очищены" in webmim_create.button(conn, orders.get_card(conn, mine), "test")["held"]
    calls = len(fake.calls)
    with pytest.raises(orders.OrderError, match="второй заказ"):
        place(conn, mine, fake, now="2026-10-23T12:05:00")
    assert len(fake.calls) == calls and len(fake.orders) == 1
    found(conn, mine, fake, "2026-10-23T12:06:00", webmim_id="1001")                                 # it is there: back to the card
    assert orders._row(conn, mine)["webmim_id"] == "1001"
    assert place(conn, mine, fake, now="2026-10-23T12:07:00")["state"] == "done" and len(fake.orders) == 1 and not fake.posts("/items")[2:]
    orders.update_card(conn, mine, {"webmim_id": "", "webmim_number": "", "webmim_status": ""}, NOW, "owner")
    fake.orders[0]["id"] = 9001                                                        # 1001 deleted in mimtest's cabinet, another order is there
    webmim_create.resolve(conn, mine, False, "2026-10-23T12:08:00", "owner", client=client_of(fake), sleep=lambda _s: None)
    assert place(conn, mine, fake, now="2026-10-23T12:09:00")["state"] == "done" and [o["id"] for o in fake.orders] == [9001, 1002]


def cleared(conn, fake):
    """The button made the order 1001 (№5001) in full, then its WebMIM fields were cleared from the card."""
    mine = card(conn)
    assert place(conn, mine, fake)["state"] == "done"
    orders.update_card(conn, mine, {"webmim_id": "", "webmim_number": "", "webmim_status": ""}, NOW, "owner")
    return mine


def test_the_known_id_is_offered_and_another_one_needs_its_own_confirmation(tmp_path):
    """Review 2026-11-06: the panel knows the id of the order its button made. The form offers it; a different id (a digit wrong) is refused
    unless the person says apart that it is another order, else «Досоздать» would add everything to somebody else's order."""
    conn = db(tmp_path)
    fake = FakeWebmim()
    mine = cleared(conn, fake)
    shown = webmim_create.button(conn, orders.get_card(conn, mine), "test")
    assert shown["held_id"] == "1001" and shown["known_id"] == "1001"
    fake.add_order(None)                                                                # 1002 / №5002: another order of the cabinet
    before = (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine))
    for typed in ({"webmim_id": "1002"}, {"number": "5002"}):
        with pytest.raises(orders.OrderError, match="создала заказ WebMIM id 1001"):
            found(conn, mine, fake, **typed)
    with pytest.raises(orders.OrderError, match="создала заказ WebMIM id 1001"):    # confirmed a reading, but not the other id
        seen = webmim_create.check(conn, mine, client_of(fake), NOW, webmim_id="1002", other=True, sleep=lambda _s: None)
        webmim_create.resolve(conn, mine, True, NOW, "owner", webmim_id="1002", client=client_of(fake), confirm=seen["token"], sleep=lambda _s: None)
    assert (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine)) == before
    assert webmim_create.check(conn, mine, client_of(fake), NOW, webmim_id="1001", sleep=lambda _s: None)["other"] == ""
    seen = webmim_create.check(conn, mine, client_of(fake), NOW, webmim_id="1002", other=True, sleep=lambda _s: None)
    assert "id 1001" in seen["other"] and "id 1002" in seen["other"]
    text = webmim_create.resolve(conn, mine, True, NOW, "owner", webmim_id="1002", client=client_of(fake), confirm=seen["token"], other=True,
                                 sleep=lambda _s: None)
    assert "id 1001" in text and orders._row(conn, mine)["webmim_id"] == "1002"


def test_no_order_is_said_only_after_the_known_id_is_read_in_the_cabinet(tmp_path):
    """Review 2026-11-06: «Заказа нет» while the panel knows the id the button made: the cabinet is read first (GETs only). The order is
    there: the mark stays and the order is shown; not read or no client: the mark stays; gone or cancelled: the mark comes off."""
    conn = db(tmp_path)
    fake = FakeWebmim()
    mine = cleared(conn, fake)
    before = (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine))
    posts = len(fake.posts())

    def refused(words, client):
        with pytest.raises(orders.OrderError, match=words):
            webmim_create.resolve(conn, mine, False, NOW, "owner", client=client, sleep=lambda _s: None)
        assert (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine)) == before
    refused(r"№5001 \(id 1001.*есть в кабинете", client_of(fake))
    refused("не настроен", None)
    fake.fail[("GET", "/api/v2/orders")] = ["500", "500"]
    refused("не прочитан", client_of(fake))
    fake.orders[0]["statusDescription"] = "Отменён"
    text = webmim_create.resolve(conn, mine, False, NOW, "owner", client=client_of(fake), sleep=lambda _s: None)
    assert "отменён" in text and webmim_create.get_state(conn, mine)["state"] == "refused"
    assert len(fake.posts()) == posts


def test_no_order_is_never_said_on_a_reading_that_is_empty_odd_or_cut(tmp_path, monkeypatch):
    """Review 2026-11-06 (the second look): «not found» is «not there» only after the whole cabinet is read strictly. An answer 200 that is
    not a list, an empty first page, more pages than the panel reads, a status «cancel requested»: the mark stays."""
    conn = db(tmp_path)
    fake = FakeWebmim()
    mine = cleared(conn, fake)
    fake.add_order(None)                                                                # 1002: another order, the newest
    before = (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine))

    def refused(words):
        with pytest.raises(orders.OrderError, match=words):
            webmim_create.resolve(conn, mine, False, NOW, "owner", client=client_of(fake), sleep=lambda _s: None)
        assert (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine)) == before
    fake.fail[("GET", "/api/v2/orders")] = ["not-a-list", "not-a-list"]
    refused("не прочитан")
    fake.fail[("GET", "/api/v2/orders")] = []
    kept = list(fake.orders)
    fake.orders[:] = []
    refused("не прочитан")
    fake.orders[:] = kept
    fake.orders[0]["statusDescription"] = "Запрошена отмена"                            # not cancelled yet: still a purchase
    refused("есть в кабинете")
    fake.orders[0]["statusDescription"] = "создано"
    fake.orders[0]["id"] = 9001                                                         # 1001 gone, but the reading is cut short
    monkeypatch.setattr(webmim_match, "PER_PAGE", 1)
    monkeypatch.setattr(webmim_match, "MAX_PAGES", 1)
    refused("не прочитан целиком")
    monkeypatch.setattr(webmim_match, "MAX_PAGES", 2)                                   # every page read: no order 1001
    assert "не найден в кабинете" in webmim_create.resolve(conn, mine, False, NOW, "owner", client=client_of(fake), sleep=lambda _s: None)


def test_the_mark_changed_while_the_cabinet_was_read_is_not_taken_off(tmp_path, monkeypatch):
    conn = db(tmp_path)
    fake = FakeWebmim()
    mine = cleared(conn, fake)
    monkeypatch.setattr(webmim_create, "_gone", lambda *_a: ("999", ""))                # another known id read than the one at the write
    with pytest.raises(orders.OrderError, match="Отметка изменилась"):
        webmim_create.resolve(conn, mine, False, NOW, "owner", client=client_of(fake), sleep=lambda _s: None)
    assert webmim_create.get_state(conn, mine)["webmim_id"] == "1001"


def test_a_cancelled_order_of_the_cabinet_is_never_bound(tmp_path):
    """Review 2026-11-06: an order cancelled in WebMIM is not the purchase: «Заказ есть» stops, nothing changes."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    place(conn, mine, fake)
    before = (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine))
    for status in ("Отменён", "отменен клиентом", "Аннулирован"):
        fake.orders[0]["statusDescription"] = status
        with pytest.raises(orders.OrderError, match="отменён"):
            found(conn, mine, fake, webmim_id="1001")
        assert (webmim_create.get_state(conn, mine), dict(orders._row(conn, mine)), events(conn, mine)) == before


@pytest.mark.parametrize("quantity", ["две", None])
def test_an_unread_quantity_in_webmim_adds_nothing(tmp_path, quantity):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    place(conn, mine, fake)
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": quantity}]
    calls = len(fake.posts("/items"))
    result = place(conn, mine, fake, now="2026-10-23T12:05:00")
    assert result["state"] == "partial" and "не разобрано" in result["text"] and len(fake.posts("/items")) == calls


def test_a_quantity_given_as_text_counts(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    place(conn, mine, fake)
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": "3"}]
    assert place(conn, mine, fake, now="2026-10-23T12:05:00")["state"] == "done"
    assert fake.posts("/items")[-2][2]["quantity"] == 1


def test_the_secrets_never_reach_the_journal_or_the_result(tmp_path):
    conn = db(tmp_path)
    texts = []
    for failure in (["timeout"], ["500"], ["Нет остатка"]):
        mine = card(conn)
        fake = FakeWebmim()
        fake.fail[("POST", "/api/v2/orders")] = list(failure)
        texts.append(place(conn, mine, fake)["text"])
        texts += events(conn, mine) + [webmim_create.get_state(conn, mine)["result"]]
    assert texts and not any("pw-SECRET-1" in t or "TOKEN-1" in t or "api-bot" in t for t in texts)


# ---- a part made -----------------------------------------------------------------------------------------------------------------------

def test_a_refused_position_leaves_the_order_and_a_new_press_adds_only_what_is_missing(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    original = fake._answer

    def answer(method, path, query, payload):
        if method == "POST" and path.endswith("/items") and payload["goodsId"] == "222" and not getattr(answer, "done", False):
            answer.done = True
            return 422, {"field": "checkMessage", "message": "Недостаточно товара на территории 85858701785"}, {}
        return original(method, path, query, payload)
    fake._answer = answer
    first = place(conn, mine, fake)
    assert first["state"] == "partial" and "Недостаточно товара" in first["text"] and "Досоздать" in first["text"]
    assert orders._row(conn, mine)["webmim_id"] == "1001" and fake.held(1001) == {"111": 4}
    assert any("недосоздан" in t.lower() for t in events(conn, mine))
    calls = len(fake.posts("/items"))
    second = place(conn, mine, fake, now="2026-10-23T12:05:00")
    assert second["state"] == "done" and len(fake.orders) == 1
    assert [c[2]["goodsId"] for c in fake.posts("/items")[calls:]] == ["222"] and fake.held(1001) == {"111": 4, "222": 2}


def test_a_position_part_in_webmim_gets_only_the_difference(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    assert place(conn, mine, fake)["state"] == "partial"
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 1}]       # the lost answer: one made
    assert place(conn, mine, fake, now="2026-10-23T12:05:00")["state"] == "done"
    assert fake.held(1001) == {"111": 4, "222": 2}


def test_more_in_webmim_than_in_the_order_is_left_and_said(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    place(conn, mine, fake)
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 6}]
    result = place(conn, mine, fake, now="2026-10-23T12:05:00")
    assert fake.held(1001) == {"111": 6, "222": 2} and "больше" in result["text"]
    assert not any(c[0] in ("PUT", "DELETE") for c in fake.calls)


class SlowWebmim(FakeWebmim):
    """WebMIM that does not answer a dictionary in time (the socket's timeout, as urllib raises it), or answers nothing at all: before the order."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def __call__(self, method, url, headers, body):
        if method == "GET" and urllib.parse.urlsplit(url).path == "/api/v2/account/shipment-types":
            raise self.error
        return super().__call__(method, url, headers, body)


@pytest.mark.parametrize("error, words", [
    (socket.timeout("timed out"), "WebMIM не ответил вовремя"),
    (urllib.error.URLError(socket.timeout("timed out")), "WebMIM не ответил вовремя"),
    (ConnectionRefusedError("refused"), "WebMIM недоступен"),
    (OSError("network is down"), "WebMIM недоступен"),
])
def test_a_slow_webmim_is_told_from_an_unreachable_one(tmp_path, error, words):
    """Review 2026-10-23: a timeout said «WebMIM недоступен»; it is «не ответил вовремя» now. Nothing is made either way."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = SlowWebmim(error)
    result = place(conn, mine, fake)
    assert result["state"] == "refused" and result["text"].startswith(words) and "ничего не создано" in result["text"] and not fake.posts()


def test_the_positions_stop_when_the_time_is_up(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    ticks = iter([0.0, 0.0, 100.0, 100.0, 100.0, 100.0])
    result = webmim_create.place(conn, mine, client_of(fake), "test", NOW, TODAY, "owner", sleep=lambda _s: None, clock=lambda: next(ticks, 100.0))
    assert result["state"] == "partial" and orders._row(conn, mine)["webmim_id"] == "1001"


def test_finishing_a_part_made_the_next_day_is_not_stopped_by_the_date(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    assert place(conn, mine, fake)["state"] == "partial"
    later = place(conn, mine, fake, now="2026-10-25T10:00:00", today=date(2026, 10, 25))          # the delivery date (24th) has passed
    assert later["state"] == "done" and fake.held(1001) == {"111": 4, "222": 2}


@pytest.mark.parametrize("answer", ["not-a-list", "no-goods-id"])
def test_positions_webmim_gives_unread_never_double_the_quantity(tmp_path, answer):
    """«Досоздать» after a part made: WebMIM's answer 200 with the positions not as a list, or a row without goodsId, must not read as «none
    there» — all would be sent again and WebMIM adds them to what is there (4 become 8). Nothing is added, the text says why."""
    import copy
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    place(conn, mine, fake)
    fake.items["1001"] = [{"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 4},
                          {"goodsId": "222", "territoryId": TERRITORY, "stockType": 0, "quantity": 2}]
    if answer == "not-a-list":
        fake.fail[("GET", "/api/v2/orders/{id}/items")] = ["not-a-list", "not-a-list"]
    else:
        fake.items["1001"][1].pop("goodsId")
    held, posts = copy.deepcopy(fake.items["1001"]), len(fake.posts("/items"))
    result = place(conn, mine, fake, now="2026-10-23T12:05:00")
    assert result["state"] == "partial" and not result["ok"] and len(fake.posts("/items")) == posts and fake.items["1001"] == held
    assert ("не список позиций" if answer == "not-a-list" else "без кода товара") in result["text"]
    assert webmim_create.get_state(conn, mine)["webmim_id"] == "1001"                  # the state as before: «Досоздать» again later


def test_an_order_found_after_its_date_is_finished(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    place(conn, mine, fake)
    found(conn, mine, fake, "2026-10-25T09:00:00", webmim_id="1001")
    later = place(conn, mine, fake, now="2026-10-25T10:00:00", today=date(2026, 10, 25))          # the delivery date (24th) has passed
    assert later["state"] == "done" and len(fake.orders) == 1 and fake.held(1001) == {"111": 4, "222": 2}


def test_the_test_server_makes_only_the_orders_tagged_test(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, tags="срочно")
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError, match="тегом «тест»"):
        place(conn, mine, fake)
    assert fake.calls == [] and webmim_create.button(conn, orders.get_card(conn, mine), "test") is None
    assert place(conn, card(conn, tags="срочно, Тест"), fake)["state"] == "done"


def test_the_client_is_made_for_the_server_the_button_checked(tmp_path):
    conn = db(tmp_path, server="prod")
    box = SecretBox(Fernet.generate_key())
    connections.set_secret(conn, box, "webmim_orders", 0, "password", "pw-SECRET-1", NOW, "owner")
    conn.commit()
    assert "mimtest" in repr(webmim_match.client_for(conn, box, FakeWebmim(), "test")._base)


# ---- the checks before -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("make, words", [
    (lambda conn: card(conn, deal_kind="stock"), "наличия точки"),
    (lambda conn: card(conn, goods=()), "позиций"),
    (lambda conn: card(conn, goods=(("x-0123456789ab", 4),)), "кода WebMIM"),
    (lambda conn: card(conn, brand="S2:cordiant"), "другого поставщика"),
    (lambda conn: card(conn, territory=""), "территори"),
    (lambda conn: card(conn, point_id=None), "точк"),
    (lambda conn: card(conn, point_id=point(conn, name="Телефон", manager_phone="+44 20 7946 0958")), "телефон не российский"),
    (lambda conn: card(conn, delivery_date=""), "дат"),
    (lambda conn: card(conn, delivery_date="2026-10-22"), "прошл"),
])
def test_a_check_before_refuses_and_nothing_goes_to_webmim(tmp_path, make, words):
    conn = db(tmp_path)
    mine = make(conn)
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError) as err:
        place(conn, mine, fake)
    assert words.lower() in str(err.value).lower()
    assert fake.calls == [] and webmim_create.get_state(conn, mine) is None


def test_a_point_without_an_address_is_refused_with_the_servers_addresses(tmp_path):
    """The owner 2026-10-23 (№429): the address had to be found by a roundabout way. The refusal lists the server's addresses (a read only)."""
    conn = db(tmp_path)
    mine = card(conn, point_id=point(conn, name="Без адреса", webmim_address_id=""))
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError) as err:
        place(conn, mine, fake)
    text = str(err.value)
    assert "не указан адрес доставки WebMIM" in text and "Адреса доставки на сервере «Тестовый сервер (mimtest)»: 77 — СПб, Гамма; 78 — СПб, Парнас" in text
    assert {c[0] for c in fake.calls} == {"GET"} and [c[1] for c in fake.calls][-1] == "/api/v2/addresses"
    assert webmim_create.get_state(conn, mine) is None


def test_the_addresses_not_read_do_not_hide_the_refusal(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, point_id=point(conn, name="Без адреса", webmim_address_id=""))
    fake = FakeWebmim()
    fake.fail[("GET", "/api/v2/addresses")] = ["timeout"]
    with pytest.raises(orders.OrderError) as err:
        place(conn, mine, fake)
    assert "не указан адрес доставки WebMIM" in str(err.value) and "Список адресов WebMIM получить не удалось" in str(err.value)


def test_other_refusals_do_not_ask_webmim_for_the_addresses(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, delivery_date="")
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError):
        place(conn, mine, fake)
    assert fake.calls == []


def test_positions_of_two_territories_are_refused(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, goods=(("111", 4),))
    orders.add_item(conn, mine, goods_id="333", name="Шина 333", brand_key="b", season="summer", diameter=16, territory="99999999999",
                    qty=4, sale_unit=5000, supplier_price=4000, terms=None, fee_pct=0, promo_pct=0, now=NOW, author="owner")
    conn.commit()
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError, match="разных территорий"):
        place(conn, mine, fake)
    assert fake.calls == []


# ---- the test server only --------------------------------------------------------------------------------------------------------------

def test_the_live_server_takes_a_persons_press(tmp_path):
    """The owner 2026-11-06: «Заказ МИМ кнопкой» on the live server; no tag needed there, the same fields as on the test server."""
    conn = db(tmp_path, server="prod")
    mine = card(conn, tags="")
    fake = FakeWebmim()
    result = place(conn, mine, fake, server="prod")
    assert result["ok"] and "боевой сервер" in result["text"] and webmim_create.get_state(conn, mine)["server"] == "prod"
    sent = fake.posts("/api/v2/orders")[0][2]
    assert sent["deliveryTime"] == "10:00-17:00" and sent["noteForSupplier"] == "Грузим на ОТХ" and sent["noteForSelf"] == "" and "externalNumber" not in sent


def test_an_order_made_on_one_server_is_not_continued_on_another(tmp_path, monkeypatch):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["timeout"]
    assert place(conn, mine, fake)["state"] == "partial"
    monkeypatch.setattr(webmim_create, "CREATE_SERVERS", ("test", "prod"))
    with pytest.raises(orders.OrderError, match="другом сервере"):
        place(conn, mine, fake, server="prod")


def live_order(conn, order_id, number):
    live = {"id": order_id, "number": number, "status_code": "20", "status_text": "подтверждено", "create_date": "2026-10-23T10:00:00",
            "external_number": "", "customer_name": "Иван", "customer_phone_norm": "9111112233", "sum": 24000.0,
            "items": json.dumps([{"goods_id": "111", "name": "Шина", "qty": 4, "price": 4000, "sum": 16000},
                                 {"goods_id": "222", "name": "Шина", "qty": 2, "price": 4000, "sum": 8000}]),
            "fingerprint": "", "seen_at": NOW, "items_at": NOW}
    conn.execute("INSERT INTO webmim_order (server, %s) VALUES ('prod', %s)" % (", ".join(live), ", ".join("?" * len(live))), tuple(live.values()))


def test_a_test_order_is_kept_away_from_the_live_reconciliation(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    place(conn, mine, FakeWebmim())                                                     # test: id 1001, number 5001
    connections.set_config(conn, "webmim_orders", 0, {"server": "prod", "login": "api-bot"}, NOW, "owner")
    live_order(conn, "1001", "5001")                                                   # the same number, phone and positions: a strong hint
    conn.commit()
    block = webmim_match.card_block(conn, orders.get_card(conn, mine))
    assert block["order"] is None and block["test_order"] and not block["not_found"] and block["hints"] == []
    rec = webmim_match.reconcile(conn, TODAY)
    assert rec["paired"] == 0 and mine not in [c["id"] for c in rec["not_found"] + rec["unpaired"]]
    assert [o["id"] for o in rec["lonely"]] == ["1001"]                                 # the live order stays free for its own order
    assert order_report.webmim_prices(conn, {mine}) == {}
    with pytest.raises(orders.OrderError):
        webmim_match.link(conn, mine, "1001", NOW, "owner")
    other = card(conn)
    webmim_match.link(conn, other, "1001", NOW, "owner")                                # the live order pairs with an order of the panel as before
    assert orders._row(conn, other)["webmim_id"] == "1001"


def test_a_test_order_whose_number_the_live_server_lacks_is_not_reported_missing(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    place(conn, mine, FakeWebmim())
    connections.set_config(conn, "webmim_orders", 0, {"server": "prod", "login": "api-bot"}, NOW, "owner")
    live_order(conn, "2001", "6001")                                                   # a live order like ours: it would be suggested
    conn.commit()
    block = webmim_match.card_block(conn, orders.get_card(conn, mine))
    assert block["test_order"] and not block["not_found"] and block["hints"] == []
    rec = webmim_match.reconcile(conn, TODAY)
    assert mine not in [c["id"] for c in rec["not_found"] + rec["unpaired"]]


def test_a_test_order_is_shown_as_its_own_on_the_test_server(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    place(conn, mine, FakeWebmim())
    block = webmim_match.card_block(conn, orders.get_card(conn, mine))
    assert not block["test_order"]                                                      # the test server: its own order, the usual block


def test_a_number_typed_by_hand_later_is_not_a_test_order(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    place(conn, mine, FakeWebmim())
    orders.update_card(conn, mine, {"webmim_id": "", "webmim_number": "9999"}, NOW, "owner")
    connections.set_config(conn, "webmim_orders", 0, {"server": "prod", "login": "api-bot"}, NOW, "owner")
    conn.commit()
    assert not webmim_match.card_block(conn, orders.get_card(conn, mine))["test_order"]


# ---- the page and the rights -----------------------------------------------------------------------------------------------------------

PANEL_NOW = "2026-10-07T15:00:00"          # make_app's clock: 12:00 UTC, the panel shows Moscow


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    box = SecretBox(Fernet.generate_key())
    fake = FakeWebmim()
    app = make_app(tmp_path, SECRET_BOX=box, WEBMIM_HTTP=fake)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, PANEL_NOW)
    connections.set_config(conn, "webmim_orders", 0, {"server": "test", "login": "api-bot"}, PANEL_NOW, "owner")
    connections.set_secret(conn, box, "webmim_orders", 0, "password", "pw-SECRET-1", PANEL_NOW, "owner")
    conn.commit()
    return app, conn, fake


def person(app, conn, role, point_id=None):
    users.add_user(conn, role + "1", PASSWORD, PANEL_NOW, role=role, point_id=point_id)
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = role + "1", store.get_session_epoch(conn, role + "1"), "tok"
    return client


def test_the_owner_and_the_partner_press_the_button_on_the_card(panel):
    app, conn, fake = panel
    first = card(conn, delivery_date="2026-10-08")
    second = card(conn, delivery_date="2026-10-08", point_id=point(conn, name="Парнас", webmim_address_id="78"))
    for login_, mine in (("owner", first), ("partner", second)):
        client = person(app, conn, login_) if login_ != "owner" else app.test_client()
        if login_ == "owner":
            with client.session_transaction() as session:
                session["user"], session["epoch"], session["csrf"] = "owner", 0, "tok"
                session["pw"] = shared_mark_of(client.application)
        html = client.get("/orders/%d" % mine).get_data(as_text=True)
        # the owner 2026-10-29: «Заказать в МИМ» opens the window «Подтверждение»; «Подтвердить» posts what the window showed
        assert "Заказать в МИМ</button>" in html and "Подтверждение заказа в МИМ" in html and "номер тестового заказа впишется" in html
        assert 'action="/orders/%d/webmim/create"' % mine in html and "Оформить в тестовом WebMIM" not in html
        assert "сообщения об оформлении уйдут сами" in html and "сообщения не меняются" not in html
        # review L2 (2026-10-23): every case the message does not go, no template name, nothing that reads as «a sent message can be wiped»
        for words in ("перейдёт в «Заказ оформлен»", "менеджеру точки в ВК", "номера перемещения", "нет чата Авито", "уже отправлено",
                      "пропустили вручную", "Ушедшее сообщение не удалить"):
            assert words in html
        assert "«Клиенту: заказ оформлен»" not in html and "сотрите" not in html
        seen = re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)
        assert seen == webmim_create.fingerprint(conn, orders.get_card(conn, mine))
        response = post(client, "/orders/%d/webmim/create" % mine, "tok", seen=seen)
        assert response.status_code == 302
        html = client.get("/orders/%d" % mine).get_data(as_text=True)
        assert "Оформлен в WebMIM" in html and "безнал (id 3)" in html
        assert "в тестовом WebMIM</button>" not in html
    assert len(fake.orders) == 2 and orders._row(conn, second)["webmim_number"] == "5002"


def owner_client(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = "owner", 0, "tok"
        session["pw"] = shared_mark_of(client.application)
    return client


def test_the_live_server_shows_the_window_with_the_sum_and_takes_the_press(panel):
    app, conn, fake = panel
    connections.set_config(conn, "webmim_orders", 0, {"server": "prod", "login": "api-bot"}, PANEL_NOW, "owner")
    conn.commit()
    mine = card(conn, delivery_date="2026-10-08", tags="")
    client = owner_client(app)
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert "только по слову администратора" not in html and "Заказать в МИМ</button>" in html and "настоящий заказ у поставщика" in html
    window = html[html.index("Подтверждение заказа в МИМ"):html.index("data-supplier-go")]
    assert "Сумма закупки" in window and "24 000" in window.replace("\xa0", " ").replace("&nbsp;", " ")        # 4 + 2 tyres × 4 000
    for words in ("адрес WebMIM 77", "08.10.2026", "Шина 111", "Шина 222", "10:00-17:00", "Примечание для поставщика</dt><dd>Грузим на ОТХ", "Примечание к заказу</dt><dd>пусто",
                  "Собственный номер</dt><dd>пусто"):
        assert words in window
    assert "10:00-18:00" not in window
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)
    assert post(client, "/orders/%d/webmim/create" % mine, "tok", seen=seen).status_code == 302
    assert orders._row(conn, mine)["webmim_id"] == "1001" and webmim_create.get_state(conn, mine)["server"] == "prod"


def test_the_way_out_is_on_the_card_for_the_owner_and_the_partner_only(panel):
    app, conn, fake = panel
    mine = card(conn, delivery_date="2026-10-08")
    fake.fail[("POST", "/api/v2/orders")] = ["made-then-timeout"]
    client = owner_client(app)
    seen = webmim_create.fingerprint(conn, orders.get_card(conn, mine))
    post(client, "/orders/%d/webmim/create" % mine, "tok", seen=seen)
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert "data-webmim-held" in html and "Заказа в WebMIM нет</button>" in html and 'action="/orders/%d/webmim/resolve"' % mine in html
    assert 'data-open-modal="supplier-window">Заказать в МИМ' not in html and "Кнопка закрыта" in html
    post(client, "/orders/%d/webmim/create" % mine, "tok", seen=seen)                       # a second press: refused, nothing sent
    assert len(fake.posts("/api/v2/orders")) == 1
    for role in ("chats", "viewer"):
        other = person(app, conn, role)
        assert other.post("/orders/%d/webmim/resolve" % mine, data={"csrf": "tok", "found": "0"}).status_code == 403
    assert webmim_create.get_state(conn, mine)["state"] == "unknown"
    partner = person(app, conn, "partner")
    post(partner, "/orders/%d/webmim/resolve" % mine, "tok", found="1", webmim_id="1001")       # a reading only: shown, nothing changed
    assert orders._row(conn, mine)["webmim_id"] == "" and webmim_create.get_state(conn, mine)["state"] == "unknown"
    html = partner.get("/orders/%d" % mine).get_data(as_text=True)
    assert "data-webmim-check" in html and "Заказ WebMIM №5001 (id 1001" in html and "создан 2026-10-23 12:00" in html
    assert "«Досоздать» добавит: «Шина 111» — 4 шт; «Шина 222» — 2 шт" in html
    token = re.search(r'name="confirm" value="([0-9a-f]+)"', html).group(1)
    post(partner, "/orders/%d/webmim/resolve" % mine, "tok", found="1", webmim_id="1001", confirm=token)
    assert orders._row(conn, mine)["webmim_id"] == "1001" and webmim_create.get_state(conn, mine)["state"] == "partial"
    assert "data-webmim-check" not in partner.get("/orders/%d" % mine).get_data(as_text=True)
    assert any(t.startswith("Отметка снята вручную (partner1)") for t in events(conn, mine))
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert "Досоздать в тестовом WebMIM</button>" in html and "Заказ будет создан в WebMIM" not in html
    assert "позиции добавятся в заказ WebMIM №5001 (id 1001, Тестовый сервер (mimtest))" in html and "«Шина 111» до 4 шт; «Шина 222» до 2 шт" in html


def test_the_card_offers_the_known_id_and_reads_it_before_no_order(panel):
    """Review 2026-11-06 on the card: the id the button made is in the form, another id needs «Это другой заказ», «Заказа нет» is refused
    while that order is in the cabinet."""
    app, conn, fake = panel
    mine = card(conn, delivery_date="2026-10-08")
    client = owner_client(app)
    post(client, "/orders/%d/webmim/create" % mine, "tok", seen=webmim_create.fingerprint(conn, orders.get_card(conn, mine)))
    orders.update_card(conn, mine, {"webmim_id": "", "webmim_number": "", "webmim_status": ""}, PANEL_NOW, "owner")
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert re.search(r'name="webmim_id"[^>]*value="1001"', html) and "data-webmim-known" in html and 'name="other" value="1"' in html
    assert "Панель сначала прочитает в кабинете заказ id 1001" in html
    post(client, "/orders/%d/webmim/resolve" % mine, "tok", found="0")
    assert webmim_create.get_state(conn, mine)["webmim_id"] == "1001" and "есть в кабинете" in client.get("/orders/%d" % mine).get_data(as_text=True)
    fake.add_order(None)                                                                    # 1002: another order of the cabinet
    post(client, "/orders/%d/webmim/resolve" % mine, "tok", found="1", webmim_id="1002")
    assert "data-webmim-check" not in client.get("/orders/%d" % mine).get_data(as_text=True)
    post(client, "/orders/%d/webmim/resolve" % mine, "tok", found="1", webmim_id="1002", other="1")
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert "data-webmim-check-other" in html and 'name="other" value="1">' in html
    token = re.search(r'name="confirm" value="([0-9a-f]+)"', html).group(1)
    post(client, "/orders/%d/webmim/resolve" % mine, "tok", found="1", webmim_id="1002", confirm=token, other="1")
    assert orders._row(conn, mine)["webmim_id"] == "1002" and len(fake.posts("/api/v2/orders")) == 1


def test_a_press_at_work_is_shown_on_the_card(panel):
    app, conn, fake = panel
    mine = card(conn, delivery_date="2026-10-08")
    conn.execute("INSERT INTO webmim_create (order_id, server, state, first_at, started_at, author, result, updated_at) "
                 "VALUES (?, 'test', 'running', ?, ?, 'partner1', 'старый итог', ?)", (mine, PANEL_NOW, PANEL_NOW, PANEL_NOW))
    conn.commit()
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = "owner", 0, "tok"
        session["pw"] = shared_mark_of(client.application)
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert "Оформляется в WebMIM (нажал partner1" in html and "старый итог" not in html


def test_the_others_have_no_button_and_are_refused(panel):
    app, conn, fake = panel
    mine_point = point(conn)
    mine = card(conn, delivery_date="2026-10-08", point_id=mine_point)
    for role, point_id in (("chats", None), ("viewer", None), ("point", mine_point)):
        client = person(app, conn, role, point_id)
        html = client.get("/orders/%d" % mine).get_data(as_text=True)
        assert "WebMIM</button>" not in html and "webmim/create" not in html
        assert client.post("/orders/%d/webmim/create" % mine, data={"csrf": "tok"}).status_code == 403
        assert client.post("/orders/%d/webmim/cabinet" % mine, data={"csrf": "tok"}).status_code == 403     # the cabinet's poll too (09.11)
    assert fake.calls == [] and orders._row(conn, mine)["webmim_id"] == ""
    assert users.has_right("owner", "supplier") and users.has_right("partner", "supplier")
    assert not any(users.has_right(r, "supplier") for r in ("chats", "point", "viewer"))


# ---- review round 1 (2026-10-23) -------------------------------------------------------------------------------------------------------

def test_a_card_gone_during_the_move_never_breaks_the_press(tmp_path, monkeypatch):
    conn = db(tmp_path)
    mine = card(conn)
    real = orders.get_card

    def gone(conn_, card_id):
        if (webmim_create.get_state(conn_, card_id) or {}).get("state") == "done":
            raise orders.OrderError("Такого заказа нет.")
        return real(conn_, card_id)
    monkeypatch.setattr(orders, "get_card", gone)
    result = place(conn, mine, FakeWebmim())
    assert result["ok"] and "Этап не сменился" in result["stage_error"]


def test_a_press_at_work_does_not_ask_webmim_for_the_addresses(tmp_path):
    """A refusal that is not about the address (here: the order is being made) asks WebMIM nothing, even for a point without its address."""
    conn = db(tmp_path)
    mine = card(conn)
    conn.execute("INSERT INTO webmim_create (order_id, server, state, first_at, started_at, author, webmim_id, result, updated_at) "
                 "VALUES (?, 'test', 'running', ?, ?, 'owner', '', '', ?)", (mine, NOW, NOW, NOW))
    conn.execute("UPDATE point SET webmim_address_id = '' WHERE name = 'Гамма'")
    conn.commit()
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError) as err:
        place(conn, mine, fake)
    assert "уже оформляется" in str(err.value) and "Адреса доставки" not in str(err.value) and fake.calls == []


class GatewayTimeout(FakeWebmim):
    def __call__(self, method, url, headers, body):
        if method == "GET" and urllib.parse.urlsplit(url).path == "/api/v2/account/payment-types":
            return 504, {}, b"{}"
        return super().__call__(method, url, headers, body)


def test_a_gateway_timeout_is_a_slow_webmim(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    result = place(conn, mine, GatewayTimeout())
    assert result["state"] == "refused" and result["text"].startswith("WebMIM не ответил вовремя")


def test_a_stage_that_did_not_change_is_a_red_line_apart_from_the_green_result(panel):
    """Хвост З4: «Этап не сменился…» is its own red line, never glued to the green «Оформлен в WebMIM»."""
    import re
    app, conn, fake = panel
    mine = card(conn, delivery_date="2026-10-08", client_name="")
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"], session["epoch"], session["csrf"] = "owner", 0, "tok"
        session["pw"] = shared_mark_of(client.application)
    post(client, "/orders/%d/webmim/create" % mine, "tok")
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    flashes = re.findall(r'<div class="flash (flash--\w+)"[^>]*>.*?<div class="flash-text">(.*?)</div>', html, re.S)
    assert any(kind == "flash--err" and text.startswith("Этап не сменился") for kind, text in flashes)
    assert not any(kind == "flash--ok" and "Этап не сменился" in text for kind, text in flashes)


def test_why_names_the_pause_and_the_code_of_a_timeout():
    """Хвост З5: a call not made (the pause after failures) says so and until when; a gateway timeout keeps its code."""
    from tires_sync import reliability
    paused = webmim_create._why(reliability.ServiceUnavailable("webmim", 1_791_900_900.0, "HTTP 503"))
    assert "пауза после сбоев подряд до" in paused and "нет ответа сети" not in paused
    assert webmim_create._why(webmim_orders.OrdersError("gateway", status=504)) == "время ожидания ответа вышло (код 504)"
    assert webmim_create._why(TimeoutError()) == "время ожидания ответа вышло"
    assert webmim_create._why(OSError("refused")) == "нет ответа сети"


def test_no_manager_name_nor_client_phone_is_needed(tmp_path):
    """The owner 2026-10-29: the contact is «Админ» and the point's phone; the client's data does not go to WebMIM."""
    conn = db(tmp_path)
    mine = card(conn, point_id=point(conn, name="Без менеджера", manager_name=""), client_phone="", client_name="Иван")
    fake = FakeWebmim()
    assert place(conn, mine, fake)["ok"]
    sent = fake.posts("/api/v2/orders")[0][2]
    assert "customerName" not in sent and "customerPhone" not in sent and sent["deliveryPerson"] == "Админ"


def test_the_window_fingerprint_must_match_the_order(tmp_path):
    """«Подтвердить» carries the fingerprint of what the window showed; the order changed meanwhile: refused, WebMIM is not asked."""
    conn = db(tmp_path)
    mine = card(conn)
    seen = webmim_create.fingerprint(conn, orders.get_card(conn, mine))
    orders.update_card(conn, mine, {"delivery_date": "2026-10-25"}, NOW, "owner")
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError) as err:
        webmim_create.place(conn, mine, client_of(fake), "test", NOW, TODAY, "owner", sleep=lambda _s: None, seen=seen)
    assert "изменились" in str(err.value) and fake.calls == [] and webmim_create.get_state(conn, mine) is None
    seen = webmim_create.fingerprint(conn, orders.get_card(conn, mine))
    result = webmim_create.place(conn, mine, client_of(fake), "test", NOW, TODAY, "owner", sleep=lambda _s: None, seen=seen)
    assert result["ok"] and fake.posts("/api/v2/orders")[0][2]["orderDate"] == "25.10.26"


@pytest.mark.parametrize("now, day, expected", [
    ("2026-10-23T16:00:00", "2026-10-23", True), ("2026-10-23T15:59:00", "2026-10-23", False), ("2026-10-23T18:00:00", "2026-10-24", False),
])
def test_late_is_today_after_sixteen(now, day, expected):
    assert webmim_create.late({"delivery_date": day}, now) is expected


def test_the_live_server_is_open_to_a_persons_press_only():
    """The owner 2026-11-06: the live server too; the only caller is the route of the press (no timer, no rule of a stage, no command)."""
    import pathlib
    assert webmim_create.CREATE_SERVERS == ("test", "prod")
    src = pathlib.Path(webmim_create.__file__).parent
    callers = sorted(f.relative_to(src).as_posix() for f in src.rglob("*.py") if f.name != "webmim_create.py"
                     and re.search(r"webmim_create\.(place|_press|resolve)\(", f.read_text(encoding="utf-8")))
    assert callers == ["panel/routes_orders.py"]


# ---- review round 1 (2026-10-30, webmim-ui) ---------------------------------------------------------------------------------------------

def test_a_new_press_without_the_window_is_refused(tmp_path):
    """Д4: the page's press of a new order carries the window's fingerprint; an empty one (an old page, a hand request) is refused."""
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError) as err:
        webmim_create.place(conn, mine, client_of(fake), "test", NOW, TODAY, "owner", sleep=lambda _s: None, seen="")
    assert "окно подтверждения" in str(err.value) and fake.calls == []


def test_the_fingerprint_knows_the_server(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    before = webmim_create.fingerprint(conn, orders.get_card(conn, mine))
    connections.set_config(conn, "webmim_orders", 0, {"server": "prod", "login": "api-bot"}, NOW, "owner")
    conn.commit()
    assert webmim_create.fingerprint(conn, orders.get_card(conn, mine)) != before


# ---- the live server (the owner 2026-11-06) --------------------------------------------------------------------------------------------

def test_the_date_of_a_late_press_or_of_a_day_off_goes_as_it_is(tmp_path):
    """The panel never moves the date itself: after 16:00 for today it only warns (late), a Saturday or a Sunday goes as typed."""
    conn = db(tmp_path)
    for day, now in (("2026-10-23", "2026-10-23T16:30:00"), ("2026-10-24", NOW), ("2026-10-25", NOW)):
        mine = card(conn, delivery_date=day)
        fake = FakeWebmim()
        assert webmim_create.late(orders.get_card(conn, mine), now) is (day == "2026-10-23")
        assert place(conn, mine, fake, now=now)["ok"]
        assert fake.posts("/api/v2/orders")[0][2]["orderDate"] == date.fromisoformat(day).strftime("%d.%m.%y")
        assert orders._row(conn, mine)["delivery_date"] == day


def test_on_the_live_server_tyres_from_oth_never_go(tmp_path):
    """All of the order from «На ОТХ»: refused before WebMIM is asked; a mixed one sends only the supplier's positions (oth_sale.supplier_items)."""
    from tires_sync import oth_sale
    conn = db(tmp_path, server="prod")
    old = card(conn, goods=(("111", 6),), tags="")
    for step in ("placed", "moving", "oth"):
        orders.move_card(conn, old, stage(conn, step)["id"], NOW, "o")
    only = card(conn, goods=(("111", 2),), tags="", client_phone=free_phone(conn, "+7 (911) 999-22-33"))
    mixed = card(conn, goods=(("111", 2), ("222", 1)), tags="", client_phone=free_phone(conn, "+7 (911) 999-22-44"))
    for cid in (only, mixed):
        data = orders.get_card(conn, cid)
        first = next(i for i in data["items"] if i["goods_id"] == "111")
        oth_sale.take(conn, cid, first["id"], oth_sale.offers(conn, data)[first["id"]][0]["from_item"], NOW, "o")
    fake = FakeWebmim()
    with pytest.raises(orders.OrderError, match="Все позиции взяты с ОТХ"):
        place(conn, only, fake, server="prod")
    assert fake.calls == []
    assert place(conn, mixed, fake, server="prod")["ok"]
    assert [(c[2]["goodsId"], c[2]["quantity"]) for c in fake.posts("/items")] == [("222", 1)]


# ---- the invoice's number right after the press (webmim_invoice.after_place, the owner 2026-11-07) ------------------------------------

def test_after_a_full_success_one_get_of_the_order_takes_the_invoice_into_an_empty_transfer(tmp_path):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    original = fake._answer

    def answer(method, path, query, payload):
        status, data, extra = original(method, path, query, payload)
        if method == "GET" and path.startswith("/api/v2/orders/") and not path.endswith("/items"):
            data = dict(data, invoiceNumber="26R-1554147")
        return status, data, extra
    fake._answer = answer
    test_server = card(conn)
    assert place(conn, test_server, fake)["ok"] and orders._row(conn, test_server)["transfer_number"] == ""   # a test invoice is never ours
    connections.set_config(conn, "webmim_orders", 0, {"server": "prod", "login": "api-bot"}, NOW, "owner")
    conn.commit()
    fake.calls.clear()
    result = place(conn, mine, fake, server="prod")
    assert result["ok"] and orders._row(conn, mine)["transfer_number"] == "26R-1554147"
    reads = [c for c in fake.calls if c[0] == "GET" and c[1].startswith("/api/v2/orders/") and not c[1].endswith("/items")]
    assert len(reads) == 1 and {c[0] for c in fake.calls if c[1].startswith("/api/v2/orders/")} <= {"GET", "POST"}
    assert "Номер перемещения из WebMIM: 26R-1554147 (счёт заказа WebMIM №5002 (id 1002))." in events(conn, mine)


@pytest.mark.parametrize("action", ["timeout", "500"])
def test_a_failed_read_after_the_press_keeps_the_success_and_is_a_grey_line(tmp_path, action):
    conn = db(tmp_path)
    mine = card(conn)
    fake = FakeWebmim()
    original = fake.__call__

    def http(method, url, headers, body):
        if method == "GET" and "/api/v2/orders/" in url and not url.endswith("/items") and "/items?" not in url:
            fake.calls.append((method, url, None))
            if action == "timeout":
                raise OSError("timed out")
            return 500, {}, b"{}"
        return original(method, url, headers, body)
    from tires_sync import webmim_orders
    result = webmim_create.place(conn, mine, webmim_orders.OrdersClient("https://mimtest.example", "api-bot", "pw-SECRET-1", http=http), "test",
                                 NOW, TODAY, "owner", sleep=lambda _s: None)
    assert result["ok"] and result["state"] == "done" and orders.get_card(conn, mine)["stage"]["code"] == "placed"
    assert len([c for c in fake.calls if c[0] == "GET" and "/api/v2/orders/" in c[1] and "items" not in c[1]]) == 1    # not repeated
    [line] = [e for e in orders.list_events(conn, mine) if e["text"].startswith("Номер счёта WebMIM сразу после оформления не прочитан")]
    assert line["level"] == "grey" and orders._row(conn, mine)["transfer_number"] == ""


def test_a_crash_of_the_read_after_the_press_never_fails_it(tmp_path, monkeypatch):
    from tires_sync import webmim_invoice
    conn = db(tmp_path)
    mine = card(conn)

    def boom(*_args):
        raise RuntimeError("x")
    monkeypatch.setattr(webmim_invoice, "after_place", boom)
    result = place(conn, mine, FakeWebmim())
    assert result["ok"] and orders.get_card(conn, mine)["stage"]["code"] == "placed"


# ---- the supplier's stock now (2026-12-07: an empty WebMIM order made for 6 tyres when the supplier had fewer) ---------------------------------

UNLOAD_AT = "2026-10-23T11:40:00"


def unloaded(conn, goods_id, stock, code="A-1", brand="IKON TYRES"):
    """A position of the last unload (catalog_item), as catalog_archive.record writes it."""
    data = json.dumps({"code": code, "brand_raw": brand, "name": "Шина " + goods_id}, ensure_ascii=False)
    conn.execute("INSERT INTO catalog_item (goods_id, supplier_id, data, first_seen, last_seen, last_stock) VALUES (?, 1, ?, ?, ?, ?)",
                 (goods_id, data, UNLOAD_AT, UNLOAD_AT, stock))
    conn.commit()


def stock_row(goods_id, qty, territory=TERRITORY, code="A-1"):
    return {"brand": "IKON TYRES", "vendor_code": code, "name": "x", "available_quantity": qty, "delivery_duration": 1, "price": 4000,
            "storage_id": int(territory), "goods_id": int(goods_id)}


def test_a_new_order_is_not_made_when_the_supplier_lacks_the_pieces_now(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, goods=(("111", 6),))
    unloaded(conn, "111", 8)
    fake = FakeWebmim()
    fake.stock = [stock_row("111", 4)]
    result = place(conn, mine, fake)
    assert not result["ok"] and result["state"] == "refused"
    assert "у поставщика сейчас 4 шт (в заказе 6)" in result["text"] and "Измените количество или выберите другую позицию" in result["text"]
    assert not fake.posts("/api/v2/orders") and not fake.posts("/items") and not fake.orders          # no empty order in WebMIM
    [ask] = fake.posts("/assessment/goods-pack")
    assert ask[2] == {"search": [{"code": "A-1", "brand": "IKON TYRES"}]}
    row = orders._row(conn, mine)
    assert row["webmim_id"] == "" and row["webmim_number"] == ""
    assert webmim_create.button(conn, orders.get_card(conn, mine), "test")["label"].startswith("Оформить")     # a new press is open
    fake.stock = [stock_row("111", 6)]                                                     # enough now: the order is made
    assert place(conn, mine, fake)["ok"] and fake.held(1001) == {"111": 6}
    assert len(fake.posts("/assessment/goods-pack")) == 2                                 # once per press: the positions reuse it


def test_an_unsure_stock_answer_never_stops_the_press(tmp_path):
    conn = db(tmp_path)
    for answer in (None, [stock_row("111", 0, territory="999")], [stock_row("555", 0)], [{"goods_id": "111", "storage_id": TERRITORY}]):
        mine = card(conn, goods=(("111", 2),))
        fake = FakeWebmim()
        fake.stock = answer                                    # 404; another territory; another position; no quantity
        if not conn.execute("SELECT 1 FROM catalog_item WHERE goods_id = '111'").fetchone():
            unloaded(conn, "111", 8)
        assert place(conn, mine, fake)["ok"]
    other = card(conn, goods=(("333", 2),))                    # not in the unload: no article, WebMIM is not asked
    fake = FakeWebmim()
    fake.stock = [stock_row("333", 0)]
    assert place(conn, other, fake)["ok"] and not fake.posts("/assessment/goods-pack")


def test_a_refusal_for_lack_of_stock_says_the_unload_and_what_to_do(tmp_path):
    conn = db(tmp_path)
    mine = card(conn, goods=(("111", 6),))
    unloaded(conn, "111", 8)
    fake = FakeWebmim()                                          # the stock is not read (404): WebMIM itself refuses
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["Недостаточно товара на территории %s" % TERRITORY]
    result = place(conn, mine, fake)
    assert result["state"] == "partial" and len(fake.orders) == 1
    text = result["text"]
    assert "Недостаточно товара" in text and "В последней выгрузке (23.10 11:40) было 8 шт" in text and "раз в час" in text
    assert "пока пустой" in text and "уменьшите количество" in text and "вручную в кабинете" in text
    row = orders._row(conn, mine)
    assert row["webmim_id"] == "1001" and row["webmim_number"] == "5001"                  # the number is kept
    block = webmim_match.card_block(conn, orders.get_card(conn, mine))
    assert block["not_found"] and block["made"]["empty"] and block["made"]["at"] == NOW
    # «Досоздать» with the live stock short: nothing sent, the same order, no second one
    fake.stock = [stock_row("111", 5)]
    again = place(conn, mine, fake)
    assert again["state"] == "partial" and "у поставщика сейчас 5 шт (в заказе 6)" in again["text"] and "не отправлена" in again["text"]
    assert len(fake.orders) == 1 and len(fake.posts("/items")) == 1
    conn.execute("UPDATE order_item SET qty = 5 WHERE order_id = ?", (mine,))          # the person lowers the quantity
    conn.commit()
    done = place(conn, mine, fake)
    assert done["ok"] and fake.held(1001) == {"111": 5} and len(fake.orders) == 1
    assert webmim_match.card_block(conn, orders.get_card(conn, mine))["made"] == {"at": NOW, "state": "done", "empty": False}


def test_the_card_explains_an_order_made_by_the_button_and_not_in_the_snapshot(panel):
    app, conn, fake = panel
    mine = card(conn, goods=(("111", 6),), delivery_date="2026-10-08")
    unloaded(conn, "111", 8)
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["Недостаточно товара на территории %s" % TERRITORY]
    client = owner_client(app)
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)
    post(client, "/orders/%d/webmim/create" % mine, "tok", seen=seen)
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert "data-webmim-made" in html and "создан кнопкой" in html and "Он пока пустой" in html
    assert "нет в снимке WebMIM этого сервера" not in html


def refused_partial(conn, fake, goods=(("111", 6), ("222", 2))):
    """An order «недосоздан»: WebMIM refused «111» for lack of stock, «222» went in."""
    mine = card(conn, goods=goods)
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["Недостаточно товара на территории %s" % TERRITORY]
    assert place(conn, mine, fake)["state"] == "partial"
    return mine


def test_the_rest_added_in_the_cabinet_by_hand_takes_the_mark_off_after_a_reading(tmp_path):
    conn = db(tmp_path)
    fake = FakeWebmim()
    mine = refused_partial(conn, fake)
    assert "Заказ есть: проверить в WebMIM" in webmim_create.SHORT_HELP
    with pytest.raises(orders.OrderError, match="не хватает: «Шина 111»: в WebMIM 0 шт, в заказе 6"):
        webmim_create.manual_done(conn, mine, client_of(fake), NOW, "owner")
    assert webmim_create.get_state(conn, mine)["state"] == "partial"
    fake.items["1001"].append({"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 6, "price": 4000})   # by hand
    posts = len(fake.posts())
    text = webmim_create.manual_done(conn, mine, client_of(fake), NOW, "owner")
    assert "все позиции на месте" in text and webmim_create.get_state(conn, mine)["state"] == "done"
    assert len(fake.posts()) == posts and len(fake.orders) == 1                      # nothing written to WebMIM
    assert orders.get_card(conn, mine)["stage"]["code"] == "new"                       # the stage is the person's
    assert text in events(conn, mine)
    with pytest.raises(orders.OrderError, match="Снимать нечего"):
        webmim_create.manual_done(conn, mine, client_of(fake), NOW, "owner")


def test_without_a_reading_of_webmim_the_mark_goes_only_on_the_persons_word(tmp_path):
    conn = db(tmp_path)
    fake = FakeWebmim()
    mine = refused_partial(conn, fake)
    with pytest.raises(orders.OrderError, match="не прочитан"):
        webmim_create.manual_done(conn, mine, None, NOW, "owner")
    text = webmim_create.manual_done(conn, mine, None, NOW, "owner", checked=True)
    assert "без чтения WebMIM" in text and webmim_create.get_state(conn, mine)["state"] == "done"


def test_a_stale_snapshot_says_why_instead_of_an_old_order(tmp_path):
    conn = db(tmp_path, server="prod")
    fake = FakeWebmim()
    mine = card(conn, goods=(("111", 2),), tags="")
    assert place(conn, mine, fake, server="prod")["ok"]
    assert webmim_match.card_block(conn, orders.get_card(conn, mine))["stale"] == ""
    connections.record_check(conn, "webmim_orders", connections.supplier_owner(1), False,
                             "снимок заказов: %s" % webmim_match.REFUSED, NOW)
    conn.commit()
    block = webmim_match.card_block(conn, orders.get_card(conn, mine))
    assert "Снимок заказов WebMIM не обновляется" in block["stale"] and "Подключения" in block["stale"]
    assert block["not_found"] and block["made"]["state"] == "done"
    assert "не обновляется" in webmim_match.reconcile(conn, TODAY)["stale"]


def test_the_card_offers_the_check_in_the_state_undermade(panel):
    app, conn, fake = panel
    mine = card(conn, goods=(("111", 6),), delivery_date="2026-10-08")
    fake.fail[("POST", "/api/v2/orders/{id}/items")] = ["Недостаточно товара на территории %s" % TERRITORY]
    client = owner_client(app)
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    post(client, "/orders/%d/webmim/create" % mine, "tok", seen=re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1))
    html = client.get("/orders/%d" % mine).get_data(as_text=True)
    assert "data-webmim-manual" in html and "Заказ есть: проверить в WebMIM</button>" in html
    order_id = str(fake.orders[0]["id"])
    fake.items[order_id].append({"goodsId": "111", "territoryId": TERRITORY, "stockType": 0, "quantity": 6, "price": 4000})
    post(client, "/orders/%d/webmim/resolve" % mine, "tok", found="manual")
    assert webmim_create.get_state(conn, mine)["state"] == "done"
    assert "data-webmim-manual" not in client.get("/orders/%d" % mine).get_data(as_text=True)
