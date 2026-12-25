"""«Настройки заказов → Тик-Так» (routes_tiktak, the owner 2026-12-08): the administrator and the partner create, change, switch and
delete (the function tiktak_edit, 2026-12-25); a new automation is saved off; a template may be made right in the constructor; «Проверить на заказе» changes nothing."""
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


def test_the_partner_makes_automations_by_default_and_the_role_switch_takes_it_away(tmp_path):
    """The owner 2026-12-25: the own automations — the administrator and the partner; a right of «Роли и права» (tiktak_edit)."""
    from tires_sync import roles
    app, client, tok, conn = setup(tmp_path)
    post(client, "/orders/settings/tiktak/save", tok, **FORM)
    item = [i for i in tiktak.listing(conn) if i["name"] == "Напомнить"][0]
    partner = as_user(app, conn, "zaman", "partner")
    assert partner.get("/orders/settings/tiktak/new").status_code == 200
    assert 'action="/orders/settings/tiktak/save"' in partner.get("/orders/settings/tiktak/%d" % item["id"]).get_data(as_text=True)
    r = partner.post("/orders/settings/tiktak/%d/switch" % item["id"], data={"csrf": "tok", "on": "1"}, headers={"X-Requested-With": "fetch"})
    assert r.get_json()["ok"] is True and tiktak.get(conn, item["id"])["enabled"] is True
    assert post(partner, "/orders/settings/tiktak/save", "tok", **dict(FORM, name="Партнёрское")).status_code == 302
    page = partner.get("/orders/settings/tiktak").get_data(as_text=True)
    assert 'action="/orders/settings/tiktak/mail-hours"' not in page                          # the hours of the letters: the administrator
    perms = roles.role_perms(conn, "partner")
    roles.set_role(conn, "partner", {}, set(perms["rights"]) - {"tiktak_edit"}, "2026-12-25T10:00:00", "owner")
    conn.commit()
    assert partner.get("/orders/settings/tiktak").status_code == 200                         # still looks
    assert partner.get("/orders/settings/tiktak/new").status_code == 403
    for url in ("/orders/settings/tiktak/save", "/orders/settings/tiktak/%d/switch" % item["id"], "/orders/settings/tiktak/%d/copy" % item["id"],
                "/orders/settings/tiktak/%d/delete" % item["id"], "/orders/settings/tiktak/bulk"):
        assert post(partner, url, "tok", **dict(FORM, on="0", auto=str(item["id"]))).status_code == 403
    assert tiktak.get(conn, item["id"])["enabled"] is True
    chats = as_user(app, conn, "olga", "chats")
    assert chats.get("/orders/settings/tiktak").status_code == 403


def test_the_built_in_texts_are_listed_and_filtered(tmp_path):
    from tires_sync import message_texts
    app, client, tok, conn = setup(tmp_path)
    page = client.get("/orders/settings/tiktak").get_data(as_text=True)
    first = message_texts.TEXTS[0]
    assert "встроенное" in page and first["name"] in page and 'name="text" value="%s"' % first["key"] in page
    own = client.get("/orders/settings/tiktak?show=own").get_data(as_text=True)
    assert "встроенное" not in own and "3 дня нет ответа клиента" in own
    built = client.get("/orders/settings/tiktak?show=builtin&to=point").get_data(as_text=True)
    assert "3 дня нет ответа клиента" not in built
    point = next(t for t in message_texts.TEXTS if t["to"] == "point")
    client_text = next(t for t in message_texts.TEXTS if t["to"] == "client")
    assert 'value="%s"' % point["key"] in built and 'value="%s"' % client_text["key"] not in built
    message_texts.switch(conn, first["key"], False, "owner", "2026-12-25T10:00:00")
    conn.commit()
    off = client.get("/orders/settings/tiktak?show=off").get_data(as_text=True)
    assert first["name"] in off


def test_several_are_switched_after_was_will_and_can_be_put_back(tmp_path):
    from tires_sync import message_texts
    app, client, tok, conn = setup(tmp_path)
    client.get("/orders/settings/tiktak")                                                    # the examples, off
    ids = [str(i["id"]) for i in tiktak.listing(conn)][:2]
    key = message_texts.TEXTS[0]["key"]
    r = post(client, "/orders/settings/tiktak/bulk", tok, on="1", auto=ids, text=[key])
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and "Было" in page and "Станет" in page and "без изменений" in page and "Подтвердить" in page
    assert not any(i["enabled"] for i in tiktak.listing(conn)) and message_texts.enabled(conn, key)      # nothing changed yet
    r = post(client, "/orders/settings/tiktak/bulk", tok, on="1", auto=ids, confirm="1")
    assert r.status_code == 200 and "Вернуть как было" in r.get_data(as_text=True)
    assert all(tiktak.get(conn, int(i))["enabled"] for i in ids)
    post(client, "/orders/settings/tiktak/bulk", tok, on="0", auto=ids, confirm="1")              # «Вернуть как было»
    assert not any(tiktak.get(conn, int(i))["enabled"] for i in ids)
    post(client, "/orders/settings/tiktak/bulk", tok, on="0", text=[key], confirm="1")
    assert not message_texts.enabled(conn, key)
    assert post(client, "/orders/settings/tiktak/bulk", tok, on="1").status_code == 302          # nothing ticked


def test_the_hours_of_the_letters_are_set_by_the_administrator_only(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    assert post(client, "/orders/settings/tiktak/mail-hours", tok, **{"from": "8", "to": "19"}).status_code == 302
    assert tiktak.mail_hours(conn) == (8, 19)
    partner = as_user(app, conn, "zaman", "partner")
    assert post(partner, "/orders/settings/tiktak/mail-hours", "tok", **{"from": "1", "to": "2"}).status_code == 403
    assert tiktak.mail_hours(conn) == (8, 19)
