"""No page of the panel answers «Ошибка на сервере» (500) — for every role and with data of every kind (the owner 2026-12-24: «Движение
денег» fell with 500 only when the first payout to a point appeared; the other tests open the pages on an empty base).

One base with invented data of every main kind (orders in every stage — tests/e2e/seed.py, payments, payouts «Рассчитан», expenses,
ДДС, the profit split, B2B, deliveries, sales, tasks, chats, reviews, KM, notifications, CRM, favourites ...), then every GET address of
app.url_map with real ids in its parameters and the known tabs/views, under every role. 403/404/302 are fine; 500 is not, nor a Python
method printed on a page («<built-in method items of dict object>» — a key of a dict read with a dot in a template)."""
from __future__ import annotations

import importlib.util
import re
import traceback
from datetime import datetime
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from tires_sync import store, users

HERE = Path(__file__).resolve().parent
NOW_DT = datetime(2026, 12, 17, 12, 0, 0)
NOW = NOW_DT.isoformat()
TODAY = NOW[:10]
PW = "длинный-пароль-1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

# GET addresses not opened, and why
SKIP_ENDPOINTS = {
    "static": "a file of the static folder",
    "logout": "ends the session of the crawl",
    "login": "the sign-in page: opened by tests/test_panel_security.py",
    "invite_page": "a one-time token; tests/test_roles.py",
    "login_reset_page": "a one-time token; tests/test_login_reset.py",
    "account_photo": "a photo by a token (Avito reads it)", "stored_photo": "a photo file by its hash",
    "share_public": "the client's page of a link: its own token", "share_photo": "a photo of that page",
    "buyer_page": "the buyer's page: its own token", "buyer_photo": "a photo of that page",
    "channel_feed_public": "the feed file of a channel: its own token",
    "health": "the outside watchdog: tests/test_health.py",
}
SKIP_PREFIXES = {
    "/api/": "the photo agent and the site of the shop: a bearer key, not a session (tests/test_agent_api.py, test_site_api.py)",
    "/hook/": "the webhooks of VK, Avito, Telegram, Max: their own secrets",
}
SKIP_SUFFIXES = (".xlsx", ".csv", ".xml", ".pdf", ".zip", ".json")   # files: opened by their own tests (export_*), not HTML pages


# --------------------------------------------------------------------------------------------------------------------------------------
# the base
# --------------------------------------------------------------------------------------------------------------------------------------

def _seed_module():
    spec = importlib.util.spec_from_file_location("e2e_seed", HERE / "e2e" / "seed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_world(root: Path, purchase=None, unload_price=None):
    """`purchase`, `unload_price`: as seed.build (tests/test_purchase_guard.py)."""
    from tires_sync.panel import create_app
    seed = _seed_module()
    made = seed.build(root, now=NOW_DT, purchase=purchase, unload_price=unload_price)
    app = create_app({
        "TESTING": True, "SECRET_KEY": "test-secret",
        "PASSWORD_HASH": generate_password_hash("pw", method="pbkdf2:sha256:1000"),
        "DB_PATH": made["db"], "UNLOAD_PATH": str(root / "unload.xml"), "REFERENCE_PATH": str(root / "reference.txt"),
        "NOW": lambda: NOW_DT,
        "PHOTO_FETCH": lambda url: (PNG, "png"),
    })
    conn = store.connect(made["db"])
    ids = {"card": made["own_orders"][0], "point": made["points"][0], "account": made["accounts"][0], "chat": made["chats"][0],
           "orders": made["orders"]}
    _more_data(app, conn, ids, purchase or 4000)
    conn.close()
    return app, ids


def _more_data(app, conn, ids, purchase=4000):
    from tires_sync import (b2b_methods, b2b_money, b2b_program, b2b_referral, b2b_clients, calls, channels, client_terms, clients,
                            connections, custom_fields, delivery, finance, finance_ledger, inquiry, km_files, oth_return_act, orders,
                            point_cash, point_payouts, roles, sales,
                            tasks, team_chat, messenger, tiktak, yandex_reviews)
    from tires_sync.settings_store import create_draft
    card, pid, account = ids["card"], ids["point"], ids["account"]
    stage = {s["code"]: s["id"] for s in orders.list_stages(conn)}

    # --- people of every role -------------------------------------------------------------------------------------------------
    office_role = roles.create(conn, "Сотрудник офиса", "partner", NOW, "owner")
    users.add_user(conn, "office2", PW, NOW, role="partner", role_id=office_role, display_name="Офис Два")
    users.add_user(conn, "drv1", PW, NOW, role="driver", display_name="Водитель Один")
    users.add_user(conn, "buyer", PW, NOW, role="client", display_name="Шиномонтаж Пример")
    users.create_invite(conn, "point", pid, "Алексей", NOW, "owner")
    client_terms.set_warehouses(conn, "buyer", (1,), NOW, "owner")
    conn.commit()
    ids["office_role"] = office_role

    # --- order money: a prepayment, «Получено на карту», a sale at the point, a refund --------------------------------------------
    done = ids["orders"]["выдан"]
    from tires_sync import finance_recipients
    finance.add_receipt(conn, "2026-12-05", "owner", "4000", str(card), "", NOW, "owner", {"owner"}, finance_recipients.label_fn(conn, "owner"))
    conn.commit()
    # --- point payouts: one «Рассчитан» (the case of the 500 of «Движение денег», PR #359) -----------------------------------------
    sales.add_sale(conn, day="2026-12-10", goods_id="100", brand_key="IKON TYRES", season="winter", diameter=16, name="IKON", ad_kind="single",
                   pieces=4, sale_total=20000.0, supplier_price=purchase, terms=None, fee_pct=0, promo_pct=0, account_id=None, point="", point_id=pid,
                   note="Заказ №%d" % done, now=NOW, author="owner", today=TODAY, source="order")
    point_payouts.settle(conn, [(pid, "order:%d" % done)], "2026-12-01", "2026-12-31", NOW, "owner", today=TODAY)
    point_payouts.fix_items(conn, [(pid, "order:%d" % done)], "issue", 100, "сверка", NOW, "owner", today=TODAY)
    point_cash.OVER = 300.0                                   # a withdrawal before the point is owed: the rule of before 2026-12-27
    try:
        point_cash.add(conn, pid, "2026-12-04", 300, "", NOW, "owner", "2026-12-04")
    finally:
        point_cash.OVER = 0.0
    conn.commit()
    # --- expenses, ДДС, the cash desk, the profit split --------------------------------------------------------------------------
    import test_finance_split
    a, _b, _v = test_finance_split.setup(conn, {"Партнёр А": ["owner"]})
    finance.add_expense(conn, "2026-12-05", "Сервер VPS", "1400", "", NOW, "owner")
    finance.add_expense(conn, "2026-12-06", "Аренда у точки", 400, "", NOW, "owner", split_to="points")
    finance.add_expense(conn, "2026-12-08", "Реклама", "300", "", NOW, "owner", wallet="m:%d" % a)
    finance_ledger.add_open(conn, "m:%d" % a, "2026-12-01", "20000", "", NOW, "owner")
    finance_ledger.add(conn, {"day": "2026-12-03", "amount": "1000", "kind": "transfer", "article": "Перевод", "from": "m:%d" % a, "to": "points",
                              "account": "", "order": "", "comment": ""}, NOW, "owner")
    conn.commit()
    batch, _plan = test_finance_split.do_import(conn)
    ids["batch"] = batch
    conn.commit()

    # --- B2B: terms, an order of the shop, an advance, a lead, the program, a referral, a pickup point -----------------------------
    store.set_state(conn, b2b_money.SINCE_KEY, "2026-12-01")
    b2b_card = orders.create_card(conn, {"client_name": "buyer", "client_phone": "+7 900 000-00-01", "source": "shop"}, NOW, "buyer",
                                  require_contact=False, many_open=True)
    conn.execute("INSERT INTO order_item (order_id, goods_id, name, qty, sale_unit, supplier_price) VALUES (?, '100', 'IKON', 4, 2500, 2000)",
                 (b2b_card,))
    conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) VALUES (?, 'buyer', ?, 'delivery', 'ул. Пример, 1')",
                 (b2b_card, NOW))
    conn.commit()
    ids["b2b_card"] = b2b_card
    from tires_sync import b2b_groups
    ids["company"] = b2b_groups.create_company(conn, {"name": "Сеть Пример"}, NOW, "owner")    # «B2B → Компании» (2026-12-25)
    b2b_groups.join(conn, "buyer", ids["company"], NOW, "owner")
    conn.commit()
    b2b_money.deposit(conn, "buyer", {"amount": "5000"}, NOW, "owner", TODAY)
    lead, _ = b2b_clients.add_lead(conn, {"site_id": "s1", "name": "Пётр", "phone": "+79001112233", "address": "ул. 1", "formats": [],
                                          "comment": "", "created_at": NOW}, NOW)
    ids["lead"] = lead
    import test_b2b_program
    b2b_program.save_settings(conn, test_b2b_program.FORM_ON, NOW, "owner")
    b2b_program.set_models(conn, "buyer", {"sells": "1", "hands": "1"}, NOW, "owner")
    referral = b2b_referral.add(conn, "buyer", {"name": "Сергей", "phone": "+7 900 123-45-67", "need": "зимние R16"}, NOW)
    b2b_referral.add(conn, "buyer", {"name": "Олег", "phone": "+7 900 123-45-68", "need": "летние R17"}, NOW)
    b2b_referral.make_order(conn, referral, "owner", NOW)
    b2b_methods.save(conn, "buyer", {"issues": "1", "fee": "100"}, TODAY, NOW, "owner")
    from tires_sync import b2b_kpi                                    # «Программы (KPI)» (2026-12-25): a program acting now
    ids["kpi"] = b2b_kpi.create(conn, {"name": "Объём", "on": "1", "period": "month", "who": "all", "c_tyres": "4", "mode": "all",
                                       "method": "bonus", "bonus_kind": "fix", "bonus": "500", "accrue": "office"}, TODAY, NOW, "owner")
    conn.commit()

    # --- a delivery and the driver's expense -------------------------------------------------------------------------------------
    moving = ids["orders"]["едет на точку"]
    conn.execute("UPDATE order_card SET delivery_date = ? WHERE id = ?", (TODAY, moving))
    conn.commit()
    delivery.assign(conn, [moving], "drv1", TODAY, NOW, "owner", TODAY)
    delivery.add_expense(conn, "drv1", "parking", "500", "own", "", TODAY, NOW, "drv1", "owner")
    conn.commit()
    row = conn.execute("SELECT id FROM delivery WHERE order_id = ? AND removed_at = ''", (moving,)).fetchone()
    ids["delivery"] = row[0] if row else None

    # --- tasks, alerts, team chat, messenger, bot dialog, reviews, inquiry --------------------------------------------------------
    tasks.add(conn, kind="callback", title="Перезвонить", due_at=NOW[:16], note="", now=NOW, author="owner", order_id=card)
    orders.add_event(conn, card, NOW, "system", "refused", "Тест", "red")
    ids["event"] = conn.execute("SELECT max(id) FROM order_event").fetchone()[0]
    conn.commit()
    group = team_chat.create_group(conn, "Склад", ["partner1", "point1", "office1"], False, "owner", "owner", NOW)
    team_chat.send(conn, group, "owner", "фото", "owner", NOW, filename="a.png", data=PNG)
    ids["team"] = group
    ids["team_file"] = _file_of(conn, group)
    from tires_sync import panel_news
    people = panel_news.audience(conn)                             # «Новости для панелей»: lasting now, for everybody
    ids["news"] = panel_news.create(conn, {"title": "Новость", "subtitle": "", "body": "Текст", "date_from": "2020-01-01", "date_to": "2099-01-01",
                                           "targets": [("all", 0, "")]}, people, NOW, "owner")
    point_chat = messenger.point_chat(conn, pid, NOW)
    messenger.send(conn, point_chat, "point1", "them", "фото", NOW, filename="a.png", data=PNG)
    messenger.send(conn, point_chat, "owner", "office", "ответ", NOW)
    ids["msgr"] = point_chat["id"]
    ids["msgr_file"] = _file_of(conn, point_chat["id"])
    shop_chat = messenger.client_chat(conn, "buyer", NOW)
    messenger.send(conn, shop_chat, "buyer", "them", "фото", NOW, filename="b.png", data=PNG)
    ids["shop_file"] = _file_of(conn, shop_chat["id"])
    ids["bot"] = conn.execute("INSERT INTO bot_dialog (transport, chat_id, created_at, updated_at) VALUES ('telegram', '77', ?, ?)",
                              (NOW, NOW)).lastrowid
    yandex_reviews.add(conn, {"point_id": str(pid), "author": "Ольга", "score": "4", "day": "2026-12-06", "text": "Хорошо",
                              "url": "https://example.com/r/1"}, NOW, "owner")
    client_row = conn.execute("SELECT id FROM client ORDER BY id LIMIT 1").fetchone()
    ids["client"] = client_row[0] if client_row else None
    if ids["client"]:
        clients.save(conn, ids["client"], "Иван", "любит IKON", NOW, "owner", car={"brand": "Kia", "model": "Rio", "year": "2017"})
        inquiry.on_inbound(conn, ids["client"], NOW, NOW)
    field = custom_fields.save_field(conn, None, entity="order", name="Статус звонка", kind="list", options="Да\nНет", now=NOW, author="owner")
    custom_fields.save_values(conn, "order", card, {field: "Нет"}, NOW, "owner")
    conn.commit()

    # --- KM, a return act, a receipt, a label, a purchase alert, a photo set, tiktak, a draft, a channel ---------------------------
    import test_km_files
    ids["km_file"] = km_files.upload(conn, test_km_files.mim([("IKON 205/55/16", "Склад Бета", 4)]), "m.xlsx", TODAY, "",
                                     NOW_DT.date(), NOW, "owner")
    conn.execute("UPDATE order_card SET codes_written_off_at = ? WHERE id = ?", (TODAY, done))
    ids["act"], _ = oth_return_act.save(conn, pid, "2026-12-05", "act.pdf", PDF, NOW, "owner")
    from tires_sync import supplier_returns                         # «Работа с поставщиком → Возвраты»: a draft and a letter of a point
    back = supplier_returns.rows(conn, TODAY)
    ids["return_draft"] = next(filter(None, (supplier_returns.make_draft(conn, back, r["point_id"], NOW, "owner") for r in back
                                             if r["point_id"] and r["state"] == supplier_returns.WAIT)), None)
    letter = conn.execute("INSERT INTO supplier_mail (created_at, author, template, to_addr, subject, body, status, sent_at) VALUES "
                          "(?, 'owner', 'returns', 'manager@example.com', 'Возвраты', 'Текст', 'sent', ?)", (NOW, NOW)).lastrowid
    for r in back[:2]:
        conn.execute("INSERT INTO supplier_mail_link (mail_id, order_id) VALUES (?, ?)", (letter, r["card"]["id"]))
    ids["receipt"] = conn.execute("INSERT INTO order_receipt (order_id, token, title, total, chat_row, image, pdf, made_at, made_by) "
                                  "VALUES (?, 't1', 'Товарный чек', 1000, NULL, ?, ?, ?, 'owner')", (card, b"\xff\xd8jpg", PDF, NOW)).lastrowid
    ids["label"] = conn.execute("INSERT INTO order_label (order_id, name, size, data, uploaded_at, uploaded_by) VALUES (?, 'labels.pdf', ?, ?, ?, "
                                "'owner')", (card, len(PDF), PDF, NOW)).lastrowid
    ids["purchase"] = conn.execute("INSERT INTO purchase_alert (at, first_change, last_change, total, head, data) VALUES (?, 1, 1, 1, 'Закупка', "
                                   "'[]')", (NOW,)).lastrowid
    conn.execute("INSERT INTO photo_set (key, state, rank, brand_name, model_name, ref_url) VALUES ('k', 'needed', 1, 'IKON', 'Test Model', "
                 "'https://example.com/a.jpg')")
    for at, present in (("2026-12-16T22:00:00", 40), ("2026-12-17T01:00:00", 55)):        # «История → Каталог»: probes of two days
        conn.execute("INSERT INTO catalog_probe (at, source, items, published, present, absent, low, waiting) VALUES (?, 'cycle', 120, 80, ?, 5, 3, 2)",
                     (at, present))
    ids["photo_set"] = conn.execute("SELECT rowid FROM photo_set WHERE key = 'k'").fetchone()[0]
    ids["tiktak"] = tiktak.save(conn, None, name="Тест", trigger={"kind": "enter", "stages": [stage["talk"]]}, conds={},
                                actions=[{"kind": "tag_add", "tag": "Новый"}], now=NOW, who="owner")
    ids["draft"] = create_draft(conn, {"overrides": {"1:999": "on"}}, NOW)
    ids["channel"] = channels.add_extra(conn, "custom", "Дром", NOW, "owner")
    conn.execute("INSERT OR IGNORE INTO seen_brand (brand_key, first_run) VALUES ('NORDMAN', 1), ('KUMHO', 1)")
    channels.set_own(conn, "site", {("NORDMAN", "winter"): (12.0, 14.0, True)}, NOW, "owner")      # «Свои бренды»: rows, a brand
    channels.set_pending(conn, "ch:%d" % ids["channel"], {"KUMHO"}, NOW, "owner")                     # waiting, another channel's block
    conn.execute("UPDATE account SET feed_enabled = 1 WHERE id = ?", (account,))
    conn.execute("INSERT INTO avito_ad (account_id, avito_id, ad_id, title, seen_at) VALUES (?, 4242, '100', 'IKON', ?)", (account, TODAY))
    conn.commit()
    from test_calls import FakeClient as FakeCalls, call
    calls.sync_account(conn, FakeCalls([[call(1, at="2026-12-17T10:00:00+03:00")]]), account, NOW, lambda s: None)
    calls.fetch_records(conn, FakeCalls(records={1: b"ID3-main"}), account, Path(app.config["DB_PATH"]).resolve().parent / "calls", NOW,
                        lambda s: None)
    ids["call"] = {r["call_id"]: r["id"] for r in calls.list_calls(conn)}.get(1)
    ids["ledger_file"] = finance_ledger.save_file(conn, "чек.png", PNG, NOW, "owner")
    from tires_sync.panel import client_catalog
    ids["shop_photo"] = client_catalog.photo_token("test-secret", "100")
    conn.commit()
    import test_avito_reviews
    from tires_sync import avito_reviews, review_ask
    avito_reviews.sync_account(conn, test_avito_reviews.FakeRatings([test_avito_reviews.raw(1), test_avito_reviews.raw(2, score=2, answer="Спасибо")]),
                               account, NOW)
    review_ask.ask(conn, [done], None, NOW, "owner")
    conn.commit()
    # the wheels of the supplier (the B2B catalog of discs, «Диски» of «Товар»)
    from test_webmim_wheels import wheel
    from tires_sync.fetcher import wheel_snapshot_path
    from tires_sync.settings_store import active_settings
    territory = connections.supplier_territory(conn, 1, active_settings(conn))
    wheel_snapshot_path(app.config["UNLOAD_PATH"]).write_text("<CATALOG>" + wheel("41", territory=territory, stock="4", price="1000") + "</CATALOG>",
                                                              encoding="utf-8")
    # what a person does with the panel's own forms: a prepayment of an order, a favourite
    from panel_helpers import login, post
    owner = app.test_client()
    tok = login(owner)
    r = post(owner, "/orders/%d/save" % ids["orders"]["в работе"], tok, prepay="1", prepay_amount="1500", prepay_opts="1", prepay_way="card",
             prepay_receiver="owner", prepay_partial="1")
    assert r.status_code == 302, r.status_code
    import test_supplier_sale                                       # «Распродажа» of the supplier: preview, then apply
    page = post(owner, "/prices/sale/preview", tok, until_stock="1", text=test_supplier_sale.LIST, valid_from=TODAY, goods_2="100").get_data(as_text=True)
    plan = re.search(r'name="plan" value="([0-9a-f]+)"', page)
    assert plan, page[:500]
    assert post(owner, "/prices/sale/apply", tok, until_stock="1", text=test_supplier_sale.LIST, valid_from=TODAY, goods_2="100",
                plan=plan.group(1)).status_code in (200, 302)
    assert owner.post("/favorites", data={"csrf": tok, "do": "add", "key": "chats", "next": "/chats"}).status_code in (200, 302)
    _last_steps(app, conn, ids)


def _file_of(conn, chat_id):
    return conn.execute("SELECT max(file_id) FROM team_message WHERE chat_id = ?", (chat_id,)).fetchone()[0]


def _last_steps(app, conn, ids):
    """What closes days (a closed report, a closed period of the split): last, a closed period refuses later writes in its days."""
    from tires_sync import finance_file as ff, order_bulk, orders, period_report as pr
    import test_finance_file
    rows = test_finance_file.rows_of(conn, [test_finance_file.line("2026-12-02", "M-A", 4, 100, 200, "Точка Один", "Выполнено", "Р")])
    ids["calc"] = ff.save(conn, "Декабрь", rows, ff.calculate(conn, rows, "", "", [], False), [], False, NOW, "owner")
    conn.commit()
    # «Закрыть разом» of one order to «Отмена» — its undo page
    from panel_helpers import login, post
    owner = app.test_client()
    tok = login(owner)
    cancel = next(s["id"] for s in orders.list_stages(conn) if s["code"] == "cancel")
    victim = ids["orders"]["новый"]
    sign = order_bulk.check(conn, [victim], cancel, "x")["sign"]
    post(owner, "/orders/bulk/run", tok, ids=str(victim), to=str(cancel), reason="x", expected=sign)
    ids["bulk"] = order_bulk.runs(conn)[0]["id"]
    from tires_sync import money_refund                              # the cancelled order had «Получено на карту»: «Вернули клиенту»
    money_refund.add_refund(conn, victim, "owner", "2026-12-16", "500", False, "", NOW, "owner", TODAY)
    conn.commit()
    # a closed report of the first week of December (a closed period of the profit split with it)
    for issue in pr.issues(conn, "2026-12-01", "2026-12-07"):
        pr.set_done(conn, issue["key"], issue["title"], True, NOW, "owner")
    conn.commit()
    ids["report"] = pr.close(conn, "custom", "2026-12-01", "2026-12-07", NOW, "owner")
    conn.commit()
    ids["period"] = pr.get(conn, ids["report"])["period_id"]


# --------------------------------------------------------------------------------------------------------------------------------------
# the addresses
# --------------------------------------------------------------------------------------------------------------------------------------

def _value(endpoint: str, arg: str, ids: dict):
    """The real value of a parameter of an address; None — nothing to put there (the address is listed as not opened)."""
    by_endpoint = {
        ("b2b_lead_page", "request_id"): ids["lead"],
        ("shop_order_page", "order_id"): ids["b2b_card"],
        ("b2b_company_page", "company_id"): ids["company"],
        ("order_receipt_kept", "receipt_id"): ids["receipt"], ("order_receipt_kept", "kind"): "jpg",
        ("order_label_file", "label_id"): ids["label"],
        ("orders_km_file_page", "file_id"): ids["km_file"], ("orders_km_edited_page", "file_id"): ids["km_file"],
        ("orders_km_file_mail_page", "file_id"): ids["km_file"],
        ("supplier_returns_draft_page", "draft_id"): ids["return_draft"],
        ("msgr_file", "file_id"): ids.get("msgr_file"), ("mypoint_msgr_file", "file_id"): ids.get("msgr_file"),
        ("shop_msgr_file", "file_id"): ids["shop_file"], ("team_file", "file_id"): ids["team_file"],
        ("finance_ledger_file", "file_id"): ids["ledger_file"], ("shop_photo", "token"): ids["shop_photo"],
        ("shop_wheels_photo", "token"): ids["shop_photo"],
        ("team_news_card", "news_id"): ids["news"], ("team_news_edit", "news_id"): ids["news"], ("team_news_report_export", "news_id"): ids["news"],
        ("team_chat_page", "chat_id"): ids["team"], ("team_messages", "chat_id"): ids["team"],
        ("finance_split_import_open", "batch_id"): ids["batch"],
        ("economics_ads_bid", "avito_id"): 4242, ("ads_bid_page", "avito_id"): 4242,
        ("settings_channel_page", "key"): "ch-%s" % ids["channel"],
        ("settings_section", "section"): "money",
        ("connections_webmim_page", "supplier_id"): 1,
        ("tiktak_form", "auto_id"): ids["tiktak"],
        ("b2b_kpi_program_page", "pid"): ids["kpi"],
        ("settings_role_page", "role_id"): ids["office_role"],
        ("settings_user_perms_page", "login"): "office2",
        ("users_card", "login"): "office2",
    }
    if (endpoint, arg) in by_endpoint:
        return by_endpoint[(endpoint, arg)]
    generic = {
        "card_id": ids["card"], "account_id": ids["account"], "event_id": ids["event"], "chat_row": ids["chat"], "client_id": ids["client"],
        "login": "buyer", "goods_id": "100", "gid": "41", "draft_id": ids["draft"], "delivery_id": ids["delivery"], "chat_id": ids.get("msgr"),
        "dialog_id": ids["bot"], "act_id": ids["act"], "alert_id": ids["purchase"], "set_id": ids["photo_set"],
        "call_row": ids.get("call"), "report_id": ids["report"], "period_id": ids["period"], "calc_id": ids["calc"], "audit_id": ids["bulk"], "file_id": None, "token": None, "name": None,
    }
    return generic.get(arg)


def addresses(app, ids):
    """[(address, endpoint)] of every GET page with its parameters filled, the extra tabs and views; {rule: why} of the ones not opened."""
    out, skipped = [], {}
    for rule in sorted(app.url_map.iter_rules(), key=lambda r: r.rule):
        if "GET" not in rule.methods:
            continue
        why = SKIP_ENDPOINTS.get(rule.endpoint) or next((w for p, w in SKIP_PREFIXES.items() if rule.rule.startswith(p)), None)
        if why is None and rule.rule.endswith(SKIP_SUFFIXES):
            why = "a file, not a page"
        if why:
            skipped[rule.rule] = why
            continue
        values = {arg: _value(rule.endpoint, arg, ids) for arg in rule.arguments}
        missing = [arg for arg, v in values.items() if v is None]
        if missing:
            skipped[rule.rule] = "no record for %s" % ", ".join(missing)
            continue
        path = rule.rule
        for arg, v in values.items():
            path = re.sub(r"<(?:[^:<>]+:)?%s>" % arg, str(v), path)
        out.append((path, rule.endpoint))
    card, client = ids["card"], ids["client"]
    extra = ["/orders?view=list", "/orders?v=list"] + ["/orders/%d?tab=%s" % (card, t) for t in ("items", "wants", "money", "intercity", "webmim")]
    extra += ["/finance/dds?g=week", "/finance/dds?v=report", "/finance/dds?v=opens", "/finance/dds?from=2026-12-01&to=2026-12-31",
              "/finance/money/dds?v=opens", "/finance/money/dds?v=opens&from=2026-12-01&to=2026-12-31",
              "/finance/money/dds?g=week", "/finance/money/dds?v=report", "/finance/money?step=week", "/finance/money?from=2026-12-01&to=2026-12-31",
              "/finance/ledger?from=2026-12-01&to=2026-12-31",
              "/economics/sales?g=week", "/economics/sales?g=month", "/economics/sales?p=30",
              "/calendar?view=week", "/calendar?view=day&day=" + TODAY,
              "/tasks?tab=all", "/tasks?tab=by_me", "/tasks?view=done",
              "/reviews?tab=ask", "/reviews?tab=settings", "/reviews?src=yandex", "/reviews?tab=ask&list=done",
              "/users?tab=points", "/users?tab=clients", "/users?tab=drivers", "/users?tab=invites",
              "/users/u/office2?tab=rights", "/users/u/office2?tab=journal", "/users/u/office2?tab=logins",
              "/handovers?tab=work", "/handovers?tab=closed", "/handovers?tab=all",
              "/orders/km?tab=queue", "/orders/km?tab=done", "/orders/km?tab=unreal", "/orders/km?tab=files", "/orders/km?tab=schedule",
              "/oth?tab=returned", "/oth?tab=agree", "/oth?tab=return", "/supplier/returns?st=wait", "/supplier/returns?st=taken",
              "/supplier/mail?st=error",
              "/my-point?tab=here", "/my-point?tab=oth", "/my-point?tab=agree", "/my-point?tab=return", "/my-point/notices?tab=others",
              "/history/points?period=week", "/points/payouts?tab=waiting", "/points/payouts?tab=history", "/points/payouts?tab=adjust",
              "/points/payouts?tab=cash", "/points/payouts?from=2026-12-01&to=2026-12-31",
              "/shop?v=tiles", "/shop/issue?tab=here", "/shop/issue?tab=issued", "/shop/issue?tab=oth", "/shop/issue?tab=return",
              "/photos/review?tab=approved", "/photos/review?tab=decision", "/photos/review?tab=queue", "/photos/review?tab=models&show=todo",
              "/orders/settings/tiktak?tab=journal", "/whats-new?tab=tour", "/b2b/analytics?g=week", "/b2b/c/buyer/orders?g=week",
              "/settings/channels/site?tab=terms", "/settings/channels/b2b?tab=terms",
              "/settings/channels/avito-%d?tab=export" % ids["account"], "/settings/channels/avito-%d?tab=brands" % ids["account"],
              "/settings/channels/ch-%d?tab=feed" % ids["channel"], "/settings/channels/ch-%d?tab=history" % ids["channel"],
              "/settings/channels/site?tab=brands", "/settings/channels/site?tab=history", "/settings/channels/ch-%d?tab=brands" % ids["channel"]]
    extra += ["/settings/section/%s" % s for s in ("sales", "orders", "goods", "stock", "team")]
    extra += ["/orders?p=%d" % ids["point"], "/orders?q=Клиент", "/orders?v=list&q=500101", "/search?q=Клиент", "/search?q=500101",
              "/clients?q=Иван", "/chats?q=Покупатель", "/reviews?view=bad", "/reviews?view=noans", "/economics/ads?l=1",
              "/stock?point=%d" % ids["point"], "/catalog/wheels", "/orders/%d?tab=main" % card, "/users/u/office2?tab=profile",
              "/finance/money/dds?g=month", "/finance/money/dds?v=report&from=2026-12-01&to=2026-12-31"]
    if client:
        extra.append("/clients/%d" % client)
    for card_id in ids["orders"].values():                         # the card of an order in every stage
        extra.append("/orders/%d" % card_id)
    out += [(u, "") for u in extra]
    return out, skipped


# --------------------------------------------------------------------------------------------------------------------------------------
# the roles
# --------------------------------------------------------------------------------------------------------------------------------------

ROLES = ["owner", "partner", "chats", "viewer", "office", "point", "driver", "client", "as_point", "as_client", "as_driver"]
LOGIN_OF = {"partner": "partner1", "chats": "office1", "viewer": "viewer1", "office": "office2", "point": "point1", "driver": "drv1",
            "client": "buyer"}


def client_of(app, role, ids):
    from panel_helpers import login
    c = app.test_client()
    if role == "owner" or role.startswith("as_"):
        login(c)
        if role.startswith("as_"):
            value = {"as_point": ids["point"], "as_client": "buyer", "as_driver": "drv1"}[role]
            with c.session_transaction() as session:
                session[role] = value
            assert _acting(c) == role[3:], role                        # the mode is entered, not the owner going on as himself
        return c
    login_name = LOGIN_OF[role]
    conn = store.connect(app.config["DB_PATH"])
    epoch = store.get_session_epoch(conn, login_name)
    conn.close()
    with c.session_transaction() as session:
        session.update(user=login_name, epoch=epoch, csrf="tok")
    return c


class NoNetwork(Exception):
    pass


def _refuse(*args, **kwargs):
    raise NoNetwork("the crawl does not go to the network")


def _block_network(patch):
    """The crawl reaches nothing outside: a page that would call Avito, MIM, Telegram ... meets an error here (and must not fall with it)."""
    import socket
    patch.setattr(socket.socket, "connect", _refuse)
    patch.setattr(socket, "create_connection", _refuse)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    _block_network(monkeypatch)


def _acting(c) -> str:
    """Whom the session works as now («point» / «client» / «driver», "" — oneself): the answer of the panel itself, by its bar."""
    from flask import session as flask_session
    from tires_sync.panel import common
    with c.application.test_request_context("/"):
        with c.session_transaction() as kept:
            flask_session.update(kept)
        common.get_conn()
        return common.current_user()["acting"]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:                     # the base is built without the network too
        patch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")
        _block_network(patch)
        built = build_world(tmp_path_factory.mktemp("crawl"))
    yield built


METHOD_ON_PAGE = re.compile(r"&lt;(?:built-in method|bound method|function) |<(?:built-in method|bound method) ")


def crawl(app, client, pages):
    """[what fell] and how many pages answered 200."""
    broken, opened = [], 0
    for url, endpoint in pages:
        try:
            r = client.get(url)
            hops = 0
            while r.status_code in (301, 302, 303) and hops < 3:          # an old address or a view sends on: the page it lands on too
                where = r.headers.get("Location", "")
                where = where[len("http://localhost"):] if where.startswith("http://localhost") else where
                if not where.startswith("/") or where.startswith("//") or where.startswith(("/login", "/logout")):
                    break
                url, hops = where.split("#")[0], hops + 1
                r = client.get(url)
        except Exception:                                          # TESTING: the error of the view comes up here
            broken.append("%s [%s]\n%s" % (url, endpoint, traceback.format_exc(limit=-3)))
            continue
        if r.status_code >= 500:
            broken.append("%s [%s] → %d" % (url, endpoint, r.status_code))
        elif r.status_code == 200 and (r.mimetype or "").startswith("text/html"):
            opened += 1
            found = METHOD_ON_PAGE.search(r.get_data(as_text=True))
            if found:
                broken.append("%s [%s]: a Python method on the page: %s" % (url, endpoint, found.group(0)))
    return broken, opened


# at least so many pages open (200) for the role: the session is real, the crawl is not a row of redirects to «Вход»
OPENED_AT_LEAST = {"owner": 250, "partner": 150, "office": 150, "chats": 60, "viewer": 60, "point": 25, "as_point": 25, "driver": 4,
                   "as_driver": 4, "client": 15, "as_client": 15}


@pytest.mark.parametrize("role", ROLES)
def test_no_page_answers_500(world, role):
    app, ids = world
    pages, _skipped = addresses(app, ids)
    broken, opened = crawl(app, client_of(app, role, ids), pages)
    assert not broken, "role %s:\n" % role + "\n\n".join(broken)
    assert opened >= OPENED_AT_LEAST[role], (role, opened)


def test_the_crawl_opens_almost_every_page(world):
    """Every GET address is opened or listed with the reason it is not: a new page with a parameter gets its id here."""
    app, ids = world
    pages, skipped = addresses(app, ids)
    no_record = sorted(rule for rule, why in skipped.items() if why.startswith("no record"))
    assert len(pages) > 250, len(pages)
    assert not no_record, no_record
