"""The catalog and the search of the bot (bot_catalog.py, bot_cars.py; the switches «catalog» and «cars» of bot_setup, off by default): the
menu, the steps with the numbers, «Ещё 5», the order, the filters, the search with a typo, the near variants, no result → the ways to reach a
person, the edit of the same message (Telegram, Max), the cars (the panel, the import, the API of the site, the bot) and «off → as before».
Synthetic data only; nothing leaves the test (fake transports)."""
from __future__ import annotations

import json

import pytest

from helpers import make_offer, make_settings
from test_bot import NOW, Fake, add_points, world
from test_bot_scenario import datas, switch
from tires_sync import bot, bot_cars, bot_catalog, bot_max, bot_setup, bot_telegram, oth_stock, site_api, users
from tires_sync.models import Season

W = Season.WINTER
STOCK = {}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    monkeypatch.setattr(oth_stock, "by_point", lambda conn: dict(STOCK))
    monkeypatch.delenv("TIRES_PUBLIC_BASE", raising=False)
    STOCK.clear()
    bot._cache.clear()


def offers():
    o = lambda gid, brand, model, price, **kw: make_offer(goods_id=gid, code="TC" + gid, brand_raw=brand, brand_key="IKON TYRES",   # noqa: E731
                                                          model_raw=model, base_price=price, stock=kw.pop("stock", 10),
                                                          name="%s 205/55/16 %s" % (brand, model), **kw)
    return [o("200", "Nokian", "Hakkapeliitta 10", 7000.0, studded=True, stock=30),
            o("201", "Nokian", "Nordman 7", 5000.0, studded=True),
            o("202", "Cordiant", "Winter Drive", 4000.0),
            o("203", "Cordiant", "Snow Cross", 4500.0, studded=True),
            o("204", "Ikon", "Character", 3500.0, season=Season.SUMMER),
            o("205", "Ikon", "Autograph Snow", 6000.0),
            o("206", "Kumho", "WinterCraft", 3800.0, width=195, height=65, diameter=15),
            o("207", "Ikon", "Nordman SZ", 6500.0, season=Season.SUMMER, width=225, height=45, diameter=17),
            o("208", "Nokian", "Nordman 8", 5200.0, studded=True, height=60),
            o("209", "Cordiant", "Polar", 4200.0, studded=True),
            o("210", "Kumho", "IZen", 3900.0)]


def settings():
    """Every tyre of the test priced: the brand of the settings of the tests, winter and summer."""
    return make_settings(enabled=[["IKON TYRES", "winter"], ["IKON TYRES", "summer"]],
                         pricing={"IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28},
                                  "IKON TYRES|summer": {"pct_small": -3.82, "pct_large": -4.28}})


def load_of(conn):
    return lambda: (offers(), settings(), None, None)


def cw(tmp_path, cars=False, **flags):
    w = world(tmp_path)
    w["app"].config["BOT_LOAD"] = lambda conn: (offers(), settings(), None, None)
    switch(w, catalog=True, cars=cars, **flags)
    return w


def say(w, event, chat="555"):
    return bot.handle(w["conn"], "tg", chat, dict({"name": "Иван Тестов", "username": "ivan_test"}, **event), NOW, load_of(w["conn"]))


def press(w, data, chat="555", mid=77):
    return say(w, {"data": data, "message_id": mid}, chat)


def labels(outs):
    return [b[0] for o in outs for row in o.get("buttons") or [] for b in row]


def opened(outs):
    return [d[4:] for d in datas(outs) if d.startswith("c:o:")]


def items(w):
    return bot.catalog(w["conn"], load_of(w["conn"]), NOW[:10])


def price(w, gid):
    return items(w)[gid][0]["offer"]["price"]


# ---- off: as before --------------------------------------------------------------------------------------------------------------------

def test_off_the_bot_is_as_before(tmp_path):
    w = world(tmp_path)
    w["app"].config["BOT_LOAD"] = lambda conn: (offers(), settings(), None, None)
    assert not bot_setup.on(w["conn"], "catalog") and not bot_setup.on(w["conn"], "cars")
    _d, outs = say(w, {"text": "/start"})
    assert outs[0]["text"] == bot.GREETING and len(outs) == 1 and "menu_rows" not in outs[0]
    _d, outs = say(w, {"text": "Каталог"})
    assert outs[0]["text"].startswith("Не понял размер")
    _d, outs = press(w, "c:new")
    assert "устарела" in outs[0]["text"] and "edit_id" not in outs[0]
    _d, outs = say(w, {"text": "Подобрать шины"})
    assert all(d.startswith("wd:") for d in datas(outs)[:2])


# ---- the menu and the steps ------------------------------------------------------------------------------------------------------------

def test_the_menu_under_the_chat_and_partners_only_by_their_link(tmp_path):
    w = cw(tmp_path, partners=True, links=True)
    _d, outs = say(w, {"text": "/start"})
    assert outs[0]["menu_rows"] == [[("Каталог", "cat"), ("Поиск", "search")], [("Мои заказы", "orders"), ("Связаться", "contact")]]
    keyboard = bot_telegram.markup(outs[0])["keyboard"]
    assert [[b["text"] for b in row] for row in keyboard] == [["Каталог", "Поиск"], ["Мои заказы", "Связаться"]]
    assert "c:s:winter" in datas(outs)                                   # the first step of the catalog at once
    _d, outs = say(w, {"text": "/start partner"}, chat="777")
    _d, outs = say(w, {"text": "/start"}, chat="777")
    assert ("Партнёрам", "partner") in outs[0]["menu_rows"][-1]
    _d, outs = say(w, {"text": "Поиск"})
    assert outs[0]["text"] == bot_setup.text(w["conn"], "cat_search")
    _d, outs = say(w, {"text": "Мои заказы"})
    assert "Заказов из этого чата пока нет" in outs[0]["text"]


def test_the_catalog_by_steps_with_the_numbers_and_back(tmp_path):
    w = cw(tmp_path)
    _d, outs = say(w, {"text": "Каталог"})
    assert labels(outs)[:2] == ["Зима · 9", "Лето · 2"]
    _d, outs = press(w, "c:s:winter")
    assert outs[0]["edit"] and outs[0]["edit_id"] == "77"
    assert labels(outs)[:2] == ["195 · 1", "205 · 8"]
    _d, outs = press(w, "c:w:205")
    assert labels(outs)[:2] == ["55 · 7", "60 · 1"] and "Выбрано: зимние 205" in outs[0]["text"]
    _d, outs = press(w, "c:p:55")                                        # one radius: taken by itself → the list
    assert "найдено 7" in outs[0]["text"] and len(opened(outs)) == 5
    _d, outs = press(w, "c:new")
    _d, outs = press(w, "c:s:winter")
    _d, outs = press(w, "c:w:205")
    _d, outs = press(w, "c:up")
    assert "Выберите ширину" in outs[0]["text"]


def test_more_five_the_order_and_the_card_with_the_price_of_four(tmp_path):
    w = cw(tmp_path)
    say(w, {"text": "Каталог"})
    press(w, "c:s:winter")
    press(w, "c:w:205")
    _d, outs = press(w, "c:p:55")
    first = opened(outs)
    prices = [price(w, g) for g in first]
    assert prices == sorted(prices) and "Ещё 2 »" in labels(outs)
    _d, outs = press(w, "c:nx")
    assert len(opened(outs)) == 2 and "6." in outs[0]["text"] and "« Назад" in labels(outs) and outs[0]["edit"]
    _d, outs = press(w, "c:so")
    dear = [price(w, g) for g in opened(outs)]
    assert dear == sorted(dear, reverse=True) and "Сортировка: дороже" in labels(outs)
    _d, outs = press(w, "c:o:200")
    card = outs[0]
    assert card["edit"] and card["photo"].startswith("https://") and "за 4 шт" in card["text"] and "шипы" in card["text"]
    assert "В наличии: более 24" in card["text"] and "30 шт" not in card["text"] and "7000" not in card["text"]
    assert datas(outs) == ["c:b:200", "c:bo:200", "c:sim:200", "c:l"] and labels(outs)[0] == "4 шт — в заказ"
    _d, outs = press(w, "c:sim:200")
    assert "Похожие на" in outs[0]["text"] and "200" not in opened(outs) and "208" not in opened(outs)   # the same size only
    _d, outs = press(w, "c:b:200")
    assert d_state(w)["co"]["qty"] == 4


def d_state(w):
    return bot.dialog(w["conn"], "tg", "555", "", "", NOW)["state"]


def test_the_filters_brand_studs_price_and_the_point(tmp_path):
    w = cw(tmp_path)
    point, _other = add_points(w["conn"])
    STOCK[("202", point)] = 4
    say(w, {"text": "Каталог"})
    press(w, "c:s:winter")
    press(w, "c:w:205")
    press(w, "c:p:55")
    _d, outs = press(w, "c:f")
    assert "Найдено: 7" in outs[0]["text"] and "c:fn" in datas(outs)
    _d, outs = press(w, "c:fb")
    assert labels(outs)[1:4] == ["Cordiant · 3", "Ikon · 1", "Kumho · 1"]
    _d, outs = press(w, "c:fb:0")
    assert "Бренд: Cordiant" in labels(outs) and "Найдено: 3" in outs[0]["text"]
    _d, outs = press(w, "c:fs")                                          # studded
    assert "Найдено: 2" in outs[0]["text"]
    _d, outs = press(w, "c:fs")                                          # without studs (velcro)
    assert "Найдено: 1" in outs[0]["text"]
    _d, outs = press(w, "c:l")
    assert opened(outs) == ["202"] and "без шипов (липучка)" in outs[0]["text"]
    _d, outs = press(w, "c:fx")
    assert len(opened(outs)) == 5
    _d, outs = press(w, "c:fp")
    steps = [d for d in datas(outs) if d.startswith("c:fp:") and d != "c:fp:0"]
    assert steps
    limit = int(steps[0][5:])
    _d, outs = press(w, steps[0])
    _d, outs = press(w, "c:l")
    assert all(price(w, g) <= limit for g in opened(outs)) and "до " in outs[0]["text"]
    press(w, "c:fx")
    _d, outs = press(w, "c:fn")
    assert "Бета · 1" in labels(outs)
    _d, outs = press(w, "c:fn:%d" % point)
    _d, outs = press(w, "c:l")
    assert opened(outs) == ["202"] and "на точке «Бета»" in outs[0]["text"]


def test_popular_sizes_and_my_last_size(tmp_path):
    w = cw(tmp_path)
    form = {"on_catalog": "1", "popular": "205/55 R16\n195 65 15\n999/10 R99"}
    form.update({"zone_name_0": "Зона 1", "zone_price_0": "990"})
    with pytest.raises(ValueError):
        bot_setup.save(w["conn"], form, NOW, "owner")
    form["popular"] = "205/55 R16\n195 65 15\n175/70 R13"
    bot_setup.save(w["conn"], form, NOW, "owner")
    assert bot_setup.popular_sizes(w["conn"]) == ["205/55 R16", "195/65 R15", "175/70 R13"]
    _d, outs = say(w, {"text": "Каталог"})
    assert "205/55 R16 · 8" in labels(outs) and "195/65 R15 · 1" in labels(outs) and not any("175/70" in l for l in labels(outs))
    _d, outs = press(w, "c:z:195-65-15")
    assert opened(outs) == ["206"]
    _d, outs = press(w, "c:new")
    assert "Мой прошлый размер: 195/65 R15" in labels(outs)


# ---- the search -----------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, found", [
    ("nokian 205/55 16 шипы", {"200", "201"}),
    ("нокиан 205 55 r16", {"200", "201"}),
    ("nokain hakka", {"200"}),                                          # a typo in the brand, a part of the model
    ("кордиант липучка 205/55R16", {"202"}),
    ("nordman", {"201", "208", "207"}),
    ("205-55-16 лето", {"204"}),
])
def test_the_search_in_plain_words(tmp_path, text, found):
    w = cw(tmp_path)
    _d, outs = say(w, {"text": text})
    assert set(opened(outs)) == found and not outs[0].get("edit")


def test_nothing_found_gives_the_near_ones_and_the_ways_to_reach_a_person(tmp_path):
    w = cw(tmp_path, ask=True)
    form = {"on_catalog": "1", "on_ask": "1", "phone": "+7 900 000-00-00", "link": "https://shop.example.com/zayavka",
            "zone_name_0": "Зона 1", "zone_price_0": "990"}
    bot_setup.save(w["conn"], form, NOW, "owner")
    _d, outs = say(w, {"text": "kumho 205/55 16 шипы"})
    assert bot_setup.text(w["conn"], "cat_none") in outs[0]["text"] and "без учёта шипов" in outs[0]["text"]
    assert opened(outs) == ["210"]
    assert {"c:lead", "call", "https://shop.example.com/zayavka"} <= set(datas(outs)) and "+7 900 000-00-00" in outs[0]["text"]
    _d, outs = say(w, {"text": "215/55 R16"})
    assert "Близкие размеры" in outs[0]["text"] and "другой размер" in outs[0]["text"] and opened(outs)
    _d, outs = say(w, {"text": "абырвалг"})
    assert outs[0]["text"].startswith(bot_setup.text(w["conn"], "cat_unclear")) and "c:lead" in datas(outs) and "c:new" in datas(outs)
    _d, outs = press(w, "c:lead")
    assert outs[0]["text"] == bot_setup.text(w["conn"], "cat_lead")
    _d, outs = say(w, {"text": "Нужны шины на Ниву зимой"})
    assert outs[0]["text"] == bot_setup.text(w["conn"], "ask_done")
    assert w["conn"].execute("SELECT text FROM bot_ask").fetchone()[0] == "Нужны шины на Ниву зимой"


def test_no_phone_no_link_no_ask_no_buttons_for_them(tmp_path):
    w = cw(tmp_path)
    _d, outs = say(w, {"text": "абырвалг"})
    assert "c:lead" not in datas(outs) and "call" in datas(outs) and not any(d.startswith("https://") for d in datas(outs))
    with pytest.raises(ValueError):
        bot_setup.save(w["conn"], {"on_catalog": "1", "link": "http://x.example.com", "zone_name_0": "З", "zone_price_0": "9"}, NOW, "o")


# ---- the edit of the same message -----------------------------------------------------------------------------------------------------

class Failing(Fake):
    def __call__(self, method, url, headers, body):
        name = url.rsplit("/", 1)[1]
        if name.startswith("edit"):
            self.calls.append((name, json.loads(body.decode("utf-8"))))
            return 400, {}, json.dumps({"ok": False, "description": "Bad Request: there is no text in the message to edit"}).encode("utf-8")
        return super().__call__(method, url, headers, body)


def test_telegram_edits_the_message_and_falls_back_to_a_new_one():
    fake = Fake()
    out = {"text": "Список", "buttons": [[("Ещё 5 »", "c:nx")]], "edit": True, "edit_id": "77"}
    bot_telegram.send(fake, bot_telegram_token(), "555", out)
    assert [n for n, _p in fake.calls] == ["editMessageText"] and fake.calls[0][1]["message_id"] == 77
    fake = Fake()
    bot_telegram.send(fake, bot_telegram_token(), "555", dict(out, photo="https://example.test/1.jpg"))
    assert [n for n, _p in fake.calls] == ["editMessageMedia"] and fake.calls[0][1]["media"]["type"] == "photo"
    fake = Failing()
    bot_telegram.send(fake, bot_telegram_token(), "555", out)
    assert [n for n, _p in fake.calls] == ["editMessageText", "deleteMessage", "sendMessage"]
    update = {"update_id": 1, "callback_query": {"id": "q1", "data": "c:nx", "from": {"first_name": "Иван"},
                                                 "message": {"message_id": 91, "chat": {"id": 555, "type": "private"}}}}
    assert bot_telegram.event_of(update)[1]["message_id"] == 91


def bot_telegram_token():
    return "123456789:" + "A" * 35


def test_max_edits_by_put_and_gives_the_message_id():
    got = []

    def http(method, url, headers, body):
        got.append((method, url))
        return 200, {}, b"{}"
    bot_max.send(http, "https://max.example.com", "tok", "42", {"text": "Список", "buttons": [[("Ещё", "c:nx")]], "edit_id": "mid.1"})
    assert got == [("PUT", "https://max.example.com/messages?message_id=mid.1")]
    update = {"update_type": "message_callback", "callback": {"payload": "c:nx", "callback_id": "cb", "user": {"user_id": 42}},
              "message": {"body": {"mid": "mid.1"}}}
    assert bot_max.event_of(update)[1]["message_id"] == "mid.1"
    rows = bot_max.attachments({"text": "x", "menu": True, "menu_rows": [[("Каталог", "cat")]]})[0]["payload"]["buttons"]
    assert rows == [[{"type": "callback", "text": "Каталог", "payload": "cat"}]]


# ---- the cars -------------------------------------------------------------------------------------------------------------------------

CARS = [{"brand": "Kia", "model": "Rio", "years": "2017–2023", "sizes": ["185/65 R15", "205/55 R16"], "slug": "kia-rio"},
        {"brand": "Kia", "model": "Ceed", "years": "", "sizes": ["195 65 15"]},
        {"brand": "Lada", "model": "Vesta", "sizes": ["185/65R15"]}]


def test_cars_import_edit_remove_return_and_the_history(tmp_path):
    w = cw(tmp_path, cars=True)
    conn = w["conn"]
    assert bot_cars.all_rows(conn) == []
    with pytest.raises(ValueError):
        bot_cars.import_json(conn, json.dumps([{"brand": "Kia", "model": "Rio", "sizes": ["205/55"]}]), NOW, "owner")
    assert bot_cars.all_rows(conn) == []                                  # a mistake: nothing changed
    changed, count = bot_cars.import_json(conn, json.dumps(CARS), NOW, "owner")
    assert count == 3 and changed == ["добавлено 3"]
    rows = bot_cars.all_rows(conn)
    assert [r["slug"] for r in rows] == ["kia-rio", "kia-ceed", "lada-vesta"] and rows[1]["sizes"] == ["195/65 R15"]
    page = w["owner"].get("/connections/bots/cars").get_data(as_text=True)
    assert "Kia" in page and "Сохранить" in page and "Импорт JSON" in page
    form = {"csrf": "tok", "count": "4"}
    for i, r in enumerate(rows):
        form.update({"car_%d_brand" % i: r["brand"], "car_%d_model" % i: r["model"], "car_%d_years" % i: r["years"],
                     "car_%d_sizes" % i: ", ".join(r["sizes"]), "car_%d_slug" % i: r["slug"]})
    form["car_0_years"] = "2017–2024"
    form["car_2_del"] = "1"
    form.update({"car_3_brand": "Skoda", "car_3_model": "Rapid", "car_3_sizes": "185/60 R15"})
    assert w["owner"].post("/connections/bots/cars", data=form).status_code == 302
    rows = bot_cars.all_rows(conn)
    assert rows[0]["years"] == "2017–2024" and rows[2]["off"] and rows[3]["slug"] == "skoda-rapid"
    assert [r["slug"] for r in bot_cars.active(conn)] == ["kia-rio", "kia-ceed", "skoda-rapid"]
    form.pop("car_2_del")
    form["car_2_back"] = "1"
    w["owner"].post("/connections/bots/cars", data=form)
    assert not bot_cars.all_rows(conn)[2]["off"]
    history = bot_cars.history(conn)
    assert history[0]["lines"] == ["Возвращено: Lada Vesta"] and any("2017–2023" in l and "2017–2024" in l for l in history[1]["lines"])
    page = w["owner"].get("/connections/bots/cars").get_data(as_text=True)
    assert "Возвращено: Lada Vesta" in page


def test_cars_for_the_site_by_its_key(tmp_path):
    w = cw(tmp_path, cars=True)
    conn = w["conn"]
    bot_cars.import_json(conn, json.dumps(CARS), NOW, "owner")
    key = site_api.issue_key(conn)
    conn.commit()
    client = w["app"].test_client()
    assert client.get("/api/site/v1/cars").status_code == 403
    resp = client.get("/api/site/v1/cars", headers={"Authorization": "Bearer " + key})
    body = resp.get_json()
    assert resp.status_code == 200 and body["count"] == 3
    assert body["cars"][0] == {"brand": "Kia", "model": "Rio", "years": "2017–2023", "sizes": ["185/65 R15", "205/55 R16"], "slug": "kia-rio"}


def test_the_bot_picks_by_the_car(tmp_path):
    w = cw(tmp_path, cars=True)
    _d, outs = say(w, {"text": "Каталог"})
    assert "c:car" not in datas(outs)                                     # no cars yet: no button
    bot_cars.import_json(w["conn"], json.dumps(CARS), NOW, "owner")
    _d, outs = say(w, {"text": "Каталог"})
    assert "c:car" in datas(outs)
    _d, outs = press(w, "c:car")
    assert labels(outs)[:2] == ["Kia", "Lada"] and outs[0]["edit"]
    _d, outs = press(w, "c:cb:0")
    assert labels(outs)[:2] == ["Rio (2017–2023)", "Ceed"]
    _d, outs = press(w, "c:cm:0")
    assert labels(outs)[0] == "205/55 R16 · 8" and "185/65" not in " ".join(labels(outs))      # only the sizes in stock
    _d, outs = press(w, "c:z:205-55-16")
    assert labels(outs)[:2] == ["Зима · 7", "Лето · 1"]
    _d, outs = press(w, "c:cm:2")                                        # not a model shown: the makes again
    assert "Выберите марку заново" in outs[0]["text"]
    press(w, "c:car")
    press(w, "c:cb:1")
    _d, outs = press(w, "c:cm:0")
    assert "Lada Vesta" in outs[0]["text"] and "Сейчас таких шин нет" in outs[0]["text"] and "call" in datas(outs)
    press(w, "c:car")                                                     # the list changes between two presses: never another make
    bot_cars.import_json(w["conn"], json.dumps([{"brand": "Audi", "model": "A4", "sizes": ["205/55 R16"]}]), NOW, "owner", replace=True)
    _d, outs = press(w, "c:cb:0")
    assert "Выберите марку заново" in outs[0]["text"] and labels(outs)[0] == "Audi"


def test_cars_off_no_button_even_with_cars(tmp_path):
    w = cw(tmp_path, cars=False)
    bot_cars.import_json(w["conn"], json.dumps(CARS), NOW, "owner")
    _d, outs = say(w, {"text": "Каталог"})
    assert "c:car" not in datas(outs)
    assert bot_catalog.price_steps([1000, 2000, 3000, 4000]) == [2000, 3000] and bot_catalog.price_steps([5000]) == []


# ---- after the review ------------------------------------------------------------------------------------------------------------------

def test_a_long_message_id_of_max_is_kept_whole(tmp_path):
    w = cw(tmp_path)
    mid = "mid." + "0123456789abcdef" * 4
    _d, outs = say(w, {"data": "c:new", "message_id": mid})
    assert outs[0]["edit_id"] == mid


def test_the_brand_and_the_studs_of_the_search_are_filters_that_can_be_taken_off(tmp_path):
    w = cw(tmp_path)
    _d, outs = say(w, {"text": "nokian 205/55 16 шипы"})
    assert set(opened(outs)) == {"200", "201"} and "Фильтры: Nokian, шипы" in outs[0]["text"]
    _d, outs = press(w, "c:f")
    assert "Бренд: Nokian" in labels(outs) and "Шипы: шипованные" in labels(outs) and "Найдено: 2" in outs[0]["text"]
    _d, outs = press(w, "c:fb:all")
    assert "Бренд: все" in labels(outs) and "Найдено: 4" in outs[0]["text"]                  # 200, 201, 203, 209
    press(w, "c:fs")                                                                         # studded → without studs
    _d, outs = press(w, "c:fs")                                                              # → not important
    assert "Шипы: не важно" in labels(outs) and "Найдено: 7" in outs[0]["text"]
    _d, outs = press(w, "c:fb")
    press(w, "c:fx")
    _d, outs = press(w, "c:fb:0")                                       # the index of the list shown: Cordiant
    assert "Бренд: Cordiant" in labels(outs)


def test_the_tyres_of_no_season_and_the_way_back_to_the_catalog(tmp_path, monkeypatch):
    import test_bot_catalog as me
    base = me.offers
    monkeypatch.setattr(me, "offers", lambda: base() + [make_offer(goods_id="211", code="TC211", brand_key="IKON TYRES", brand_raw="Ikon",
                                                                   model_raw="Mystery", season=Season.UNKNOWN, base_price=4000.0)])
    w = cw(tmp_path)
    w["app"].config["BOT_LOAD"] = lambda conn: (me.offers(), settings(), None, None)
    _d, outs = say(w, {"text": "Каталог"})
    if any(l.startswith("Прочие") for l in labels(outs)):            # when the settings let such a tyre through, it has its button
        _d, outs = press(w, "c:s:unknown")
        assert "211" in opened(outs) or "Выберите" in outs[0]["text"]
    _d, outs = say(w, {"text": "Поиск"})
    assert "c:new" in datas(outs)
    switch(w, catalog=True, ask=True)
    _d, outs = press(w, "c:lead")
    assert "c:new" in datas(outs)


def test_cars_a_row_emptied_is_kept_removed_and_a_broken_json_is_a_clear_error(tmp_path):
    w = cw(tmp_path, cars=True)
    conn = w["conn"]
    bot_cars.import_json(conn, json.dumps(CARS), NOW, "owner")
    rows = bot_cars.all_rows(conn)
    form = {"count": "3"}
    for i, r in enumerate(rows[:2]):
        form.update({"car_%d_brand" % i: r["brand"], "car_%d_model" % i: r["model"], "car_%d_sizes" % i: ", ".join(r["sizes"]),
                     "car_%d_slug" % i: r["slug"], "car_%d_years" % i: r["years"]})
    assert bot_cars.save_form(conn, form, NOW, "owner") == ["удалено 1"]                # the third row emptied
    kept = {r["slug"]: r["off"] for r in bot_cars.all_rows(conn)}
    assert kept == {"kia-rio": False, "kia-ceed": False, "lada-vesta": True}
    with pytest.raises(ValueError):
        bot_cars.import_json(conn, "[" * 100000 + "]" * 100000, NOW, "owner")
    resp = w["owner"].post("/connections/bots/cars/import", data={"csrf": "tok", "json": "{oops"})
    assert resp.status_code == 302
