"""The stock of the client's catalog (the owner 2026-12-08, shop_stock.py): a position from 4 pieces (a setting), the stock a word and
never the number, the cart never above the stock («Доступно N шт.»), «Есть на точке» of our points' ОТХ without numbers, the settings
of «B2B → Настройки» kept with a journal."""
from __future__ import annotations

import re

import pytest

from panel_helpers import login, post
from test_shop import make_shop, page, wm
from test_shop_cart import add, keys
from test_shop_new_view import new_view
from tires_sync import order_points, oth_manual, shop_cart, shop_stock, store

NOW = "2026-10-07T12:00:00"
ROWS = (
    wm(NNOMMODIF="91001", SMODIFNAME="IKON 205/55/16 T 94 Test Model", NPRICE_DELAYED="5000", NREST="53", SMNFCODE="S1"),
    wm(NNOMMODIF="91002", SMODIFNAME="IKON 215/55/16 T 94 Test Model", SWIDTH="215", NPRICE_DELAYED="6000", NREST="3", SMNFCODE="S2"),
)


@pytest.mark.parametrize("n, word", [(1, "мало"), (7, "мало"), (8, "более 8"), (12, "более 8"), (13, "более 12"), (24, "более 12"),
                                     (25, "более 24"), (48, "более 24"), (49, "более 48"), (62, "более 48"), (63, "много"), (900, "много")])
def test_the_words_of_the_owner(n, word):
    assert shop_stock.word(n, shop_stock.DEFAULTS) == word


def test_the_buyer_reads_only_few():
    assert shop_stock.share_word(11, shop_stock.DEFAULTS) == "остаток мало" and shop_stock.share_word(12, shop_stock.DEFAULTS) == ""


def _bare(html: str) -> str:
    """The page without its opaque keys and the logo's drawing (digits that are no stock)."""
    html = re.sub(r"[0-9a-f]{16,}", "", html)
    return re.sub(r"<svg.*?</svg>", "", html, flags=re.S)


@pytest.mark.parametrize("view", ["off", "all"])
def test_from_four_pieces_and_the_number_never_in_the_page(tmp_path, view):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS, min_show=4)
    new_view(conn, view)
    html = page(client)
    assert "215/55 R16" not in html                                   # 3 pcs: below «Показывать от 4»
    assert "более 48" in html and not re.search(r"(?<![\d.,])53(?![\d.,])", _bare(html))
    add(client, keys(html)[0], qty="1")
    cart = page(client, "/shop/cart")
    assert not re.search(r"(?<![\d.,])53(?![\d.,])", _bare(cart))
    store.set_state(conn, shop_stock.KEY, '{"min_show": 3, "bounds": [8, 12, 24, 48, 62], "share_few": 12}')
    assert "215/55 R16" in page(client)                               # the setting: from 3 now


def test_the_cart_takes_no_more_than_the_stock(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    key = keys(page(client))[0]
    r = add(client, key, qty="54")
    assert r.status_code == 302 and shop_cart.cart(conn, "buyer") == {}
    assert "Доступно 53 шт." in page(client)
    add(client, key, qty="50")
    add(client, key, qty="4")                                         # 50 + 4 > 53: refused, the cart keeps 50
    assert shop_cart.cart(conn, "buyer") == {"91001": 50}
    assert "Доступно 53 шт. В корзине уже 50 шт." in page(client)
    post(client, "/shop/cart/set", "tok", key=key, qty="60")
    assert shop_cart.cart(conn, "buyer") == {"91001": 50}


def test_at_our_points_a_word_never_a_number(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS)
    new_view(conn)
    pid = order_points.save_point(conn, {"name": "Бета", "address": "ул. Шинная, 1"})
    conn.commit()
    assert "Есть на точке" not in page(client)
    oth_manual.set_qty(conn, "91001", pid, 5, NOW, "owner", "")
    conn.commit()
    html = page(client)
    assert re.search(r"data-at-points>\s*Бета — мало\s*<", html)
    oth_manual.set_qty(conn, "91001", pid, 27, NOW, "owner", "")
    conn.commit()
    html = page(client)
    assert "Бета — более 24" in html and not re.search(r"(?<![\d.,])27(?![\d.,])", _bare(html))


def test_the_owner_sets_the_rules_with_a_journal(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=ROWS, min_show=4)
    owner = app.test_client()
    login(owner)
    assert "Остатки в каталоге клиента" in page(owner, "/b2b/settings")
    form = dict(min_show="2", b1="10", b2="20", b3="30", b4="40", b5="50", share_few="6")
    assert post(owner, "/b2b/settings/stock", "tok", **form).status_code == 302
    assert shop_stock.rules(conn) == {"min_show": 2, "bounds": [10, 20, 30, 40, 50], "share_few": 6}
    assert "215/55 R16" in page(client) and "много" in page(client)          # 53 > 50
    post(owner, "/b2b/settings/stock", "tok", **dict(form, b2="5"))          # not rising: refused, the rules stay
    assert shop_stock.rules(conn)["bounds"] == [10, 20, 30, 40, 50]
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_stock_rules'").fetchone()[0] == 1
    assert post(client, "/b2b/settings/stock", "tok", **form).status_code in (302, 403)   # a client: never
    assert shop_stock.rules(conn)["min_show"] == 2
