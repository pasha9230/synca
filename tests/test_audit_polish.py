"""The low findings of the screen audit 2026-12-04 (look only: no money, no data): the client's filters folded on a phone, the old palette
of the office under «Строгий» (the overlay of the windows, the season's snowflake, the dots of the stages in «Настройка воронки»)."""
from __future__ import annotations

import re
from pathlib import Path

from helpers import no_catalog_script
from test_shop import make_shop, page
from tires_sync import store

STATIC = Path(__file__).resolve().parents[1] / "src" / "tires_sync" / "panel" / "static"
OLD = ("#101828", "#2E90FA", "rgba(16,24,40")


def folded(html: str) -> bool:
    return bool(re.search(r'<div class="shop-ff" data-tour="filters"><input type="checkbox" id="shop-ff" class="shop-ff-toggle" aria-label="Все фильтры">\s*'
                          r'<div class="shop-fbar"', html)) and '<div class="shop-ff-body">' in html \
        and [w for w in ("Размер", "Сезон", "Бренд") if "<span>%s</span></label>" % w in html] == ["Размер", "Сезон", "Бренд"]


def test_the_filters_of_the_client_are_one_line_and_open_by_a_checkbox_in_both_designs(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    old = page(client)
    assert folded(old) and old.index("shop-ff-body") < old.index('class="filters o2-filters"')
    store.set_state(conn, "ui_new.client", "all")
    conn.commit()
    new = page(client)
    assert folded(new) and "<script" not in no_catalog_script(new)                    # no script needed: the checkbox opens the block (the CSP of /shop)
    css = (STATIC / "shop.css").read_text(encoding="utf-8")
    assert "\n.shop-ff-toggle:not(:checked)~.shop-ff-body{display:none}" in css                        # any width since 2026-12-26


def test_the_button_counts_the_filters_on(tmp_path):
    app, client, conn, _ = make_shop(tmp_path)
    store.set_state(conn, "ui_new.client", "all")
    conn.commit()
    off = page(client)
    assert 'shop-count' not in off[off.index('class="shop-fbar"'):off.index('class="shop-ff-body"')] and "shop-fchip is-on" not in off
    on = page(client, "/shop?s=winter&q=ikon&t=friction&w=205&w=195&h=55")           # what the line names is lit, the rest is counted
    bar = on[on.index('class="shop-fbar"'):on.index('class="shop-ff-body"')]
    assert re.findall(r'is-on" data-ff-focus="\w+" title="([^"]+)"', bar) == ["Размер: 195, 205/55", "Сезон: Зима"]
    assert '<span class="shop-count">2</span></label>' in bar


def test_strict_redefines_the_overlay_and_the_snowflake():
    css = (STATIC / "panel.css").read_text(encoding="utf-8")
    strict = css[css.index("body.ui-new{"):].split("\n}", 1)[0]
    overlay = re.search(r"--overlay:([^;]+);", strict).group(1)
    winter = re.search(r"--winter:([^;]+);", strict).group(1)
    assert not any(o.lower() in (overlay + winter).lower() for o in OLD)


def test_the_dot_of_a_stage_in_the_settings_goes_through_the_tokens():
    tpl = (STATIC.parent / "templates" / "orders_settings.html").read_text(encoding="utf-8")
    assert "background:{{ s.color|stage_color }}" in tpl and "background:{{ s.color }}" not in tpl
