"""The country of a tyre, one rule for the Avito feed ({country}, {made_in} of description.py) and the client's catalog (the card of a tyre,
the owner 2026-12-08): the country of the brand (the supplier's SBRANDCOUNTRY in a human form, the owner's word over it for some brands) and
the country it was made in, by the supplier's mark at the end of the name («… CN», «… China», «… Китай»: made in China, e.g. a Kumho or a
Nexen of a Chinese plant). A brand with no country in the unload and no word of the owner has none: nothing is made up."""
from __future__ import annotations

import re
from typing import Tuple

COUNTRY_WORDS = {           # the supplier's uppercase country names in a normal form; any other one is title-cased (owner, 2026-10-27)
    "КИТАЙ": "КНР", "КОРЕЯ": "Корея", "КОРЕЯ, РЕСПУБЛИКА": "Корея", "СОЕДИНЕННЫЕ ШТАТЫ АМЕРИКИ": "США", "РОССИЯ": "Россия",
    "ИТАЛИЯ": "Италия", "ГЕРМАНИЯ": "Германия", "ЯПОНИЯ": "Япония", "ТАИЛАНД": "Таиланд", "БЕЛАРУСЬ": "Беларусь",
    "ФРАНЦИЯ": "Франция", "ВЕНГРИЯ": "Венгрия",
}
BRAND_COUNTRY = {           # brand -> its country over the supplier's value: Gislaved by the owner's word, the rest have none in the unload
    "GISLAVED": "Россия", "BARS": "Россия", "HAIDA": "КНР",
    "ATTAR": "Казахстан",   # KamaTyresKZ (Tatneft and Allur), the plant in Saran
    "PACE": "КНР",          # SD-International, Shanghai
}                           # Satoya: no reliable source, the line drops
CHINA = "КНР"
# the supplier marks a tire made in China at the end of the name (before its age note): «CN» in capitals (a lower «cn» is not its mark),
# «China» / «Китай» in any case (the owner 2026-12-08), in brackets or with a dot too
MADE_IN_CHINA = re.compile(r"(?:\bCN\b|(?i:\bchina\b|(?<![^\W\d_])китай(?![^\W\d_])))\W*$")
SHOWN = {"КНР": "Китай"}    # the client's card says it in plain words (the owner 2026-12-08: «Произведено: Китай»); the feed keeps «КНР»


def _brand_key(key: str) -> str:
    return re.sub(r"^S\d+:", "", key or "").upper()


def brand_country(brand: str, brand_key: str, raw_country: str) -> str:
    """The country of the brand: the owner's word for the brand (by its Avito name or the bare key), else the supplier's value in a
    normal form, else ""."""
    override = BRAND_COUNTRY.get((brand or "").upper()) or BRAND_COUNTRY.get(_brand_key(brand_key))
    if override:
        return override
    raw = " ".join((raw_country or "").split()).upper()
    return COUNTRY_WORDS.get(raw) or raw.title()


def made_in(name_orig: str) -> str:
    """The country the tyre was made in by the supplier's mark at the end of its name: «КНР» or "" (no mark: not known)."""
    from .feed import AGE_NOTE                          # feed imports description, which imports this module
    return CHINA if MADE_IN_CHINA.search(AGE_NOTE.sub(" ", name_orig or "")) else ""


def of_offer(offer, brand: str = "") -> Tuple[str, str]:
    """(the country of the brand, the country it was made in) of a supplier's position; `brand` is its Avito / shown brand name."""
    return (brand_country(brand, getattr(offer, "brand_key", ""), getattr(offer, "country", "")),
            made_in(getattr(offer, "name_orig", "") or ""))


def card_line(brand_label: str, brand_c: str, made: str) -> str:
    """The line of the client's card: «Бренд: Kumho (Корея) · Произведено: Китай» when the two differ, «Страна: Корея» when they are
    the same (or the plant is not known), «Произведено: Китай» when only the plant is known, "" when nothing is."""
    brand_c, made = SHOWN.get(brand_c, brand_c), SHOWN.get(made, made)
    if made and made != brand_c:
        if brand_c:
            return "Бренд: %s (%s) · Произведено: %s" % (brand_label, brand_c, made) if brand_label else \
                "Бренд: %s · Произведено: %s" % (brand_c, made)
        return "Произведено: %s" % made
    return "Страна: %s" % brand_c if brand_c else ""
