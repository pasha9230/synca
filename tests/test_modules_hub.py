"""«Настройки → Модули» (modules_hub, the owner 2026-12-12): every switch of the panel on one page; a row is the switch of its own page (the
same setting, the same function, the same journal), the right is that of its own form, the page itself changes nothing (до = после)."""
from __future__ import annotations

import json
import re
from datetime import datetime

from panel_helpers import login, make_app, post
from test_calendar import as_user
from tires_sync import (b2b_program, connections, km_auto, order_wait, orders, review_ask, stock_places as sp, store, tiktak, users)

NOW = "2026-12-12T12:00:00"
PASSWORD = "пароль-для-теста-1"
ROW = re.compile(r'id="m-([^"]+)".*?aria-checked="(true|false)"[^>]*?( disabled)?>', re.S)


def setup(tmp_path):
    app = make_app(tmp_path, NOW=lambda: datetime(2026, 12, 12, 9, 0, 0))
    client = app.test_client()
    tok = login(client)
    conn = store.connect(app.config["DB_PATH"])
    orders.ensure_pipeline(conn, "2026-10-01T10:00:00")
    connections.list_suppliers(conn)
    conn.execute("INSERT INTO supplier (id, name, created) VALUES (2, 'Второй', '')")
    connections.create_account(conn, "Север Пример", NOW, "owner")
    conn.execute("INSERT INTO point (name) VALUES ('Альфа')")
    stage = conn.execute("SELECT id FROM order_stage WHERE code = 'talk'").fetchone()[0]
    tiktak.save(conn, None, name="Тег разговора", trigger={"kind": "enter", "stages": [stage]}, conds={},
                actions=[{"kind": "tag_add", "tag": "Т"}], now=NOW, who="owner")
    km_auto.add_schedule(conn, "0", "10:00", NOW, "owner")
    conn.commit()
    return app, client, tok, conn


def rows(client):
    page = client.get("/settings/modules")
    assert page.status_code == 200
    return {key: (on == "true", not off) for key, on, off in ROW.findall(page.get_data(as_text=True))}


def dump(conn):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: sorted(map(repr, conn.execute("SELECT * FROM %s" % t).fetchall())) for t in tables}


def test_page_lists_every_group_and_changes_nothing(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    client.get("/settings")                                          # the first request of the app: its own startup writes
    before = dump(conn)
    page = client.get("/settings/modules").get_data(as_text=True)
    for name in ("Заказы", "Точки", "B2B и клиенты", "Каналы и Авито", "Сообщения и уведомления", "Финансы", "Склад"):
        assert "<h3>%s</h3>" % name in page
    for text in ("Модуль: Свой склад", "Подробные настройки →", "data-mh-search", "Тик-Так: Тег разговора", "Поставщик «Второй»",
                 "Остатки на Авито", "Не повторять адрес", "Автоотправка предложений из листа ожидания", "Автозапрос отзывов",
                 "Страница «Доход» у точек", "Вкладка «Другие точки» у точек", "B2B: программы и уровни", "B2B: лимит долга",
                 "Бот-продавец в Telegram", "Списание КМ: отправлять файл письмом сам", "ДДС: закупка у поставщика"):
        assert text in page, text
    assert dump(conn) == before                                     # the page only reads


def test_each_switch_is_the_same_setting_and_back_is_as_before(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    start = rows(client)
    program_before = b2b_program.settings(conn)
    tried = 0
    for key, (on, may) in start.items():
        if not may or key.startswith("bot-"):                       # the bots: a form straight to their own page (Telegram/Max)
            continue
        hub_key = key.replace("-", ":")
        post(client, "/settings/modules/switch", tok, key=hub_key, on="0" if on else "1")
        now = rows(client)
        changed = {k for k in start if now[k][0] != start[k][0]}
        assert changed <= {key}, (key, changed)                     # one switch moves only itself
        if changed:
            tried += 1
            post(client, "/settings/modules/switch", tok, key=hub_key, on="1" if on else "0")
        assert {k: v[0] for k, v in rows(client).items()} == {k: v[0] for k, v in start.items()}, key
    assert tried >= 20
    assert b2b_program.settings(conn) == program_before             # the levels and the figures as they were


def test_hub_and_own_page_are_one_switch_with_its_journal(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    post(client, "/settings/modules/switch", tok, key="own_stock", on="1")
    assert sp.own_on(conn)
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'stock_own_module'").fetchone()[0] == 1
    post(client, "/settings/modules", tok, own="0")                  # the old form of the same setting
    assert rows(client)["own_stock"][0] is False
    post(client, "/orders/templates/wait-auto", tok, on="1")         # its own page → the hub shows it
    assert rows(client)["wait_auto"][0] is True and order_wait.auto_on(conn)
    post(client, "/settings/modules/switch", tok, key="review_auto", on="1")
    assert review_ask.auto_on(conn)
    post(client, "/settings/modules/switch", tok, key="b2b_program", on="1")
    saved = json.loads(store.get_state(conn, b2b_program.SETTINGS_KEY))
    assert saved["on"] is True and conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'b2b_program_settings'").fetchone()[0] == 1
    post(client, "/settings/modules/switch", tok, key="km:mail_auto", on="1")
    assert km_auto.settings(conn)["mail_auto"] is True and km_auto.settings(conn)["send_file"] is True


def test_rights_stay_as_on_their_own_pages(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    users.add_user(conn, "zaman", PASSWORD, NOW, role="partner", display_name="Заман")
    partner = as_user(app, conn, "zaman")
    seen = rows(partner)
    assert seen["wait_auto"] == (False, False) and seen["review_auto"] == (False, False)     # the owner's own switches: shown, off-limits
    assert seen["own_stock"][1] is False
    assert partner.post("/settings/modules/switch", data={"csrf": "tok", "key": "wait_auto", "on": "1"}).status_code == 403
    assert partner.post("/settings/modules/switch", data={"csrf": "tok", "key": "own_stock", "on": "1"}).status_code == 403
    assert not order_wait.auto_on(conn) and not sp.own_on(conn)
    assert partner.post("/settings/modules", data={"csrf": "tok", "own": "1"}).status_code == 403
    assert client.post("/settings/modules/switch", data={"csrf": "tok", "key": "nothing", "on": "1"}).status_code == 404


def test_avito_stock_turns_on_only_on_its_own_page(tmp_path):
    app, client, tok, conn = setup(tmp_path)
    account = connections.list_accounts(conn)[0]["id"]
    assert rows(client)["avito_stock-%d" % account] == (False, False)
    post(client, "/connections/accounts/%d/stock" % account, tok, mode="all", codes="", cap="")
    assert rows(client)["avito_stock-%d" % account] == (True, True)
    post(client, "/settings/modules/switch", tok, key="avito_stock:%d" % account, on="0")
    assert rows(client)["avito_stock-%d" % account][0] is False


def test_tabs_by_address_with_counters_and_every_row_in_the_page(tmp_path):
    """The tabs (the owner 2026-12-14): links ?tab=, the chosen one shown without the script, «вкл N из M», every row still in the page (search)."""
    from tires_sync.panel import modules_hub
    app, client, tok, conn = setup(tmp_path)
    page = client.get("/settings/modules").get_data(as_text=True)
    for slug, name in modules_hub.TABS:
        assert 'href="?tab=%s"' % slug in page
    assert re.search(r'<section class="mh-panel" id="tab-orders" data-mh-panel="orders">', page)        # the first tab by default
    assert re.search(r'id="tab-messages" data-mh-panel="messages" hidden>', page)
    page = client.get("/settings/modules?tab=messages").get_data(as_text=True)
    assert re.search(r'id="tab-messages" data-mh-panel="messages">', page) and 'id="tab-orders" data-mh-panel="orders" hidden>' in page
    assert client.get("/settings/modules?tab=nothing").status_code == 200
    panels = dict(re.findall(r'data-mh-panel="(\w+)"[^>]*>(.*?)(?=<section class="mh-panel"|\Z)', page, re.S))
    assert sum(len(ROW.findall(body)) for body in panels.values()) == len(ROW.findall(page))           # every row lies in a tab
    for slug, body in panels.items():
        found = ROW.findall(body)
        on = sum(1 for _, state, _ in found if state == "true")
        assert "вкл %d из %d" % (on, len(found)) in body, slug                                           # the counter of the tab
        assert ('data-mh-tab="%s"' % slug) in page
    where = {key: slug for slug, body in panels.items() for key, _, _ in ROW.findall(body)}
    assert where["wait_auto"] == "messages" and where["point_notify-1"] == "messages" and where["daily_summary"] == "messages"
    assert where["supplier-2"] == "stock" and where["tiktak-1"] == "orders" and where["own_stock"] == "stock"
    assert "<h4>Клиенту</h4>" in panels["messages"] and "<h4>Поставщики</h4>" in panels["stock"]
    response = post(client, "/settings/modules/switch", tok, key="own_stock", on="1")
    assert "/settings/modules?tab=stock#m-own_stock" in response.headers.get("Location", "")
