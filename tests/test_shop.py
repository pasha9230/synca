"""The client's catalog /shop (build 2 of the role «Клиент», plan client-role §4.3-§6, §9.2, §9.3, §13): a white list of fields, the price
from the purchase by the client's % of the brand by the diameter, «Склад 1/2», 41 of 4tochki as «40+», the filters, and the photos through
our server: nothing of the supplier (its price, our retail price, its codes, its photo address, its name) reaches the client."""
from __future__ import annotations

import io
import json
import re

import pytest

from helpers import catalog_xml, commodity_xml, make_offer, no_catalog_script, no_chat_csp, no_chat_script, own_script_csp
from panel_helpers import login, make_app
from tires_sync import client_terms, connections, settings_store, share_photos, shop_cart, shop_stock, store, users
from tires_sync.models import Season
from tires_sync.panel import client_catalog as cc, service, shop_photos
from tires_sync.panel.data import load_merged, load_reference
from tires_sync.settings_store import active_settings

NOW = "2026-10-29T12:00:00"


def picture(color, size=(1600, 1200), kind="JPEG"):
    """A real picture with the supplier's marks in its metadata (EXIF Artist and Copyright, an XMP packet, a comment)."""
    from PIL import Image
    image = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[0x013B] = "4tochki supplier-one"
    exif[0x8298] = "(c) WebMIM cdn.supplier-one.test"
    out = io.BytesIO()
    if kind == "JPEG":
        image.save(out, "JPEG", exif=exif.tobytes(), comment=b"4tochki WebMIM", xmp=b"<x:xmpmeta>supplier-one.test 4tochki</x:xmpmeta>")
    else:
        image.save(out, kind, exif=exif.tobytes())
    return out.getvalue()


JPEG = picture((0, 0, 255))
OWN_JPEG = picture((255, 0, 0))


def color_of(data):
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG" and max(image.size) <= shop_photos.MAX_SIDE
        return image.convert("RGB").getpixel((5, 5))
FETCHED = []
TOKEN_RE = re.compile(r"/shop/photo/([0-9a-f]{32})")


@pytest.fixture(autouse=True)
def cheap_hashes_and_clean_photos(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    FETCHED.clear()
    shop_photos.drain()
    shop_photos.forget()
    yield
    shop_photos.drain()
    shop_photos.forget()


def fake_fetch(url):
    FETCHED.append(url)
    if "broken" in url:
        raise share_photos.PhotoError("не картинка")
    return JPEG, "jpg"


def wm(**kw):
    """A WebMIM row whose original name is its name (the default original name is of another size)."""
    return commodity_xml(SMODIFNAME_ORIG=kw.get("SMODIFNAME", "IKON 205/55/16 T 94 Test Model"), **kw)


ROWS = (
    wm(NNOMMODIF="77001", SMODIFNAME="IKON 205/55/16 T 94 Test Model", NPRICE_DELAYED="12345", NREST="12",
                  SMNFCODE="SECRETCODE1", SPICTURE="https://cdn.supplier-one.test/p/77001.jpg"),
    wm(NNOMMODIF="77002", SMODIFNAME="IKON 245/45/18 T 96 Test Model", SWIDTH="245", SHEIGHT="45", SDIAMETR="18",
                  NPRICE_DELAYED="54321", NREST="41", SMNFCODE="SECRETCODE2", SPICTURE="https://cdn.supplier-one.test/p/77002.jpg"),
    wm(NNOMMODIF="77003", SSEASON="Летняя", SMARKA="Лауфенн", SMODIFNAME="LAUFENN 195/65/15 G Fit", SMODEL="G Fit",
                  SWIDTH="195", SHEIGHT="65", SDIAMETR="15", NPRICE_DELAYED="3333", NREST="9", SMNFCODE="SECRETCODE3",
                  SPICTURE="https://cdn.supplier-one.test/p/77003.jpg"),
    wm(NNOMMODIF="77004", SMODIFNAME="IKON 205/55/16 T 94 Test Model Zero", NPRICE_DELAYED="0", NREST="5", SMNFCODE="SECRETCODE4"),
    wm(NNOMMODIF="77005", SMODIFNAME="IKON 195/65/15 T 91 Test Model", SWIDTH="195", SHEIGHT="65", SDIAMETR="15",
                  NPRICE_DELAYED="4444", NREST="0", SMNFCODE="SECRETCODE5"),
)


def tochki_row(code, rest=41, price=7001.0):
    return {"code": code, "name": "Ikon Tyres Test Model 205/55 R16 94T", "marka": "Ikon Tyres", "model": "Test Model", "season": "w",
            "thorn": True, "type": "car", "quality": 0, "img_big_my": "", "img_big_pish": "https://img.4tochki.test/%s.jpg" % code,
            "price": price, "rest": rest, "width": "205", "height": "55", "diameter": "16", "load_index": "94", "speed_index": "T",
            "puncture": "", "strengthening": False, "omolog": "", "card": True}


def set_ours(conn, pricing: dict) -> None:
    """Our % of the brands in the active settings («Бренды и наценки»): {"BRAND|season": (small, large)}; the clients' % is ours + shift."""
    vid, raw = settings_store.get_active(conn)
    raw.pop("version", None)
    raw["pricing"] = {k: {"pct_small": v[0], "pct_large": v[1]} for k, v in pricing.items()}
    raw["enabled"] = [p for p in raw.get("enabled", []) if "%s|%s" % tuple(p) in raw["pricing"]]
    conn.execute("UPDATE settings_version SET json = ? WHERE id = ?", (json.dumps(raw, ensure_ascii=False), vid))
    conn.commit()


def make_shop(tmp_path, rows=ROWS, tochki=(), role=(10, 20), rows_of=(), warehouses=None, min_show=1):
    """An app with the rows of WebMIM, 4tochki (switch off: shown in the catalog only) and a client «buyer». `role`: OUR % (up to R17,
    from R18) of the brands of the rows (IKON winter, LAUFENN summer, IKON of 4 Точки winter; None: no % of ours); `rows_of`: the buyer's
    own rows ((bare key, small, small_abs, large, large_abs), …) — the owner 2026-10-31: the client's % = ours + the shift. `warehouses`:
    the warehouses on for the buyer; by default a shop with 4tochki rows switches «Склад 2» on (the owner 2026-11-10: it is off for a
    client until the owner switches it on — these tests are about a client who has both), a shop without them keeps the default."""
    app = make_app(tmp_path, PHOTO_FETCH=fake_fetch)
    open(app.config["UNLOAD_PATH"], "wb").write(catalog_xml(*rows))
    conn = store.connect(app.config["DB_PATH"])
    sid = None
    if tochki:
        sid = connections.create_supplier(conn, "4Точки", NOW, "o")
        connections.set_config(conn, "tochki", 0, {"login": "api-user", "supplier_id": sid, "feed": False}, NOW, "o")
        (tmp_path / "tochki-snapshot.json").write_text(json.dumps({"version": 1, "fetched_at": "2026-10-07T11:00:00",   # an hour before the app's clock
                                                                   "warehouse_id": 7, "items": list(tochki)}), encoding="utf-8")
    users.add_user(conn, "buyer", "длинный-пароль-1", NOW, role="client")
    if min_show != shop_stock.DEFAULTS["min_show"]:          # «Показывать от» (2026-12-08): the old tests read every row from 1 pc.;
        store.set_state(conn, shop_stock.KEY, json.dumps(dict(shop_stock.DEFAULTS, min_show=min_show)))   # test_shop_stock: from 4
    keys = ["IKON TYRES|winter", "LAUFENN|summer"] + (["S%d:IKON TYRES|winter" % sid] if sid else [])
    set_ours(conn, {k: role for k in keys} if role != (None, None) else {})
    conn.executemany("INSERT INTO client_brand_pct (login, brand_key, small, small_abs, large, large_abs) VALUES ('buyer', ?, ?, ?, ?, ?)", rows_of)
    conn.commit()
    if warehouses is None and tochki:
        warehouses = (1, 2)
    if warehouses is not None:
        client_terms.set_warehouses(conn, "buyer", warehouses, NOW, "o")
    # Most legacy shop tests exercise the explicitly selected script-free view.
    from tires_sync import user_prefs
    user_prefs.put(conn, "buyer", "shop.fview2", 1, NOW)
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = "buyer"
        session["epoch"] = store.get_session_epoch(conn, "buyer")
        session["csrf"] = "tok"
    return app, client, conn, sid


def page(client, url="/shop"):
    response = client.get(url)
    assert response.status_code == 200, url
    return no_chat_script(response.get_data(as_text=True))      # the chat's tag carries a new nonce every answer (test_messenger checks it)


def prices(html):
    return [int(re.sub(r"\D", "", p)) for p in re.findall(r'<b class="strong">([\d\s\u00a0\u202f]+)₽</b>', html)]


def listing(html):
    """The part of the page after the filters (the filters echo what the client typed)."""
    return html[html.index("Найдено"):] if "Найдено" in html else html


# --- §9.2 leaks ------------------------------------------------------------------------------------------------------------------------

def test_the_page_has_nothing_of_the_supplier_nor_the_purchase_nor_our_retail_price(tmp_path):
    app, client, conn, sid = make_shop(tmp_path, tochki=[tochki_row("T1")])
    # since 2026-10-31 (the owner) a client without its own % gets our % of the brand: its price IS our base price, no leak to look for
    html = page(client)
    shop_photos.drain()
    html += page(client)
    assert sorted(prices(html)) == sorted([13580, 65190, 7710, 3670] * 2)      # 12345×1.10, 54321×1.20 (R18), 7001×1.10, Laufenn 3333×1.10
    lowered = html.lower()
    for leak in ["12345", "12 345", "12 345", "54321", "54 321", "54 321", "7001", "7 001", "7 001", "secretcode", "77001",
                 "77002", "s%d-t1" % sid, "supplier-one", "4tochki", "webmim", "4 точки", "4точки", "mim", "4т", "/img/"]:
        assert leak.lower() not in lowered, leak
    assert "Склад 1" in html and "Склад 2" in html


def test_the_row_has_exactly_the_white_list_of_fields(tmp_path):
    app, client, conn, sid = make_shop(tmp_path, tochki=[tochki_row("T1")])
    parsed = load_merged(conn, active_settings(conn), app.config["UNLOAD_PATH"])
    from tires_sync import tochki_feed
    view, _ = tochki_feed.catalog_view(conn, parsed, app.config["UNLOAD_PATH"])
    items = cc.visible(conn, "buyer", view.offers.values(), sid)
    rows = {r["warehouse"] + r["size"]: r for r in (cc.row(i, None) for i in items)}
    assert all(tuple(r) == cc.FIELDS for r in rows.values())
    assert cc.FIELDS == ("brand", "model", "name", "size", "season", "studs", "load", "speed", "runflat", "country", "origin", "year", "stock",
                         "warehouse", "price", "photo", "qty", "qty_max", "rec", "gain")    # rec/gain: «Продаёт» (b2b_program) only
    assert all(r["rec"] is None and r["gain"] is None for r in rows.values())                       # off: none
    # «Количество»: 4; the input's max is the cart's line limit, never the stock (the owner 2026-12-08: the stock is a word only, the
    # cart answers «Доступно N шт.» — test_shop_stock)
    assert rows["Склад 1205/55 R16"]["qty"] == 4 and rows["Склад 1205/55 R16"]["qty_max"] == shop_cart.MAX_QTY
    assert rows["Склад 2205/55 R16"]["stock"] == "много" and rows["Склад 2205/55 R16"]["studs"] is True    # 4tochki 41 = «more than 40»
    assert rows["Склад 1245/45 R18"]["stock"] == "более 24"                    # WebMIM's 41: a word (25–48)
    assert rows["Склад 1205/55 R16"]["stock"] == "более 8" and rows["Склад 1205/55 R16"]["price"] == 13580


def test_every_brand_of_the_suppliers_is_shown_and_a_brand_without_its_own_pct_has_the_roles_general(tmp_path):
    """The owner 2026-10-30: every brand the suppliers have (WebMIM and 4 Точки), not only the set; a brand without its own % is priced
    by the general % of the role «Клиент» (up to R17 / from R18). Laufenn is in no set: 3333 × 1.10."""
    app, client, conn, _ = make_shop(tmp_path)
    for url in ("/shop", "/shop?q=Laufenn", "/shop?q=G+Fit", "/shop?b=laufenn", "/shop?b=LAUFENN", "/shop?size=195/65R15"):
        html = page(client, url)
        assert "laufenn" in listing(html).lower() and 3670 in prices(html), url
    assert 'name="b"' not in page(client)                                     # no brand ticks since 2026-11-09 (the owner); a link with b= still works
    assert 3670 not in prices(page(client, "/shop?xb=laufenn"))               # «кроме брендов» works for it
    assert "Найдено 0" in page(client, "/shop?q=SECRETCODE1")                 # the supplier's article is not searched
    assert "Найдено 0" in page(client, "/shop?q=77001")                       # nor the goods id


def test_no_purchase_no_stock_or_no_markup_hides_the_position(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    html = page(client)
    assert "Найдено 3" in html                                                 # 77004 (purchase 0) and 77005 (stock 0) are not shown
    set_ours(conn, {"LAUFENN|summer": (10, 20)})
    html = page(client)
    assert "Найдено 1" in html and prices(html) == [3670]                      # IKON without a % of ours is hidden, never at the purchase
    set_ours(conn, {})
    html = page(client)
    assert "Ассортимент ещё не настроен" in html and prices(html) == []        # nothing has a price: as nothing set up


def test_an_empty_role_shows_an_empty_catalog(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, role=(None, None))
    html = page(client)
    assert "Ассортимент ещё не настроен" in html and prices(html) == [] and "<table" not in html


def test_the_headers_of_the_page(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    response = client.get("/shop")
    assert response.headers["Cache-Control"] == "private, no-store"
    csp = response.headers["Content-Security-Policy"]
    assert "img-src 'self';" in csp and "https:" not in csp and own_script_csp(csp) and "default-src 'none'" in csp
    assert "<script" not in no_catalog_script(no_chat_script(response.get_data(as_text=True)))      # our own shop_catalog.js only (2026-12-26)


def test_the_catalog_takes_our_own_fonts_and_nothing_from_outside(tmp_path):
    """panel.css has @font-face from /static/fonts: without font-src the client saw a fallback font and 5 errors (the audit 2026-12-04)."""
    app, client, conn, _ = make_shop(tmp_path)
    for path in ("/shop", "/shop/cart", "/shop/orders", "/shop/profile"):
        csp = client.get(path).headers["Content-Security-Policy"]
        assert "font-src 'self';" in csp and "default-src 'none'" in csp and "https:" not in csp


# --- §9.3 price ------------------------------------------------------------------------------------------------------------------------

def terms_conn(tmp_path):
    conn = store.connect(tmp_path / "terms.db")
    from helpers import settings_dict
    settings_store.init_settings(conn, settings_dict(), NOW)
    set_ours(conn, {"IKON TYRES|winter": (10, 20), "IKON TYRES|summer": (12, 22), "S2:IKON TYRES|winter": (11, 21)})
    return conn


def price(conn, login="buyer", **kw):
    return cc.client_price(cc.terms_of(conn, login), make_offer(**kw))


def own(conn, key, small=None, large=None, small_abs=False, large_abs=False, login="buyer"):
    conn.execute("INSERT OR REPLACE INTO client_brand_pct VALUES (?, ?, ?, ?, ?, ?)", (login, key, small, int(small_abs), large, int(large_abs)))


@pytest.mark.parametrize("base, diameter, expected", [
    (7001, 16, 7710),        # 7701.1 -> up to tens, not to 50: the client catalog keeps tens (the owner, 2026-11-01)
    (7000, 16, 7700),        # an even ten does not grow
    (7000, 17, 7700),        # R17 is «up to R17»
    (7000, 18, 8400),        # R18 takes the large %
    (12345, 22, 14820),      # 14814 -> up
])
def test_without_its_own_the_client_gets_our_percent_by_the_diameter_up_to_tens(tmp_path, base, diameter, expected):
    assert price(terms_conn(tmp_path), base_price=base, diameter=diameter) == expected


def test_the_clients_percent_is_ours_of_the_tyre_plus_the_shift_and_follows_ours(tmp_path):
    """The owner 2026-10-31: «у нас Gislaved до R17 10, у клиента 12; у нас стало 13 — у клиента 15»: the shift of the brand is one for
    every season and warehouse, our % is the tyre's own (its brand at its supplier, its season)."""
    conn = terms_conn(tmp_path)
    own(conn, "ikon tyres", small=2, large=-1)
    assert price(conn, base_price=1000, diameter=16) == 1120                                       # winter 10 + 2
    assert price(conn, base_price=1000, diameter=18) == 1190                                       # winter 20 − 1
    assert price(conn, base_price=1000, diameter=16, season=Season.SUMMER) == 1140                 # summer 12 + 2
    assert price(conn, base_price=1000, diameter=16, brand_key="S2:IKON TYRES") == 1130            # 4 Точки: their 11 + 2
    assert price(conn, "other", base_price=1000, diameter=16) == 1100                              # another client: ours
    set_ours(conn, {"IKON TYRES|winter": (13, 20)})
    assert price(conn, base_price=1000, diameter=16) == 1150                                       # ours 13: the client's 15
    assert price(conn, base_price=1000, diameter=16, season=Season.SUMMER) is None                 # no % of ours for summer: hidden


def test_a_brand_we_have_no_percent_of_is_shown_by_the_clients_own_only(tmp_path):
    conn = terms_conn(tmp_path)
    assert price(conn, base_price=1000, diameter=16, brand_key="NOKIAN") is None
    own(conn, "nokian", small=-5, small_abs=True)
    assert price(conn, base_price=1000, diameter=16, brand_key="NOKIAN") == 950                    # below the purchase: allowed down to −50
    assert price(conn, base_price=1000, diameter=18, brand_key="NOKIAN") is None                   # from R18 not given: hidden


def test_the_sum_of_two_decimals_is_never_a_float_tail(tmp_path):
    conn = terms_conn(tmp_path)
    set_ours(conn, {"IKON TYRES|winter": (10.1, 20)})
    own(conn, "ikon tyres", small=0.2)
    assert price(conn, base_price=10000, diameter=16) == 11030                                     # 10.3 % of 10000 = 11030, not 11040


@pytest.mark.parametrize("shift, shown", [(-60.01, None), (-60, 500), (290, 4000), (290.01, None)])
def test_a_percent_out_of_minus_50_300_hides_the_position(tmp_path, shift, shown):
    conn = terms_conn(tmp_path)
    own(conn, "ikon tyres", small=shift)
    assert price(conn, base_price=1000, diameter=16) == shown


def test_no_purchase_is_hidden(tmp_path):
    conn = terms_conn(tmp_path)
    assert price(conn, base_price=0, diameter=16) is None and price(conn, base_price=-5, diameter=16) is None


# --- §6 filters -----------------------------------------------------------------------------------------------------------------------

def test_the_sizes_line(tmp_path):
    assert cc.parse_sizes("205/55R16 195/65 r15 205/55/16 225/45ZR17 235/40 Р18 junk 225 45 17") == (
        [(205, 55, 16), (195, 65, 15), (225, 45, 17), (235, 40, 18)], ["junk", "225", "45", "17"])
    assert cc.parse_sizes("") == ([], [])
    assert len(cc.parse_sizes("205/55R16 " * 200)[0]) == 1                     # the line is cut at 120 signs, a repeat counts once


def many_rows(n):
    return [wm(NNOMMODIF=str(80000 + k), SMODIFNAME="IKON %d/55/16 T 94 Test Model" % (150 + k), SWIDTH=str(150 + k),
                          NPRICE_DELAYED=str(1000 + k * 10), NREST=str(1 + k % 7), SMNFCODE="C%d" % k) for k in range(n)]


def test_the_filters_the_sort_and_the_pages(tmp_path):
    app, client, conn, sid = make_shop(tmp_path, tochki=[tochki_row("T1", rest=3)])
    assert "Найдено 4" in page(client)
    html = page(client, "/shop?size=205/55R16+245/45R18")
    assert "Найдено 3" in html and "195/65 R15" not in html
    assert "Найдено 1" in page(client, "/shop?size=195/65R15") and "Найдено 1" in page(client, "/shop?b=laufenn")
    assert "Найдено 3" in page(client, "/shop?xb=laufenn") and "Найдено 0" in page(client, "/shop?b=laufenn&xb=laufenn")
    assert "Найдено 4" in page(client, "/shop?b=laufenn&b=ikon+tyres")
    assert "Найдено 1" in page(client, "/shop?s=summer") and "Найдено 3" in page(client, "/shop?s=winter")
    assert "Найдено 1" in page(client, "/shop?t=studded") and "Найдено 3" in page(client, "/shop?t=friction")
    assert "Найдено 1" in page(client, "/shop?wh=2") and "Найдено 3" in page(client, "/shop?wh=1")
    assert "Найдено 1" in page(client, "/shop?q=G+Fit") and "Найдено 2" in page(client, "/shop?q=205/55")
    assert "Не понял: abc" in page(client, "/shop?size=205/55R16+abc")
    assert prices(page(client, "/shop?o=price")) == sorted(prices(page(client, "/shop?o=price")))
    assert prices(page(client, "/shop?o=price&r=1")) == sorted(prices(page(client, "/shop?o=price")), reverse=True)
    for junk in ("/shop?o=goods_id", "/shop?p=-3", "/shop?p=x", "/shop?wh=3", "/shop?s=%00", "/shop?b=" + "x" * 5000):
        page(client, junk)


def test_pages_of_fifty(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=many_rows(60))
    first, second = page(client), page(client, "/shop?p=2")
    assert len(prices(first)) == 50 and len(prices(second)) == 10 and "страница 2 из 2" in second
    assert len(prices(page(client, "/shop?p=99"))) == 10                       # past the end: the last page


# --- the photos through our server ---------------------------------------------------------------------------------------------------

def tokens(html):
    return TOKEN_RE.findall(html)


def own_photo(app, conn, goods_id, data=None):
    """Our own photo (an approved three-quarter frame of a set sent to the feed) for the position `goods_id`; returns its sha."""
    from pathlib import Path
    from tires_sync import photo_library
    import hashlib
    data = data or OWN_JPEG
    offer = load_merged(conn, active_settings(conn), app.config["UNLOAD_PATH"]).offers[goods_id]
    key = photo_library.set_key_for(offer).text()
    sha = hashlib.sha256(data).hexdigest()
    root = Path(app.config["PHOTOS_ROOT"])
    root.mkdir(parents=True, exist_ok=True)
    (root / ("%s.jpg" % sha)).write_bytes(data)
    pid = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM photo").fetchone()[0]
    conn.execute("INSERT INTO photo (id, sha256, ext, source, created) VALUES (?, ?, 'jpg', 'gen', ?)", (pid, sha, NOW))
    conn.execute("INSERT INTO photo_set (key, brand_key, model_key, season, studded, size_class, state, in_feed) "
                 "VALUES (?, 'ikon tyres', 'x', 'winter', 0, 'r15_18', 'ready', 1)", (key, ))
    conn.execute("INSERT INTO set_frame (set_key, kind, photo_id, status, created) VALUES (?, 'three_quarter', ?, 'approved', ?)", (key, pid, NOW))
    conn.commit()
    return sha


def cc_tochki_gid(app, conn):
    from tires_sync.panel.routes_shop import _offers
    with app.test_request_context():
        return next(g for g in _offers(app, conn).offers if g.startswith("s"))


def test_the_photo_comes_through_our_server_under_an_opaque_name(tmp_path):
    """The owner 2026-11-09: the supplier's photo (its marks in the metadata are dropped), fetched in the background, never by the page."""
    app, client, conn, sid = make_shop(tmp_path, tochki=[tochki_row("T1")])
    assert tokens(page(client)) == []                                          # not drawn yet: no link
    shop_photos.drain()
    found = tokens(page(client))
    every = {cc.photo_token(app.secret_key, g) for g in ("77001", "77002", "77003", cc_tochki_gid(app, conn))}
    assert set(found) == every                                                 # every visible position has the supplier's photo
    assert sorted(FETCHED) == sorted(["https://cdn.supplier-one.test/p/7700%d.jpg" % n for n in (1, 2, 3)] + ["https://img.4tochki.test/T1.jpg"])
    for token in found:
        response = client.get("/shop/photo/" + token)
        data = response.get_data()
        assert response.status_code == 200 and response.mimetype == "image/jpeg" and color_of(data)[2] > 200
        for mark in (b"4tochki", b"supplier-one", b"WebMIM", b"Exif", b"xmpmeta", b"http"):                # drawn anew: no metadata
            assert mark not in data, mark
        assert response.headers["Cache-Control"] == "private, max-age=86400" and "Location" not in response.headers
        assert "ETag" not in response.headers and "Last-Modified" not in response.headers
        text = " ".join("%s: %s" % kv for kv in response.headers.items()).lower()
        for leak in ("supplier-one", "4tochki", "77001", "77002", "t1.jpg", "s%d-" % sid):
            assert leak not in text, leak
    shop_photos.drain()
    page(client)
    shop_photos.drain()
    assert len(FETCHED) == 4                                                   # made once: the supplier is not asked again
    made = sorted(p.name for p in (tmp_path.glob("**/shop/*.jpg")))
    assert len(made) == 4 and all(re.match(r"^sup-[0-9a-f]{64}\.jpg$", n) for n in made)    # no code, no address in a name


def test_the_photo_of_a_position_out_of_the_set_or_any_address_is_never_served(tmp_path):
    app, client, conn, sid = make_shop(tmp_path)
    set_ours(conn, {"IKON TYRES|winter": (10, 20)})                            # no % of Laufenn: not of the client's set
    page(client)
    shop_photos.drain()
    outside = cc.photo_token(app.secret_key, "77003")                         # Laufenn: not of the client's set (its photo exists)
    hidden = cc.photo_token(app.secret_key, "77005")                          # no stock
    for token in (outside, hidden, "0" * 32, "77001", "..%2f..%2fetc%2fpasswd", "https:%2f%2fexample.com%2fa.jpg",
                  cc.photo_token("other-secret", "77001")):
        assert client.get("/shop/photo/" + token).status_code == 404, token
    assert client.get("/shop/photo/https://example.com/a.jpg").status_code == 404
    assert client.get("/shop/photo?url=https://example.com/a.jpg").status_code in (403, 404)
    assert not any("77003" in u or "example.com" in u for u in FETCHED)
    assert client.get("/shop/photo/" + cc.photo_token(app.secret_key, "77001")).status_code == 200   # the link works while it is the client's
    conn.execute("UPDATE client_terms SET pct_small = NULL, pct_large = NULL WHERE subject = '*'")
    conn.commit()
    set_ours(conn, {})                                    # no % of the brand at all (since 2026-10-31 ours counts): the old link closes
    assert client.get("/shop/photo/" + cc.photo_token(app.secret_key, "77001")).status_code == 404


def test_the_photo_is_the_clients_only(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    page(client)
    shop_photos.drain()
    token = cc.photo_token(app.secret_key, "77001")
    assert client.get("/shop/photo/" + token).status_code == 200
    owner = app.test_client()
    login(owner)
    assert owner.get("/shop/photo/" + token).status_code == 403
    assert app.test_client().get("/shop/photo/" + token).status_code == 302   # signed out: to the login page


def test_the_supplier_s_photo_and_not_ours(tmp_path):
    """The owner 2026-11-09 (replacing 2026-10-29 В6): with our approved frame and the supplier's photo the client gets the supplier's."""
    app, client, conn, _ = make_shop(tmp_path)
    sha = own_photo(app, conn, "77001")                                        # ours: red; the supplier's: blue
    html = page(client)
    token = cc.photo_token(app.secret_key, "77001")
    assert token not in tokens(html)                                           # being made
    shop_photos.drain()
    html = page(client)
    assert token in tokens(html)
    made = client.get("/shop/photo/" + token).get_data()
    assert color_of(made)[2] > 200 and color_of(made)[0] < 50 and b"4tochki" not in made
    assert "https://cdn.supplier-one.test/p/77001.jpg" in FETCHED
    lowered = html.lower()
    for leak in (sha, "supplier-one", "cdn.", "77001", "secretcode1", "/img/"):  # nor our library's name, nor the supplier, nor the code
        assert leak not in lowered, leak


def test_our_photo_without_the_supplier_s_is_a_stub(tmp_path):
    """The owner 2026-11-09: our own frames never reach /shop; no supplier's photo: a placeholder."""
    rows = (wm(NNOMMODIF="77001", SMODIFNAME="IKON 205/55/16 T 94 Test Model", NPRICE_DELAYED="12345", NREST="12", SPICTURE=""),) + ROWS[1:]
    app, client, conn, _ = make_shop(tmp_path, rows=rows)
    own_photo(app, conn, "77001")
    page(client)
    shop_photos.drain()
    html = page(client)
    token = cc.photo_token(app.secret_key, "77001")
    assert token not in tokens(html) and cc.photo_token(app.secret_key, "77002") in tokens(html) and "нет фото" in html
    assert client.get("/shop/photo/" + token).status_code == 404
    shop_photos.drain()
    assert not any("77001" in u for u in FETCHED)


def test_a_broken_supplier_s_photo_is_a_stub_and_not_asked_again_within_the_hour(tmp_path):
    rows = (wm(NNOMMODIF="77001", SMODIFNAME="IKON 205/55/16 T 94 Test Model", NPRICE_DELAYED="12345", NREST="12",
               SPICTURE="https://cdn.supplier-one.test/broken/77001.jpg"),) + ROWS[1:]
    app, client, conn, _ = make_shop(tmp_path, rows=rows)
    token = cc.photo_token(app.secret_key, "77001")
    for _ in range(3):
        html = page(client)
        assert client.get("/shop/photo/" + token).status_code == 404
        shop_photos.drain()
    assert token not in tokens(html) and FETCHED.count("https://cdn.supplier-one.test/broken/77001.jpg") == 1


def test_no_season_label_of_unknown_and_the_search_fields_have_no_code():
    item = cc.Visible(make_offer(code="ART123", name="IKON ART123 205/55/16", name_orig="", season=Season.UNKNOWN), 100, 1, "ikon tyres", "Ikon")
    out = cc.row(item, None)
    assert out["season"] == "" and "ART123" not in out["name"]
    assert not any("art123" in f or "100" == f for f in cc._search_fields(item)[0])


def test_the_copy_kept_for_img_is_taken_and_the_supplier_not_asked(tmp_path):
    """photo_cache keeps the supplier's original (the feed's /img): it is drawn anew, nobody is asked; an old picture named by the goods id
    (a build before) is never served."""
    app, client, conn, _ = make_shop(tmp_path)
    from tires_sync import photo_cache
    kept = photo_cache.root(app.config["DB_PATH"], app.config.get("IMG_ROOT"))
    (kept / "shop").mkdir(parents=True, exist_ok=True)
    (kept / "77001.png").write_bytes(picture((0, 255, 0), kind="PNG"))         # the copy /img keeps: green
    (kept / "shop" / "77002.jpg").write_bytes(OWN_JPEG)                        # red, named by the goods id: never served
    page(client)
    shop_photos.drain()
    html = page(client)
    assert {cc.photo_token(app.secret_key, g) for g in ("77001", "77002")} <= set(tokens(html))
    green = client.get("/shop/photo/" + cc.photo_token(app.secret_key, "77001")).get_data()
    assert color_of(green)[1] > 200 and color_of(green)[2] < 50 and b"Exif" not in green
    blue = client.get("/shop/photo/" + cc.photo_token(app.secret_key, "77002")).get_data()
    assert color_of(blue)[2] > 200
    assert "https://cdn.supplier-one.test/p/77001.jpg" not in FETCHED and "https://cdn.supplier-one.test/p/77002.jpg" in FETCHED


def test_a_huge_or_false_picture_is_refused():
    with pytest.raises(share_photos.PhotoError):
        shop_photos.clean(b"\xff\xd8\xff\xe0 not really a jpeg")
    with pytest.raises(share_photos.PhotoError):
        shop_photos.clean(picture((1, 2, 3), size=(8000, 6000)))           # more than MAX_PIXELS: not decoded


def test_the_links_carry_only_the_filters_and_a_window_of_pages(tmp_path):
    app, client, conn, _ = make_shop(tmp_path, rows=many_rows(60) * 1)
    html = page(client, "/shop?evil=%3Cscript%3E&q=Test&p=2")
    assert "evil" not in html and "script" not in no_catalog_script(no_chat_script(html)).lower().replace("<script", "")
    assert 'href="/shop?q=Test&amp;p=1"' in html


def test_a_turned_phone_photo_stands_up_and_a_transparent_palette_is_on_white():
    from PIL import Image
    image = Image.new("RGB", (400, 200), (0, 0, 255))
    exif = Image.Exif()
    exif[0x0112] = 6                                                           # «turn 90°»: the picture is shown 200 × 400
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif.tobytes())
    with Image.open(io.BytesIO(shop_photos.clean(out.getvalue()))) as made:
        assert made.size == (200, 400)
    palette = Image.new("P", (50, 50), 0)
    palette.putpalette([0, 0, 0] * 256)
    out = io.BytesIO()
    palette.save(out, "PNG", transparency=0)
    assert color_of(shop_photos.clean(out.getvalue())) == (255, 255, 255)


def test_the_frame_of_the_client_is_for_a_phone_too_and_the_staff_css_is_untouched(tmp_path):
    from pathlib import Path
    app, client, conn, sid = make_shop(tmp_path, tochki=[tochki_row("T1")])
    html = page(client)
    assert '<body class="shop">' in html and "/static/shop.css" in html and 'class="shop-top"' in html
    static = Path(__file__).resolve().parents[1] / "src" / "tires_sync" / "panel" / "static"
    css = (static / "shop.css").read_text(encoding="utf-8")
    assert "body.shop{min-width:0}" in css and "@media (max-width:720px)" in css
    bare = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    selectors = [sel.strip() for block in re.findall(r"([^{}]+)\{[^{}]*\}", re.sub(r"@media[^{]*\{", "", bare)) for sel in block.split(",")]
    ok = r"(body)?\.shop|@font-face$"                       # the font of the site (2026-12-08): shop.css is on the client's pages only
    assert selectors and all(re.match(ok, sel) for sel in selectors), [s for s in selectors if not re.match(ok, s)]
    assert "min-width:1024px" in (static / "panel.css").read_text(encoding="utf-8")       # the staff pages stay as they are (1024 since 2026-12-16: no sideways scroll at 1024-1279)
    assert client.get("/static/shop.css").status_code == 200
    assert "Зима · шип" in html                                               # 4tochki T1: winter, studded
    assert "Ikon Tyres Test Model 205/55 R16" not in html                     # the supplier's name is not repeated
    assert all('id="f-%s"' % n in html and 'data-msel="%s"' % n in html for n in ("w", "h", "d"))      # the office's filters (lists, 2026-11-09)


@pytest.mark.parametrize("fetched, shown", [("2026-10-07T07:00:00", True), ("2026-10-07T06:00:00", True), ("2026-10-07T05:59:00", False),
                                            ("2026-10-07T09:00:00+03:00", True), ("2026-10-07T08:59:00+03:00", False), ("2026-10-07T12:09:00", True),
                                            ("2026-10-07T15:00:00", False), ("", False), ("not a time", False)])
def test_an_old_snapshot_of_4tochki_hides_the_second_warehouse_and_warns_once(tmp_path, fetched, shown):
    """The owner 2026-10-29: the hourly cycle refreshes the snapshot in a feed or not; one older than 6 hours (the app's clock is
    2026-10-07 12:00 UTC) means the refresh fails: «Склад 2» is not shown, the journal says it once per snapshot."""
    app, client, conn, sid = make_shop(tmp_path, tochki=[tochki_row("T1")])
    path = tmp_path / "tochki-snapshot.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["fetched_at"] = fetched
    path.write_text(json.dumps(data), encoding="utf-8")
    html = page(client)
    page(client)
    warned = conn.execute("SELECT author, detail FROM audit WHERE action = 'shop_tochki_stale'").fetchall()
    assert len(warned) == (0 if shown else 1) and all(a == "system" for a, _ in warned)
    owner = app.test_client()
    login(owner)
    preview = page(owner, "/b2b/c/buyer/preview")
    rows_of = lambda text: text[text.index("Найдено "):]
    assert ("«Склад 2» скрыт" in preview) is not shown
    assert ("Склад 2</td>" in rows_of(preview)) is shown and ("Склад 2</td>" in rows_of(html)) is shown
    assert "скрыт" not in html and "4 Точ" not in html                                  # the client is never told why


def test_the_client_sees_everything_we_have_a_percent_of_whatever_the_feed_shows(tmp_path):
    """The owner 2026-10-31: «клиент должен видеть все значения, на которые мы задаём %»: a brand, a season or a position switched off in
    our feed is still the client's (its % is ours of the brand + the client's shift)."""
    app, client, conn, _ = make_shop(tmp_path)
    before = sorted(prices(page(client)))
    vid, raw = settings_store.get_active(conn)
    raw.pop("version", None)
    raw["enabled"] = []                                                       # no brand × season in our feed
    raw["excluded_brands"] = ["LAUFENN"]
    raw["overrides"] = {"77001": "off", "77002": "off"}
    conn.execute("UPDATE settings_version SET json = ? WHERE id = ?", (json.dumps(raw, ensure_ascii=False), vid))
    conn.commit()
    assert sorted(prices(page(client))) == before == [3670, 13580, 65190]
