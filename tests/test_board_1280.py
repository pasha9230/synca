"""«Заказы», the board on a laptop (the owner's mockup 2026-12-26, screen 1): a column is never narrower than 200px and the board scrolls
sideways; an empty stage is a narrow strip that opens; three lines on a card; «Есть примечание», «Передал партнёр» and «Согласование
возврата» are signs with a hint and the same words for a screen reader. Nothing of the orders, the sums or the moves changes."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from test_oth_seventh_day import ENTERED, started
from test_vk_commands import _card, _stage, ready
from test_office_orders_new_view import NOW, cheap_hashes, client_of, flag, html, w  # noqa: F401
from tires_sync import b2b_referral, order_intercity, order_oth, orders, store
from tires_sync.panel.routes_orders import short_tyre

STATIC = Path(__file__).resolve().parents[1] / "src" / "tires_sync" / "panel" / "static"


def tile(text, cid):
    return re.search(r'<a class="ocard o2-card[^"]*"[^>]*data-card="%d".*?</a>' % cid, text, re.S).group(0)


@pytest.mark.parametrize("name, key, short", [
    ("Nokian Hakkapeliitta 10 205/55 R16", "nokian", ("Nokian", "205/55 R16")),
    ("IKON 205/55/16 T 94 Test Model", "IKON TYRES", ("IKON", "205/55 R16")),
    ("Кама Евро 185/75 Р16С 104", "S2:КАМА", ("Кама", "185/75 R16C")),
    ("Диск 6.5x16 5x114.3 ET45", "KIK", ()),              # no size of a tyre: the whole name
    ("Шины 205/55 R16", "", ("Шины", "205/55 R16")),     # typed by hand, no brand: its words, the size still whole
    ("Autograph 205/55 R16", "IKON", ("Autograph", "205/55 R16")),      # the name does not say the brand
    ("215/65 R16", "", ("", "215/65 R16")),
    ("BFGOODRICH Mud-Terrain T/A KM3 31x10.5 R15 109Q", "BFGOODRICH", ("BFGOODRICH", "31x10.5 R15")),     # inches
    ("Cordiant Off Road 33х12,50R15LT 108Q", "CORDIANT", ("Cordiant", "33x12.50 R15LT")),
    ("Кама 301 195 R14C 106/104", "КАМА", ("Кама", "195 R14C")),                                          # no profile
    ("Yokohama RY55 185R14С", "YOKOHAMA", ("Yokohama", "185 R14C")),
    ("Continental HSR 385/65 R22.5 160K", "CONTINENTAL", ("Continental", "385/65 R22.5")),                # a rim with a half
    ("Кама NF 202 235/75/17.5", "КАМА", ("Кама", "235/75 R17.5")),
    ("Cordiant FR-1 265/70 R19,5", "CORDIANT", ("Cordiant", "265/70 R19.5")),
    ("BFGoodrich All-Terrain 245/75 R16 LT 120S", "BFGOODRICH", ("BFGoodrich", "245/75 R16LT")),
    ("Диск литой 6.5x16 5x114.3 ET45 D67.1", "KIK", ()), ("Диск 16x6.5 5x114.3 ET45 R", "KIK", ()),       # wheels
    ("", "IKON", ())])
def test_the_short_name_is_the_brand_and_the_size_apart_or_nothing(name, key, short):
    assert short_tyre(name, key) == short


def test_a_card_has_three_lines_and_the_whole_name_in_the_hint(w):  # noqa: F811
    flag(w, "all")
    text = html(client_of(w, "owner"), "/orders")
    a = tile(text, w["ids"]["a"])
    assert 'title="Nokian Hakkapeliitta 10 205/55 R16"' in a and '<b class="o2-model o2-model--short"><span class="o2-brand">Nokian</span> <span class="o2-size">205/55 R16</span></b>' in a
    first, second = a.index('class="o2-t1"'), a.index('class="o2-items"')
    assert first < a.index('class="o2-sum"') < second < a.index("data-qty>4 шт.") < a.index('class="o2-line3"') < a.index("дн.")    # the sum beside №
    c = tile(text, w["ids"]["c"])
    assert '<b class="o2-model">Ikon Autograph Snow 3</b>' in c and "o2-model--short" not in c                       # no size in the name
    assert "o2-sign" not in a                                                                                       # nothing to say: no signs


def test_the_labels_are_signs_with_a_hint_and_words_for_a_screen_reader(w):  # noqa: F811
    flag(w, "all")
    cid = w["ids"]["a"]
    orders.add_note(w["conn"], cid, "Позвонить после 18", NOW, "manager1")
    orders.update_card(w["conn"], cid, {"tags": b2b_referral.TAG + ", срочно"}, NOW, "o")
    w["conn"].commit()
    a = tile(html(client_of(w, "owner"), "/orders"), cid)
    signs = re.findall(r'<span class="o2-sign[^"]*" title="([^"]*)"><svg [^>]*aria-hidden="true">.*?</svg><span class="o2-sign-text" ([\w-]+)>([^<]*)</span></span>', a)
    assert signs == [(b2b_referral.TAG, "data-handed-tag", b2b_referral.TAG), ("Есть примечание: Позвонить после 18", "data-note", "Есть примечание")]
    assert '<span class="badge badge--neutral">срочно</span>' in a and '">%s</span>' % b2b_referral.TAG not in a       # a tag of the person: in words, once
    css = (STATIC / "office2.css").read_text(encoding="utf-8")
    hidden = re.search(r"body\.o2 \.o2-sign-text\{([^}]*)\}", css).group(1)
    assert "clip:" in hidden and "display:none" not in hidden and "visibility" not in hidden                        # out of sight, still read aloud


LABEL = re.compile(r'<span class="(?:o2-sign-text|badge[^"]*)"[^>]*>([^<]+)</span>')


def test_a_return_is_a_sign_while_asked_and_words_with_the_date_when_agreed_and_no_label_is_lost(tmp_path):
    """The set of the labels of a card is the one of before the signs; only how two of them and «Согласование возврата» are drawn changed."""
    app, client, tok, conn, pid, card = ready(tmp_path)
    cid = _card(conn, pid, webmim="700200", code="at_point")
    started(conn)
    orders.move_card(conn, cid, _stage(conn, "oth"), ENTERED, "o", changes={"cancel_reason": "Клиент не пришёл"})
    order_oth.ask_seventh_day(conn, "2026-10-26T12:30:00")
    orders.add_note(conn, cid, "Позвонить после 18", ENTERED, "manager1")
    orders.update_card(conn, cid, {"tags": b2b_referral.TAG + ", срочно"}, ENTERED, "o")
    conn.execute("INSERT OR REPLACE INTO order_intercity (order_id, enabled, city, updated_at) VALUES (?, 1, 'Псков', ?)", (cid, ENTERED))
    store.set_state(conn, "ui_new.office", "all")
    conn.commit()
    assert order_intercity.is_on(conn, cid)
    rest = {"В другой город", "срочно", b2b_referral.TAG, "Есть примечание"}
    asked = tile(client.get("/orders").get_data(as_text=True), cid)
    assert re.search(r'<span class="o2-sign o2-sign--warn" title="Согласование возврата"><svg .*?</svg><span class="o2-sign-text" data-return-label>Согласование возврата</span></span>', asked)
    assert sorted(LABEL.findall(asked)) == sorted(rest | {"Согласование возврата"})                      # each once
    order_oth.agree(conn, orders.get_card(conn, cid), orders.date.fromisoformat("2026-10-27"), "2026-10-27T10:00:00", "owner")
    conn.commit()
    agreed = tile(client.get("/orders").get_data(as_text=True), cid)
    assert '<span class="badge badge--warn" data-return-label>Согласовано, отдать до 28.10</span>' in agreed and "o2-sign--warn" not in agreed
    assert sorted(LABEL.findall(agreed)) == sorted(rest | {"Согласовано, отдать до 28.10"})


def test_an_empty_stage_is_a_strip_that_opens_and_a_stage_with_orders_is_not(w):  # noqa: F811
    flag(w, "all")
    text = html(client_of(w, "owner"), "/orders")
    cols = re.findall(r'<section class="col([^"]*)" data-stage="(\d+)"[^>]*>(.*?)</section>', text, re.S)
    busy = [c for c in cols if "data-card=" in c[2]]
    empty = [c for c in cols if "data-card=" not in c[2]]
    assert busy and empty
    for cls, sid, inside in empty:
        name = next(s["name"] for s in orders.list_stages(w["conn"]) if s["id"] == int(sid))
        assert "is-folded" in cls and '<button type="button" class="col-head" data-fold-toggle aria-expanded="false" aria-controls="col-body-%s"' % sid in inside
        assert '<span class="col-name">%s</span> <span class="o2-count">0</span>' % name in inside
    assert all("is-folded" not in cls and "data-fold-toggle" not in inside for cls, sid, inside in busy)


def test_the_size_of_a_tyre_is_never_cut_only_the_brand_is():
    """«CORDIANT 215/65... · 4 шт.» on a window of 1200px (2026-12-27): the size matters more than the brand."""
    css = (STATIC / "office2.css").read_text(encoding="utf-8")
    size = re.search(r"body\.o2 \.o2-size\{([^}]*)\}", css).group(1)
    brand = re.search(r"body\.o2 \.o2-brand\{([^}]*)\}", css).group(1)
    assert "flex:none" in size and "white-space:nowrap" in size and "ellipsis" not in size and "overflow" not in size
    assert "min-width:0" in brand and "text-overflow:ellipsis" in brand
    assert "flex-wrap:wrap" in re.search(r"\.o2-card--col \.o2-items\{([^}]*)\}", css).group(1)                 # «· 4 шт.» goes to a second line


def test_the_board_scrolls_and_its_columns_keep_200px():
    css = (STATIC / "office2.css").read_text(encoding="utf-8")
    assert "body.o2 .o2-board .col{flex:1 0 200px;min-width:200px}" in css and "body.o2 .o2-board{overflow-x:auto" in css
    assert "body.o2 .o2-board .col{min-width:0" not in css and "body.o2 .o2-board{overflow:visible}" not in css       # squeezed to 100px before
    head = re.search(r"body\.o2 \.o2-board \.col:not\(\.is-folded\) \.col-head\{(position:relative[^}]*)\}", css).group(1)
    assert "background:var(--gray-50)" in head and "z-index:4" in head                                              # the cards go under a kept head, not through it
    js = (STATIC / "office2.js").read_text(encoding="utf-8")
    assert "--o2-head-y" in js and "o2-board-bar" in js and "scrollTo(" not in js and "scrollIntoView" not in js      # the page itself never moves
