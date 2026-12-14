"""«Шинный калькулятор» of the client (/shop/calc, tirecalc.py; the owner 2026-12-08): the formulas and the words of the site's
calculator one to one — the examples are those of the site's own tests (web/app/tests/tirecalc.test.ts); the page counts on the
server without a script, its own script (shop_calc.js) carries the same constants and words."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from test_shop import make_shop, page
from tires_sync import tirecalc as t

STATIC = Path(t.__file__).resolve().parent / "panel" / "static"


def test_205_55_r16_geometry_as_on_the_site():
    g = t.geometry(205, 55, 16)
    assert g["sidewall"] == pytest.approx(112.75, abs=0.01)
    assert g["outer"] == pytest.approx(631.9, abs=0.05)
    assert round(g["circumference"]) == 1985 and round(g["revs_per_km"], 0) == 504
    assert g["rim_width"] == (5.5, 7)


def test_the_thresholds_one_and_a_half_and_three_percent():
    for pct, verdict in ((0, "ok"), (1.5, "ok"), (-1.5, "ok"), (1.51, "acceptable"), (2, "acceptable"), (-3, "acceptable"),
                         (3.01, "bad"), (-3.5, "bad")):
        assert t.verdict_for(pct) == verdict, pct


def test_205_to_215_plus_1_7_percent_clearance_5_5_at_60_really_61():
    c = t.compare((205, 55, 16), (215, 55, 16))
    assert c["diff_pct"] == pytest.approx(1.74, abs=0.05) and c["verdict"] == "acceptable"
    assert c["clearance"] == pytest.approx(5.5, abs=0.05)
    assert [s for s, _ in c["speeds"]] == [60, 90, 110] and c["speeds"][0][1] == pytest.approx(61.04, abs=0.05)


def test_225_45_r17_fits_235_60_r18_does_not_and_the_control_diameters():
    assert t.compare((205, 55, 16), (225, 45, 17))["verdict"] == "ok"
    assert t.compare((205, 55, 16), (235, 60, 18))["verdict"] == "bad"
    assert t.geometry(175, 70, 13)["outer"] == pytest.approx(575.2, abs=0.05)
    assert t.geometry(185, 60, 14)["outer"] == pytest.approx(577.6, abs=0.05)


def test_the_numbers_are_written_as_the_site_writes_them():
    v = t.view((205, 55, 16), (215, 55, 16))
    assert v["diff"] == "+1,7" and v["clearance"] == "+5,5" and v["verdict_title"] == "Допустимо"
    assert v["speeds"][0] == (60, "61,0", "+1,0")
    rows = {name: (x, y, d) for name, x, y, d in v["rows"]}
    assert rows["Длина окружности, мм"][0] == "1 985,2" and rows["Оборотов на 1 км"][2] == "−8,6"
    assert rows["Ширина шины, мм"] == ("205", "215", "+10") and rows["Диаметр диска, мм"][2] == "0"
    assert v["rim_a"] == "5,5–7" and v["rim_b"] == "6–7" and v["catalog"] == "/shop?w=215&h=55&d=16"


def test_only_the_values_of_the_lists_are_taken():
    assert t.parse({"aw": "195", "ap": "65", "ad": "R15"}, "a", t.DEFAULT_A) == (195, 65, 15)
    for bad in ({"aw": "200"}, {"aw": "<script>"}, {"ap": "57"}, {"ad": "30"}, {}):
        assert t.parse(bad, "a", t.DEFAULT_A) == t.DEFAULT_A, bad


def test_the_script_counts_with_the_same_constants_and_words():
    js = (STATIC / "shop_calc.js").read_text(encoding="utf-8")
    assert "OK = 1.5, ACCEPTABLE = 3, SPEEDS = [60, 90, 110]" in js
    assert "d * 25.4" in js and "(2 * w * p) / 100" in js and "(w * 0.7) / 25.4" in js and "(w * 0.85) / 25.4" in js
    for _, text in t.VERDICT.values():
        assert text in js


def test_the_page_counts_on_the_server_and_links_the_catalog(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    html = page(client, "/shop/calc?aw=205&ap=55&ad=16&bw=235&bp=60&bd=18")
    assert "Шинный калькулятор" in html and "Не рекомендуется: больше 3%" in html and "235/60 R18" in html
    assert 'href="/shop?w=235&amp;h=60&amp;d=18"' in html and "Найти шины этого размера в каталоге" in html
    assert 'method="get" action="/shop/calc"' in html and "shop_calc.js" in html
    assert re.search(r'<option value="235" selected>235</option>', html)
    default = page(client, "/shop/calc")
    assert "215/55 R16" in default and "Допустимо: 1,5–3%" in default
    response = client.get("/shop/calc")
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp and "'unsafe-inline'" not in csp.split("script-src")[1]
    nav = html[html.index('class="shop-nav"'):].split("</nav>")[0]
    assert '<a href="/shop/calc" class="shop-link is-active" aria-current="page"' in nav
    assert page(client, "/shop?w=235&h=60&d=18")                      # the link of the result opens the catalog with the size


def test_the_calculator_is_the_clients_page_only(tmp_path):

    app, client, conn, _ = make_shop(tmp_path)
    other = app.test_client()
    assert other.get("/shop/calc").status_code in (302, 401, 403)             # not signed in: to the sign-in


def test_whats_new_has_the_express_tour_of_the_client(tmp_path):
    """«Что нового → Экспресс-тур» (the owner 2026-12-08): the steps of the panel as it is, «Пройти тур на странице» = /tour/again."""
    app, client, conn, _ = make_shop(tmp_path)
    updates = page(client, "/whats-new")
    assert 'href="/whats-new?tab=tour"' in updates and "Экспресс-тур по панели" not in updates
    assert 'action="/tour/again" class="shop-express-start"' not in updates
    html = page(client, "/whats-new?tab=tour")
    assert "Экспресс-тур по панели" in html and "Пройти тур на странице" in html
    assert 'action="/tour/again" class="shop-express-start"' in html
    for section in ("Каталог", "Корзина", "Мои заказы", "Шинный калькулятор", "Личный кабинет", "Поделиться с клиентом",
                    "Управление ценами", "Мои подборки", "Заявки покупателей"):
        assert section in html, section
    for never in ("гарант", "оплат", "рабочих дн", "срок доставки"):         # nothing the panel does not do or promise
        assert never not in html.lower(), never
    response = client.post("/tour/again", data={"csrf": _csrf(client)})
    assert response.status_code == 302 and response.headers["Location"].endswith("/shop")


def _csrf(client):
    html = page(client, "/whats-new?tab=tour")
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)
