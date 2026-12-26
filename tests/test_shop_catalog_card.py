"""The card of the client's catalog (/shop, the owner's mock-up 2026-12-26): one main figure «Ваша цена за 1 шт», «−» / «+», the sum of the
quantity on «В корзину», the filters in one line, the cart's line at the bottom. Nothing new of ours or the supplier's in the page."""
from __future__ import annotations

import re

import pytest

from panel_helpers import post
from test_catalog_multi import view
from test_shop import make_shop, page, prices, wm
from test_shop_cart import add, keys


def forms(html) -> list:
    """(the price of the row in data-price, the quantity, its min and max, the text of the button's sum) of each «В корзину»."""
    out = []
    for body in re.findall(r'<form method="post" action="/shop/cart/add".*?</form>', html, flags=re.S):
        price = re.search(r'data-price="(\d+)"', body)
        qty = re.search(r'name="qty" value="(\d+)" min="(\d+)" max="(\d+)"', body).groups()
        shown = re.search(r'data-buy-sum[^>]*>(.*?)</span>', body).group(1).replace("&nbsp;", " ").replace("\xa0", " ")
        out.append((int(price.group(1)) if price else None,) + tuple(map(int, qty)) + (shown,))
    return out


def spaced(n) -> str:
    return "{:,}".format(n).replace(",", " ")


@pytest.mark.parametrize("state", ["off", "all"])
@pytest.mark.parametrize("url", ["/shop", "/shop?v=tiles"])
def test_the_button_carries_the_sum_of_the_price_shown_and_the_quantity(tmp_path, state, url):
    app, client, conn, _ = make_shop(tmp_path)
    view(conn, "client", state)
    html = page(client, url)
    listed = html.split('class="shop2-sheet"')[0]
    found = forms(listed)
    assert [f[0] for f in found] == prices(listed) and found                                   # the very price of the row, nothing else
    for price, qty, low, high, text in found:
        assert (qty, low, high) == (4, 1, 100) and text == "4 шт · %s ₽" % spaced(price * qty)
    assert listed.count('aria-label="Уменьшить количество"') == listed.count('aria-label="Увеличить количество"') == len(found)
    for leak in ("12345", "12 345", "54321", "7001", "SECRETCODE", "77001"):                   # the purchase and the codes of the seed
        assert leak not in html.replace("\xa0", " "), leak


def test_the_price_hidden_by_the_client_is_nowhere_in_the_row_nor_in_the_cart_line(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    view(conn, "client", "all")
    add(client, keys(page(client))[0], qty="4")
    assert post(client, "/shop/columns", "tok", show=["season", "stock"]).status_code == 302
    listed = page(client).split('class="shop2-sheet"')[0]
    assert {f[0] for f in forms(listed)} == {None} and {f[4] for f in forms(listed)} == {"4 шт", "ещё 4 шт"}
    line = re.search(r'data-cart-bar.*?</a>', page(client), re.S).group(0)
    assert "В корзине 4 шт" in line and "₽" not in line


@pytest.mark.parametrize("state", ["off", "all"])
def test_the_line_of_the_cart_only_while_something_is_in_it(tmp_path, state):
    app, client, conn, _ = make_shop(tmp_path)
    view(conn, "client", state)
    html = page(client)
    assert "data-cart-bar" not in html
    price, key = prices(html)[0], keys(html)[0]
    r = add(client, key, qty="3")
    assert r.headers["Location"].endswith("#t-" + key) and 'id="t-%s"' % key in html             # back at the very tyre
    html = page(client)
    line = re.search(r'<a class="shop-cartbar" href="/shop/cart" data-cart-bar>.*?</a>', html, re.S).group(0).replace("\xa0", " ")
    assert "В корзине 3 шт" in line and spaced(price * 3) + " ₽" in line
    assert "В корзине: 3 шт" in html
    post(client, "/shop/cart/set", "tok", key=key, drop="1")
    assert "data-cart-bar" not in page(client)


def test_the_brand_and_the_model_are_one_line_and_the_stock_is_the_servers_word(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    view(conn, "client", "all")
    html = page(client)
    assert re.search(r'<div class="shop2-name"><b>[^<]+</b> Test Model</div>', html) and "Ваша цена за 1 шт" in html
    words = set(re.findall(r'В наличии: </span>([^<]+)</span>', html))
    assert words and all(w in ("мало", "много") or w.startswith("более ") for w in words)


def test_the_line_of_the_filters_keeps_the_sets_open_and_the_fields_as_they_were(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    view(conn, "client", "all")
    post(client, "/shop/filters-view", "tok", fv="2")
    html = page(client)
    names = set(re.findall(r'name="(\w+)"', html[html.index("data-fv2"):html.index("</form>", html.index("data-fv2"))]))
    assert names == {"o", "q", "w", "h", "d", "c", "bm", "b", "mixed", "s", "t", "sn", "pf", "pt", "rf", "commercial"}
    assert not re.search(r'id="shop-ff"[^>]* checked', html)
    assert re.search(r'id="shop-ff"[^>]* checked', page(client, "/shop?mixed=1"))


@pytest.mark.parametrize("fv", ["1", "2"])
def test_show_the_tyres_sends_the_filters(tmp_path, fv):
    """«Показать шины» is the submit button of the form of the filters, not a label that only folds the block: it works without a script."""
    app, client, conn, _ = make_shop(tmp_path)
    view(conn, "client", "all")
    post(client, "/shop/filters-view", "tok", fv=fv)
    html = page(client)
    tag, form = re.search(r'<(\w+)([^>]*)>Показать шины</\1>', html).groups()
    assert tag == "button" and "type=" not in form                                               # a button without a type submits
    form_id = re.search(r'form="([^"]+)"', form).group(1)
    opened = re.search(r'<form method="get" action="/shop"[^>]*id="%s"[^>]*>.*?</form>' % form_id, html, re.S).group(0)
    assert html.count('id="%s"' % form_id) == 1
    for name in ("w", "h", "d", "q", "s"):
        assert 'name="%s"' % name in opened, name


def test_a_tyre_of_several_sets_has_one_place_to_come_back_to(tmp_path):
    rows = [wm(NNOMMODIF="7701%d" % i, SMODIFNAME="IKON %d/%d/18 T 95 Test Model" % (w, h), SWIDTH=str(w), SHEIGHT=str(h), SDIAMETR="18",
               NPRICE_DELAYED="9000", NREST="12") for i, (w, h) in enumerate(((245, 45), (275, 40), (285, 35)))]
    app, client, conn, _ = make_shop(tmp_path, rows=tuple(rows))
    post(client, "/shop/filters-view", "tok", fv="2")
    html = page(client, "/shop?mixed=1&fw=245&fh=45")
    ids = re.findall(r'id="(t-[^"]+)"', html)
    assert html.count("data-kit") == 2 and len(ids) == len(set(ids)) == 3                       # the front tyre stands in both sets


def test_the_line_says_except_when_the_brands_are_excluded(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    post(client, "/shop/filters-view", "tok", fv="2")
    label = r"data-brand-label>([^<]+)<"
    assert re.search(label, page(client)).group(1) == "Бренд"
    assert re.search(label, page(client, "/shop?bm=x&xb=ikon+tyres")).group(1) == "Бренд: кроме"
    script = client.get("/static/shop_v2.js").get_data(as_text=True)                             # the script says the same two at once
    assert '"Бренд: кроме" : "Бренд"' in script and "[data-brand-label]" in script
