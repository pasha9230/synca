"""Guards of the layout fixes of 2026-12-16 (tests/e2e/overlap.py finds them in a browser; these read the styles without one):
a control never lies over another one and never pushes the page sideways."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "src" / "tires_sync" / "panel" / "static"


def css(name: str) -> str:
    return re.sub(r"/\*.*?\*/", "", (STATIC / name).read_text(encoding="utf-8"), flags=re.S)


def rule(text: str, selector: str) -> str:
    m = re.search(r"(?:^|[}\n])\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", text)
    assert m, selector
    return m.group(1)


def test_catalog_reset_is_beside_the_summary_not_stacked_over_it():
    text = css("office_catalog.css")
    assert "grid-area: 1 / 1" not in text                 # «Сбросить фильтры» lay in the same cell as the opened fields
    assert "flex-wrap: wrap" in rule(text, ".oc-filter-actions")
    assert "flex-basis: 100%" in rule(text, ".oc-advanced[open]")


def test_catalog_option_pills_keep_their_hidden_checkbox_out_of_the_switch_look():
    assert ".oc-filter-option input," in css("panel.css")   # the switch style of every checkbox gave the pills a blank 36 px


def test_computer_layout_fits_a_1024_window():
    body = rule(css("panel.css"), "body")
    assert "min-width:1024px" in body.replace(" ", "")


def test_rows_of_controls_wrap_instead_of_running_out():
    panel = css("panel.css")
    for sel in (".tabs", ".owin-add", ".owin-foot", ".card-head"):
        assert "flex-wrap:wrap" in rule(panel, sel).replace(" ", ""), sel
    assert "flex-wrap:wrap" in rule(css("finance_dash.css"), ".dash-tools").replace(" ", "")
    assert "width:fit-content" in css("wheel_catalog.css").replace(" ", "")
