"""«Настройки заказов → Тик-Так» (routes_tiktak, the owner 2026-12-08): only the administrator creates, changes, switches and deletes; the
partner looks; a new automation is saved off; a template may be made right in the constructor; «Проверить на заказе» changes nothing."""
from __future__ import annotations

from test_custom_fields import as_user, new_card, setup
from panel_helpers import post
from tires_sync import order_templates as tpl, orders, tiktak

FORM = {"name": "Напомнить", "t_kind": "enter", "a1_kind": "tag_add", "a1_tag": "Новый", "hours_from": "10", "hours_to": "20", "per_order": "3",
        "per_day": "100"}


def stage(conn, code):
    return next(s["id"] for s in orders.list_stages(conn) if s["code"] == code)


def test_the_administrator_makes_an_automation_off_and_switches_it_on(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    page = client.get("/orders/settings/tiktak").get_data(as_text=True)
    assert "Тик-Так" in page and "3 дня нет ответа клиента" in page and "Резерв истекает завтра" in page      # the examples, off
    assert not any(i["enabled"] for i in tiktak.listing(conn))
    assert client.get("/orders/settings/tiktak/new").status_code == 200
    r = post(client, "/orders/settings/tiktak/save", tok, t_stages=[str(stage(conn, "talk"))], **FORM)
    assert r.status_code == 302
    made = [i for i in tiktak.listing(conn) if i["name"] == "Напомнить"][0]
    assert made["enabled"] is False and made["trigger"] == {"kind": "enter", "stages": [stage(conn, "talk")]}
    assert made["actions"] == [{"kind": "tag_add", "tag": "Новый"}]
    r = client.post("/orders/settings/tiktak/%d/switch" % made["id"], data={"csrf": tok, "on": "1"}, headers={"X-Requested-With": "fetch"})
    assert r.get_json() == {"ok": True, "id": made["id"], "on": True}
    assert tiktak.get(conn, made["id"])["enabled"] is True
    form = client.get("/orders/settings/tiktak/%d" % made["id"]).get_data(as_text=True)
    assert "Напомнить" in form and "Проверить на заказе" in form


def test_a_refused_form_comes_back_as_typed(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    r = post(client, "/orders/settings/tiktak/save", tok, **dict(FORM, a1_kind="", name="Без действий"))
    assert r.status_code == 400 and "добавьте хотя бы одно действие" in r.get_data(as_text=True) and "Без действий" in r.get_data(as_text=True)


def test_a_new_template_is_made_from_the_constructor(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    r = post(client, "/orders/settings/tiktak/save", tok, **dict(FORM, a1_kind="message", a1_template="new", a1_new_name="Клиенту: спасибо",
                                                                 a1_new_audience="client", a1_new_body="Спасибо, {client_name}!"))
    assert r.status_code == 302
    made = [t for t in tpl.list_templates(conn) if t["name"] == "Клиенту: спасибо"]
    assert made and made[0]["body"] == "Спасибо, {client_name}!"
    item = [i for i in tiktak.listing(conn) if i["name"] == "Напомнить"][0]
    assert item["actions"] == [{"kind": "message", "template": made[0]["id"]}]


def test_check_on_an_order_shows_and_changes_nothing(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    card = new_card(conn)
    post(client, "/orders/settings/tiktak/save", tok, **FORM)
    item = [i for i in tiktak.listing(conn) if i["name"] == "Напомнить"][0]
    events = conn.execute("SELECT COUNT(*) FROM order_event").fetchone()[0]
    page = client.get("/orders/settings/tiktak/%d?check=%d" % (item["id"], card)).get_data(as_text=True)
    assert "сделалось бы" in page and "поставить тег «Новый»" in page
    assert orders.get_card(conn, card)["tags"] == [] and conn.execute("SELECT COUNT(*) FROM order_event").fetchone()[0] == events


def test_only_the_administrator_changes_the_partner_looks(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    post(client, "/orders/settings/tiktak/save", tok, **FORM)
    item = [i for i in tiktak.listing(conn) if i["name"] == "Напомнить"][0]
    partner = as_user(app, conn, "zaman", "partner")
    assert partner.get("/orders/settings/tiktak").status_code == 200
    page = partner.get("/orders/settings/tiktak/%d" % item["id"]).get_data(as_text=True)
    assert 'action="/orders/settings/tiktak/save"' not in page
    assert partner.get("/orders/settings/tiktak/new").status_code == 403
    for url in ("/orders/settings/tiktak/save", "/orders/settings/tiktak/%d/switch" % item["id"], "/orders/settings/tiktak/%d/copy" % item["id"],
                "/orders/settings/tiktak/%d/delete" % item["id"]):
        assert post(partner, url, "tok", **dict(FORM, on="1")).status_code == 403
    assert tiktak.get(conn, item["id"])["enabled"] is False
    chats = as_user(app, conn, "olga", "chats")
    assert chats.get("/orders/settings/tiktak").status_code == 403


def test_the_hours_of_the_letters_are_set_by_the_administrator_only(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    assert post(client, "/orders/settings/tiktak/mail-hours", tok, **{"from": "8", "to": "19"}).status_code == 302
    assert tiktak.mail_hours(conn) == (8, 19)
    partner = as_user(app, conn, "zaman", "partner")
    assert post(partner, "/orders/settings/tiktak/mail-hours", "tok", **{"from": "1", "to": "2"}).status_code == 403
    assert tiktak.mail_hours(conn) == (8, 19)
