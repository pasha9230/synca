"""«Передаёт» (b2b_referral, the owner 2026-12-08): a B2B partner hands a client over; the office makes or binds its order; the bonus per tyre
of the sold order by the level of the month (0–12 → 100, 13–30 → 150, 31+ → 200, 72+ → 250 ₽; settings; by hand), the payouts, the rights."""
from __future__ import annotations

import pytest

from panel_helpers import login, post
from test_shop import make_shop, page
from test_b2b_clients import as_user
from test_b2b_program import FORM_ON, sell
from tires_sync import b2b_program as bp, b2b_referral as br, orders, users

NOW = "2026-12-07T12:00:00"


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def ready(tmp_path, hands=True):
    app, buyer, conn, _ = make_shop(tmp_path)
    orders.ensure_pipeline(conn, NOW)
    bp.save_settings(conn, FORM_ON, NOW, "owner")
    if hands:
        bp.set_models(conn, "buyer", {"hands": "1"}, NOW, "owner")
    return app, buyer, conn


def handed(conn, phone="+7 900 123-45-67", name="Сергей"):
    return br.add(conn, "buyer", {"name": name, "phone": phone, "need": "зимние R16"}, NOW)


def done(conn, order_id):
    stage = conn.execute("SELECT id FROM order_stage WHERE role = 'done'").fetchone()[0]
    conn.execute("UPDATE order_card SET stage_id = ? WHERE id = ?", (stage, order_id))
    conn.commit()


def test_a_client_hands_over_while_the_programs_and_its_switch_are_on(tmp_path):
    """The owner 2026-12-10 (was 2026-12-09: every client): «Передать клиента» — the programs on AND «Передаёт клиентов» of the card."""
    app, buyer, conn = ready(tmp_path, hands=False)
    bp.save_settings(conn, dict(FORM_ON, on=""), NOW, "owner")
    with pytest.raises(br.ReferralError):
        handed(conn)
    bp.save_settings(conn, FORM_ON, NOW, "owner")
    with pytest.raises(br.ReferralError):                                            # the programs on, the switch off: no
        handed(conn)
    bp.set_models(conn, "buyer", {"hands": "1"}, NOW, "owner")
    with pytest.raises(br.ReferralError):
        handed(conn, phone="123")
    rid = handed(conn)
    assert br.get(conn, rid)["status"] == "new" and br.new_count(conn) == 1


def test_the_bonus_per_tyre_by_the_level_of_the_month(tmp_path):
    app, buyer, conn = ready(tmp_path)
    o = br.make_order(conn, handed(conn), "owner", NOW)
    assert br.get(conn, 1)["order_id"] == o and "Передал партнёр" in orders.get_card(conn, o)["tags"]
    sell(conn, o, 4, "2026-12-10")
    assert br.totals(conn, "buyer")["bonus"] == 0                                    # not «Выполнено» yet
    done(conn, o)
    m = br.months(conn, "buyer")[0]
    assert (m["month"], m["tyres"], m["tier"], m["rub"], m["bonus"]) == ("2026-12", 4, "start", 100, 400)
    o2 = br.make_order(conn, handed(conn, phone="+7 900 765-43-21"), "owner", NOW)
    sell(conn, o2, 10, "2026-12-11")
    done(conn, o2)
    m = br.months(conn, "buyer")[0]
    assert (m["tyres"], m["tier"], m["bonus"]) == (14, "partner", 14 * 150)          # 13–30: 150 ₽ for every tyre of the month
    sid = sell(conn, o2, 20, "2026-12-12")
    assert br.months(conn, "buyer")[0]["bonus"] == 34 * 200                          # 31+: 200 ₽
    conn.execute("UPDATE sale SET reversed_at = ? WHERE id = ?", (NOW, sid))
    conn.commit()
    assert br.months(conn, "buyer")[0]["bonus"] == 14 * 150                          # a reversed sale does not count


def test_a_level_by_hand_and_the_payouts(tmp_path):
    app, buyer, conn = ready(tmp_path)
    o = br.make_order(conn, handed(conn), "owner", NOW)
    sell(conn, o, 4, "2026-12-10")
    done(conn, o)
    with pytest.raises(br.ReferralError):
        br.set_level(conn, "buyer", "2026-12", "flagman", "", NOW, "owner")
    br.set_level(conn, "buyer", "2026-12", "flagman", "договор", NOW, "owner")
    assert br.months(conn, "buyer")[0]["bonus"] == 4 * 250
    with pytest.raises(br.ReferralError):
        br.pay(conn, "buyer", {"month": "2026-12", "amount": "1001"}, NOW, "owner")
    assert br.pay(conn, "buyer", {"month": "2026-12", "amount": "600"}, NOW, "owner") == 600
    assert br.totals(conn, "buyer")["owed"] == 400
    pid = br.payouts(conn, "buyer")[0]["id"]
    br.undo_pay(conn, "buyer", pid, "ошибка", NOW, "owner")
    assert br.totals(conn, "buyer")["owed"] == 1000
    assert br.pay(conn, "buyer", {"month": "2026-12"}, NOW, "owner") == 1000          # empty: everything owed


def test_bind_an_order_and_never_the_partners_own(tmp_path):
    app, buyer, conn = ready(tmp_path)
    other = orders.create_card(conn, {"client_name": "Тест", "client_phone": "+7 900 222-33-44"}, NOW, "owner", require_contact=False)
    own = orders.create_card(conn, {"client_name": "buyer", "client_phone": "+7 900 000-00-01", "source": "shop"}, NOW, "buyer",
                             require_contact=False, many_open=True)
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'buyer', ?, 'delivery', 'x')", (own, NOW))
    conn.commit()
    rid = handed(conn)
    with pytest.raises(br.ReferralError):
        br.bind_order(conn, rid, own, "owner", NOW)
    br.bind_order(conn, rid, "№%d" % other, "owner", NOW)
    assert br.get(conn, rid)["order_id"] == other
    rid2 = handed(conn, phone="+7 900 765-43-21")
    with pytest.raises(br.ReferralError):
        br.bind_order(conn, rid2, other, "owner", NOW)                              # one order — one partner
    br.nothing(conn, rid2, "owner", NOW)
    assert br.get(conn, rid2)["status"] == "nothing"


def test_the_office_pages_and_the_rights(tmp_path):
    app, buyer, conn = ready(tmp_path)
    rid = handed(conn)
    owner = app.test_client()
    tok = login(owner)
    html = page(owner, "/b2b/referrals")
    assert 'data-referral="%d"' % rid in html and "Создать заказ" in html and "Бонус за шину" in html
    assert post(owner, "/b2b/referrals/%d/order" % rid, tok).status_code == 302 and br.get(conn, rid)["status"] == "order"
    assert post(owner, "/b2b/referrals/settings", tok, rub_start="110", rub_partner="150", rub_key="200", rub_flagman="250",
                from_partner="13", from_key="31", from_flagman="72").status_code == 302
    assert br.settings(conn)["tiers"][0]["rub"] == 110
    assert "data-referral-card" in page(owner, "/b2b/c/buyer/program")
    assert "передал клиента" in page(owner, "/b2b/c/buyer/journal")
    users.add_user(conn, "who", "длинный-пароль-1", NOW, role="partner")
    partner = as_user(app, conn, "who")
    assert partner.get("/b2b/referrals").status_code == 200
    rid2 = handed(conn, phone="+7 900 765-43-21")
    for url in ("/b2b/referrals/%d/order" % rid2, "/b2b/referrals/%d/nothing" % rid2, "/b2b/c/buyer/referral/pay"):
        assert partner.post(url, data={"csrf": "tok", "month": "2026-12"}).status_code == 403, url
    assert as_user(app, conn, "buyer").get("/b2b/referrals").status_code == 403
    assert br.get(conn, rid2)["status"] == "new"


def test_the_partner_hands_over_in_its_cabinet_and_sees_its_bonus(tmp_path):
    app, buyer, conn = ready(tmp_path, hands=False)
    bp.save_settings(conn, dict(FORM_ON, on=""), NOW, "owner")
    assert "data-shop-referral" not in page(buyer, "/shop/profile")                  # the programs off: nothing
    bp.save_settings(conn, FORM_ON, NOW, "owner")
    assert "Передать клиента" not in page(buyer, "/shop/profile")                     # the switch of the card off: nothing
    bp.set_models(conn, "buyer", {"hands": "1"}, NOW, "owner")
    assert "Передать клиента" in page(buyer, "/shop/profile")
    r = post(buyer, "/shop/profile", "tok", part="referral", name="Сергей", phone="+7 900 123-45-67", need="R16")
    assert r.status_code == 302 and br.new_count(conn) == 1
    rid = br.listing(conn)[0]["id"]
    o = br.make_order(conn, rid, "owner", NOW)
    sell(conn, o, 4, "2026-12-10")
    done(conn, o)
    cab = page(buyer, "/shop/profile").replace("\u00a0", " ").replace("\u202f", " ")
    assert "data-ref-bonus>400" in cab and "Создан заказ" in cab
    assert "/orders/" not in cab.split("data-shop-referral")[1].split("</section>")[0]  # no link to the office's order


def test_a_bonus_lowered_after_its_payout_is_set_off_against_the_next_month(tmp_path):
    app, buyer, conn = ready(tmp_path)
    o = br.make_order(conn, handed(conn), "owner", NOW)
    sid = sell(conn, o, 4, "2026-11-10")
    done(conn, o)
    br.pay(conn, "buyer", {"month": "2026-11"}, NOW, "owner")                       # 400 paid
    conn.execute("UPDATE sale SET reversed_at = ? WHERE id = ?", (NOW, sid))        # the sale reversed: November owes −400
    conn.commit()
    sell(conn, o, 6, "2026-12-10")                                                   # December: 600
    assert br.totals(conn, "buyer")["owed"] == 200
    with pytest.raises(br.ReferralError):
        br.pay(conn, "buyer", {"month": "2026-12", "amount": "600"}, NOW, "owner")
    assert br.pay(conn, "buyer", {"month": "2026-12"}, NOW, "owner") == 200
    pvz = orders.create_card(conn, {"client_name": "Тест", "client_phone": "+7 900 222-33-44", "source": "pvz"}, NOW, "owner",
                             require_contact=False)
    with pytest.raises(br.ReferralError):
        br.bind_order(conn, handed(conn, phone="+7 900 765-43-21"), pvz, "owner", NOW)


def test_an_order_a_point_hands_over_later_gives_no_partner_bonus(tmp_path):
    app, buyer, conn = ready(tmp_path)
    o = br.make_order(conn, handed(conn), "owner", NOW)
    sell(conn, o, 4, "2026-12-10")
    done(conn, o)
    assert br.totals(conn, "buyer")["bonus"] == 400
    conn.execute("UPDATE order_card SET source = 'pvz' WHERE id = ?", (o,))
    conn.commit()
    assert br.totals(conn, "buyer")["bonus"] == 0


def test_the_payout_day_is_not_in_the_future_nor_before_dds_old_rows_untouched(tmp_path):
    """Аудит 14.12 (как #282): дата выплаты бонуса за переданных клиентов — не позже сегодня (МСК) и не раньше начала учёта ДДС (01.12).
    Было: 20.12 и 25.11 записывались. Стало: отказ в поле «Дата»; старая выплата 25.11 остаётся как была."""
    app, buyer, conn = ready(tmp_path)
    conn.execute("INSERT INTO app_state (key, value) VALUES ('finance_dds_settings', '{\"auto_from\": \"2026-12-01\"}')")   # «Считать с» 01.12
    o = br.make_order(conn, handed(conn), "owner", NOW)
    sell(conn, o, 4, "2026-12-05")
    done(conn, o)
    conn.execute("INSERT INTO b2b_referral_paid (login, month, amount, day, comment, at, author) VALUES ('buyer', '2026-11', 50, "
                 "'2026-11-25', 'старая', ?, 'owner')", (NOW,))
    conn.commit()
    for day, word in (("2026-12-20", "позже сегодняшней"), ("2026-11-25", "раньше 01.12.2026"), ("12.12.2026", "ГГГГ-ММ-ДД")):
        with pytest.raises(br.ReferralError, match=word) as err:
            br.pay(conn, "buyer", {"month": "2026-12", "amount": "100", "day": day}, NOW, "owner", "2026-12-07")
        assert err.value.field == "day"
    assert br.pay(conn, "buyer", {"month": "2026-12", "amount": "100", "day": "2026-12-07"}, NOW, "owner", "2026-12-07") == 100
    assert br.pay(conn, "buyer", {"month": "2026-12", "amount": "100"}, NOW, "owner", "2026-12-07") == 100     # empty: today
    assert sorted((p["day"], p["amount"]) for p in br.payouts(conn, "buyer")) == [("2026-11-25", 50), ("2026-12-07", 100), ("2026-12-07", 100)]
