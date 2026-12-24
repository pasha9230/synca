"""«Каналы продаж» as one section (the owner 2026-12-08): «Общие настройки» (the former «Бренды и наценки», /settings/brands leads there),
«Бренды и условия» in every channel (brands on/off, conditions, the sections of the supplier, one «было → станет»), the panel of the client
(B2B) as a channel. Nothing saved: every feed, the site, the files of the channels and the prices of the clients are the very same."""
from __future__ import annotations

import re

import pytest

from helpers import make_offer
from panel_helpers import login, make_app, post
from test_account_brands import NOW, REF, TODAY, feed, prepared, two_brands
from tires_sync import channels, connections, cycle, filters, store, users
from tires_sync.models import Season
from tires_sync.panel import client_catalog
from tires_sync.settings_store import active_settings, get_active

RAW = {"IKON TYRES|winter": {"pct_small": -3.82, "pct_large": -4.28}, "PIRELLI|winter": {"pct_small": -5.85, "pct_large": -6.2},
       "S2:PIRELLI|winter": {"pct_small": 1.0, "pct_large": 1.5}}
OFFERS = [make_offer(goods_id=str(i), brand_key=b, season=s, diameter=d, base_price=4321.0 + 7 * i)
          for i, (b, s, d) in enumerate([("IKON TYRES", Season.WINTER, 16), ("IKON TYRES", Season.WINTER, 19), ("PIRELLI", Season.WINTER, 18),
                                         ("S2:PIRELLI", Season.WINTER, 15), ("NOKIAN", Season.WINTER, 17), ("IKON TYRES", Season.SUMMER, 17)])]


def old_terms(raw, rows=None):
    """client_catalog.terms_of of master before 2026-12-08, as it was written: the general % as kept, nothing of a channel."""
    ours = {}
    for key, rule in raw.items():
        brand, _, season = key.rpartition("|")
        ours[(brand, season)] = (rule.get("pct_small"), rule.get("pct_large"))
    return client_catalog.Terms(ours, rows or {})


def prices(terms):
    return [client_catalog.client_price(terms, o) for o in OFFERS]


# --- the panel of the client (B2B) -----------------------------------------------------------------------------------------------------

def test_nothing_set_keeps_every_price_of_the_clients(tmp_path):
    conn = prepared(tmp_path, accounts=2, pricing=RAW)
    channels.set_marks(conn, "avito:1", {channels.ALL: 2.0}, "", "2026-12-08", NOW, "owner")     # an account's correction: not the base
    ch = channels.b2b_terms(conn)
    assert ch == channels.B2BTerms()
    new = client_catalog.Terms(client_catalog.ours_of(get_active(conn)[1]["pricing"], ch), {}, ch.off, ch.plus)
    assert new.ours == old_terms(get_active(conn)[1]["pricing"]).ours
    assert prices(new) == prices(old_terms(get_active(conn)[1]["pricing"]))
    assert prices(new)[4] is None and prices(new)[5] is None               # no condition: hidden, as before


def test_b2b_brands_off_on_without_condition_and_tires(tmp_path):
    conn = prepared(tmp_path, accounts=1, pricing=RAW)
    channels.set_offs(conn, channels.B2B, {"brands": {"PIRELLI"}, "brands_on": {"NOKIAN"}}, NOW, "owner")
    ch = channels.b2b_terms(conn)
    terms = client_catalog.Terms(client_catalog.ours_of(RAW, ch), {}, ch.off, ch.plus)
    got, was = prices(terms), prices(old_terms(RAW))
    assert got[2] is None and got[3] == was[3]                              # PIRELLI off; S2:PIRELLI is another key and stays
    assert got[4] == client_catalog.final_price(OFFERS[4].base_price, client_catalog.PricingRule(0.0, 0.0), 17,
                                                step=client_catalog.TENS)  # on with no condition: the supplier's price
    assert got[0] == was[0] and got[5] is None
    channels.set_offs(conn, channels.B2B, {"sections": {"tires"}}, NOW, "owner")
    assert channels.b2b_terms(conn).tires_off
    assert client_catalog.visible(conn, "nobody", OFFERS, None) == []
    assert not any(channels.offs(conn, "avito:1").values())                               # another channel untouched


def test_b2b_conditions_over_a_base(tmp_path):
    conn = prepared(tmp_path, accounts=1, pricing=RAW)
    channels.set_marks(conn, "avito:1", {("IKON TYRES", "*", "*"): 2.0}, "", "2026-12-08", NOW, "owner")
    channels.set_marks(conn, channels.B2B, {("IKON TYRES", "winter", "small"): -1.0}, "", "2026-12-08", NOW, "owner")
    general = channels.b2b_terms(conn)
    assert general.delta("IKON TYRES", "winter", "small") == -1.0 and general.delta("IKON TYRES", "winter", "large") == 0.0
    channels.set_b2b_base(conn, "avito:1", NOW, "owner")
    assert channels.b2b_base(conn) == "avito:1"
    on_account = channels.b2b_terms(conn)
    assert on_account.delta("IKON TYRES", "winter", "small") == 1.0 and on_account.delta("PIRELLI", "winter", "small") == 0.0
    ours = client_catalog.ours_of(RAW, on_account)
    channels.set_marks(conn, "avito:1", {("PIRELLI", "*", "*"): 8.0}, "", "2026-12-08", NOW, "owner")
    channels.set_marks(conn, channels.B2B, {("PIRELLI", "*", "*"): 5.0}, "", "2026-12-08", NOW, "owner")
    assert channels.b2b_terms(conn).delta("PIRELLI", "winter", "small") == 10.0                  # ±10 in all
    channels.set_marks(conn, "avito:1", {("PIRELLI", "*", "*"): 0.0}, "", "2026-12-08", NOW, "owner")
    channels.set_marks(conn, channels.B2B, {("PIRELLI", "*", "*"): 0.0}, "", "2026-12-08", NOW, "owner")
    assert ours[("IKON TYRES", "winter")] == (pytest.approx(-2.82), pytest.approx(-2.28)) and ours[("PIRELLI", "winter")] == (-5.85, -6.2)
    with pytest.raises(ValueError):
        channels.set_b2b_base(conn, "nonsense", NOW, "owner")


def test_no_level_does_not_change_the_price_and_a_level_is_a_pct_of_the_price():
    """channels.b2b_level_pct (the owner 2026-12-08, «вариант Б»): the price × (1 − level %); no level — the very same %."""
    for level in (None, 0, 0.0):
        assert channels.b2b_level_pct(12.5, level) == 12.5
    assert channels.b2b_level_pct(12.5, 4) == pytest.approx(8.0)                  # 1.125 × 0.96 − 1


# --- the sections of the supplier ------------------------------------------------------------------------------------------------------

def test_tires_off_takes_every_tyre_of_one_channel_oth_too(tmp_path):
    conn = prepared(tmp_path, accounts=2)
    channels.set_offs(conn, "avito:2", {"sections": {"tires"}}, NOW, "owner")
    eff = connections.effective_settings(conn, 2, active_settings(conn))
    assert filters.exclusion_reason(make_offer(), eff) == "channel_excluded"
    assert filters.exclusion_reason(make_offer(), eff, on_oth=True) == "channel_excluded"
    assert filters.exclusion_reason(make_offer(), connections.effective_settings(conn, 1, active_settings(conn))) is None


def test_the_feeds_are_ad_for_ad_the_same_until_something_is_saved(tmp_path):
    conn = prepared(tmp_path, accounts=2)
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    before = {a: feed(tmp_path, conn, a) for a in (1, 2)}
    channels.set_offs(conn, channels.B2B, {"brands": {"PIRELLI"}, "sections": {"tires"}}, NOW, "owner")   # the panel of the client only
    channels.set_b2b_base(conn, "avito:2", NOW, "owner")
    cycle.run_for_accounts(conn, two_brands(), REF, TODAY, tmp_path / "feed")
    assert {a: feed(tmp_path, conn, a) for a in (1, 2)} == before


# --- the pages ------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
    app = make_app(tmp_path)
    conn = store.connect(app.config["DB_PATH"])
    connections.create_account(conn, "Тестовый", NOW, "owner")
    connections.create_account(conn, "Второй", NOW, "owner")
    conn.commit()
    client = app.test_client()
    tok = login(client)
    return app, client, tok, conn


def _seen(html):
    return re.search(r'name="seen" value="([0-9a-f]+)"', html).group(1)


def _terms_form(html):
    """The form «Бренды и условия» as the page gives it: every key listed, the ticked ones on, the cells empty."""
    keys = re.findall(r'name="t_key" value="([^"]+)"', html)
    on = re.findall(r'name="t_on" value="([^"]+)" checked', html)
    sec = re.findall(r'name="sec_key" value="([^"]+)"', html)
    sec_on = set(re.findall(r'name="sec_on" value="([^"]+)" checked', html)) | {"passenger", "truck"}     # the tyres on (as «Шины» ticked)
    return {"t_key": keys, "t_on": on, "sec_list": "1", "sec_key": sec, "sec_on": sorted(sec_on & set(sec))}


def test_the_old_addresses_lead_to_the_general_settings(panel):
    app, client, tok, conn = panel
    r = client.get("/settings/brands")
    assert r.status_code == 302 and r.headers["Location"].endswith("/settings/channels/general")
    r = client.get("/settings/brands?hist=PIRELLI")
    assert r.headers["Location"].endswith("/settings/channels/general?hist=PIRELLI")
    r = client.get("/settings/brands/card?supplier=1&brand=PIRELLI")
    assert r.headers["Location"].endswith("/settings/channels/general/card?supplier=1&brand=PIRELLI")
    html = client.get("/settings/channels/general").get_data(as_text=True)
    assert "Общие настройки" in html and 'id="pricing-wheels"' in html and "/settings/channels/general/card?" in html
    assert client.get("/settings/channels").status_code == 200
    assert "Бренды и наценки</a>" not in client.get("/settings/channels").get_data(as_text=True)


def test_every_channel_opens_on_brands_and_terms(panel):
    app, client, tok, conn = panel
    page = client.get("/settings/channels").get_data(as_text=True)
    assert 'data-channel="b2b"' in page and "Панель клиента (B2B)" in page and ">None<" not in page
    for key in ("avito-1", "avito-2", "site", "b2b"):
        html = client.get("/settings/channels/%s" % key).get_data(as_text=True)
        assert "data-terms-table" in html and 'name="sec_on" value="passenger" checked' in html, key
        assert client.get("/settings/channels/%s?tab=prices" % key).status_code == 200
        assert client.get("/settings/channels/%s?tab=history" % key).status_code == 200
    avito = client.get("/settings/channels/avito-1").get_data(as_text=True)
    assert 'name="t_on" value="PIRELLI" checked' in avito and 'name="c|PIRELLI|winter|small"' in avito
    assert 'name="m_brands"' not in client.get("/settings/channels/avito-1?tab=export").get_data(as_text=True)
    b2b = client.get("/settings/channels/b2b").get_data(as_text=True)
    assert 'name="b2b_base" value="general" checked' in b2b and "?tab=export" not in b2b


def test_the_form_as_given_changes_nothing(panel):
    app, client, tok, conn = panel
    for key in ("avito-1", "site", "b2b"):
        form = _terms_form(client.get("/settings/channels/%s" % key).get_data(as_text=True))
        r = post(client, "/settings/channels/%s/terms" % key, tok, do="preview", **form)
        assert r.status_code == 302, key                                          # «Изменений нет»
    assert not conn.execute("SELECT 1 FROM channel_off").fetchone() and not conn.execute("SELECT 1 FROM channel_markup").fetchone()


def test_a_brand_off_and_a_condition_through_the_window(panel):
    app, client, tok, conn = panel
    form = _terms_form(client.get("/settings/channels/avito-1").get_data(as_text=True))
    form["t_on"] = [k for k in form["t_on"] if k != "PIRELLI"]
    form["c|IKON TYRES|winter|small"] = "1,5"
    html = post(client, "/settings/channels/avito-1/terms", tok, do="preview", **form).get_data(as_text=True)
    assert "data-was-will" in html and channels.offs(conn, "avito:1")["brands"] == set()
    seen = _seen(html)
    r = post(client, "/settings/channels/avito-1/terms", tok, do="save", seen=seen, **form)
    if r.status_code == 200:                                                  # a big cut: its own tick
        r = post(client, "/settings/channels/avito-1/terms", tok, do="save", seen=seen, ack="1", **form)
    assert r.status_code == 302 and r.headers["Location"].endswith("?tab=terms")
    assert channels.offs(conn, "avito:1")["brands"] == {"PIRELLI"}
    assert channels.marks_on(conn, "avito:1") == {("IKON TYRES", "winter", "small"): 1.5}
    assert channels.offs(conn, "avito:2")["brands"] == set() and channels.marks_on(conn, "avito:2") == {}
    page = client.get("/settings/channels/avito-1").get_data(as_text=True)
    pirelli = re.search(r'<tr data-terms-row="pirelli".*?</tr>', page, re.S).group(0)
    assert 'value="PIRELLI" checked' not in pirelli and "+1.5 →" in page
    # «Что выгружать» without the brands keeps the brands switched off here
    r = post(client, "/settings/channels/avito-1/export", tok, do="preview", m_radii="own", v_radii=[])
    assert channels.offs(conn, "avito:1")["brands"] == {"PIRELLI"}


def test_the_panel_of_the_client_from_the_page(panel):
    app, client, tok, conn = panel
    html = client.get("/settings/channels/b2b").get_data(as_text=True)
    form = _terms_form(html)
    form["b2b_base"] = "avito:2"
    html = post(client, "/settings/channels/b2b/terms", tok, do="preview", **form).get_data(as_text=True)
    assert "data-was-will" in html
    r = post(client, "/settings/channels/b2b/terms", tok, do="save", seen=_seen(html), **form)
    assert r.status_code == 302 and channels.b2b_base(conn) == "avito:2"
    assert "Основа цены панели клиента" in client.get("/settings/channels/b2b?tab=history").get_data(as_text=True)
    assert post(client, "/settings/channels/b2b/export", tok, do="preview").status_code == 404


def test_the_partner_looks_and_cannot_change(panel):
    app, client, tok, conn = panel
    users.add_user(conn, "zaman", "pw-pw-pw-pw", NOW, role="partner", display_name="Заман")
    zaman = app.test_client()
    with zaman.session_transaction() as s:
        s["user"], s["epoch"], s["csrf"] = "zaman", store.get_session_epoch(conn, "zaman"), "tok"
    for key in ("avito-1", "b2b"):
        page = zaman.get("/settings/channels/%s" % key)
        assert page.status_code == 200 and "ro-form" in page.get_data(as_text=True)
        assert post(zaman, "/settings/channels/%s/terms" % key, "tok", do="save", **{"t_key": ["PIRELLI"]}).status_code == 403
    assert channels.offs(conn, "avito:1")["brands"] == set() and not conn.execute("SELECT 1 FROM channel_off").fetchone()
