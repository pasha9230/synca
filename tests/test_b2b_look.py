"""⚙ «Вид кабинета» of a B2B client (the owner 2026-12-26): the style and the order of the menu, kept on the server for the cabinet until
somebody changes it; the office working as the client changes the same; a client changes its own only. Everything here is made up."""
from __future__ import annotations

import json
import re

import pytest

from panel_helpers import login, post
from test_shop import page
from test_shop_cart import second_client, shop
from test_work_as import start
from tires_sync import b2b_look, users

NOW = "2026-12-27T02:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def nav(html):
    part = html[html.index('class="shop-nav"'):]
    part = part[:part.index("</nav>")]
    return re.findall(r'href="([^"]+)" class="shop-link', part)


def say(client, **form):
    return client.post("/shop/look", data=dict(form, csrf="tok"))


def audits(conn, action):
    return [(r[0], json.loads(r[1])) for r in conn.execute("SELECT author, detail FROM audit WHERE action = ? ORDER BY id", (action,))]


def test_the_gear_opens_the_page_and_the_default_is_classic(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    html = page(buyer, "/shop")
    assert 'href="/shop/look"' in html and "data-look-open" in html and "data-look=" not in html   # «Классик»: no style attribute
    look = page(buyer, "/shop/look")
    assert [m for m in re.findall(r'data-look-choice="(\w+)"', look)] == [k for k, _n, _h in b2b_look.LOOKS]
    assert len(b2b_look.LOOKS) == 5 and b2b_look.look(conn, "buyer") == "classic"
    assert "data-look-reset" not in look                                                          # nothing to give back yet


def test_a_style_is_kept_on_the_server_until_changed_and_the_journal_says_was_and_now(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    r = say(buyer, look="market")
    assert r.status_code == 302 and r.headers["Location"].endswith("/shop/look")
    assert 'data-look="market"' in page(buyer, "/shop") and 'data-look="market"' in page(buyer, "/shop/cart")
    again = app.test_client()                                                                     # another device, the same login
    with again.session_transaction() as s:
        s.update(user="buyer", csrf="tok")
        from tires_sync import store
        s["epoch"] = store.get_session_epoch(conn, "buyer")
    assert 'data-look="market"' in page(again, "/shop")
    assert [d for _a, d in audits(conn, "b2b_look_changed")] == [{"login": "buyer", "was": "Классик", "now": "Маркет"}]
    assert say(buyer, look="no-such").status_code == 400 and b2b_look.look(conn, "buyer") == "market"
    assert say(buyer, look="market").status_code == 302 and len(audits(conn, "b2b_look_changed")) == 1   # the same again: no line


def test_the_order_moves_a_section_keeps_the_rest_and_comes_back(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    before = nav(page(buyer, "/shop"))
    assert before[:2] == ["/shop", "/shop/cart"]
    assert say(buyer, move="/shop/calc", step="up").status_code == 302
    after = nav(page(buyer, "/shop"))
    at = before.index("/shop/calc")
    assert after[at - 1] == "/shop/calc" and after[at] == before[at - 1] and sorted(after) == sorted(before)
    assert nav(page(buyer, "/shop/look#menu")) == after                                            # the page lists the same order
    assert say(buyer, move="/shop", step="up").status_code == 302 and nav(page(buyer, "/shop")) == after   # already the first
    assert say(buyer, move="/not-a-section", step="down").status_code == 302 and nav(page(buyer, "/shop")) == after
    assert audits(conn, "b2b_nav_moved")[0][1] == {"login": "buyer", "href": "/shop/calc", "label": "Калькулятор", "up": True}
    assert "data-look-reset" in page(buyer, "/shop/look")
    assert say(buyer, reset="1").status_code == 302 and nav(page(buyer, "/shop")) == before
    assert b2b_look.order(conn, "buyer") == [] and audits(conn, "b2b_look_reset")


def test_the_default_order_keeps_the_ways_of_work_after_the_catalog_and_a_new_section_keeps_its_place(tmp_path):
    from tires_sync import b2b_methods
    app, buyer, conn, tg, pid = shop(tmp_path)
    assert say(buyer, move="/shop/cart", step="down").status_code == 302                          # ordered before the switches
    b2b_methods.save(conn, "buyer", {"hands": "1", "issues": "1"}, NOW[:10], NOW, "owner")
    shown = nav(page(buyer, "/shop"))
    assert shown[:3] == ["/shop", "/shop/issue", "/shop/refer"]                                    # new sections: their default places
    assert shown.index("/shop/orders") < shown.index("/shop/cart")                                 # the client's own order stays
    assert "data-refer-bar" in page(buyer, "/shop")                                                # «Передать клиента» at the top right


def test_a_client_changes_its_own_cabinet_only(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    other = second_client(app, conn)
    assert say(buyer, look="graphite", login="buyer2").status_code == 302                          # a login in the form means nothing
    assert b2b_look.look(conn, "buyer") == "graphite"
    others = [r[0] for r in conn.execute("SELECT login FROM b2b_client WHERE look != ''")]
    assert others == ["buyer"] and "data-look=" not in page(other, "/shop")


def test_the_office_working_as_the_client_changes_the_same_and_the_journal_names_the_person(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    boss = app.test_client()
    login(boss)
    assert boss.get("/shop/look").status_code in (302, 403)                                        # the office itself has no cabinet
    start(boss, "client", "buyer")
    html = page(boss, "/shop")
    assert 'href="/shop/look"' in html                                                            # ⚙ also while working as the client
    assert "клиент увидит то же самое" in page(boss, "/shop/look")
    assert post(boss, "/shop/look", "tok", look="air").status_code == 302
    assert b2b_look.look(conn, "buyer") == "air" and 'data-look="air"' in page(buyer, "/shop")
    author, _d = audits(conn, "b2b_look_changed")[-1]
    assert author != "buyer" and "за клиента" in author


def test_the_staff_and_other_roles_never_reach_the_page(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    from tires_sync.panel.common import SECTION_OF
    assert "shop_look_page" in SECTION_OF and "shop_look_save" in SECTION_OF
    anon = app.test_client()
    assert anon.get("/shop/look").status_code == 302 and anon.post("/shop/look", data={"look": "air"}).status_code in (302, 400)


def test_every_style_is_readable_and_the_touch_targets_stay_large():
    css = (b2b_look.__file__.rsplit("b2b_look.py", 1)[0] + "panel/static/shop-looks.css")
    text = open(css, encoding="utf-8").read()

    def lum(hexc):
        c = [int(hexc[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def ratio(a, b):
        hi, lo = sorted((lum(a), lum(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    for key, _name, _hint in b2b_look.LOOKS[1:]:
        block = text[text.index('body.shop[data-look="%s"],' % key):]
        block = block[:block.index("}")]
        tok = dict(re.findall(r"--([a-z]+-[a-z0-9-]+):(#[0-9A-Fa-f]{6})\b", block))
        assert ratio(tok.get("gray-0", "#FFFFFF"), tok["cl-primary"]) >= 4.5, key                # the text of a main button
        assert ratio(tok["look-buy-text"], tok["look-buy"]) >= 4.5, key                          # «В корзину»
        assert ratio(tok["look-active-text"], tok["look-active"]) >= 4.5, key                    # the current section of the menu
        for t in ("cl-text", "cl-text-2", "cl-text-3", "cl-primary"):
            for ground in ("cl-layout", "look-surface", "look-page"):
                assert ratio(tok[t], tok[ground]) >= 4.5, (key, t, ground)
    dark = text[text.index('body.shop[data-look="graphite"],'):]
    dark = dict(re.findall(r"--([a-z]+-[a-z0-9-]+):(#[0-9A-Fa-f]{6})\b", dark[:dark.index("}")]))
    assert lum(dark["look-surface"]) < 0.05 and lum(dark["cl-text"]) > 0.7                            # «Графит» is really dark
    assert ".look-arrow{min-width:44px;min-height:44px" in text and ".look-pick{" in text and "min-height:44px" in text


def test_market_opens_the_catalog_as_tiles_and_the_list_chosen_by_the_client_wins(tmp_path):
    _app, buyer, _conn, _tg, _pid = shop(tmp_path)
    assert 'class="shop-tiles' not in page(buyer, "/shop")                                          # «Классик»: the list, as before
    say(buyer, look="market")
    html = page(buyer, "/shop")
    assert 'class="shop-tiles' in html and "v=table" in html                                       # the window first; «Список» asks for it
    assert 'class="shop-tiles' not in page(buyer, "/shop?v=table")
    say(buyer, look="air")
    assert 'class="shop-tiles' not in page(buyer, "/shop") and "v=table" not in page(buyer, "/shop")


def test_every_fixed_light_background_of_the_cabinet_has_its_colour_in_the_styles():
    """«Графит» is dark: a light background written straight into shop.css (#fff and the like) would carry the light text of the
    dark theme — each such rule gets its surface in shop-looks.css (the review of 2026-12-27)."""
    static = b2b_look.__file__.rsplit("b2b_look.py", 1)[0] + "panel/static/"
    css = "".join(open(static + name, encoding="utf-8").read() for name in ("shop.css", "shop_calc.css"))
    looks = open(static + "shop-looks.css", encoding="utf-8").read()

    def light(value):
        value = value.lower()
        if value in ("#fff", "#ffffff", "white"):
            return True
        six = re.fullmatch(r"#([0-9a-f]{6})", value)
        return bool(six) and sum(int(six.group(1)[i:i + 2], 16) for i in (0, 2, 4)) / 3 > 225

    missed = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        found = re.search(r"background(?:-color)?:\s*(#[0-9A-Fa-f]{3,6}|white)\b", body)
        if not found or not light(found.group(1)):
            continue
        for one in selector.split(","):
            names = [n for n in re.findall(r"\.([a-z0-9-]+)", one) if n not in ("shop", "ui-new", "is-active", "is-on", "is-in")]
            if names and names[-1] not in looks:
                missed.append(one.strip())
    assert not missed, missed
