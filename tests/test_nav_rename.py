"""The renamings of the navigation, step 3 (the owner 2026-12-23): «Пункты выдачи» → «Выплаты точкам», «Точки выдачи» → «Наши точки»,
B2B «Пункт выдачи» → «Пункт B2B-партнёра» («Пункты B2B-партнёров»), «Генерация» → «Фото шин», «CRM» → «Клиенты (CRM)». Only the words a
person sees: the addresses open as before, and the search finds a place by its former name and says «было: …»."""
from __future__ import annotations

import pytest

from panel_helpers import login, make_app
from tires_sync import users

OLD_ADDRESSES = ("/points/payouts", "/points/payouts/analytics", "/connections/points", "/photos/review", "/clients",
                 "/clients/duplicates", "/b2b")


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


@pytest.fixture
def client(tmp_path):
    c = make_app(tmp_path).test_client()
    login(c)
    return c


def found(client, q):
    response = client.get("/search.json", query_string={"q": q})
    assert response.status_code == 200
    return [i for g in response.get_json()["groups"] for i in g["items"]]


def test_the_old_addresses_open(client):
    for href in OLD_ADDRESSES:
        assert client.get(href).status_code in (200, 301, 302), href


def test_the_menu_and_the_pages_say_the_new_names(client):
    menu = client.get("/orders").get_data(as_text=True)
    for new in ("Выплаты точкам", "Фото шин", "Клиенты (CRM)"):
        assert new in menu, new
    for old in (">Пункты выдачи<", ">Генерация<", ">CRM<"):
        assert old not in menu, old
    assert "<h1>Выплаты точкам" in client.get("/points/payouts").get_data(as_text=True)
    assert "<h1>Фото шин" in client.get("/photos/review").get_data(as_text=True)
    assert "Клиенты (CRM)" in client.get("/clients").get_data(as_text=True)
    points = client.get("/connections/points").get_data(as_text=True)
    assert "Наши точки" in points and "Точки выдачи" not in points


@pytest.mark.parametrize("query, title, url, old", [
    ("пункты выдачи", "Выплаты точкам", "/points/payouts", "Пункты выдачи"),
    ("точки выдачи", "Наши точки", "/connections/points", "Точки выдачи"),
    ("генерация", "Фото шин", "/photos/review", "Генерация"),
    ("пункт выдачи b2b", "Пункты B2B-партнёров", "/b2b", "Пункт выдачи B2B"),
])
def test_the_search_finds_a_place_by_its_former_name(client, query, title, url, old):
    item = [i for i in found(client, query) if i["title"] == title]
    assert item, (query, found(client, query))
    assert item[0]["url"] == url and "было: " + old in item[0]["subtitle"]


def test_the_new_names_are_found_too(client):
    for query, title in (("выплаты точкам", "Выплаты точкам"), ("наши точки", "Наши точки"), ("фото шин", "Фото шин"),
                         ("клиенты crm", "Клиенты (CRM)"), ("пункты b2b", "Пункты B2B-партнёров")):
        assert title in [i["title"] for i in found(client, query)], query
