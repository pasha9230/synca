"""The check of the screens before the start (2026-12-26): the point's errors on a phone, deletes without a question,
«−0 ₽», «1 заказ(ов)», fields without a caption."""
from __future__ import annotations

import re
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
