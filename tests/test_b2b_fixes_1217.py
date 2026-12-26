"""B2B, the owner's remarks of 2026-12-17: «B2B → Программы» «Сохранить» answered 400 (the form had no CSRF field — so did «Закрепить» and
«Изменить уровень» of the card); «+ Новый клиент» sets the level of B2B, the formats and the limit at once; the card's «Условия» switch a
brand on or off for ONE client (the other clients and the channels unchanged); the card's «Основное» shows and sets the limit."""
from __future__ import annotations

import re
from html.parser import HTMLParser

import pytest

from panel_helpers import login, post
from test_shop import listing, make_shop, page, prices
from test_b2b_clients import as_user
from tires_sync import b2b_money as money, b2b_program as bp, channels, client_brands as cb, users

NOW = "2026-12-17T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


class Forms(HTMLParser):
    """The POST forms of a page as a browser sends them: the inputs (checked boxes only), the selected option of a select."""

    def __init__(self):
        super().__init__()
        self.forms, self._form, self._select = [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and (a.get("method") or "").lower() == "post":
            self._form = {"action": a.get("action", ""), "fields": [], "first": {}}
            self.forms.append(self._form)
        elif self._form is None or "disabled" in a:
            return
        elif tag == "input" and a.get("name"):
            if a.get("type") in ("checkbox", "radio") and "checked" not in a:
                return
            self._form["fields"].append((a["name"], a.get("value", "on" if a.get("type") == "checkbox" else "")))
        elif tag == "select" and a.get("name"):
            self._select = a["name"]
        elif tag == "option" and self._select:
            self._form["first"].setdefault(self._select, a.get("value", ""))
            if "selected" in a:
                self._form["fields"].append((self._select, a.get("value", "")))
                self._select = None

    def handle_endtag(self, tag):
        if tag == "select" and self._select:
            self._form["fields"].append((self._select, self._form["first"].get(self._select, "")))
            self._select = None
        elif tag == "form":
            self._form = None


def forms_of(html):
    p = Forms()
    p.feed(html)
    return p.forms


def owner_of(app):
    owner = app.test_client()
    login(owner)
    return owner


# ---- 1. «Сохранить» of «Программы»: as a browser sends it ------------------------------------------------------------------------

def test_the_programs_form_is_saved_as_a_browser_sends_it(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    form = next(f for f in forms_of(page(owner, "/b2b/programs")) if f["action"] == "/b2b/programs")
    data = dict(form["fields"])
    assert data.get("csrf") == "tok" and "on" not in data
    data["on"] = "1"                                                  # the switch turned on, nothing else typed
    r = owner.post("/b2b/programs", data=data)
    assert r.status_code == 302 and bp.enabled(conn)
    assert "Настройки программ сохранены" in page(owner, "/b2b/programs")


def test_every_post_form_of_the_b2b_pages_carries_the_csrf_field(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    post(owner, "/b2b/programs", "tok", **dict(forms_of(page(owner, "/b2b/programs"))[0]["fields"], on="1"))
    bp.set_models(conn, "buyer", {"sells": "1", "hands": "1"}, NOW, "owner")
    urls = ("/b2b", "/b2b/programs", "/b2b/settings", "/b2b/new", "/b2b/c/buyer", "/b2b/c/buyer/terms", "/b2b/c/buyer/program",
            "/b2b/c/buyer/money", "/b2b/c/buyer/addresses")
    seen = 0
    for url in urls:
        for form in forms_of(page(owner, url)):
            assert ("csrf", "tok") in form["fields"], (url, form["action"])
            seen += 1
    assert seen > 15
    pin = next(f for f in forms_of(page(owner, "/b2b/c/buyer/program")) if f["action"].endswith("/program/pin"))
    r = owner.post("/b2b/c/buyer/program/pin", data=dict(pin["fields"], pin_reason="договорились"))
    assert r.status_code == 302 and bp.pin_of(conn, "buyer")["reason"] == "договорились"


# ---- 2. «+ Новый клиент»: the level, the formats, the limit ------------------------------------------------------------------------

def test_a_new_client_gets_its_level_formats_and_limit_at_once(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    html = page(owner, "/b2b/new")
    assert "Авто — по объёму покупок" in html and "Ключевой — скидка 4 %" in html and 'name="limit"' in html
    assert "— список пуст" in html and "Метка для фильтра (свой список)" in html          # the old empty «Уровень»: said what it is
    r = post(owner, "/b2b/new", "tok", login="shop2", password="длинный-пароль-2", name="Шиномонтаж Тест", tier="key", pin="1",
             limit="250 000", sells="1", hands="1")
    assert r.status_code == 302, r.get_data(as_text=True)[:400]
    assert bp.pin_of(conn, "shop2")["code"] == "key" and bp.tier_of(conn, "shop2", bp.pin_of(conn, "shop2")["since"])["code"] == "key"
    assert bp.models(conn, "shop2") == {"sells": True, "issues": False, "hands": True, "sells_since": ""}
    assert money.manual_limit(conn, "shop2") == 250000
    r = post(owner, "/b2b/new", "tok", login="shop3", password="длинный-пароль-2", name="Без уровня", tier="", limit="")
    assert r.status_code == 302 and bp.pin_of(conn, "shop3") is None and money.manual_limit(conn, "shop3") is None
    assert conn.execute("SELECT COUNT(*) FROM b2b_program_month WHERE login = 'shop3'").fetchone()[0] == 0     # «Авто»: the rule decides


def test_a_new_client_with_a_wrong_level_or_limit_is_not_made(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    for extra in ({"tier": "boss"}, {"limit": "много"}):
        r = post(owner, "/b2b/new", "tok", login="shop4", password="длинный-пароль-2", name="Тест", **extra)
        assert r.status_code == 400 and not users.exists(conn, "shop4")


def test_a_level_chosen_without_a_pin_is_this_month_by_hand(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    assert post(owner, "/b2b/new", "tok", login="shop5", password="длинный-пароль-2", name="Тест", tier="partner").status_code == 302
    row = conn.execute("SELECT month, tier, source FROM b2b_program_month WHERE login = 'shop5'").fetchall()
    assert len(row) == 1 and row[0][1:] == ("partner", "manual")
    month = bp.tier_of(conn, "shop5", row[0][0])
    assert bp.pin_of(conn, "shop5") is None and month["code"] == "partner" and month["source"] == "manual"


# ---- 3. the client's own brands ---------------------------------------------------------------------------------------------------

def _sees(client):
    text = listing(page(client))
    return {"IKON": "205/55 R16" in text, "LAUFENN": "LAUFENN" in text.upper()}


def test_a_brand_switched_on_or_off_for_one_client_only(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    users.add_user(conn, "other", "длинный-пароль-1", NOW, role="client")
    other = as_user(app, conn, "other")
    owner = owner_of(app)
    channels.set_offs(conn, channels.B2B, {"brands": {"LAUFENN"}}, NOW, "owner")     # the channel switched LAUFENN off for every client
    assert _sees(buyer) == _sees(other) == {"IKON": True, "LAUFENN": False}
    other_before = prices(page(other))
    html = page(owner, "/b2b/c/buyer/terms")
    assert "Бренды клиента" in html and "выключен в канале" in html
    r = owner.post("/b2b/c/buyer/brands", data={"csrf": "tok", "step": "check", "flag:laufenn": "on", "flag:ikon tyres": "off"})
    body = r.get_data(as_text=True)
    assert r.status_code == 200 and "Было → станет (2)" in body and "скрыт для клиента" in body
    assert cb.flags(conn, "buyer") == {}                                         # «Проверить» writes nothing
    save = next(f for f in forms_of(body) if ("step", "save") in f["fields"])
    assert owner.post(save["action"], data=dict(save["fields"])).status_code == 302
    assert cb.flags(conn, "buyer") == {"laufenn": "on", "ikon tyres": "off"}
    assert _sees(buyer) == {"IKON": False, "LAUFENN": True}
    assert _sees(other) == {"IKON": True, "LAUFENN": False} and prices(page(other)) == other_before    # the others: as before
    assert channels.offs(conn, channels.B2B)["brands"] == {"LAUFENN"}             # the channel itself untouched
    assert "LAUFENN: Как в канале → Показывать" in page(owner, "/b2b/c/buyer/journal")
    r = owner.post("/b2b/c/buyer/brands", data={"csrf": "tok", "step": "save", "flag:laufenn": "", "flag:ikon tyres": ""})
    assert r.status_code == 302 and cb.flags(conn, "buyer") == {} and _sees(buyer) == {"IKON": True, "LAUFENN": False}


def test_a_brand_with_no_percent_of_ours_switched_on_goes_at_the_supplier_price(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(None, None))
    assert prices(page(buyer)) == []                                             # no % at all: nothing shown
    cb.save(conn, "buyer", {"ikon tyres": "on"}, NOW, "owner")
    got = sorted(prices(page(buyer)))
    assert got == [12350, 54330]                                                 # the purchase 12 345 / 54 321 up to tens, 0 %


def test_the_flags_change_no_price_of_a_client_without_them(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    before = prices(page(buyer))
    cb.save(conn, "buyer", {"laufenn": "on"}, NOW, "owner")                     # on, and the channel has it on already: the same price
    assert prices(page(buyer)) == before


def test_a_wrong_choice_is_refused_and_the_partner_only_looks(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    r = owner.post("/b2b/c/buyer/brands", data={"csrf": "tok", "step": "save", "flag:laufenn": "maybe"})
    assert r.status_code == 400 and cb.flags(conn, "buyer") == {}
    users.add_user(conn, "who", "длинный-пароль-1", NOW, role="partner")
    partner = as_user(app, conn, "who")
    assert partner.post("/b2b/c/buyer/brands", data={"csrf": "tok", "step": "save", "flag:laufenn": "on"}).status_code == 403
    assert 'action="/b2b/c/buyer/brands' not in page(partner, "/b2b/c/buyer/terms")


# ---- 4. the limit in the card ----------------------------------------------------------------------------------------------------

def test_the_card_shows_and_sets_the_own_limit(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    html = page(owner, "/b2b/c/buyer")
    assert re.search(r"data-limit-kind>\(по уровню «Старт»", html) and "120000" in re.sub(r"\D", "", html)
    r = post(owner, "/b2b/c/buyer/money/limit", "tok", limit="333000", back="main")
    assert r.status_code == 302 and r.headers["Location"].endswith("/b2b/c/buyer#limit")
    html = page(owner, "/b2b/c/buyer")
    assert "data-limit-kind>(свой)" in html and "333000" in re.sub(r"\D", "", html)
    assert post(owner, "/b2b/c/buyer/money/limit", "tok", limit="", back="main").status_code == 302
    assert money.manual_limit(conn, "buyer") is None


def test_on_shows_only_the_seasons_with_our_percent_of_a_brand_that_has_some(tmp_path):
    """«Показывать» never sells a season without our % at the purchase when the brand has our % for another season (the review)."""
    from tires_sync.panel import client_catalog as cc
    from types import SimpleNamespace
    terms = cc.Terms({("IKON TYRES", "winter"): (10.0, 20.0)}, {}, frozenset({"IKON TYRES"}), frozenset(), {"ikon tyres": "on"})
    offer = lambda season: SimpleNamespace(base_price=10000.0, brand_key="IKON TYRES", diameter=16, season=season)   # noqa: E731
    assert cc.client_price(terms, offer("winter")) == 11000 and cc.client_price(terms, offer("summer")) is None
    bare = cc.Terms({}, {}, frozenset(), frozenset(), {"ikon tyres": "on"})
    assert cc.client_price(bare, offer("summer")) == 10000
