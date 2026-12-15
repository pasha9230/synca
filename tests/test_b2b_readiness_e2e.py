"""Сквозная проверка B2B перед выдачей доступов внешним партнёрам (2026-12-15): полный путь партнёра через страницы панели (Flask test
client), как его пройдёт человек — офис создаёт клиента и пароль, клиент входит, видит каталог без закупки и чужих данных, кладёт в
корзину, оформляет заказ; офис видит его на вкладке B2B, колокольчик и Telegram; статусы у клиента; выдача; оплата/долг/лимит; «Доход»;
«Поделиться» и страница покупателя; «Передать клиента». Два клиента — для проверки изоляции. Вымышленные данные."""
from __future__ import annotations

import json
import re

import pytest

from panel_helpers import login, post
from test_shop import page
from test_shop_cart import keys, shop
from test_b2b_program import FORM_ON
from tires_sync import b2b_methods as bmeth, b2b_money as bm, b2b_program as bp, b2b_referral as br, client_share, orders, store, users
from tires_sync.panel import routes_client_share

NOW = "2026-12-15T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    routes_client_share._hits.clear()
    yield
    routes_client_share._hits.clear()


def text(r):
    return r.get_data(as_text=True).replace("\xa0", " ").replace(" ", " ")


def new_client(app, office, name, login_):
    """«B2B → + Новый клиент» с пустым паролем: пароль делает панель и показывает один раз."""
    r = post(office, "/b2b/new", "tok", login=login_, name=name, phone="+7 900 000-11-22")
    assert r.status_code == 200, text(r)[:2000]
    assert r.headers.get("Cache-Control") == "no-store"
    password = re.search(r"<code data-password>([^<]+)</code>", text(r)).group(1)
    assert len(password) >= 8
    again = text(office.get("/b2b/c/" + login_))
    assert password not in again                                                     # больше не показывается
    return password


def sign_in(app, login_, password):
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', text(c.get("/login"))).group(1)
    r = c.post("/login", data={"login": login_, "password": password, "csrf": tok})
    assert r.status_code == 302, text(r)[:500]
    with c.session_transaction() as s:
        s["csrf"] = "tok"
    return c


def start(tmp_path):
    app, buyer, conn, tg, pid = shop(tmp_path)
    store.set_state(conn, bm.SINCE_KEY, "2026-10-01")        # часы тестовой панели — 07.10
    conn.commit()
    office = app.test_client()
    login(office)
    pa = new_client(app, office, "ООО Альфа-Шина", "alfa")
    pb = new_client(app, office, "ИП Бета-Колёса", "beta")
    a, b = sign_in(app, "alfa", pa), sign_in(app, "beta", pb)
    return app, conn, tg, pid, office, a, b


# ---- 1. доступ, первый вход, каталог -------------------------------------------------------------------------------------------------

def test_access_first_login_and_catalog_of_a_new_client(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    first = a.get("/")
    assert first.status_code == 302 and "/shop" in first.headers["Location"]          # клиент попадает в свой каталог
    bad = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', text(bad.get("/login"))).group(1)
    assert bad.post("/login", data={"login": "alfa", "password": "неверный", "csrf": tok}).status_code == 401
    html = text(a.get("/shop"))
    assert a.get("/shop").status_code == 200
    rows = keys(html)
    assert rows, "новый клиент без настроек должен видеть каталог (иначе пустая витрина)"
    for secret in ("12345", "54321", "SECRETCODE", "77001", "77002", "supplier-one", "zaman1", "WebMIM"):
        assert secret not in html, secret
    # офисные страницы клиенту закрыты
    for url in ("/orders", "/b2b", "/b2b/c/beta", "/finance", "/settings", "/catalog", "/users"):
        r = a.get(url)
        assert r.status_code in (302, 403, 404), url
        if r.status_code == 302:
            assert "/shop" in r.headers["Location"] or "/login" in r.headers["Location"], url
    # восстановление: офис делает одноразовую ссылку «Сбросить вход», клиент ставит новый пароль
    r = post(office, "/users/alfa/reset", "tok")
    assert r.status_code == 302
    with office.session_transaction() as s:
        url = s["reset_link"]["url"]
    token = url.rsplit("/", 1)[1]
    anon = app.test_client()
    form = text(anon.get("/reset/" + token))
    ctok = re.search(r'name="csrf" value="([^"]+)"', form).group(1)
    r = anon.post("/reset/" + token, data={"csrf": ctok, "password": "новый-пароль-альфа-1", "password2": "новый-пароль-альфа-1", "login": ""})
    assert r.status_code == 302
    sign_in(app, "alfa", "новый-пароль-альфа-1")


def test_the_tour_and_the_phone_layout_of_the_cabinet(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    html = text(a.get("/shop"))
    assert "Пройти обзор" in html or "data-tour" in html
    assert 'name="viewport"' in html and "width=device-width" in html
    assert "<script>" not in html                                                      # CSP: без инлайн-скриптов


# ---- 2. «Покупает у нас»: корзина → заказ → офис → статусы → оплата ------------------------------------------------------------------

def _order(client):
    ks = keys(text(client.get("/shop")))
    r = post(client, "/shop/cart/add", "tok", key=ks[0], qty="2", next="/shop")
    assert r.status_code == 302
    conn_point = re.search(r'name="point_id" value="(\d+)"', text(client.get("/shop/cart")))
    r = post(client, "/shop/checkout", "tok", phone="+7 900 111-22-33", way="point", point_id=conn_point.group(1) if conn_point else "",
             comment="")
    assert r.status_code == 302, text(r)[:3000]
    return int(re.search(r"/shop/orders/(\d+)", r.headers["Location"]).group(1))


def test_buyer_full_path_and_isolation(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    oid = _order(a)
    mine = text(a.get("/shop/orders/%d" % oid))
    assert ("№%d" % oid) in mine or ("№ %d" % oid) in mine
    # изоляция: второй клиент не видит и не отменяет чужой заказ
    assert b.get("/shop/orders/%d" % oid).status_code == 404
    assert post(b, "/shop/orders/%d/cancel" % oid, "tok", confirm="1").status_code == 404
    assert ("/shop/orders/%d" % oid) not in text(b.get("/shop/orders"))
    assert "Альфа" not in text(b.get("/shop/orders"))
    # офис: вкладка B2B, колокольчик, Telegram
    from tires_sync import order_channel
    pipe = order_channel.b2b_pipeline(conn)
    assert ('/orders/%d"' % oid) in text(office.get("/orders?v=list&f=%d" % pipe))
    sent = [json.loads(c[3])["text"] for c in tg.calls if "sendMessage" in c[1]]
    assert any("B2B" in s for s in sent), sent
    # статусы у клиента: «оформлен у поставщика», «выполнено»
    for role in ("placed", "done"):
        st = orders.role_stage(conn, role, pipeline_id=pipe) or orders.role_stage(conn, role)
        assert st, role
        conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (st["id"], oid))
        conn.commit()
        page_ = text(a.get("/shop/orders/%d" % oid))
        assert {"placed": "Оформлен", "done": "Выполнен"}[role] in page_, role
    # долг: выполненный неоплаченный заказ
    sm = bm.summary(conn, "alfa", "2026-12")
    assert sm["debt"] > 0
    assert "Не оплачен" in text(a.get("/shop/orders"))
    r = post(office, "/b2b/c/alfa/money/pay/%d" % oid, "tok", amount="")
    assert r.status_code == 302
    assert bm.order_pay(conn, oid)["pay"] == "paid"
    assert bm.summary(conn, "beta", "2026-12")["debt"] == 0
    # офисный маршрут денег по чужому логину не платит заказ другого клиента
    oid_b = _order(b)
    st = orders.role_stage(conn, "done", pipeline_id=pipe) or orders.role_stage(conn, "done")
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (st["id"], oid_b))
    conn.commit()
    post(office, "/b2b/c/alfa/money/pay/%d" % oid_b, "tok", amount="")
    assert bm.order_pay(conn, oid_b)["pay"] == "unpaid"


def test_csrf_and_the_limit(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    ks = keys(text(a.get("/shop")))
    r = a.post("/shop/cart/add", data={"key": ks[0], "qty": "2"})                  # без csrf
    assert r.status_code in (400, 403)
    r = a.post("/shop/checkout", data={"way": "point"})
    assert r.status_code in (400, 403)
    # лимит долга: включён, долг выше лимита → нового заказа нет
    oid = _order(a)
    pipe = orders.role_stage(conn, "done")
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (pipe["id"], oid))
    conn.commit()
    r = post(office, "/b2b/c/alfa/money/limit", "tok", limit="1000")
    assert r.status_code == 302
    bm.save_settings(conn, {"on": "1", "limit_start": "120000", "limit_partner": "200000", "limit_key": "300000",
                            "limit_flagman": "450000"}, NOW, "owner")
    ks = keys(text(a.get("/shop")))
    post(a, "/shop/cart/add", "tok", key=ks[0], qty="1", next="/shop")
    r = post(a, "/shop/checkout", "tok", phone="+7 900 111-22-33", way="point", point_id=str(pid))
    body = text(r)
    assert r.status_code == 400 and "Оплатите" in body, body[:1500]


# ---- 3. «Пункт выдачи» -----------------------------------------------------------------------------------------------------------------

def test_pickup_point_method(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    assert a.get("/shop/issue").status_code == 404
    r = post(office, "/b2b/c/alfa/methods", "tok", sells="1", issues="1", fee="100")
    assert r.status_code == 302
    point = bmeth.point_of(conn, "alfa")
    assert point
    assert a.get("/shop/issue").status_code == 200 and a.get("/shop/income").status_code == 200
    assert b.get("/shop/issue").status_code == 404                                      # у второго клиента этого нет
    # точка клиента не видна другим клиентам при оформлении
    cart_b = text(b.get("/shop/cart"))
    assert "B2B: " not in cart_b
    inc = text(a.get("/shop/income"))
    for bad in ("75 ₽", "гарантир", "в течение"):
        assert bad not in inc, bad


# ---- 4. «Передаёт клиентов» -------------------------------------------------------------------------------------------------------------

def test_hands_over_method(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    bp.save_settings(conn, FORM_ON, NOW, "owner")
    assert "Передать клиента" not in text(a.get("/shop/profile"))
    r = post(office, "/b2b/c/alfa/methods", "tok", sells="1", hands="1")
    assert r.status_code == 302
    assert "Передать клиента" in text(a.get("/shop/profile"))
    assert "Передать клиента" not in text(b.get("/shop/profile"))
    r = post(a, "/shop/profile", "tok", part="referral", name="Сергей", phone="+7 900 123-45-67", need="R16")
    assert r.status_code == 302 and br.new_count(conn) == 1
    r = post(b, "/shop/profile", "tok", part="referral", name="Олег", phone="+7 900 123-45-68", need="R17")
    assert br.new_count(conn) == 1                                                       # у Беты тумблер выключен
    office_page = text(office.get("/b2b/referrals"))
    assert "Сергей" in office_page
    assert "Сергей" not in text(b.get("/shop/profile"))


# ---- 5. «Поделиться» и страница покупателя --------------------------------------------------------------------------------------------

def test_share_and_buyer_page(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    ks = keys(text(a.get("/shop")))
    r = a.post("/shop/share", data={"csrf": "tok", "title": "Для Юры", "show_price": "1", "k": ks[:1]})
    assert r.status_code == 302, text(r)[:2000]
    tok = re.search(r"/p/([A-Za-z0-9_-]{32})\"", text(a.get("/shop/shares"))).group(1)
    assert tok not in text(b.get("/shop/shares"))
    anon = app.test_client()
    html = text(anon.get("/p/" + tok))
    assert "Для Юры" in html
    for secret in ("12345", "SECRETCODE", "77001", "zaman1"):
        assert secret not in html
    r = anon.post("/p/%s/want" % tok, data={"name": "Юра", "phone": "+7 900 555-66-77", "want": ["0"]})
    assert r.status_code == 302
    assert "Юра" in text(a.get("/shop/requests")) and "Юра" not in text(b.get("/shop/requests"))
    rid = client_share.requests(conn, "alfa")[0]["id"]
    assert post(b, "/shop/requests/%d/order" % rid, "tok").status_code == 404


# ---- 6. изоляция двух пунктов выдачи, «Выключен», «Приостановлен» -----------------------------------------------------------------------

def test_two_pickup_points_never_press_each_others_orders(tmp_path):
    from test_vk_commands import _card
    app, conn, tg, pid, office, a, b = start(tmp_path)
    for who in ("alfa", "beta"):
        post(office, "/b2b/c/%s/methods" % who, "tok", sells="1", issues="1", fee="100")
    orders.ensure_pipeline(conn, NOW)
    card_b = _card(conn, bmeth.point_of(conn, "beta"), code="moving")
    assert "Татьяна" in text(b.get("/shop/issue?tab=moving")) and "Татьяна" not in text(a.get("/shop/issue?tab=moving"))
    r = post(a, "/shop/issue/%d/arrived" % card_b, "tok", token="a" * 24, tab="moving")
    assert r.status_code == 404 and orders.get_card(conn, card_b)["stage"]["code"] == "moving"
    card_a = _card(conn, bmeth.point_of(conn, "alfa"), code="moving")                   # свой заказ Альфа отмечает
    tok = re.search(r'action="/shop/issue/%d/arrived".*?name="token" value="([0-9a-f]{24})"' % card_a, text(a.get("/shop/issue?tab=moving")), re.S).group(1)
    assert post(a, "/shop/issue/%d/arrived" % card_a, "tok", token=tok, tab="moving").status_code == 302
    assert orders.get_card(conn, card_a)["stage"]["code"] == "at_point"


def test_paused_client_browses_but_never_orders_and_off_client_is_out(tmp_path):
    app, conn, tg, pid, office, a, b = start(tmp_path)
    post(office, "/b2b/c/alfa/status", "tok", status="paused")
    assert a.get("/shop").status_code == 200
    ks = keys(text(a.get("/shop")))
    post(a, "/shop/cart/add", "tok", key=ks[0], qty="1", next="/shop")
    r = post(a, "/shop/checkout", "tok", phone="+7 900 111-22-33", way="point", point_id=str(pid))
    assert r.status_code == 400 and not conn.execute("SELECT 1 FROM shop_order WHERE login = 'alfa'").fetchone()
    post(office, "/b2b/c/alfa/status", "tok", status="off")
    r = a.get("/shop")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
