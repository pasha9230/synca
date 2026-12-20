"""One table «Бренд × показ × условие» in the card of a B2B client and «свой %» of a brand we have no % of under «Продаёт» (the owner 2026-12-20)."""
from __future__ import annotations

import re

from test_b2b_fixes_1217 import forms_of, owner_of
from test_b2b_program import switch_on
from test_shop import NOW, make_shop, page, prices
from tires_sync import channels, client_brands as cb, client_terms as ct, users

TERMS = "/b2b/c/buyer/terms"


def main_form(html):
    """The fields of the table as a browser sends them, the selects too."""
    part = html[html.index('class="stack"', html.index('action="%s"' % TERMS)):]
    part = part[:part.index("</form>")]
    data = {}
    for tag in re.findall(r"<input[^>]*>", part):
        name = re.search(r'name="([^"]+)"', tag)
        if name and not ('type="checkbox"' in tag and "checked" not in tag):
            data.setdefault(name.group(1), []).append((re.search(r'value="([^"]*)"', tag) or [None, ""])[1])
    for name, body in re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', part, re.S):
        data[name] = [(re.search(r'value="([^"]*)" selected', body) or [None, ""])[1]]
    return data


def index(data, key):
    return data["bk"].index(key)


def test_a_brand_without_ours_goes_by_the_own_percent_under_the_program(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(None, None), rows_of=[("laufenn", 12, True, None, False)])
    by_terms = prices(page(buyer))
    assert by_terms == [3740]                                                                 # 3 333 × 1.12, up to tens
    switch_on(conn)
    assert prices(page(buyer)) == by_terms                                                     # was hidden
    cb.save(conn, "buyer", {"laufenn": "on"}, NOW, "owner")
    assert prices(page(buyer)) == by_terms                                                     # «Показывать»: by the own %, not the supplier's price
    cb.save(conn, "buyer", {"laufenn": "off"}, NOW, "owner")
    assert prices(page(buyer)) == []


def test_never_below_the_purchase_under_the_program(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(None, None), rows_of=[("laufenn", -10, True, None, False)])
    switch_on(conn)
    assert prices(page(buyer)) == [3340]                                                       # the purchase 3 333 up to tens


def test_a_brand_with_ours_and_the_other_clients_are_priced_as_before(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    switch_on(conn)
    before = prices(page(buyer))
    ct.save_rows(conn, "buyer", {"laufenn": (2, False, None, False)}, NOW, "owner")              # a shift over ours: the program prices it
    assert before and prices(page(buyer)) == before


def test_the_table_shows_was_and_becomes_and_writes_both(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path)
    users.add_user(conn, "other", "длинный-пароль-1", NOW, role="client")
    owner = owner_of(app)
    html = page(owner, TERMS)
    assert html.count('id="client-brands"') == 1 and "client-brand-flags" not in html            # one table
    for head in ("Бренд", "Показывать клиенту", "Клиенту до R17", "Клиенту от R18", "Клиент видит"):
        assert "<th>%s</th>" % head in html
    data = main_form(html)
    i = index(data, "laufenn")
    data["s_%d" % i], data["flag:ikon tyres"], data["step"] = ["25"], ["off"], ["check"]
    r = owner.post(TERMS, data=data)
    body = r.get_data(as_text=True)
    assert r.status_code == 200 and "Было → станет (2)" in body and "Как в канале → Не показывать" in body and "условия: как общие" in body
    assert cb.flags(conn, "buyer") == {} and ct.rows(conn, "buyer") == {}                        # nothing written yet
    save = next(f for f in forms_of(body) if ("step", "save") in f["fields"])
    sent = {}
    for name, value in save["fields"]:
        sent.setdefault(name, []).append(value)
    assert [n for n in sent if n.startswith("flag:")] == ["flag:ikon tyres"]                      # only what was changed
    assert owner.post(TERMS, data=sent).status_code == 302
    assert cb.flags(conn, "buyer") == {"ikon tyres": "off"} and set(ct.rows(conn, "buyer")) == {"laufenn"}
    assert cb.flags(conn, "other") == {} and ct.rows(conn, "other") == {}
    html = page(owner, TERMS)
    assert "свои условия" in html and "скрыт для клиента" in html
    data = main_form(html)
    data["step"] = ["check"]
    assert "Изменений нет" in owner.post(TERMS, data=data).get_data(as_text=True)
    data["s_%d" % index(data, "laufenn")], data["flag:ikon tyres"], data["step"] = [""], [""], ["save"]
    assert owner.post(TERMS, data=data).status_code == 302
    assert cb.flags(conn, "buyer") == {} and ct.rows(conn, "buyer") == {}                        # «как общие» again


def test_a_wrong_value_writes_neither_the_show_nor_the_conditions(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    data = main_form(page(owner, TERMS))
    data["flag:ikon tyres"], data["s_%d" % index(data, "laufenn")] = ["off"], ["много"]
    for step in ("check", "save"):
        r = owner.post(TERMS, data=dict(data, step=[step]))
        assert r.status_code == 400 and 'value="много"' in r.get_data(as_text=True)
    data["s_%d" % index(data, "laufenn")], data["flag:ikon tyres"] = ["15"], ["maybe"]
    assert owner.post(TERMS, data=dict(data, step=["save"])).status_code == 400
    assert cb.flags(conn, "buyer") == {} and ct.rows(conn, "buyer") == {}


def test_the_words_of_the_table_follow_the_price(tmp_path):
    app, buyer, conn, _ = make_shop(tmp_path, role=(None, None), rows_of=[("laufenn", 12, True, 12, True)])
    word = lambda: {b["key"]: b["sees_word"] for b in cb.rows(conn, "buyer", [("laufenn", "LAUFENN"), ("ikon tyres", "IKON")])}
    assert word() == {"laufenn": "показывается по своему % клиента", "ikon tyres": "не показывается (нет нашего %)"}
    channels.set_offs(conn, channels.B2B, {"brands": {"LAUFENN"}}, NOW, "owner")
    assert word()["laufenn"] == "не показывается (выключен в канале)" and prices(page(buyer)) == []
    cb.save(conn, "buyer", {"laufenn": "on"}, NOW, "owner")
    assert word()["laufenn"] == "показывается по своему % клиента" and prices(page(buyer)) == [3740]


def test_the_save_keeps_what_another_administrator_saved_meanwhile(tmp_path):
    app, _buyer, conn, _ = make_shop(tmp_path)
    owner = owner_of(app)
    data = main_form(page(owner, TERMS))
    data["s_%d" % index(data, "laufenn")], data["step"] = ["25"], ["check"]
    save = next(f for f in forms_of(owner.post(TERMS, data=data).get_data(as_text=True)) if ("step", "save") in f["fields"])
    ct.save_rows(conn, "buyer", {"ikon tyres": (7, False, None, False)}, NOW, "other")
    before = ct.warehouses(conn, "buyer")
    sent = {}
    for name, value in save["fields"]:
        sent.setdefault(name, []).append(value)
    assert owner.post(TERMS, data=sent).status_code == 302
    assert set(ct.rows(conn, "buyer")) == {"ikon tyres", "laufenn"} and ct.warehouses(conn, "buyer") == before


def test_an_own_percent_of_one_diameter_is_said_so(tmp_path):
    _app, _buyer, conn, _ = make_shop(tmp_path, role=(None, None), rows_of=[("laufenn", 12, True, None, False)])
    word = lambda: cb.rows(conn, "buyer", [("laufenn", "LAUFENN")])[0]["sees_word"]
    assert word() == "показывается по своему % клиента до R17; от R18 — не показывается"
    cb.save(conn, "buyer", {"laufenn": "on"}, NOW, "owner")
    assert word().endswith("от R18 — цена поставщика")


def test_the_price_of_avito_stays_the_first_and_one_below_the_purchase_gives_way(tmp_path, monkeypatch):
    from tires_sync import b2b_program as bp
    _app, buyer, conn, _ = make_shop(tmp_path, role=(None, None), rows_of=[("laufenn", 12, True, None, False)])
    switch_on(conn)
    monkeypatch.setattr(bp.Pricer, "_priced", lambda self, offer: (5000, False))
    assert prices(page(buyer)) == [4850]                                                       # 5 000 − the level's 3 %, as before
    monkeypatch.setattr(bp, "program_price", lambda *a: None)
    assert prices(page(buyer)) == [3740]
