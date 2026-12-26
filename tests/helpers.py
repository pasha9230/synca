from __future__ import annotations

import copy
from xml.sax.saxutils import escape

from tires_sync.config import settings_from_dict
from tires_sync.models import Offer, Season, Settings

BASE_SETTINGS = {
    "version": 1,
    "territory_rn": "T1",
    "min_stock": 4,
    "hysteresis": 1,
    "min_diameter": 15,
    "portion_limit": 100,
    "stale_days": 3,
    "price_jump_limit": 30.0,
    "guard_min": 10,
    "guard_fraction": 0.3,
    "allow_mass_removal": False,
    "pct_limit": 15.0,
    "date_end_days": 29,
    "date_end_renew_days": 7,
    "contact_phone": "+70000000000",
    "point_mode": "percent",
    "point_values": {"P1": 40, "P2": 40, "P3": 20},
    "point_rest": None,
    "enabled": [["IKON TYRES", "winter"], ["PIRELLI", "winter"]],
    "pricing": {
        "IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28},
        "PIRELLI|winter": {"pct_small": -5.85, "pct_large": -6.2},
    },
}


def settings_dict(**overrides):
    raw = copy.deepcopy(BASE_SETTINGS)
    raw.update(overrides)
    return raw


def make_settings(**overrides) -> Settings:
    return settings_from_dict(settings_dict(**overrides))


def make_offer(**kw) -> Offer:
    values = dict(
        goods_id="100", name="IKON 205/55/16 T 94 Test Model", name_orig="Ikon  205/55/16  T 94 Test Model",
        brand_raw="Ikon Tyres", brand_key="IKON TYRES", model_raw="Test Model", season=Season.WINTER,
        width=205, height=55, diameter=16, speed="T", load="94", code="TS1", stock=10, base_price=5000.0,
        image="https://example.test/1.jpg", runflat=False, studded=False, car_type="", mnf_year="",
        territory_rn="T1",
    )
    values.update(kw)
    return Offer(**values)


COMMODITY_DEFAULTS = dict(
    NNOMMODIF="100", SMODIFNAME="IKON 205/55/16 T 94 Test Model",
    SMODIFNAME_ORIG="Ikon  205/55/16  T 94 Test Model", SSEASON="Зимняя", SMARKA="Ikon Tyres",
    SMODEL="Test Model", SDIAMETR="16", SWIDTH="205", SHEIGHT="55", SSPEED="T", SLOAD="94",
    SMNFCODE="TS1", NREST="10", NPRICE_DELAYED="5000", SPICTURE="https://example.test/1.jpg",
    SRUNFLAT="", SCARTYPE="", SMNFYEAR="", TERRITORY_RN="T1",
)


def commodity_xml(**kw) -> str:
    values = dict(COMMODITY_DEFAULTS)
    if "SLOAD" not in kw and "NNOMMODIF" in kw:
        # Positions of a test are different tires (one tire is published once, see same_tire.py): the load index follows the number
        import re as _re
        digits = _re.sub(r"\D", "", str(kw["NNOMMODIF"]))
        number = int(digits) if digits else sum(map(ord, str(kw["NNOMMODIF"])))
        values["SLOAD"] = str(94 + (number - 100) % 30)
    values.update(kw)
    body = "".join("<%s>%s</%s>" % (k, escape(str(v)), k) for k, v in values.items())
    return "<COMMODITY>%s</COMMODITY>" % body


def catalog_xml(*commodities: str) -> bytes:
    return ("<CATALOG><COMMODITIES>%s</COMMODITIES></CATALOG>" % "".join(commodities)).encode("utf-8")


# ---- the one script of the chat «Офис» on a B2B client's pages (the owner 2026-12-18) ---------------------------------------------------
# The client's pages run no script but this one tag: our messenger.js of /static, let in by the nonce of the answer (routes_messenger.nonce).
# The guards of «no script on the client's pages» look at a page without it; test_messenger checks the tag and its CSP themselves.
import re as _re

CHAT_SCRIPT = _re.compile(r'<script src="/static/messenger\.js(?:\?v=[\w.-]+)?" nonce="([\w-]{20,})" defer></script>')


def no_chat_script(html: str) -> str:
    """The page without the chat's tag (at most one, of our /static, with a long nonce)."""
    assert len(CHAT_SCRIPT.findall(html)) <= 1
    return CHAT_SCRIPT.sub("", html)


CATALOG_SCRIPT = _re.compile(r'<script src="/static/shop_catalog\.js(?:\?[^"]*)?" defer></script>')


def no_catalog_script(html: str) -> str:
    """The catalog of the client without its own file (the quantity and the sum of «В корзину», 2026-12-26): at most one tag, of our /static,
    by this very name — any other script stays in the page and is seen by the test."""
    assert len(CATALOG_SCRIPT.findall(html)) <= 1
    return CATALOG_SCRIPT.sub("", html)


def own_script_csp(csp: str) -> bool:
    """The scripts of the catalog: our own files only — never inline, eval, a host or a scheme; the rest of the frame as strict as before."""
    script = _re.search(r"script-src ([^;]*)", no_chat_csp(csp))
    return bool(script) and script.group(1).split() == ["'self'"] and "default-src 'none'" in csp


CATALOG_SCRIPT = _re.compile(r'<script src="/static/shop_catalog\.js(?:\?[^"]*)?" defer></script>')


def no_catalog_script(html: str) -> str:
    """The catalog of the client without its own file (the quantity and the sum of «В корзину», 2026-12-26): at most one tag, of our /static,
    by this very name — any other script stays in the page and is seen by the test."""
    assert len(CATALOG_SCRIPT.findall(html)) <= 1
    return CATALOG_SCRIPT.sub("", html)


def own_script_csp(csp: str) -> bool:
    """The scripts of the catalog: our own files only — never inline, eval, a host or a scheme; the rest of the frame as strict as before."""
    script = _re.search(r"script-src ([^;]*)", no_chat_csp(csp))
    return bool(script) and script.group(1).split() == ["'self'"] and "default-src 'none'" in csp


def no_chat_csp(csp: str) -> str:
    """The CSP without what the chat's tag adds: its nonce in script-src, and script-src / connect-src 'self' when nothing else is left.
    Whatever is in script-src is only 'self' or a nonce: never 'unsafe-inline', 'unsafe-eval', a host or a scheme."""
    parts = [p.strip() for p in csp.split(";") if p.strip()]
    found = {p.split()[0]: p.split()[1:] for p in parts}
    script = found.get("script-src")
    if script is None:
        return csp
    assert all(t == "'self'" or _re.fullmatch(r"'nonce-[\w-]{20,}'", t) for t in script), script
    left = [t for t in script if t != "'self'" and not t.startswith("'nonce-")] + [t for t in script if t == "'self'"]
    out = []
    for p in parts:
        name = p.split()[0]
        if name == "script-src":
            if left:
                out.append("script-src " + " ".join(left))
        elif name == "connect-src" and not left and found.get("connect-src") == ["'self'"]:
            continue
        else:
            out.append(p)
    return "; ".join(out)
