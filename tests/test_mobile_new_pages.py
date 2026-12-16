"""Phone fixes of 2026-12-16 for the pages of 14–16.12 (only narrow windows; a computer sees nothing new):
the office menu fills the screen's height (a fixed box with «align-self:start» of panel.css took the height of its links in new Chrome — the
lower sections were past the screen), a switch takes a finger's 44px, the head of a point wraps instead of going past 375px, the filter and
the summary of «Исключения» stay readable."""
from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "tires_sync" / "panel" / "static"


def _read(name: str) -> str:
    return re.sub(r"/\*.*?\*/", "", (STATIC / name).read_text(encoding="utf-8"), flags=re.S)


def _media_bodies(css: str, query: str) -> str:
    """Everything inside the @media blocks of `query` (a nested @media of a rule counts too)."""
    out, i = [], 0
    while True:
        at = css.find("@media %s" % query, i)
        if at < 0:
            return "\n".join(out)
        start = css.index("{", at) + 1
        depth, j = 1, start
        while depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        out.append(css[start:j - 1])
        i = j


def test_the_office_menu_on_a_phone_fills_the_height_of_the_screen():
    phone = _media_bodies(_read("office-mobile.css"), "(max-width:1023px)")
    rule = re.search(r"body\.ofc \.sidebar\{([^}]*)\}", phone).group(1)
    assert "position:fixed" in rule and "top:0" in rule and "bottom:0" in rule
    assert "align-self:stretch" in rule


def test_a_switch_on_a_phone_takes_a_finger_of_44px():
    phone = _media_bodies(_read("panel.css"), "(max-width:760px)")
    assert "height:28px!important" in phone and "margin:8px 0 8px" in phone
    ring = re.search(r"&::before\{([^}]*)\}", phone).group(1)
    assert "position:absolute" in ring and "inset:-8px -4px" in ring       # 28 + 8 + 8 = 44


def test_the_head_of_a_point_wraps_on_a_phone():
    phone = _media_bodies(_read("point2.css"), "(max-width:760px)")
    assert re.search(r"\.p2-head\{flex-wrap:wrap\}", phone)
    assert re.search(r"\.p2-head-acts\{flex-wrap:wrap;max-width:100%", phone)


def test_the_exclusions_filter_and_summary_on_a_phone():
    phone = _media_bodies(_read("office-mobile.css"), "(max-width:760px)")
    assert "form[data-excl-season]{display:grid!important" in phone
    assert "tr[data-excl-totals]{display:grid" in phone
    assert "tr[data-excl-totals]>td:empty{display:none}" in phone
