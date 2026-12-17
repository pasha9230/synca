"""The site's madeIn (the owner 2026-12-17): the country the tyre was made in, one rule with the client's card (brand_info.Countries,
#216, #245) — the owner's word «B2B → Настройки → Страна производства», else the supplier's mark in the name; null when not known.
`country` stays the brand's (the supplier's SBRANDCOUNTRY), never read as madeIn."""
from __future__ import annotations

import pytest

from helpers import make_offer
from test_site_api import NOW, call, world
from test_site_api_stage2 import fill
from tires_sync import brand_info, site_catalog


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    from tires_sync import users
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def _rule(conn, brand, country, model=""):
    brand_info.add_rule(conn, {"brand": brand, "model": model, "country": country}, NOW, "owner")


def test_made_in_by_the_mark_by_the_owner_word_or_null_and_country_stays(tmp_path, monkeypatch):
    w = world(tmp_path)
    offers = [
        make_offer(goods_id="1", name_orig="Kumho 205/55/16 KW31 94T CN", brand_raw="Ikon Tyres", brand_key="IKON TYRES", model_raw="KW31",
                   country="КОРЕЯ"),
        make_offer(goods_id="2", name_orig="Pirelli 205/55/16 Ice Zero 94T", brand_raw="Ikon Tyres", brand_key="IKON TYRES",
                   model_raw="Ice Zero", country="ИТАЛИЯ"),
        make_offer(goods_id="3", name_orig="Pirelli 205/55/16 Winter Sottozero 94T", brand_raw="Ikon Tyres", brand_key="IKON TYRES",
                   model_raw="Winter Sottozero", country="ИТАЛИЯ"),
        make_offer(goods_id="4", name_orig="Nokian 205/55/16 Nordman 94T", brand_raw="Ikon Tyres", brand_key="IKON TYRES", model_raw="Nordman",
                   country="ФИНЛЯНДИЯ"),
    ]
    _rule(w["conn"], "Ikon Tyres", "Россия", model="Ice Zero")
    _rule(w["conn"], "IKON", "Германия", model="Winter Sottozero")     # the brand written another way
    fill(w, offers, {}, monkeypatch)
    got = {i["id"]: i for i in call(w, "GET", "/catalog").get_json()["items"]}
    assert got["1"]["madeIn"] == "Китай" and got["1"]["country"] == "КОРЕЯ"     # the mark in the name, as the client's card says it
    assert got["2"]["madeIn"] == "Россия" and got["2"]["country"] == "ИТАЛИЯ"   # the owner's word for the model
    assert got["3"]["madeIn"] == "Германия"                                     # the model's word, the brand written another way
    assert got["4"]["madeIn"] is None and got["4"]["country"] == "ФИНЛЯНДИЯ"    # not known: null, the brand's country is not a guess
    assert call(w, "GET", "/catalog/4").get_json()["madeIn"] is None
    assert "madeIn" not in call(w, "GET", "/offers?ids=1").get_json()[0]        # /offers gives the offer only, no position


def test_a_new_word_of_the_owner_is_a_change_of_the_position(tmp_path, monkeypatch):
    w = world(tmp_path)
    offer = make_offer(goods_id="7", brand_raw="Ikon Tyres", brand_key="IKON TYRES", model_raw="Nordman", country="ФИНЛЯНДИЯ")
    assert fill(w, [offer], {}, monkeypatch)["rev"] == 1
    assert fill(w, [offer], {}, monkeypatch)["changed"] == 0
    _rule(w["conn"], "Ikon Tyres", "Россия")
    assert fill(w, [offer], {}, monkeypatch) == {"rev": 2, "changed": 1, "removed": 0}
    r = call(w, "GET", "/catalog/changes?since_rev=1").get_json()
    assert [(i["id"], i["madeIn"], i["country"]) for i in r["items"]] == [("7", "Россия", "ФИНЛЯНДИЯ")]


def test_the_same_country_as_the_clients_card():
    class Item:
        def __init__(self, offer):
            self.offer, self.brand, self.brand_label = offer, "KUMHO", "Kumho"

    lands = brand_info.Countries.__new__(brand_info.Countries)
    lands.by_model, lands.by_brand = {}, {}
    o = make_offer(name_orig="Kumho 205/55/16 KW31 94T China", brand_key="IKON TYRES", country="КОРЕЯ")
    assert site_catalog.made_in(lands, o, "Kumho", "KW31") == "Китай"
    assert "Производство: Китай" in lands.line(Item(o))
    assert site_catalog.made_in(lands, make_offer(name_orig="Kumho 205/55/16 KW31 94T"), "Kumho", "KW31") is None
    lands.by_brand = {"nexen": "Корея"}                                 # another supplier's key «S2:…» is read bare
    assert site_catalog.made_in(lands, make_offer(brand_key="S2:NEXEN"), "", "N'blue") == "Корея"
