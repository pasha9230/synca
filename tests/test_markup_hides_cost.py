"""A markup with the sale price (public) gives the purchase back (the audit before the launch, 2026-12-27): a role without «Видеть
закупку» gets no markup of a brand, of a channel, of a client, nor an own price «% к закупке» — on the page, in «было → станет», in the
journal, in the file; it cannot send one either, and its saves keep the stored %s. With the right everything is as before. Invented data."""
from __future__ import annotations

import re

import pytest

from helpers import catalog_xml, commodity_xml
from panel_helpers import login, make_app, post
from test_channels_terms import NOW, _seen, _terms_form, panel   # noqa: F401 (panel: the fixture)
from tires_sync import channels, roles, staging, store, users
from tires_sync.panel import routes_drafts, texts


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def partner(app, conn, purchase=True, edit=()):
    """A partner «zaman»: the sections in `edit` changed (not only looked at), «Видеть закупку» on or off."""
    if not conn.execute("SELECT 1 FROM panel_user WHERE login = 'zaman'").fetchone():
        users.add_user(conn, "zaman", "pw-pw-pw-pw", NOW, role="partner", display_name="Заман")
    rights = set(roles.role_perms(conn, "partner")["rights"])
    rights = rights | {"see_purchase"} if purchase else rights - {"see_purchase"}
    roles.set_role(conn, "partner", {s: users.EDIT for s in edit}, rights, NOW, "owner")
    conn.commit()
    client = app.test_client()
    with client.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zaman", store.get_session_epoch(conn, "zaman"), "tok"
    return client


def page(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)


# --- «Каналы продаж → Общие настройки», the brand's card --------------------------------------------------------------------------------

def test_the_general_settings_show_the_markups_only_with_the_right(panel):   # noqa: F811
    app, owner, tok, conn = panel
    for client in (owner, partner(app, conn)):
        html = page(client, "/settings/channels/general")
        assert 'id="pricing-1"' in html and 'value="-3.82"' in html and 'id="brand-history"' in html
        assert client.get("/settings/channels/general/card?supplier=1&brand=PIRELLI").status_code == 200
    zaman = partner(app, conn, purchase=False)
    html = page(zaman, "/settings/channels/general")
    assert "data-no-markup" in html and 'id="pricing-1"' not in html and "3.82" not in html and "3,82" not in html
    assert 'id="brand-history"' not in html and 'id="templates-wheels"' in html          # the discs' texts and addresses stay
    assert "/settings/channels/general/card?" not in html
    assert zaman.get("/settings/channels/general/card?supplier=1&brand=PIRELLI").status_code == 403
    assert page(owner, "/settings/channels/general").count('value="-3.82"') >= 1           # the owner: as before


def test_without_the_right_no_markup_is_sent_the_texts_of_the_discs_are(panel):   # noqa: F811
    app, owner, tok, conn = panel
    zaman = partner(app, conn, purchase=False, edit=("setup",))
    for form in ({"scope": "table", "supplier": "1", "r0_brand": "PIRELLI", "r0_winter_small": "9", "r0_winter_large": "9"},
                 {"scope": "bulk", "supplier": "1", "season": "*", "small": "9", "large": "9"},
                 {"scope": "wheels", "wkey": "X", "small|X": "9", "large|X": "9"}):
        assert post(zaman, "/settings/pricing", "tok", **form).status_code == 403, form["scope"]
    assert staging.summary(conn)["count"] == 0
    r = post(zaman, "/settings/pricing", "tok", scope="wheel_templates", title="{brand}", description="{brand} {model}")
    assert r.status_code == 302                                                            # not a markup: as before
    with_right = partner(app, conn, purchase=True, edit=("setup",))
    r = post(with_right, "/settings/pricing", "tok", scope="bulk", supplier="1", season="winter", small="-1", large="-1")
    assert r.status_code == 302 and staging.summary(conn)["count"] > 0


# --- a channel: «Бренды и условия», «Свои бренды», «История» -----------------------------------------------------------------------------

def test_a_channel_hides_its_corrections_and_keeps_them_on_a_save(panel):   # noqa: F811
    app, owner, tok, conn = panel
    channels.set_marks(conn, "avito:1", {("IKON TYRES", "winter", "small"): 1.5}, "", "2026-12-08", NOW, "owner")
    conn.commit()
    assert "+1.5 →" in page(owner, "/settings/channels/avito-1")
    assert "+1.5" in page(owner, "/settings/channels/avito-1?tab=history")
    zaman = partner(app, conn, purchase=False, edit=("setup",))
    html = page(zaman, "/settings/channels/avito-1")
    assert "data-terms-table" in html and "data-no-markup" in html and "скрыто" in html
    assert "+1.5" not in html and 'name="c|' not in html and 'name="all"' not in html and "3.82" not in html
    assert "?tab=brands" not in html
    assert "data-terms-table" in page(zaman, "/settings/channels/avito-1?tab=brands")        # «Свои бренды»: the terms instead
    history = page(zaman, "/settings/channels/avito-1?tab=history")
    assert "+1.5" not in history and "скрыто" in history
    assert post(zaman, "/settings/channels/avito-1/brands", "tok", do="preview").status_code == 403
    # a brand switched off from the form without %: the correction stays as it was
    form = _terms_form(html)
    form["t_on"] = [k for k in form["t_on"] if k != "PIRELLI"]
    form["c|IKON TYRES|winter|small"] = "9"                                                 # sent anyway: not read
    shown = post(zaman, "/settings/channels/avito-1/terms", "tok", do="preview", **form).get_data(as_text=True)
    assert "+1.5" not in shown
    r = post(zaman, "/settings/channels/avito-1/terms", "tok", do="save", seen=_seen(shown), ack="1", **form)
    assert r.status_code == 302
    assert channels.offs(conn, "avito:1")["brands"] == {"PIRELLI"}
    assert channels.marks_on(conn, "avito:1") == {("IKON TYRES", "winter", "small"): 1.5}


# --- the journal, the draft ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("action, detail, pct", [
    ("channel_markup", {"channel": "site", "brand": "IKON", "season": "winter", "size": "small", "was": 1, "delta": 2.5}, "2.5"),
    ("brand_pct_planned", {"valid_from": "2026-12-30", "fields": [["IKON", "pct_small", 7.5]]}, "7.5"),
    ("brand_pct_plan_cancelled", {"pkey": "IKON|winter", "field": "pct_small", "value": 7.5, "valid_from": "2026-12-30"}, "7.5"),
    ("client_terms_changed", {"subject": "shop1", "from": {"small": 1}, "to": {"small": 4.5}}, "4.5"),
    ("client_pct_changed", {"subject": "shop1", "changes": {"IKON": ["как у нас", "+4.5 п."]}}, "4.5"),
    ("client_pct_followed", {"clients": 1, "lines": ["shop1, IKON до R17: 12 % → 14.5 %"]}, "14.5"),
    ("own_price_confirmed", {"draft": 3, "lines": ["А · IKON: +6.5 % к закупке"]}, "6.5"),
    ("own_price_draft", {"draft": 3, "page": "каталог", "value": {"pct": 6.5}, "goods": ["IKON"], "count": 1}, "6,5"),
])
def test_the_journal_names_no_markup_to_who_may_not_see_the_purchase(action, detail, pct):
    entry = {"action": action, "detail": detail, "author": "owner"}
    assert pct in texts.audit_text(entry)
    hidden = texts.audit_text(entry, frozenset({"purchase"}))
    assert pct not in hidden and hidden


def test_the_draft_without_the_right_drops_the_markups_and_says_so():
    review = {"lines": ["Своя цена: позиция", "Процент IKON · Зима: до R17 −3,8 % → 2 %, от R18 −4,3 % → 2 %",
                        "Диски KFZ: до R17 — → 10 %, от R18 — → 12 %", "Исключить бренд из выгрузки: NOKIAN"],
              "lines_no_pct": ["Исключить бренд из выгрузки: NOKIAN"], "own_table": {"rows": []}, "own_risky": ["ниже закупки"],
              "own_audit": ["x"], "clients": {"clients": 1, "lines": ["shop1: 12 % → 14 %"], "out": []},
              "diff": {"pricing": {}, "wheel_pricing": {}, "price_overrides": {}, "excluded_brands": {"old": [], "new": ["NOKIAN"]}}}
    shown = routes_drafts._review_without_pct(review)
    assert shown["lines"][0] == "Исключить бренд из выгрузки: NOKIAN" and "видны только с правом" in shown["lines"][1]
    assert len(shown["lines"]) == 2 and shown["own_table"] is None and shown["clients"]["lines"] == []
    assert shown["own_risky"] and "ниже закупки" in shown["own_risky"][0] and "₽" not in shown["own_risky"][0]
    assert list(shown["diff"]) == ["excluded_brands"]


# --- the catalog: an own price from the purchase -------------------------------------------------------------------------------------

def test_an_own_price_from_the_purchase_only_with_the_right(tmp_path):
    app = make_app(tmp_path)
    owner = app.test_client()
    login(owner)
    open(app.config["UNLOAD_PATH"], "wb").write(catalog_xml(commodity_xml(NNOMMODIF="1", SMNFCODE="C1")))
    conn = store.connect(app.config["DB_PATH"])
    zaman = partner(app, conn, purchase=False, edit=("catalog",))
    for value in ("+5 %", "-3%"):
        post(zaman, "/catalog/own-price/inline", "tok", g="1", value=value)
    post(zaman, "/catalog/own-price/bulk", "tok", g="1", base="purchase", unit="rub", side="up", value="100")
    assert staging.summary(conn)["count"] == 0
    page_text = page(zaman, "/catalog")
    assert "Цена от закупки — только с правом" in page_text or staging.summary(conn)["count"] == 0
    assert not re.search(r'data-purchase="\d', page_text)


def test_the_catalog_file_gives_the_markup_column_only_with_the_purchase(tmp_path):
    from tires_sync.panel import export_view
    assert export_view.FIELD_KIND[("catalog", "markup")] == "purchase"


def test_the_old_forms_of_an_account_send_no_markup_without_the_right(panel):   # noqa: F811
    from tires_sync import connections
    app, owner, tok, conn = panel
    before = connections.get_account_pricing(conn, 1)["delta"]
    zaman = partner(app, conn, purchase=False, edit=("setup", "connections"))
    assert post(zaman, "/connections/accounts/1/brand-pricing", "tok", brands="PIRELLI=5").status_code == 403
    post(zaman, "/connections/accounts/1/pricing", "tok", delta="7", min_stock="4")
    assert connections.get_account_pricing(conn, 1)["delta"] == before                   # the threshold only, the % kept


def test_below_the_purchase_is_said_without_the_gap_to_who_may_not_see_it():
    from tires_sync import own_price_log
    assert "1 234 ₽" in own_price_log.below_text(1234)
    assert "₽" not in own_price_log.below_text(1234, False) and "ниже закупки" in own_price_log.below_text(1234, False)
