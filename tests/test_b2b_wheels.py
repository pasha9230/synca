"""«Диски» of the client's panel (b2b_wheels, the owner 2026-12-17): the cell «Диски × Панель клиента (B2B)» of «Категории товаров», off by
default (the client's pages as before); on — the tab, the price of the level (never below the purchase and the guard), the cart and the order."""
from __future__ import annotations

import json
import re
from datetime import datetime

from panel_helpers import post
from test_shop import NOW, make_shop, page
from test_shop_cart import checkout, second_client
from test_webmim_wheels import wheel
from tires_sync import b2b_program, b2b_wheels, categories, channels, connections, orders, shop_cart, store
from tires_sync.fetcher import wheel_snapshot_path
from tires_sync.panel import shop_photos
from tires_sync.settings_store import active_settings, confirm_draft, create_draft


def discs(app, conn, rows=None, rules=None):
    """A fresh unload of discs: «Brand» 6,5x16 at 1 000 (stock 8) and «Hidden» (not published) at 1 000; the pricing of the discs +10 %."""
    territory = connections.supplier_territory(conn, 1, active_settings(conn))
    rows = rows if rows is not None else [("41", "Brand", "1000", "8"), ("42", "Hidden", "1000", "8")]
    data = "<CATALOG>" + "".join(wheel(gid, territory=territory, price=price, stock=stock).replace("<SMARKA>Brand</SMARKA>", "<SMARKA>%s</SMARKA>" % brand)
                                 .replace("<SMODIFNAME>Disk</SMODIFNAME>", "<SMODIFNAME>Disk</SMODIFNAME><SMNFCODE>SUPCODE%s</SMNFCODE>" % gid)
                                 for gid, brand, price, stock in rows) + "</CATALOG>"
    path = wheel_snapshot_path(app.config["UNLOAD_PATH"])
    path.write_text(data, encoding="utf-8")
    path.with_name(path.name + ".meta.json").write_text(json.dumps({"fetched_at": datetime.utcnow().isoformat()}))
    rules = rules or {"BRAND": {"pct_small": 10, "pct_large": 10, "enabled": True}, "HIDDEN": {"pct_small": 10, "pct_large": 10, "enabled": False}}
    draft = create_draft(conn, {"wheel_pricing": rules}, NOW)
    confirm_draft(conn, draft, NOW, "owner")
    conn.commit()


def switch(conn, on=True):
    off = channels.offs(conn, channels.B2B)
    categories.save(conn, {}, {channels.B2B: (off, categories.applied(off, channels.B2B, {"wheels": on}))}, NOW, "owner")


def keys(html):
    return re.findall(r'name="key" value="([0-9a-f]{32})"', html)


def money(html):
    return html.replace("\xa0", " ").replace(" ", " ")


def test_off_by_default_the_clients_pages_stay_as_they_were(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    page(client)                                                                           # the photos made once
    shop_photos.drain()                                                                    # in the background: the next page has them all (else it differs)
    before = page(client)
    discs(app, conn)
    assert categories.channel_cell(channels.offs(conn, channels.B2B), channels.B2B, "wheels") is False
    assert not b2b_wheels.on(conn) and categories.wheels_on(conn, 1)                     # the Avito feed of discs: untouched
    after = page(client)
    assert after == before and "/shop/wheels" not in after and "data-shop-tabs" not in after
    assert client.get("/shop/wheels").status_code == 404
    assert b2b_wheels.visible(conn, "buyer", list(b2b_wheels.fresh(conn, app.config["UNLOAD_PATH"]).values()), NOW[:10]) == []


def test_on_the_tab_shows_the_discs_at_our_price_without_secrets(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    discs(app, conn)
    switch(conn)
    assert b2b_wheels.on(conn)
    assert 'href="/shop/wheels"' in page(client)                                          # the tab and the menu item
    html = money(page(client, "/shop/wheels"))
    assert "6.5x16 5x114.3 ET40 DIA66.1" in html and "1 100" in html                       # 1 000 + 10 %: the Avito price, no level
    assert "Hidden" not in html                     # «Публиковать» off: not shown in any channel (the owner 2026-12-25)
    for secret in ("SUPCODE41", ">41<", "w-41", "1 000"):
        assert secret not in html, secret
    assert len(keys(html)) == 1
    assert client.get("/shop/wheels?d=17").status_code == 200 and "6.5x16" not in page(client, "/shop/wheels?d=17")
    assert "6.5x16" in page(client, "/shop/wheels?pcd=5x114.3&d=16&b=Brand")


def test_the_level_discount_and_the_guard_never_below_the_purchase(tmp_path):
    assert b2b_wheels.price_of(1200, 1000, None, 0.0) == (1200, False)
    assert b2b_wheels.price_of(990, 1000, None, 0.0) is None                                 # the Avito price below the purchase: hidden
    assert b2b_wheels.price_of(1200, 1000, 5.0, 3.0) == (b2b_program.program_price(1200, 1000, 5.0, 0.0, 3.0)[0], False)
    assert b2b_wheels.price_of(1200, 1000, 5.0, 3.0)[0] == 1140                             # 1 200 × 0,95, up to tens
    price, guarded = b2b_wheels.price_of(1050, 1000, 5.0, 3.0)                              # 997,5 < 1 030: the guard
    assert price == 1030 and guarded and price >= 1000
    app, client, conn, _ = make_shop(tmp_path)
    discs(app, conn)
    switch(conn)
    store.set_state(conn, b2b_program.SETTINGS_KEY, json.dumps(dict(b2b_program.DEFAULTS, on=True)))
    b2b_program.set_models(conn, "buyer", {"sells": "1"}, NOW, "owner")
    conn.commit()
    tier = b2b_program.tier_of(conn, "buyer", NOW[:7])
    want = b2b_program.level_price(1100, tier["pct"])
    html = money(page(client, "/shop/wheels"))
    assert ("%d %03d" % divmod(want, 1000)) in html and "Рекомендованная" in html and want < 1100


def test_the_cart_and_the_order_go_to_b2b_like_a_tyre(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    from tires_sync import order_points
    pid = order_points.save_point(conn, {"name": "Бета", "address": "ул. Шинная, 1"})
    conn.commit()
    discs(app, conn)
    switch(conn)
    key = keys(page(client, "/shop/wheels"))[0]
    r = post(client, "/shop/wheels/cart/add", "tok", key=key, qty="4", next="/shop/wheels")
    assert r.status_code == 302 and shop_cart.cart(conn, "buyer") == {"w-41": 4}
    post(client, "/shop/wheels/cart/add", "tok", key=key, qty="5")                         # 4 + 5 > 8 in stock: refused
    assert shop_cart.cart(conn, "buyer") == {"w-41": 4}
    cart = money(page(client, "/shop/cart"))
    assert "Диск Brand" in cart and "4 400" in cart and "SUPCODE41" not in cart and "w-41" not in cart
    ck = keys(page(client, "/shop/cart"))[0]
    post(client, "/shop/cart/set", "tok", key=ck, qty="2")
    assert shop_cart.cart(conn, "buyer") == {"w-41": 2}
    r = checkout(client, way="point", point_id=str(pid))
    assert r.status_code == 302, r.get_data(as_text=True)
    card = orders.get_card(conn, int(r.headers["Location"].split("?")[0].rsplit("/", 1)[1]))
    from tires_sync import order_channel
    assert card["stage"]["pipeline_id"] == order_channel.b2b_pipeline(conn) and card["source"] == "shop"
    [item] = card["items"]
    assert (item["goods_id"], item["qty"], item["sale_unit"], item["supplier_price"]) == ("41", 2, 1100, 1000)
    assert item["brand_key"] == "" and item["name"].startswith("Диск Brand")
    from tires_sync import webmim_create
    from datetime import date
    assert not [m for m in webmim_create.problems(conn, card, date(2026, 10, 29)) if "кода WebMIM" in m]     # WebMIM takes the disc by its own id
    mine = page(client, r.headers["Location"])
    assert "SUPCODE41" not in mine and "w-41" not in mine
    from panel_helpers import login
    office = app.test_client()
    login(office)
    assert office.get("/orders/%d" % card["id"]).status_code == 200                       # the office opens the order with a disc


def test_the_clients_brands_and_the_switch_off_and_isolation(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    discs(app, conn, rules={k: {"pct_small": 10, "pct_large": 10, "enabled": True} for k in ("BRAND", "HIDDEN")})
    switch(conn)
    conn.execute("INSERT INTO client_brand_flag (login, brand_key, state, at, author) VALUES ('buyer', 'hidden', 'on', ?, 'o')", (NOW,))
    conn.execute("INSERT INTO client_brand_flag (login, brand_key, state, at, author) VALUES ('buyer', 'brand', 'off', ?, 'o')", (NOW,))
    conn.commit()
    html = page(client, "/shop/wheels")
    assert "Hidden" in html and "6.5x16 5x114.3" in html and ">Brand<" not in html          # this client's own brands
    other = second_client(app, conn)
    theirs = other.get("/shop/wheels").get_data(as_text=True)
    assert "Hidden" in theirs and ">Brand<" in theirs           # the other client: as the channel
    key = [k for k in keys(theirs) if k not in keys(html)][0]
    assert post(client, "/shop/wheels/cart/add", "tok", key=key).status_code == 302        # not this client's disc: nothing put
    assert shop_cart.cart(conn, "buyer") == {}
    switch(conn, on=False)
    assert client.get("/shop/wheels").status_code == 404 and "/shop/wheels" not in page(client)


def test_the_page_of_categories_shows_the_cell_off_and_saves_it(tmp_path):
    from panel_helpers import login, make_app
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    client = app.test_client()
    tok = login(client)
    html = client.get("/settings/categories").get_data(as_text=True)
    assert 'value="c|wheels|b2b"' in html and 'value="c|wheels|b2b" checked' not in html
    form = {"csrf": tok, "do": "preview", "cell": ["c|wheels|b2b"], "on": ["c|wheels|b2b"]}
    shown = client.post("/settings/categories", data=form).get_data(as_text=True)
    assert "вкладка «Диски» у клиентов" in shown
    seen = re.search(r'name="seen" value="([0-9a-f]+)"', shown).group(1)
    client.post("/settings/categories", data=dict(form, do="save", seen=seen))
    assert categories.channel_cell(channels.offs(conn, channels.B2B), channels.B2B, "wheels") is True
    assert categories.wheels_on(conn, 1)                                                      # the Avito discs stay as they were
