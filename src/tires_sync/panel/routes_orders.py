"""«Заказы»: the board, the list, a new order and moving cards."""
from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import time
from datetime import date, timedelta
from typing import Optional
from urllib.parse import urlencode

from flask import abort, flash, jsonify, redirect, render_template, request, session

from ..amounts import parse_amount
from ..avito import AvitoClient
from ..secretbox import SecretKeyError
from ..transport import urllib_transport
from .. import order_arrive, order_partial as order_partial_store
from .. import order_channel
from .. import message_texts, onboarding_texts, order_autosend, order_bulk, order_chain, order_cleanup, order_intercity, order_merge as order_merge_store, order_notes, order_notify, order_oth, oth_sale, oth_storage, oth_swap, point_arrival, point_log, user_prefs
from .. import chat_deals as deals, chats as chats_store, connections, economics, order_alerts, order_supplier, order_offers, order_placed, order_report, order_search, order_sheet, order_wait, orders_export, point_payouts, users as panel_users, order_engine as engine, order_manager as manager, order_points as points, order_rules as rules, order_templates as templates, orders, orders_list, sales as sales_store, terms as terms_store, trash, vk_point_fix, vk_send, webmim_cabinet, webmim_create, webmim_match
from .. import point_cash, webmim_orders
from . import economics_view, export_view, service
from .common import author, can, can_post, current_user, get_conn, has_right, sees, login_required, now, now_iso, own_point, point_account, safe_path
from .routes_design import office_new, office_page
from .routes_main import context

log = logging.getLogger(__name__)
MONEY_PAGE = "/orders/settings/money"                # «Настройки заказов › Расчёты»: «Ставки» and «Подписи долей» (п. 28 of the audit, 2026-11-08)


AUTOSAVED = ("client_name", "client_phone", "point_id", "deal_kind", "responsible", "delivery_date")     # saved by themselves on change (order_autosave;
# the date: the owner 2026-11-11, «Оформить в MIM» takes the stored one)
ORDER_PARTS = ("items", "wants", "money", "intercity", "webmim")        # the parts of the order page a form comes back to (old links name them as ?tab=)


def local_now():
    """Moscow time; the panel clock is UTC."""
    return now() + timedelta(hours=3)


TWIN_TEXT = "Заказ №%d этому клиенту создан только что: открыт он, второй не создан. Нужен ещё один отдельный заказ: нажмите кнопку через минуту."


def local_iso() -> str:
    return local_now().isoformat(timespec="seconds")


def prepay_new_apply(conn, card_id: int, whole: bool, way: str = "", receiver: str = "") -> None:
    """A new order made with «Предоплата» ticked (the owner 2026-12-14: a prepayment is whole unless «Частичная оплата» is ticked): whole —
    the sum = the sum of the order, kept following it; partial — the typed sum stays. The way and the receiver are chosen in the new
    order's window (obligatory since 2026-12-15)."""
    from flask import current_app
    from .. import finance_recipients, order_prepay
    try:
        main = current_app.config["AUTHOR"]
        said = order_prepay.apply(conn, card_id, {"prepay_partial": "" if whole else "1", "prepay_way": way, "prepay_receiver": receiver},
                                  local_iso(), author(), local_now().date().isoformat(),
                                  {o["login"] for o in finance_recipients.choices(conn, main)}, finance_recipients.label_fn(conn, main),
                                  require_way=True)
        if said:
            flash(said, "ok")
    except (orders.OrderError, ValueError) as err:
        conn.rollback()                                                   # the guessed sum is no partial prepayment: the tick is taken off
        orders.update_card(conn, card_id, {"prepay": "", "prepay_amount": "0"}, local_iso(), author())
        flash("Заказ создан, предоплата не отмечена: %s Отметьте её в карточке." % err, "error")


def _float(value) -> float:
    """A price or pieces of the new order's rows for a guess of its sum: 0 when there is none."""
    try:
        return float(str(value).replace(",", ".").replace(" ", "")) if value not in (None, "") else 0.0
    except ValueError:
        return 0.0


def prepay_follow(conn, card_id: int) -> None:
    """The positions of an order changed by a person: a whole prepayment follows the sum of the order (order_prepay.follow, the owner
    2026-12-14), with its row of «Получено на карту» / its payment from the balance. A refusal is a message; the positions stay."""
    from flask import current_app
    from .. import finance_recipients, order_prepay
    try:
        main = current_app.config["AUTHOR"]
        said = order_prepay.follow(conn, card_id, local_iso(), author(), local_now().date().isoformat(),
                                   {o["login"] for o in finance_recipients.choices(conn, main)}, finance_recipients.label_fn(conn, main))
        if said:
            flash(said, "ok")
    except (orders.OrderError, ValueError) as err:                        # finance.FinanceError, b2b_money.MoneyError: a text for the person
        conn.rollback()
        flash("Предоплата не пересчитана: %s" % err, "error")


def from_panel() -> bool:
    """A page opened by GET that also does something («взяли в работу», «просмотрено», the journal of listening) does it only when it is
    opened inside the panel or directly (the address bar, a link from an app): Sec-Fetch-Site «same-origin» or «none», or no such header
    (an old browser). Sent from another site, the page is shown and nothing is done (хвост З20)."""
    return request.headers.get("Sec-Fetch-Site", "none").strip().lower() in ("same-origin", "none")


WAIT_FROM = ("new", "talk")              # «Поставить в ожидание» of the card: from the first stages only (before the order is placed)
WISH_SEASONS = (("зим", "winter"), ("лет", "summer"), ("всесезон", "all"))


def match_url(card: dict) -> str:
    """«Подходящие варианты» of an order on «Ожидает наличие» (the owner 2026-11-26): the catalog's own search (/catalog) for the sizes of
    «Что нужно клиенту» and those written in the wishes, the season when every line or the words name one, a brand when no size is known.
    Only a search: nothing goes to the client. "" when the order waits for nothing the catalog can look for."""
    if card["stage"]["code"] != "wait":
        return ""
    from .client_catalog import parse_sizes
    wish = str(card.get("wait_wish") or "")
    lines = card.get("wants") or []
    sizes = ["%d/%dR%d" % (w["width"], w["profile"], w["radius"]) for w in lines if w.get("width") and w.get("profile") and w.get("radius")]
    sizes += ["%d/%dR%d" % s for s in parse_sizes(wish)[0]]
    sizes = list(dict.fromkeys(sizes))
    seasons = {w["season"] for w in lines if w.get("season")} or {code for word, code in WISH_SEASONS if word in wish.lower()}
    args = {}
    if sizes:
        args["size"] = " ".join(sizes)
    elif lines and lines[0].get("brand"):
        args["q"] = " ".join(x for x in (lines[0]["brand"], lines[0].get("model") or "") if x)
    if len(seasons) == 1 and next(iter(seasons)) in ("winter", "summer", "all"):
        args["s"] = next(iter(seasons))
    return "/catalog?" + urlencode(args) if args else ""


def error_kind(conn, fields: dict, err=None) -> str:
    """The flash category of a refused order form: «field:<name>» for the first field that its own check refuses (the message goes under
    that field, docs/design.md §4), else «error» (a banner at the top)."""
    for key, value in fields.items():
        if key not in orders.EDITABLE:
            continue
        try:
            orders._clean(key, value, conn)
        except orders.OrderError:
            return "field:" + key
        except Exception:
            continue
    if err is not None and str(err) == orders.PREPAY_NEEDS_SUM:          # «Предоплата» ticked without its sum: the message under the sum
        return "field:prepay_amount"
    return "error"


def _delete_arrived(conn, card_id) -> str:
    """The warning of «Удалить заказ…» for an order whose tyres came to a point (the owner 2026-11-28); "" otherwise."""
    text = trash.arrived_text(trash.arrived_info(conn, card_id))
    if text and (current_user().get("role") or "") not in trash.ADMINS:
        text += " " + trash.ARRIVED_ONLY_ADMIN
    return text


def _int(value):
    text = str(value or "").strip()
    return int(text) if text.isascii() and text.isdigit() else None


def _ajax() -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def _responsible_options(app, conn, current: str = "") -> list:
    """Who can answer for an order: the owner and the panel users (and a name already on the card, so that it is not lost)."""
    logins = [app.config["AUTHOR"]] + [u["login"] for u in panel_users.list_users(conn) if u["role"] not in ("client", "driver")]     # a client, a driver are not staff
    if current and current not in logins:
        logins.append(current)
    return [{"login": login, "label": panel_users.person_name(conn, login, app.config["AUTHOR"])}
            for login in dict.fromkeys(logins)]


def _chain_staff(app, conn) -> dict:
    """For «Новый заказ этому клиенту»: who may answer for an order, and the panel's admin to name when the responsible of the earlier
    order was deleted (the owner 2026-11-20): the one active panel user of the role «Владелец»; none or several: the main login."""
    owners = [u["login"] for u in panel_users.list_users(conn) if u["active"] and u["role"] == "owner"]
    return {"staff": {o["login"] for o in _responsible_options(app, conn)}, "admin": owners[0] if len(owners) == 1 else app.config["AUTHOR"]}


def check_responsible(app, conn, login, current: str = "") -> None:
    """The person sent as responsible (or on duty) must be one of the list the form offers (the owner, the staff, the one already set):
    a forged POST never names a client (a buyer) or anybody else. Empty is «nobody»."""
    login = str(login or "").strip()
    if login and login not in {o["login"] for o in _responsible_options(app, conn, current)}:
        raise orders.OrderError("Ответственный: выберите из списка сотрудников.")


SEND_ALL_SECONDS = 15                              # «Отправить все»: a next message starts only this soon after the press, so a press is at
                                                   # most 15 s + one send (gunicorn and nginx cut a request at 120 s; one send alone as before)
MAX_NEW_ROWS = 20                                  # positions in the window of a new order; more are added in the card


POINT_SALE_FIELDS = ("client_name", "client_phone", "delivery_date", "comment")     # what the point edits in its own sale (the owner 2026-10-30)
# A manager of a point never sees WebMIM (the owner 2026-10-30): the deal kinds without the word, the journal without its records.
POINT_DEAL_KINDS = {"webmim": "Наш заказ (перемещение)", "stock": "Из наличия точки"}
POINT_NO_WEBMIM = re.compile(r"WebMIM|\bMIM\b|\bМИМ\b")       # whole words: never «мимо», «Мимоза» of a client (review)


POINT_SYSTEM = "система"                                          # the author a point reads instead of «после оформления в WebMIM» (order_placed)


def point_no_webmim(row: dict) -> bool:
    """A record of the journal or a row of the alerts about WebMIM: never the point's (the owner 2026-10-30)."""
    return row.get("kind") == "webmim" or bool(POINT_NO_WEBMIM.search(str(row.get("text") or "")))


def placed_kind(line: str) -> str:
    """How a line of order_placed.on_placed is shown after «Заказать в МИМ»: sent — green; a point in the panel or a merged order already told
    — grey information; anything else (not sent, data lacking) — red."""
    if " отправлено «" in line and "не отправлено" not in line:
        return "ok"
    return "info" if order_placed.IN_PANEL in line or line == order_placed.MERGED else "error"


def _known_tags(conn) -> list:
    """The tags already on orders, the most used first: the suggestions of the tag field of the order window."""
    count = {}
    for (text,) in conn.execute("SELECT tags FROM order_card WHERE tags != ''"):
        for tag in orders.tag_list(text):
            count[tag] = count.get(tag, 0) + 1
    return sorted(count, key=lambda t: (-count[t], t.lower()))[:50]


def _price_text(value) -> str:
    """A price for a field: 1234.5 → «1234.5», 5875.0 → «5875» (kopeks are kept, as in the position form of the card)."""
    return ("%.2f" % float(value)).rstrip("0").rstrip(".")


def _new_rows(form) -> list:
    """The positions of the window of a new order, one per row: the code chosen in the list, the text, pieces and the price for one
    (empty = the panel's). A row without a code and without a text is the empty field of the window: skipped."""
    names = ("item_goods_id", "item_query", "item_qty", "item_sale_unit", "item_sale_auto")
    lists = [form.getlist(name) for name in names]
    rows = []
    for i in range(max(len(values) for values in lists)):
        code, text, qty, price, auto = (values[i].strip() if i < len(values) else "" for values in lists)
        if code or text:
            rows.append({"goods_id": code, "query": text, "name": text, "qty": qty or "1", "sale_unit": price, "sale_auto": auto})
    return rows


def _amount_field(amount) -> str:
    """A sum for a field of the window: «16000», «1500.5»; empty when there is none."""
    return ("%.2f" % float(amount)).rstrip("0").rstrip(".") if amount and float(amount) > 0 else ""


def _return_amount(values: dict, money: dict, items: list, typed) -> dict:
    """«Сумма возврата» (the owner 2026-10-26): an empty sum is suggested by the kind, a return to the supplier with the purchase as
    written in the order (each position's price × qty, the «Закупка … за N шт» of the window, not `money["cost"]` with the supplier's
    discount: the owner 2026-10-27), a client's return with the sale; the manager keeps or types it and saves. `suggest`: the sum of each kind, for app.js to switch with the kind;
    the purchase is money: never in the page of who has no right «money», nor of a point, nor when a position has no purchase yet (it
    would be short). The window «Отмена или возврат» fills its empty field (its one button makes the return); the order window only
    shows the suggestion greyed (`hint`): every button of that window sends the whole form, so a value put there would be saved by
    «Отвязать» or a stage too. A saved or a typed sum stays as it is."""
    suggest = {"client": _amount_field(money["sale"])}
    if sees("purchase") and not money["no_purchase"]:
        suggest["supplier"] = _amount_field(round(sum(float(i["supplier_price"]) * int(i["qty"]) for i in items), 2))
    saved = values["return_amount"]
    empty = not (typed and "return_amount" in typed) and not float(saved or 0) > 0
    shown = "" if empty else _amount_field(saved) if isinstance(saved, (int, float)) else str(saved)
    return {"value": shown, "hint": suggest.get(values["return_kind"] or "", "") if empty else "",
            "suggest": {k: v for k, v in suggest.items() if v}}


def _row_money(row) -> None:
    """The price for one and what a row of the window comes to (pieces × the price typed); None while the price is the panel's or is not a number."""
    row["unit"] = row["sum"] = None
    try:
        row["unit"] = parse_amount(row["sale_unit"]) if row["sale_unit"] else None
        qty = int(row["qty"])
    except ValueError:
        return
    if row["unit"] is not None and 1 <= qty <= 100:
        row["sum"] = round(qty * row["unit"], 2)


def _touched(conn, changes: dict, was, stored: dict) -> dict:
    """Only the fields the manager changed on the page. The order window sends all of them, and a page opened before the system wrote a
    field (a tag of the wait check, the chat or the phone from the chats) must not wipe it. `was`: what the page showed (as stored);
    without it, or broken, everything sent is taken, as before. Tags are merged: the ones added or taken off on the page go over the
    tags stored now (`stored`), so a tag the system gave meanwhile stays."""
    try:
        shown = json.loads(was) if was else None
    except ValueError:
        shown = None
    if not isinstance(shown, dict):
        return changes
    out = {}
    for key, value in changes.items():
        try:
            clean = orders._clean(key, value, conn)
        except orders.OrderError:
            out[key] = value                                              # a wrong value goes on: update_card says what is wrong
            continue
        before = shown.get(key)
        same = key in shown and (clean == before or (isinstance(clean, float) and isinstance(before, (int, float)) and float(before) == clean))
        if same:
            continue
        if key == "tags" and key in shown:
            mine, before, now_tags = orders.tag_list(clean), orders.tag_list(before), orders.tag_list(stored.get("tags"))
            value = ", ".join([t for t in now_tags if t in mine or t not in before] + [t for t in mine if t not in before and t not in now_tags])
        out[key] = value
    return out


def _offer(conn, card_id, made: list) -> None:
    """Messages ready to send have just come: the next page of this order opens the window «Сообщения по заказу» once (the board and «Чаты»
    open «Отправить клиенту?» for the first message to the client, with a link to the window when other messages wait too)."""
    if not made:
        return
    to_client = [t for t in made if engine.audience(conn, t) == "client"]
    session["send_offer"] = {"card": card_id, "task": to_client[0]["id"] if to_client else None, "more": len(made) > len(to_client[:1])}


def offer_send(conn, card_id, moved_at: str) -> None:
    """A move has just made messages (to the client, to the point): the window opens once on the next page."""
    _offer(conn, card_id, engine.new_messages(conn, card_id, moved_at))


def offer_waiting(conn, card_id) -> None:
    """A chat was just bound, the order was placed in WebMIM, a lacking value was filled in: the waiting messages are offered once (they go
    only by a press)."""
    _offer(conn, card_id, [t for t in engine.list_tasks(conn, card_id, ("pending",)) if t["kind"] == "message"])


def messages_link(card_id) -> str:
    """The page of the order with the window «Сообщения по заказу» open."""
    return "/orders/%d?messages=1#messages" % card_id


def bind_chat(conn, card_id, chat_row, how: str, move: bool = False, deliver=None) -> None:
    """A person binds a chat to the order (the field «Чат Авито», the chat found by the phone, «Перепривязать сюда»); said by a flash.
    `deliver` (routes' avito_deliver): «можно забирать» that waited for a chat goes once by itself (order_manager.arrived_after_link)."""
    result = deals.bind_chat(conn, card_id, chat_row, how, local_iso(), author(), move=move)
    if result["state"] == "linked":
        flash("Чат %s привязан к заказу: сообщения клиенту уйдут в него по кнопке «Отправить»." % deals.ref(chat_row), "ok")
        line = manager.arrived_after_link(conn, card_id, deliver, local_iso(), author())
        if line:
            flash(line, "ok" if line.startswith("Клиенту отправлено") else "error")
        offer_waiting(conn, card_id)
    elif result["state"] == "other":
        flash("Чат %s уже в заказе №%s: он не перенесён. Перенести можно кнопкой «Перепривязать сюда»." % (deals.ref(chat_row), result["order"]))
    elif result["state"] == "busy":
        flash("Чат %s сейчас оформляется в заказ: попробуйте через минуту." % deals.ref(chat_row))
    elif result["state"] == "missing":
        flash("Чат %s не найден." % deals.ref(chat_row))


def _chat_label(conn, chat_row) -> dict:
    """Who is in the chat and about which ad: to check before «Привязать» (the client card may join people by mistake)."""
    chat = chats_store.get_chat(conn, chat_row)
    return {"chat": chat_row, "name": chat["peer_name"] or "без имени", "item": chat["item_title"]}


def chat_bind_view(conn, card: dict, linked: list):
    """What the order window says about binding a chat (None without the section «Чаты»): the chat of the field that is another order's,
    a field that names no chat of the panel, the free chat to bind (the field's, or the one found by the client's phone)."""
    if not can("chats", "edit"):
        return None
    field = str(card["avito_chat"] or "").strip()
    named = deals.chat_of_field(conn, field) if field else None
    names_chat = bool(orders.CHAT_REF.match(field) or deals.AVITO_CHAT_PAGE.match(field))      # not an ad link: that is no chat at all
    view = {"other": None, "missing": field if names_chat and named is None and not linked else "", "offer": None}
    if named is not None and named not in {ch["id"] for ch in linked}:
        owner = chats_store.get_chat(conn, named)["order_id"]
        if owner and owner > 0:
            view["other"] = {"chat": named, "order": owner}
        elif owner != -1:
            view["offer"] = dict(_chat_label(conn, named), why="из поля «Чат Авито»")
    if not linked and view["offer"] is None:
        found = deals.phone_chats(conn, card)
        if found:
            view["offer"] = dict(_chat_label(conn, found[0]), why="по телефону клиента")
    return view


def board_offer(conn, card_id, moved_at: str):
    """The window for the board (it has no page of the order to draw it in): what it shows, as data. A message that cannot go from the
    panel is said in the board's next message instead."""
    made = engine.new_messages(conn, card_id, moved_at)
    to_client = [t for t in made if engine.audience(conn, t) == "client"]
    form = send_form(conn, to_client[0]) if to_client else None
    if form and not form["chat"]:
        flash("Правило этапа подготовило сообщение клиенту «%s» (заказ №%d), но отправить его из панели нельзя: %s" % (form["task"]["title"], card_id, form["why"]))
    others = [t["title"] for t in made if not (form and form["chat"] and t["id"] == form["task"]["id"])]
    more = {"more": messages_link(card_id), "others": others} if others else {}       # the point's message never waits unseen (the lead 2026-10-23)
    if not (form and form["chat"]):
        return dict(more, card=card_id) if more else None
    return dict(more, url="/orders/%d/task/%d/send" % (card_id, form["task"]["id"]), task=form["task"]["id"], card=card_id, title=form["task"]["title"],
                client=form["client"], ref=form["ref"], chat=form["chat"]["id"], body=form["task"]["body"])


def take_offer(card_id):
    """The offer of a window for this order (taken once), or None. The live refresh of «Чаты» reads the page too: it must not take it away."""
    if _ajax():
        return None
    offer = session.pop("send_offer", None)
    return offer if offer and offer.get("card") == card_id else None


def send_offer(conn, card_id, prefer=None):
    """«Чаты»: the window to open on this page (taken once): the task, its text and the chat it goes to, and `more` (the link to «Сообщения
    по заказу») when other messages wait too; None when there is nothing to offer."""
    offer = take_offer(card_id)
    if not offer:
        return None
    form = None
    try:
        task = engine.get_task(conn, offer.get("task")) if offer.get("task") else None
    except orders.OrderError:
        task = None
    if task is not None and task["status"] == "pending":
        form = send_form(conn, task, prefer)
    more = messages_link(card_id) if offer.get("more") or (form is not None and not form["chat"]) else ""
    if form is None:
        return {"task": None, "chat": None, "card_id": card_id, "more": more} if more else None
    return dict(form, more=more)


def send_form(conn, task: dict, prefer=None):
    """What the «Отправить клиенту?» window of a waiting message to the client shows; `why` is set instead of `chat` when it cannot go."""
    if task["kind"] != "message" or engine.audience(conn, task) != "client":
        return None
    chat, why = engine.send_target(conn, task, prefer)
    card = orders.get_card(conn, task["order_id"])
    return {"task": task, "chat": chat, "ref": "Ч-%d" % chat["id"] if chat else "", "why": why, "client": card["client_name"], "card_id": card["id"]}


def _lacking(result: str) -> str:
    """What a message lacks, said as what to do in the order window."""
    names = [n.strip() for n in str(result or "").rsplit(":", 1)[-1].rstrip(".").split(",") if n.strip()]
    if templates.VARIABLES["transfer_number"] in names:
        rest = [n for n in names if n != templates.VARIABLES["transfer_number"]]
        return "Впишите номер перемещения в окне заказа (поле «Номер перемещения»)%s." % ("; ещё не хватает: " + ", ".join(rest) if rest else "")
    return "Заполните в окне заказа: %s." % ", ".join(names) if names else str(result or "")


ORDER_FIELDS = ("webmim_number", "transfer_number", "client_name", "client_phone", "delivery_date")    # the order window's own fields


def _lacking_names(result) -> str:
    """The values a message lacks, in words, for «Не отправляйте этот текст»."""
    return ", ".join(n.strip() for n in str(result or "").rsplit(":", 1)[-1].rstrip(".").split(",") if n.strip())


def _lacking_fields(result) -> list:
    """The fields of the order window a message lacks: [(name of the field, its label)], for «Вписать …» next to «Не хватает»."""
    names = [n.strip() for n in str(result or "").rsplit(":", 1)[-1].rstrip(".").split(",")]
    return [(key, templates.VARIABLES[key]) for key in ORDER_FIELDS if templates.VARIABLES[key] in names]


def messages_view(conn, card_id, vk_ready: bool, now: Optional[str] = None) -> list:
    """The window «Сообщения по заказу»: every waiting message of the order (to the client, to the manager of the point), where it goes, what
    it lacks, and why it cannot go from the panel. `can`: its own button sends it. `current`: made since the order entered its stage (the
    owner 2026-10-25: «Отправить все» sends only these; the older ones keep their own buttons)."""
    out = []
    entered = orders._row(conn, card_id)["entered_at"] or ""
    for task in engine.list_tasks(conn, card_id, ("pending", "error", "running")):
        if task["kind"] != "message":
            continue
        whom = engine.audience(conn, task)
        view = {"task": task, "whom": whom, "where": "", "chat": None, "point": None, "why": "", "lacking": "", "draft": "", "fields": [], "can": False,
                "current": str(task["created_at"] or "") >= entered}
        if whom == "client":
            chat, view["why"] = engine.send_target(conn, task)
            if chat:
                view["chat"], view["where"] = chat["id"], "чат Ч-%d" % chat["id"]
        elif whom == "manager":
            point, view["why"] = engine.point_target(conn, task)
            if point:
                view["point"], view["where"] = point["id"], "точка «%s» в ВК" % point["name"]
                view["why"] = "" if vk_ready else engine.NO_VK_KEY
        else:
            view["why"] = "Шаблона этого сообщения больше нет: отправьте текст сами и отметьте «Отправлено вручную»."
        if task["status"] == "error":
            view["lacking"] = _lacking(task["result"])
            view["draft"] = engine.draft(conn, task, now or local_iso())
            view["lacking_names"] = _lacking_names(task["result"])
            view["fields"] = _lacking_fields(task["result"])
        view["can"] = task["status"] == "pending" and bool(view["chat"] or view["point"]) and not view["why"]
        out.append(view)
    return out


def _with_stubs(events: list, chats_shown: list) -> list:
    """Avito's stub of a voice, a file… in «Клиент написал»: a label and the button «Открыть чат в Авито» (the chat shown on the card) in
    place of the raw text (хвост З19); the stored record is as it was."""
    chat_id = next((ch["chat_id"] for ch in chats_shown), "")
    out = []
    for event in events:
        shown = order_alerts.stub_text(event["text"])
        out.append(dict(event, text=shown, avito_link=chats_store.unsupported_link(event["text"][len(order_alerts.CLIENT_WROTE):], chat_id))
                   if shown else event)
    return out


OTH_OFFER = ("cancel",)                           # «Отмена / невыкуп» of an order at the point: the tyres stay there (the owner 2026-10-29)
OTH_QUESTION = "Шины остаются на точке — перевести на «На ОТХ»?"


def point_number(card: dict) -> str:
    """The number of the order a point sees (the owner 08.11, the prototype of the audit): the WebMIM number, never the panel's inner one;
    the point's own sale has no WebMIM number: «панель N», as on «Рабочее место» (point2/mypoint.html)."""
    return "№ %s" % (card.get("webmim_number") or "панель %d" % card["id"])


def point_entity(entity: dict, card: dict) -> dict:
    """The head of the order's window for a point: the order by its WebMIM number (point_number), no inner number anywhere in it."""
    number = point_number(card)
    return dict(entity, ref=number, hint="Заказ %s · %s" % (number, entity["title"]),
                crumbs=[dict(entity["crumbs"][0]), {"label": number}])


def no_account_tags(conn, tags):
    """The tags a manager of a point sees: never the name of an Avito account (chat_deals._account_tag puts it on the orders of the chats and
    the calls; the owner 2026-10-29: a point never sees an account's name). Everybody else: the tags as they are."""
    if own_point() is None:
        return tags
    names = orders.account_tags(conn)
    return [t for t in tags if t.lower() not in names]


def oth_offer(conn, card: dict, stage_id) -> Optional[dict]:
    """The stage «Отмена / невыкуп» chosen for an order on «Товар на точке» before the person answered the question: the move
    waits and the card asks it (the owner 2026-10-29); None: move as asked. The answer comes as the field oth_answer (yes / no)."""
    if card["stage"]["code"] != "at_point" or request.form.get("oth_answer") in ("yes", "no"):
        return None
    if own_point() is not None and card["id"] in points.own_sales(conn, own_point()):
        return None                                                        # the point's own tyres: no «На ОТХ» (it lies at the point anyway)
    stage = next((s for s in orders.all_stages(conn) if s["id"] == stage_id), None)
    return stage if stage is not None and stage["code"] in OTH_OFFER else None


def ask_oth(card_id: int, stage: dict, reason: Optional[str] = None):
    """Keep the move asked for (and its reason) for the question of the card; the board is told where the question is."""
    reason = str(request.form.get("cancel_reason") or "").strip()[:300] if reason is None else reason
    session["oth_offer"] = {"card": card_id, "stage_id": stage["id"], "cancel_reason": reason}
    where = "/orders/%d#oth-offer" % card_id
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, message=OTH_QUESTION, go=where)
    return redirect(where)


BACK_QUESTION = "Шины с ОТХ забирает новый клиент или тот же?"


def back_offer(conn, card: dict, stage_id) -> Optional[dict]:
    """«Товар на точке» chosen for an order on «На ОТХ» by the office (the owner 2026-10-30, the order 444): the move waits for the answer of
    the card — a new client (a new order takes the tyres) or the same one (as before); None: move as asked (a point, another stage)."""
    if card["stage"]["code"] != "oth" or own_point() is not None:
        return None
    stage = next((s for s in orders.all_stages(conn) if s["id"] == stage_id), None)
    return stage if stage is not None and stage["code"] == "at_point" else None


def ask_back(card_id: int, stage: dict):
    """Keep the move for the question of the card; the board is told where the question is."""
    session["oth_back"] = {"card": card_id, "stage_id": stage["id"]}
    where = "/orders/%d#oth-back" % card_id
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, message=BACK_QUESTION, go=where)
    return redirect(where)


def rest_ask(conn, card_id: int, stage_id):
    """«Выполнено» of an order with «Частичная оплата» (the owner 2026-12-14) without the rest confirmed: the window «Остаток получен?»
    first (the board — told where it is); None — nothing to ask."""
    from .. import order_prepay
    if stage_id is None or request.form.get("rest_paid") == "yes":
        return None
    target = next((s for s in orders.all_stages(conn) if s["id"] == stage_id), None)
    rest = order_prepay.debts(conn, [card_id]).get(card_id) if target is not None and target["code"] == "done" else None
    if not rest:
        return None
    where = "/orders/%d/rest-confirm?stage_id=%d" % (card_id, stage_id)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, message=order_prepay.rest_text(conn, card_id, rest), go=where)
    return redirect(where)


def tk_rest(conn, card_id: int) -> float:
    """What of an order sent by a carrier nobody is named to have got (the owner 2026-12-15: money without a receiver is not counted, it
    is usually a transfer on a card): the sum of the order − the transfers on a card tied to it − a prepayment left in cash / paid from
    the B2B balance. A B2B client's order: 0 (its money comes by its payments)."""
    from .. import b2b_money, finance_dds, order_prepay
    if b2b_money.login_of_order(conn, card_id):
        return 0.0
    total = order_prepay.order_sum(conn, card_id)
    got = finance_dds._receipts(conn, {card_id}).get(card_id, 0.0)
    card, pp = orders._row(conn, card_id), order_prepay.get(conn, card_id)
    prepay = float(card["prepay_amount"] or 0) if card["prepay"] and pp["way"] in ("cash", "balance") else 0.0
    return round(max(0.0, total - got - prepay), 2)


def tk_ask(conn, card_id: int, stage_id):
    """«Отправлен в ТК» by the office with money nobody is named to have got: «Кто получил оплату?» first (the window /tk-pay); None —
    nothing to ask. A point moves as before."""
    if stage_id is None or own_point() is not None or (request.form.get("tk_receiver") and request.path.endswith("/move")):
        return None                                                   # the answer comes to /move only (order_move writes it)
    target = next((s for s in orders.all_stages(conn) if s["id"] == stage_id), None)
    card = orders._row(conn, card_id)
    if target is None or (target.get("role") or target["code"]) != orders.SHIPPED or card["stage_id"] == stage_id:
        return None
    if tk_rest(conn, card_id) < 0.005:
        return None
    where = "/orders/%d/tk-pay?stage_id=%d" % (card_id, stage_id)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, message="Отправка ТК: укажите, кто получил оплату.", go=where)
    return redirect(where)


def tk_pay(conn, card_id: int) -> None:
    """The answer of /tk-pay: a row of «Получено на карту» for the order (who got it, the sum). Refuses with an OrderError."""
    from flask import current_app
    from .. import finance, finance_recipients
    main = current_app.config["AUTHOR"]
    staff = {o["login"] for o in finance_recipients.choices(conn, main)}
    try:
        finance.add_receipt(conn, local_now().date().isoformat(), request.form.get("tk_receiver", ""), request.form.get("tk_amount", ""),
                            str(card_id), "оплата заказа с отправкой ТК", local_iso(), author(), staff, finance_recipients.label_fn(conn, main))
    except finance.FinanceError as err:
        conn.rollback()
        raise orders.OrderError(str(err)) from None
    conn.commit()


def _day(value) -> str:
    """A date of a filter (ГГГГ-ММ-ДД) or ""."""
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def in_dates(data: dict, start: str, end: str) -> dict:
    """«Дата создания» of «Заказы» in «Новый вид» (lane port-office-orders): only the cards made from `start` to `end` (either may be ""),
    the columns' counts and sums of what is left; the tiles above stay those of the whole board, as in the prototype."""
    if not start and not end:
        return data
    columns = []
    for col in data["columns"]:
        cards = [c for c in col["cards"] if (not start or c["created"] >= start) and (not end or c["created"] <= end)]
        total = None if col["sum"] is None else round(sum(c["sum"] or 0 for c in cards), 2)
        columns.append(dict(col, cards=cards, count=len(cards), sum=total))
    return dict(data, columns=columns)


FLAG_FILTERS = {"tk": "Отправка ТК", "pp": "Предоплата", "debt": "Есть долг клиента", "b2bdue": "B2B: не оплачен"}   # «Есть долг клиента»: order_prepay.debts (2026-12-14)   # «B2B: не оплачен» (2026-12-10): b2b_money.waiting     # «Фильтры» of «Заказы» (the owner 2026-11-28): ?tk=1, ?pp=1


def _b2b_due(conn, flags: dict) -> dict:
    """«Ждут оплаты» above the list when «B2B: не оплачен» is chosen: «Оплачено» right here (the same /b2b/paid as in «B2B»)."""
    if not flags.get("b2bdue"):
        return {}
    from .. import b2b_money
    from .. import b2b_cash
    return {"waiting_pay": b2b_money.waiting(conn), "pay_wallets": b2b_money.wallets(conn), "pay_wallet0": b2b_money.default_wallet(conn),
            "cash_due": [c for c in b2b_cash.due(conn) if c["due"] > b2b_money.CENT], "cash_wallets": b2b_cash.wallets(conn)}


def flag_ids(conn, args) -> Optional[set]:
    """The orders the flags of «Фильтры» keep (every flag set must hold), None when no flag is set. «Отправка ТК»: «Доставка в другой
    город» ticked (order_intercity); «Предоплата»: ticked or its sum typed."""
    found = None
    for key in FLAG_FILTERS:
        if args.get(key) != "1":
            continue
        if key == "tk":
            ids = order_intercity.enabled_ids(conn)
        elif key == "debt":                                       # «Частичная оплата»: the client owes the rest of an open order (2026-12-14)
            from .. import order_prepay
            ids = set(order_prepay.debts(conn))
        elif key == "b2bdue":                                     # sold orders of B2B clients not paid in full (and the ones merged in)
            from .. import b2b_money
            ids = {i for w in b2b_money.waiting(conn) for i in w["ids"]}
        else:
            ids = {r[0] for r in conn.execute("SELECT id FROM order_card WHERE prepay = 1 OR prepay_amount > 0")}
        found = ids if found is None else found & ids
    for key, ids in pick_ids(conn, args).items():                 # «Канал», «Откуда» (2026-12-04)
        found = ids if found is None else found & ids
    return found


PICK_FILTERS = {"ch": "Канал", "src": "Откуда"}     # «Фильтры» of «Заказы» (2026-12-04): ?ch=<channel id>|none, ?src=<orders.SOURCES>


def pick_values(args) -> dict:
    """The values of PICK_FILTERS asked (a known source, a channel's id or «none»)."""
    out = {}
    ch, src = str(args.get("ch") or ""), str(args.get("src") or "")
    if ch == "none" or ch.isdigit():
        out["ch"] = ch
    if src in orders.SOURCES or src == "none":
        out["src"] = src
    return out


def pick_ids(conn, args) -> dict:
    """{key: the orders it keeps} of PICK_FILTERS asked."""
    from .. import order_channel
    out = {}
    for key, value in pick_values(args).items():
        if key == "ch":
            out[key] = order_channel.matching(conn, value)
        else:
            out[key] = {r[0] for r in conn.execute("SELECT id FROM order_card WHERE source = ?", ("" if value == "none" else value,))}
    return out


def custom_kept(conn, kept: Optional[set], flags: dict) -> tuple:
    """«Фильтры» of «Заказы» by the own fields (custom_fields, the owner 2026-12-02; the office only — the caller asks for a point never):
    (the orders kept — `kept` narrowed, None: no filter at all; the flags with the fields' filters added, for the links and the pages)."""
    from .. import custom_fields
    chosen = custom_fields.read_filters(conn, "order", request.args)
    found = custom_fields.matching(conn, "order", chosen)
    if found is not None:
        kept = found if kept is None else kept & found
    return kept, dict(flags, **chosen)


def only_ids(data: dict, ids: Optional[set]) -> dict:
    """The board of only the cards `ids` (None: all), as in_dates: the counts and sums of what is left."""
    if ids is None:
        return data
    columns = []
    for col in data["columns"]:
        cards = [c for c in col["cards"] if c["id"] in ids]
        total = None if col["sum"] is None else round(sum(c["sum"] or 0 for c in cards), 2)
        columns.append(dict(col, cards=cards, count=len(cards), sum=total))
    return dict(data, columns=columns)


CARD_LAYOUT = "order.card.layout"      # user_pref: the three columns of the card in «Новый вид» — {"w": [3 shares], "off": [3 folded]}


def card_layout(conn, login) -> dict:
    """The columns of the order's card variant C as the person left them (user_pref), else the prototype's default."""
    value = user_prefs.get(conn, login, CARD_LAYOUT) if login else None
    return clean_layout(value) or {"w": [1.15, 1.0, 0.85], "off": [False, False, False]}


def clean_layout(value):
    """A layout sent by the page, checked: three shares 0.2–5 and three folds, never all three folded; None if it is not one."""
    if not isinstance(value, dict):
        return None
    w, off = value.get("w"), value.get("off")
    if not isinstance(w, list) or not isinstance(off, list) or len(w) != 3 or len(off) != 3:
        return None
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not 0.2 <= x <= 5 for x in w) or any(not isinstance(x, bool) for x in off):
        return None
    if all(off):
        return None
    return {"w": [round(float(x), 3) for x in w], "off": list(off)}


def card_or_404(conn, card_id):
    try:
        return orders.get_card(conn, card_id)
    except orders.OrderError:
        abort(404)


def register(app) -> None:
    def offer_item(conn, goods_id, account_id=None):
        """The keyword arguments of orders.add_item for a position of the supplier's unload, with its money of today: the price of its ad in
        the Avito account `account_id` (order_offers.account_for; the main one by default)."""
        _conn, settings, parsed, ref = context(app)
        return order_offers.item_args(conn, settings, parsed, ref, goods_id, local_now().date().isoformat(), account_id)

    def catalog_row(conn, goods_id):
        """A row of a new window for a position the office orders though it is not on sale (ТЗ 94, «Заказ» of the catalog): of today's
        unload or of the permanent base of positions, with the panel's price when it has one, else an empty price to type. None: no such position."""
        _conn, settings, parsed, ref = context(app)
        try:
            found = order_search.locate(conn, parsed, goods_id)
        except order_search.NotLocated:
            return None
        name = found.offer.name_orig or found.offer.name
        try:
            shown = _price_text(order_search.located_args(conn, settings, parsed, ref, found, local_now().date().isoformat(), manual_sale="")["sale_unit"])
        except orders.OrderError:
            shown = ""
        return {"goods_id": found.offer.goods_id, "query": name, "name": name, "qty": "1", "sale_unit": shown, "sale_auto": shown}

    def typed_goods(conn, code, text, stock=False):
        """(order_search.Located, name when found by the text): the position the manager chose in the list (by its code, else by the supplier's exact
        name the list filled in: the code moves when the supplier rewrites a name), or the one the text names exactly, else the one position of the
        permanent base of positions with that name (order_search.locate, the same as a chat's ad). Raises OrderError when the text is not exact
        enough: then the manager chooses in the list. `stock`: a deal of the point's stock, whose tyre the unload may not have (the list offers it)."""
        _conn, _settings, parsed, ref = context(app)
        if code:
            try:
                return order_search.locate(conn, parsed, code, [text]), ""
            except order_search.NotLocated as err:
                raise orders.OrderError(order_search.first_line(err))
        named = order_search.same_named(parsed, text)
        if len(named) > 1:                                                # the list shows no position without a stock: the codes are named here
            raise orders.OrderError("Позиций с названием «%s» в выгрузке поставщика: %d, ни одна не добавлена. Впишите в поле код нужной: %s." % (
                text[:80], len(named), "; ".join("%s (остаток %d шт.)" % (o.goods_id, o.stock) for o in named[:order_search.SHOWN_VARIANTS])))
        offer, count = order_search.typed(conn, parsed, ref, text)
        if offer is not None and offer.stock <= 0:                        # taken without a stock today: the journal and the page say so
            return order_search.Located(offer, "name", searched="название «%s»" % text[:120]), offer.name_orig or offer.name
        if offer is not None:
            return order_search.Located(offer, "id"), offer.name_orig or offer.name
        hint = " Шину, которой нет в выгрузке, выберите в списке строкой «шина с точки»." if stock else ""
        if count:
            raise orders.OrderError("По «%s» нашлось позиций: %d. Выберите нужную в списке под полем.%s" % (text[:80], count, hint))
        try:                                                              # the unload has it not: the permanent base of positions, by the exact name
            found = order_search.locate(conn, parsed, "", [text])
        except order_search.NotLocated:
            raise orders.OrderError("По «%s» не нашлось ни кода позиции, ни модели с остатком, ни позиции с таким названием в базе позиций.%s" % (text[:80], hint))
        return found, found.offer.name_orig or found.offer.name

    def row_item(conn, code, text, sale_unit, stock=False, account_id=None, sale_auto=""):
        """(keyword arguments of orders.add_item without qty, name found by the text, journal records of where it came from: order_search.notes,
        a warning for the page: Located.warning) for a row of «Позиции»: a position of the unload or of the base of positions, or a tyre of the point
        (code POINT_GOODS, chosen in the list: its name is the text). The price typed wins over the panel's; the price the list or the catalog put
        in the field and nobody changed (`sale_auto`, the same text) is the panel's: priced now by the account of the window."""
        if code == orders.POINT_GOODS:
            return order_offers.point_item_args(conn, text, sale_unit), "", [], ""
        found, by_text = typed_goods(conn, code, text, stock)
        _conn, settings, parsed, ref = context(app)
        manual = str(sale_unit or "") if own_point() is None else None      # ТЗ 94: the office may type the price the panel has not; never a point
        try:
            args = order_search.located_args(conn, settings, parsed, ref, found, local_now().date().isoformat(), account_id, manual_sale=manual)
        except order_search.NotLocated as err:
            raise orders.OrderError(order_search.first_line(err))
        if str(sale_unit or "").strip() and str(sale_unit).strip() != str(sale_auto or "").strip():
            args["sale_unit"] = sale_unit
        return args, by_text, order_search.notes(found, "item"), found.warning()

    def account_default(conn, fields) -> str:
        """The responsible of a new order made by hand: the manager of the point of the account of its chat («Чат Авито»), else the
        account's responsible (the owner 2026-10-29, 2026-10-30) unless the person picked somebody else than the prefilled self; else as typed."""
        typed = str(fields.get("responsible") or "").strip()
        if typed and typed != author():
            return typed
        chat_row = deals.chat_of_field(conn, fields.get("avito_chat")) if fields.get("avito_chat") else None
        chat = chats_store.get_chat(conn, chat_row) if chat_row else None
        if chat is None:
            return typed
        of_account = points.point_by_account(conn, chat["account_id"])
        return deals.order_responsible(conn, chat["account_id"], of_account and of_account["id"]) or typed

    def window_account(conn, values, card_id=None):
        """The Avito account that prices the positions of a window (order_offers.account_for): the order's (`card_id`, or `order` of the
        search), the chat's (`chat`, the search of «Чаты»), else the chat named in «Чат Авито» or the point of a window not saved yet."""
        card_id = card_id if card_id is not None else _int(values.get("order"))
        chat_row = _int(values.get("chat"))
        if card_id is None and chat_row is None and values.get("avito_chat"):
            chat_row = deals.chat_of_field(conn, values.get("avito_chat"))
        return order_offers.account_for(conn, chat_row=chat_row, card_id=card_id, point_id=None if card_id is not None else _int(values.get("point_id")))

    @app.route("/orders/items/find")
    @login_required
    def order_item_find():
        conn = get_conn()
        _conn, settings, parsed, ref = context(app)
        query = request.args.get("q", "").strip()
        account = window_account(conn, request.args) if len(query) >= 2 else None
        office = own_point() is None                                           # ТЗ 94: the office finds every position of the base, marked
        items = order_search.suggestions(conn, settings, parsed, ref, query, local_now().date().isoformat(), account_id=account,
                                         every=office) if len(query) >= 2 else []
        if items and office:                                                   # the tyres lying on «На ОТХ» (oth_sale): «на ОТХ: Бета 2 шт»
            marks = oth_sale.find_hint(conn, [it["goods_id"] for it in items])
            items = [dict(it, oth=marks[str(it["goods_id"])]) if str(it["goods_id"]) in marks else it for it in items]
        if len(query) >= 2 and request.args.get("deal") == "stock":           # a deal of the point's stock: its tyre may be one the unload has not
            items.append({"goods_id": orders.POINT_GOODS, "name": " ".join(query.split())[:200], "point": True})
        return jsonify({"items": items})

    def _dots(conn):
        """{order: colour of its most important open alert} for the dots by the numbers. The same rows as the «Уведомления» page and
        the bell (one's own records are skipped, except red; no chats, no stages: order_alerts.bell_row, the owner 2026-11-06), so a dot
        never burns for a record «Принять все» cannot take. A failure here never breaks the page of orders."""
        try:
            from .routes_alerts import grouped
            order = order_alerts.ALERT_LEVELS
            found = {}
            for row in grouped(conn, session["user"]):
                order_id = row["order_id"]
                if order_id is None:
                    continue
                have = found.get(order_id)
                if have is None or order.index(row["level"]) < order.index(have):
                    found[order_id] = row["level"]
            return found
        except Exception:
            log.exception("order dots failed")
            return {}

    @app.route("/orders")
    @login_required
    def orders_page():
        conn = get_conn()
        orders.ensure_pipeline(conn, local_iso())
        view = "list" if request.args.get("v") == "list" else "board"
        point, tag, query = own_point() or _int(request.args.get("p")), request.args.get("t", "").strip()[:30], request.args.get("q", "").strip()[:80]
        returning = request.args.get("r", "") if request.args.get("r", "") in order_oth.FILTERS else ""     # «На возврат» (2026-11-03)
        pipelines, funnel = ([], orders.DEFAULT_PIPELINE) if own_point() else (orders.list_pipelines(conn), _int(request.args.get("f")))
        picked = next((s for s in orders.all_stages(conn) if s["id"] == _int(request.args.get("s"))), None) if pipelines else None
        if funnel not in {p["id"] for p in pipelines}:                   # no funnel asked: the one of the stage asked (a link of «Рабочее место»)
            funnel = picked["pipeline_id"] if picked else orders.DEFAULT_PIPELINE
        from .. import b2b_orders                                        # the tabs «B2C» / «B2B» (the owner 2026-12-07); a point: none
        tabs = b2b_orders.tabs(conn, funnel) if pipelines else None
        funnel_choices = [p for p in pipelines if not tabs or p["id"] != tabs["b2b"]] if not tabs or tabs["on"] == "b2c" else []
        data = orders.board(conn, local_now(), point_id=point, tag=tag, query=query,          # a manager of a point: only the point (common.own_point),
                            with_sums=own_point() is None, returning=returning,                  # and no sums (the owner 2026-10-26);
                            pipeline_id=funnel)                                                  # the funnel chosen (2026-12-01; «Воронка 1» by default)
        only = _int(request.args.get("s"))                     # one stage (the stages of «Рабочее место» lead here, the owner 2026-10-29)
        if only is not None and not own_point() and any(col["stage"]["id"] == only for col in data["columns"]):    # a point: its four
            data = dict(data, columns=[col for col in data["columns"] if col["stage"]["id"] == only])
        else:
            only = None
        if own_point():                                                   # the tags with an account's name are not the point's to see
            for col in data["columns"]:
                for c in col["cards"]:
                    c["tags"] = no_account_tags(conn, c["tags"])
            data = point_board(conn, data, own_point())                   # the point's own sales on four stages (the owner 2026-10-30)
        rows = sorted(({"card": c, "stage": col["stage"]} for col in data["columns"] for c in col["cards"]), key=lambda r: -r["card"]["id"])
        labels = orders.origin_labels(conn, own_point(), [r["card"]["id"] for r in rows]) if own_point() else {}   # not from the point's account
        start, end = (_day(request.args.get(k)) for k in ("from", "to")) if office_new() else ("", "")
        if start or end:                                         # «Дата создания» (the new view only): the list and the file the same
            data = in_dates(data, start, end)
            rows = [r for r in rows if (not start or r["card"]["created"] >= start) and (not end or r["card"]["created"] <= end)]
        flags = {k: "1" for k in FLAG_FILTERS if request.args.get(k) == "1"} if own_point() is None else {}   # «Отправка ТК», «Предоплата»: the office's
        if own_point() is None:
            flags.update(pick_values(request.args))                          # «Канал», «Откуда» (2026-12-04)
        kept = flag_ids(conn, flags)
        if own_point() is None:                                          # «Свои поля» of «Фильтры» (cf<id>, 2026-12-02): the office's, kept
            kept, flags = custom_kept(conn, kept, flags)                  # across the pages as the flags
        if kept is not None:
            data = only_ids(data, kept)
            rows = [r for r in rows if r["card"]["id"] in kept]
        table = list_table(conn, rows, only, flags) if view == "list" else None
        notes = order_notes.latest(conn, [r["card"]["id"] for r in rows],          # «Есть примечание» (the owner 2026-10-30); a point:
                                   clean=(lambda text: orders.without_account_names(conn, text)) if own_point() else None)   # no account's name
        total = sum(col["count"] for col in data["columns"])
        to_list = [{"stage": col["stage"], "count": col["count"]} for col in data["columns"]    # «Выполнено» and «Отмена» — links into «Список» (audit 32)
                   if col["stage"]["code"] in ("done", "cancel")] if view == "board" and not own_point() and only is None else []
        if view == "board" and not own_point():          # «Показывать на доске» off: no column (the stage chosen in «Этап» shows; the owner 2026-11-03),
            found = bool(query or tag or returning or flags)                   # unless a search or a tag found orders there (what was found shows, as the folded ones)
            data = dict(data, columns=[col for col in data["columns"] if col["stage"]["on_board"] or col["stage"]["id"] == only
                                       or (found and col["count"])])
        extra = dict(date_from=start, date_to=end, bulk_targets=order_bulk.targets(conn, funnel), channel_choices=order_channel.choices(conn),
                     sources=orders.SOURCES, other_pipelines=[p for p in pipelines if p["id"] != funnel], bulk_reason=order_bulk.DEFAULT_REASON, responsible_options=_responsible_options(app, conn)) if office_new() else {}
        if tabs:                                              # «Новый B2B-заказ» lit on its tab, board and list; a search
            tabs["lit"] = b2b_orders.fresh_ids(conn) if tabs["on"] == "b2b" else set()          # says what the other tab has too
            if query:
                other = tabs["b2c"] if tabs["on"] == "b2b" else tabs["b2b"]
                found = orders.board(conn, local_now(), point_id=point, tag=tag, query=query, with_sums=False, returning=returning, pipeline_id=other)
                tabs["other_found"] = sum(col["count"] for col in found["columns"])
        if office_new() and view == "board":                  # the card of the board (the owner 08.11): the tyres, the count, the account as a label
            known = set() if own_point() else orders.account_tags(conn)
            extra.update(positions=board_positions(conn), to_list=to_list, account_names=sorted(
                {t for col in data["columns"] for c in col["cards"] for t in c["tags"] if t.lower() in known}))
        return render_template(office_page("orders.html"), data=data, view=view, point=point, tag=tag, query=query, labels=labels, table=table, notes=notes, **extra,
                               xport=None if own_point() else export_view.window(orders_export.spec(conn, _card_money()), "/orders/export"),
                               points=[p for p in points.list_points(conn) if not own_point() or p["id"] == own_point()],
                               stages=[] if own_point() else orders.list_stages(conn, funnel), pipelines=pipelines, funnel=funnel,
                               tabs=tabs, funnel_choices=funnel_choices, dots=_dots(conn), rows=rows, total_cards=total, only_stage=only, returning=returning, returning_filters=order_oth.FILTERS,
                               flags=flags, flag_filters={} if own_point() else FLAG_FILTERS, **_b2b_due(conn, flags),
                               waiting={} if own_point() else engine.waiting_counts(conn), inbox_new=0 if own_point() else manager.new_count(conn),
                               empty_old=[] if own_point() else order_cleanup.empty_to_delete(conn, local_iso()), empty_sign=order_cleanup.empty_sign)

    def board_positions(conn) -> dict:
        """The positions of every order for the card of the board (view only): {order: {"n": positions, "qty": pieces, "name": the first one}}."""
        found: dict = {}
        for order_id, name, qty in conn.execute("SELECT order_id, name, qty FROM order_item ORDER BY id"):
            row = found.setdefault(order_id, {"n": 0, "qty": 0, "name": name})
            row["n"] += 1
            row["qty"] += int(qty or 0)
        return found

    def point_board(conn, data: dict, point_id: int) -> dict:
        """«Заказы» of the manager of a point (the owner 2026-10-30): the point sells its own tyres through its Avito account and orders
        nothing from the supplier — only its own sales (order_points.own_sales; the lead's default: its account's orders or «Из наличия
        точки», never ordered from WebMIM) on points.POINT_STAGES; a sale on another stage of the owner's is in the nearest column, its real stage
        named on the card (`real`). Our orders brought to the point are «Рабочее место»'s. The owner's pipeline is not changed."""
        mine = points.own_sales(conn, point_id)
        by_code = {col["stage"]["code"]: col for col in data["columns"]}
        columns = [dict(by_code[code], cards=[], count=0) for code in points.POINT_STAGES if code in by_code]
        target = {col["stage"]["code"]: col for col in columns}
        shown = [c["id"] for col in data["columns"] if col["stage"]["code"] not in order_oth.RETURNING for c in col["cards"] if c["id"] in mine]
        no_mim = lambda c: dict(c, oth_title="", oth_card=None, client="На ОТХ") if c.get("oth_title") else c      # «№ MIM …» of «На ОТХ»: not the point's (2026-10-30)
        sales = {cid: orders.totals(items)["sale"] for cid, items in orders.items_of(conn, shown).items()}    # «Итого» of the order window,
        for col in data["columns"]:                                       # one query for the page; «На ОТХ»: no client, no sum (2026-11-07)
            into = target.get(points.point_column(col["stage"]))
            if into is None:
                continue
            for c in col["cards"]:
                if c["id"] in mine:
                    into["cards"].append(dict(no_mim(c), real="" if col["stage"]["code"] in target else col["stage"]["name"], point_sale=sales.get(c["id"])))
        for col in columns:
            col["cards"].sort(key=lambda c: -c["id"])
            col["count"] = len(col["cards"])
        summary = dict(data["summary"], open=sum(c["count"] for c in columns if c["stage"]["kind"] == "open"))
        return dict(data, columns=columns, summary=summary)

    def list_money() -> frozenset:
        """The money columns of the list: «Видеть закупку» (Цена/Сумма MIM) and «Видеть прибыль» (Прибыль), never a point (common.sees)."""
        return frozenset(k for k in ("purchase", "profit") if sees(k))

    def list_table(conn, rows: list, only, flags: Optional[dict] = None) -> dict:
        """«Список» as the Google table (orders_list): the rows of one page, the totals of every page of the filter."""
        money, ids = list_money(), [r["card"]["id"] for r in rows]
        pages = max(1, -(-len(ids) // orders_list.PAGE))
        page = min(max(_int(request.args.get("page")) or 1, 1), pages)
        shown = set(ids[(page - 1) * orders_list.PAGE:page * orders_list.PAGE])
        if money:                                                         # the totals count every order of the filter
            found = orders_list.rows(conn, ids, money)
            lines = [r for r in found if r["order"] in shown]
        else:
            found = lines = orders_list.rows(conn, [i for i in ids if i in shown], money, point=own_point() is not None)
        row_of = {r["card"]["id"]: r for r in rows}
        for line in lines:
            line["stage"], line["stage_day"] = row_of[line["order"]]["stage"], row_of[line["order"]]["card"]["stage_day"]
        columns = orders_list.choice(conn, session["user"], money, point=own_point() is not None)
        keep = {k: v for k, v in (("v", "list"), ("p", request.args.get("p", "")), ("t", request.args.get("t", "")),
                                  ("q", request.args.get("q", "")), ("s", only or ""), ("from", _day(request.args.get("from")) if office_new() else ""),
                                  ("to", _day(request.args.get("to")) if office_new() else "")) if v}       # «Дата создания»: the new view's
        keep.update(flags or {})                                          # «Отправка ТК», «Предоплата» across the pages
        return {"rows": lines, "columns": columns, "shown": [c["name"] for c in columns if c["shown"]], "totals": orders_list.totals(found, money),
                "numbers": orders_list.NUMBERS, "page": page, "pages": pages, "orders": len(ids), "keep": keep,
                "link": lambda n: "/orders?" + urlencode(dict(keep, page=n))}

    @app.route("/orders/list/columns", methods=["POST"])
    @login_required
    def orders_list_columns():
        """«Колонки» of the list: the person's own choice and order of the columns (user_pref), or back to the default."""
        conn = get_conn()
        if current_user()["as_point"] is not None:                       # the person's own columns are the office's: not from a point
            flash("В режиме точки колонки не сохраняются.")
        elif request.form.get("reset"):
            orders_list.reset(conn, session["user"])
        elif not orders_list.save(conn, session["user"], list_money(), request.form.getlist("order"), request.form.getlist("shown"), now_iso(),
                                   point=own_point() is not None):
            flash("Оставьте хотя бы одну колонку.")
        keep = {k: request.form.get(k, "").strip()[:80] for k in ("p", "t", "q", "s", "from", "to")}
        return redirect("/orders?" + urlencode(dict({"v": "list"}, **{k: v for k, v in keep.items() if v})))

    def hint_folded(where: str) -> bool:
        """«Что делать сейчас» folded by the person signed in (user_pref «hint.<where>»): on the order's card and on «Рабочее место»."""
        return bool(session.get("user")) and bool(user_prefs.get(get_conn(), session["user"], onboarding_texts.PREF % where, False))

    def stage_hint(code, point=False):
        """onboarding_texts.stage_hint with the current names of the stages."""
        return onboarding_texts.stage_hint(code, point, names={s["code"]: s["name"] for s in orders.list_stages(get_conn()) if s["code"]})

    def stage_name(code):
        """The current name of a system stage, for the texts of the templates that name it."""
        return orders.stage_name(get_conn(), code)

    app.jinja_env.globals.update(hint_folded=hint_folded, stage_hint=stage_hint, point_hint=onboarding_texts.point_hint, stage_name=stage_name)

    @app.route("/orders/card/layout", methods=["POST"])
    @login_required
    def order_card_layout():
        """The columns of the order's card in «Новый вид» folded and widened: one's own setting (user_pref), sent by the page as JSON in `layout`."""
        try:
            layout = clean_layout(json.loads(request.form.get("layout", "")))
        except (ValueError, RecursionError):                             # a deeply nested value is not one either
            layout = None
        if layout is None:
            return jsonify(ok=False), 400
        if current_user()["as_point"] is not None:                       # one's own setting is the office's: not from a point
            return jsonify(ok=False), 409
        user_prefs.put(get_conn(), session["user"], CARD_LAYOUT, layout, now_iso())
        return jsonify(ok=True)

    @app.route("/orders/hint/fold", methods=["POST"])
    @login_required
    def orders_hint_fold():
        """«Свернуть» / «Развернуть» of «Что делать сейчас»: one's own setting, then back to the page it was pressed on."""
        where = request.form.get("where", "")
        back = safe_path(request.form.get("back", "")) or "/"
        if where in onboarding_texts.PLACES:
            user_prefs.put(get_conn(), session["user"], onboarding_texts.PREF % where, request.form.get("fold") == "1", now_iso())
        return redirect(back)

    def _card_money() -> bool:
        """«Бонус + ЕЖ» and «Ожидаемая прибыль» of the file: «Видеть бонус + ЕЖ» / «Видеть прибыль» (export_view hides each apart)."""
        return sees("bonus") or sees("profit")

    @app.route("/orders/export.xlsx")
    @app.route("/orders/export")
    @login_required
    def orders_export_file():
        """«Выгрузить» (export_any, the owner 2026-12-10): the orders of the page (the same funnel / tab «B2B», stage, filters, search) as
        .xlsx or .csv of the fields chosen; an old link without a choice — the columns of before. Read only."""
        conn = get_conn()
        orders.ensure_pipeline(conn, local_iso())
        stamp = local_now()
        new = office_new()                                           # «Excel» of the selected and «Дата создания»: the new view's only
        ids = ({i for i in (_int(x) for x in request.args.get("ids", "").split(",")) if i} or None) if new else None
        kept = flag_ids(conn, request.args) if own_point() is None else None       # «Отправка ТК», «Предоплата», «Канал», «Откуда»
        if own_point() is None:
            kept = custom_kept(conn, kept, {})[0]                                 # «Свои поля» of «Фильтры» (2026-12-02)
        if kept is not None:
            ids = kept if ids is None else ids & kept
        funnel, stage, returning = orders.DEFAULT_PIPELINE, None, ""
        if own_point() is None:                                      # the office: the funnel (the tab «B2B») and the stage of the page
            funnel = _int(request.args.get("f"))
            picked = next((s for s in orders.all_stages(conn) if s["id"] == _int(request.args.get("s"))), None)
            if funnel not in {p["id"] for p in orders.list_pipelines(conn)}:
                funnel = picked["pipeline_id"] if picked else orders.DEFAULT_PIPELINE
            stage = picked["id"] if picked and picked["pipeline_id"] == funnel else None
            returning = request.args.get("r", "") if request.args.get("r", "") in order_oth.FILTERS else ""
        order_list = orders_export.order_ids(conn, stamp, point_id=own_point() or _int(request.args.get("p")), tag=request.args.get("t", "").strip()[:30],
                                             query=request.args.get("q", "").strip()[:80], only=ids, start=_day(request.args.get("from")) if new else "",
                                             end=_day(request.args.get("to")) if new else "", pipeline_id=funnel, returning=returning, stage=stage)
        try:
            return export_view.send(orders_export.spec(conn, _card_money()), lambda fields: orders_export.rows(conn, order_list, fields, office=export_view.office()),
                                    "orders")
        except ImportError:                                           # the library of Excel files is not installed on this machine
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect("/orders")

    def _report_args():
        today = local_now().date()
        start, end = request.args.get("from", "").strip()[:10], request.args.get("to", "").strip()[:10]
        try:
            start = date.fromisoformat(start).isoformat()
            end = date.fromisoformat(end).isoformat()
        except ValueError:
            start, end = today.replace(day=1).isoformat(), today.isoformat()
        return start, end, request.args.get("pt", "").strip()[:80]

    def _handed_args():
        """The slice «Все / Только переданные точкой / Без переданных точкой» and the point that handed them over (ТЗ 95)."""
        hs = request.args.get("hs", "")
        hs = hs if hs in order_report.HANDED_SLICES else ""
        hp = request.args.get("hp", "").strip()
        hp = int(hp) if hp.isdigit() else None
        if hp is not None and hs != "none":
            hs = "only"                                                     # a chosen point: its handed clients
        return hs, (hp if hs == "only" else None)

    @app.route("/orders/report")
    @login_required
    def orders_report():
        """What the orders sold, per point, with the point fee and the split of the profit. Read only."""
        conn = get_conn()
        start, end, point = _report_args()
        names = [r[0] for r in conn.execute("SELECT DISTINCT %s FROM sale s LEFT JOIN point p ON p.id = s.point_id WHERE s.source = 'order'"
                                            " AND %s != ''" % (sales_store.POINT_NAME, sales_store.POINT_NAME))]        # the point's name now
        hs, hp = _handed_args()
        report = order_report.build(conn, start, end, point, hs, hp)
        every = order_report.build(conn, start, end) if point or hs else report         # a point paid only for the clients it handed over
        names = sorted(set(names) | {r["point"] for r in every["handoff"]["lines"] if r["point"] != order_report.NO_POINT})   # is chosen too (З8)
        rates, today = order_report.list_rates(conn), local_now().date().isoformat()
        return render_template("orders_report.html", report=report, start=start, end=end, point=point, point_names=names,
                               fee=order_report.rate_on(rates, "point_fee", today), owner_share=order_report.rate_on(rates, "owner_share", today),
                               labels=order_report.share_labels(conn), handed_slices=order_report.HANDED_SLICES, hs=hs, hp=hp,
                               all_points=points.list_points(conn),
                               xport=_report_xport(conn, start, end, point, hs, hp))

    def _report_xport(conn, start, end, point, hs, hp):
        """«Выгрузить» of the report (export_any, 2026-12-16): it replaces «Скачать CSV»; its period, point and «переданные» go along."""
        from .. import analytics_export
        from . import export_view
        return export_view.window(analytics_export.report_spec(order_report.share_labels(conn)), "/orders/report/export.csv",
                                  [("from", start), ("to", end), ("pt", point or ""), ("hs", hs or ""), ("hp", hp or "")])

    @app.route("/orders/settings/money")
    @login_required
    def orders_settings_money():
        """«Настройки заказов › Расчёты»: the forms «Ставки» and «Подписи долей» of the report (п. 28 of the audit, 2026-11-08), as they were
        there: the same values, the same POST (/orders/report/rates). Who sees the money sees it (the section of the report, common.SECTION_OF)."""
        conn = get_conn()
        rates, today = order_report.list_rates(conn), local_now().date().isoformat()
        return render_template("orders_money.html", rates=rates, today=today, fee=order_report.rate_on(rates, "point_fee", today),
                               owner_share=order_report.rate_on(rates, "owner_share", today), defaults=order_report.DEFAULTS,
                               handoff_fee=order_report.rate_on(rates, "handoff_fee", today), labels=order_report.share_labels(conn),
                               oth_sale_fee=order_report.rate_on(rates, "oth_sale_fee", today), income_shown=order_report.income_shown(conn),
                               income_switch=current_user()["role"] == "owner", cash_over=point_cash.over_limit(conn),
                               kpi={name: order_report.rate_on(rates, name, today) for name in ("kpi_orders", "kpi_tyres", "kpi_bonus")},
                               kpi_from=order_report.KPI_FROM, per_tyre_from=order_report.HANDOFF_PER_TYRE_FROM,
                               issue_per_tyre_from=order_report.POINT_FEE_PER_TYRE_FROM,
                               point_rates=order_report.list_point_rates(conn), point_rate_names=order_report.POINT_RATES,
                               points=points.list_points(conn),
                               saved_labels=order_report.saved_share_labels(conn), label_defaults=order_report.SHARE_LABELS,
                               label_max=order_report.SHARE_LABEL_MAX)

    @app.route("/orders/report/rates", methods=["GET", "POST"])
    @login_required
    def orders_report_rates():
        """The point fee and the owner's share from a date (today or later); an order is counted with the rates of its day.
        The form «Подписи долей» comes here too (`what=labels`): who the two shares are shown to, with no date (a label, not money).
        The forms are in «Настройки заказов › Расчёты» (п. 28, 2026-11-08): the answer and the old address (GET) lead there."""
        if request.method == "GET":
            return redirect(MONEY_PAGE)
        conn = get_conn()
        if request.form.get("what") == "labels":
            if not has_right("money"):
                abort(403)
            changed = order_report.set_share_labels(conn, request.form.get("owner_label", ""), request.form.get("partner_label", ""), now_iso(), author())   # UTC: the journal reads it so
            flash("Подписи долей сохранены." if changed else "Подписи не менялись.")
            return redirect(MONEY_PAGE)
        if request.form.get("what") == "point_income":                  # «Показывать точкам страницу дохода»: the owner's own switch (ТЗ 80)
            if current_user()["role"] != "owner":
                abort(403)
            on = request.form.get("on") == "1"
            if order_report.set_income_shown(conn, on, now_iso(), author()):
                flash("Точки видят страницу «Доход»." if on else "Страница «Доход» скрыта от точек.")
            return redirect(MONEY_PAGE)
        if request.form.get("what") == "cash_over":                     # «Сняли с кассы»: how far a point may go below 0 (the owner's)
            if current_user()["role"] != "owner":
                abort(403)
            try:
                changed = point_cash.set_over_limit(conn, parse_amount(request.form.get("cash_over", "")), local_iso(), author())
            except (ValueError, point_cash.PayoutError) as err:
                flash(str(err) if isinstance(err, point_cash.PayoutError) else "Порог: нужно число.")
                return redirect(MONEY_PAGE)
            flash("Порог «Сняли с кассы» сохранён." if changed else "Порог не менялся.")
            return redirect(MONEY_PAGE)
        if request.form.get("what") == "point_rates":                   # «Индивидуальные настройки» of a point (ТЗ 95): from a date, as «Ставки»
            try:
                point_id = int(request.form.get("point_id", ""))
                if request.form.get("reset") == "1":                       # every own rate back to the general one from the date
                    values = {name: None for name in order_report.POINT_RATES}
                else:
                    values = {name: parse_amount(request.form[name]) for name in order_report.POINT_RATES if request.form.get(name, "").strip()}
                if not values:
                    raise ValueError("Впишите хотя бы одну ставку точки.")
                changed = order_report.set_point_rates(conn, point_id, request.form.get("valid_from", "").strip()[:10], local_now().date().isoformat(),
                                                       local_iso(), author(), values)
            except ValueError as err:
                flash(str(err) if str(err) not in ("not a number", "") and not str(err).startswith("invalid literal") else "Ставка: нужно число.")
                return redirect(MONEY_PAGE)
            flash("Ставки точки сохранены." if changed else "Ничего не записано: такие ставки уже действуют с этой даты.")
            return redirect(MONEY_PAGE)
        def typed(name):                     # a field left as the form filled it is not sent: it would undo a rate already saved for a later date
            text = request.form.get(name, "").strip()
            return None if text == request.form.get(name + "_was", "").strip() else parse_amount(text)
        try:
            fee, pct, handoff, oth = typed("point_fee"), typed("owner_pct"), typed("handoff_fee"), typed("oth_sale_fee")
            kpi = {name: typed(name) for name in ("kpi_orders", "kpi_tyres", "kpi_bonus")}       # absent from an old form: None, not touched
            share = None if pct is None else pct / 100
            changed = order_report.set_rates(conn, request.form.get("valid_from", "").strip()[:10], local_now().date().isoformat(), local_iso(), author(),
                                             point_fee=fee, owner_share=share, handoff_fee=handoff, oth_sale_fee=oth, **kpi)
        except ValueError as err:
            flash(str(err) if str(err) != "not a number" else "Ставка: нужно число.")
            return redirect(MONEY_PAGE)
        flash("Ставки сохранены." if changed else "Ничего не записано: поля не менялись или такие ставки уже действуют с этой даты. "
              "Чтобы записать прежнее значение поверх будущей ставки, впишите его заново (например, 75,00).")
        return redirect(MONEY_PAGE)

    @app.route("/orders/report/export.csv")
    @login_required
    def orders_report_export():
        start, end, point = _report_args()
        conn = get_conn()
        hs, hp = _handed_args()
        from .. import analytics_export
        from . import export_view
        report = order_report.build(conn, start, end, point, hs, hp)
        labels = order_report.share_labels(conn)
        spec = analytics_export.report_spec(labels)
        if not request.args.get("xf"):                                   # an old address «Скачать CSV»: byte for byte the CSV of before
            if not export_view.allowed(spec):
                abort(403)
            resp = app.response_class(order_report.export_csv(report, labels), mimetype="text/csv")
            resp.headers["Content-Disposition"] = 'attachment; filename="orders-report-%s_%s.csv"' % (start, end)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        try:
            return export_view.send(spec, lambda fields: analytics_export.report_rows(report, order_report.MANUAL),
                                    name="orders-report-%s_%s" % (start, end), dated=False)
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect("/orders/report")

    def new_page(conn, values: dict, rows: list, status: int = 200, busy=None):
        """The window of a new order: what was typed (or the defaults) and the positions chosen so far. `busy`: the client's open order
        that refused this one, linked when the user can open it (a point's manager: only an order of the point)."""
        for row in rows:
            _row_money(row)
        if busy is not None and own_point() is not None and conn.execute("SELECT point_id FROM order_card WHERE id = ?", (busy,)).fetchone() != (own_point(),):
            busy = None
        return render_template(office_page("order_new.html"), v=values, rows=rows, busy=busy,     # «Новый вид»: the card's frame (2026-11-26)
                               **({"layout": card_layout(conn, session.get("user"))} if office_new() else {}), points=points.list_points(conn), sources=orders.SOURCES, deal_kinds=orders.DEAL_KINDS,
                               responsible_options=_responsible_options(app, conn, values.get("responsible", "")), known_tags=_known_tags(conn),
                               tags=orders.tag_list(values.get("tags", ""))), status

    @app.route("/orders/new")
    @login_required
    def order_new_page():
        conn = get_conn()
        rows, goods_id = [], request.args.get("goods_id", "").strip()
        if goods_id:                                                      # «Оформить заказ» from the catalog: the position is already in the window
            try:
                args = offer_item(conn, goods_id)
                shown = _price_text(args["sale_unit"])                     # the main account's: priced again by the window's account if kept
                rows.append({"goods_id": args["goods_id"], "query": args["name"], "name": args["name"], "qty": "1", "sale_unit": shown, "sale_auto": shown})
            except orders.OrderError as err:
                row = catalog_row(conn, goods_id) if own_point() is None else None
                if row is None:
                    flash(str(err), "error")
                else:                                                     # ТЗ 94: out of the feed, without a price or the unload has it no more
                    rows.append(row)
                    if row["sale_unit"]:                                  # the base has its price: only its stock is to check
                        flash("Позиции «%s» нет в выгрузке поставщика сегодня: заказ оформить можно, цена из базы позиций, "
                              "проверьте наличие у поставщика." % row["name"][:120], "warning")
                    else:
                        flash("Позиция «%s» не в продаже (вне фида, без цены или нет в выгрузке): заказ оформить можно, впишите цену за шт. "
                              "и проверьте наличие у поставщика." % row["name"][:120], "warning")
        return new_page(conn, {"source": "avito", "deal_kind": "webmim", "responsible": author()}, rows)

    def wait_stage(conn, fields: dict, lines: int = 0, card: Optional[dict] = None) -> tuple:
        """«Лист ожидания» of the new order's window (the owner 2026-11-26): «Поставить в ожидание» makes the order right on «Ожидает
        наличие». It needs the client (a name or a phone) and the wishes in words; the journal names them. (stage, events) or OrderError."""
        stage = orders.role_stage(conn, "wait", card)                     # an order of a funnel: its own (2026-12-01)
        if stage is None:
            raise orders.OrderError("В воронке нет этапа «Ожидает наличие».")
        wish = orders._clean("wait_wish", fields.get("wait_wish"), conn)
        if not wish and not lines:
            raise orders.OrderError("Лист ожидания: опишите, что ждёт клиент (размер, бренд, сезон, бюджет), или добавьте строку «Что нужно клиенту».")
        if not (str(fields.get("client_name") or "").strip() or str(fields.get("client_phone") or "").strip()):
            raise orders.OrderError("Лист ожидания: укажите имя или телефон клиента.")
        yes = lambda key: "да" if orders._clean(key, fields.get(key), conn) else "нет"
        return stage, (("want", "Поставлен в лист ожидания. Ждёт: %s. Можно другие бренды: %s. Можно другие размеры: %s." % (
            wish[:300] or "строки «Что нужно клиенту»", yes("wait_analogs"), yes("wait_other_sizes"))),)

    @app.route("/orders/blank", methods=["POST"])
    @login_required
    def order_blank():
        """«Новый заказ» of «Заказы» (the owner 2026-11-26: one card of an order whatever it comes from): an empty order on the first stage,
        made at once like «Создать заказ» of a chat and «Добавить заказ» of CRM, and its card opens — the same card, fields and settings.
        The person's own empty order (orders.EMPTY_SQL: a double press, or one left unfilled) opens instead: empty orders never pile up;
        an empty one is on no board and in no analytics (orders.empty_ids)."""
        conn = get_conn()
        stamp = local_iso()
        orders.ensure_pipeline(conn, stamp)
        funnel = _int(request.form.get("f")) or orders.DEFAULT_PIPELINE       # the funnel of the board it was pressed on (2026-12-01)
        if own_point() is not None or funnel not in {p["id"] for p in orders.list_pipelines(conn)}:
            funnel = orders.DEFAULT_PIPELINE
        twin = conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.created_by = ? AND s.code = 'new' AND "
                            "s.pipeline_id = ? AND " + orders.EMPTY_SQL + " ORDER BY c.id DESC LIMIT 1", (author(), funnel)).fetchone()
        if twin:
            return redirect("/orders/%d" % twin[0])
        card_id = orders.create_card(conn, {"source": "avito", "deal_kind": "webmim", "responsible": author()}, stamp, author(), require_contact=False,
                                     stage=orders._first_stage(conn, funnel))
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/new", methods=["POST"])
    @login_required
    def order_new():
        conn = get_conn()
        orders.ensure_pipeline(conn, local_iso())
        fields = {k: v for k, v in request.form.items() if k in orders.EDITABLE}
        typed = fields.get("client_name", "")
        if len(re.sub(r"\D", "", typed)) >= 10 and not re.search(r"[^\W\d_]", typed) and not fields.get("client_phone"):
            fields["client_phone"], fields["client_name"] = typed, ""            # quick add: a phone typed into the name field
        rows = _new_rows(request.form)
        goods_id = request.form.get("goods_id", "").strip()
        if goods_id:                                                      # the older form of the catalog: one position, one piece, the panel's price
            rows.insert(0, {"goods_id": goods_id, "query": "", "name": "", "qty": "1", "sale_unit": "", "sale_auto": ""})
        found = []
        try:
            if len(rows) > MAX_NEW_ROWS:
                raise orders.OrderError("В новом заказе не больше %d позиций: остальные добавьте в карточке." % MAX_NEW_ROWS)
            check_responsible(app, conn, fields.get("responsible"))
            fields["responsible"] = account_default(conn, fields)
            items, account, records, warnings = [], window_account(conn, fields) if rows else None, [], []
            for row in rows:                                              # every position is checked before anything is written
                args, by_text, notes, warning = row_item(conn, row["goods_id"], row["query"], row["sale_unit"], fields.get("deal_kind") == "stock",
                                                         account, row["sale_auto"])
                items.append(dict(args, qty=row["qty"]))
                records += notes
                if warning:
                    warnings.append(warning)
                if by_text:
                    found.append(by_text)
            stage, events = wait_stage(conn, fields) if request.form.get("wait_on") == "1" else (None, ())
            prepay_new = own_point() is None and request.form.get("prepay") == "1"     # the office: whole or «Частичная оплата» (2026-12-14)
            prepay_whole = prepay_new and request.form.get("prepay_partial") != "1"
            if prepay_new:                                                # money without a receiver is not counted (the owner 2026-12-15)
                from .. import order_prepay
                if request.form.get("prepay_way") not in ("card", "cash"):
                    raise orders.OrderError(order_prepay.NO_WAY)
                if request.form.get("prepay_way") == "card" and not request.form.get("prepay_receiver"):
                    raise orders.OrderError("«Перевод на карту»: выберите, кто получил.")
            if prepay_whole:                                              # a whole prepayment: its sum is the order's, whatever was typed
                from .. import order_prepay
                guess = round(sum(_float(i.get("sale_unit")) * _float(i.get("qty")) for i in items), 2)
                if guess < order_prepay.CENT:
                    raise orders.OrderError(order_prepay.NO_SUM)
                fields["prepay_amount"] = "%.2f" % guess                  # order_prepay.apply below puts the exact sum of the positions
            stamp = local_iso()
            card_id = orders.create_card_with_items(conn, fields, items, stamp, author(), require_contact=not items, scope_point=own_point(),
                                                    stage=stage, events=events)
            if prepay_new:
                prepay_new_apply(conn, card_id, prepay_whole, request.form.get("prepay_way", ""), request.form.get("prepay_receiver", ""))
            if records:                                                   # where a position came from (the base of positions, a moved code)
                order_search.write_notes(conn, card_id, records, stamp, author())
                conn.commit()
        except orders.OpenOrderExists as err:                            # the owner 2026-10-27: one open order per phone
            flash(str(err), "error")
            return new_page(conn, dict(request.form.items()), rows, busy=err.order_id)
        except orders.OrderError as err:
            flash(str(err), error_kind(conn, fields, err))                 # the window comes back with what was typed: nothing is lost, no card is made
            return new_page(conn, dict(request.form.items()), rows)
        if found:
            flash("Добавлено по тексту: %s." % "; ".join(found))
        for warning in warnings:
            flash(warning, "error")
        named = deals.chat_of_field(conn, fields.get("avito_chat")) if fields.get("avito_chat") else None     # a free chat only (bind_chat):
        # the person typed it, the section «Чаты» is not needed for that (2026-12-08: a link saved without the binding, orders №725, №701)
        if named is not None and (can("chats", "edit") or not chats_store.get_chat(conn, named)["unlinked"]):   # unlinked: «Чаты» only
            bind_chat(conn, card_id, named, "field", deliver=avito_deliver(conn, local_iso()))   # the chat is bound before the window offers the message
        if fields.get("webmim_number") and fields.get("transfer_number"):
            reconcile_saved_webmim(conn, card_id, fields)
        offer_send(conn, card_id, stamp)                                  # the rules of the first stage made a message: «Отправить клиенту?» at once
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/rest-confirm")
    @login_required
    def order_rest_confirm(card_id):
        """«Предоплата N ₽, остаток M ₽ — получили остаток от клиента?» (the owner 2026-12-14): «Да» sends the move with rest_paid=yes."""
        from .. import order_prepay
        conn = get_conn()
        card = card_or_404(conn, card_id)
        stage_id = _int(request.args.get("stage_id"))
        rest = order_prepay.rests(conn, [card_id]).get(card_id)
        target = next((s for s in orders.all_stages(conn) if s["id"] == stage_id), None)
        if not rest or target is None:
            return redirect("/orders/%d" % card_id)
        return render_template("order_rest_confirm.html", card=card, rest=rest, stage=target, label=manager.label(card))

    @app.route("/orders/<int:card_id>/tk-pay")
    @login_required
    def order_tk_pay(card_id):
        """«Отправлен в ТК»: «Кто получил оплату?» (the owner 2026-12-15) — the receiver and the sum, then the move (routes_orders.order_move)."""
        from .. import finance_recipients
        conn = get_conn()
        card = card_or_404(conn, card_id)
        stage_id = _int(request.args.get("stage_id"))
        target = next((s for s in orders.all_stages(conn) if s["id"] == stage_id), None)
        rest = tk_rest(conn, card_id)
        if target is None or own_point() is not None or rest < 0.005:
            return redirect("/orders/%d" % card_id)
        return render_template("order_tk_pay.html", card=card, rest=rest, stage=target, label=manager.label(card),
                               receivers=finance_recipients.choices(conn, app.config["AUTHOR"]))

    @app.route("/orders/<int:card_id>/move", methods=["POST"])
    @login_required
    def order_move(card_id):
        conn = get_conn()
        stage_id = _int(request.form.get("stage_id"))
        changes = {} if own_point() else {k: v for k, v in request.form.items() if k in orders.EDITABLE}     # a point manager only moves
        card = card_or_404(conn, card_id)
        reason = None
        if "cancel_kind" in request.form:                                  # «Отмена / невыкуп»: the choice of the reason and its text
            try:
                reason = orders.cancel_reason_of(request.form.get("cancel_kind"), request.form.get("cancel_reason"))
            except orders.OrderError as err:
                flash(str(err), "error")
                return back(card_id)
            changes["cancel_reason"] = reason
        target = next((s for s in orders.all_stages(conn) if s["id"] == stage_id), None)
        # «Шины физически не приезжали?» of «Отменить заказ» (the owner 2026-11-25, point_arrival): «да» — the fee of the order is taken off;
        # nothing to leave on «На ОТХ» then, the question of the point is not asked
        no_arrival = request.form.get("no_arrival") == "yes" and target is not None and target["code"] == "cancel" and has_right("money")
        asked = oth_offer(conn, card, stage_id) if stage_id is not None and not no_arrival else None
        if asked is not None:
            return ask_oth(card_id, asked, reason)
        going_back = back_offer(conn, card, stage_id) if stage_id is not None else None
        if going_back is not None:                                         # from «На ОТХ» to the point: a new client or the same?
            return ask_back(card_id, going_back)
        asked_rest = rest_ask(conn, card_id, stage_id)                     # «Частичная оплата»: «Остаток получен?» first (2026-12-14)
        if asked_rest is not None:
            return asked_rest
        asked_tk = tk_ask(conn, card_id, stage_id)                         # «Отправлен в ТК»: «Кто получил оплату?» first (2026-12-15)
        if asked_tk is not None:
            return asked_tk
        tk_pending = bool(request.form.get("tk_receiver") and own_point() is None and target is not None
                          and (target.get("role") or target["code"]) == orders.SHIPPED)
        if request.form.get("oth_answer") in ("yes", "no"):                # the answer to the question: its reason goes with the move, for a point too
            session.pop("oth_offer", None)
            if reason is None and request.form.get("cancel_reason"):
                changes["cancel_reason"] = str(request.form.get("cancel_reason"))[:300]
        send = None
        try:
            if stage_id is None:
                raise orders.OrderError("Этап выбран неверно.")
            points.check_point_move(conn, own_point(), card_id, orders.get_stage(conn, stage_id))     # its own sale: between the four only
            check_responsible(app, conn, changes.get("responsible"), card["responsible"])
            stamp = local_iso()
            closed = point_arrival.none_refusal(conn, card_id, stamp[:10]) if no_arrival else None
            if closed:                                                     # a fee of a closed period: neither the mark nor the cancel (2026-12-04)
                raise orders.OrderError(closed)
            exception = request.form.get("return_exception", "") if own_point() is None else ""     # the office's reason (the owner 2026-11-28)
            moved = orders.move_card(conn, card_id, stage_id, stamp, author(), changes, return_exception=exception,
                                     rest_paid=request.form.get("rest_paid") == "yes")
            message, ok = ("Заказ перенесён." if moved else "Заказ уже на этом этапе."), True
            if moved and tk_pending:                                      # «Кто получил оплату?» answered: the row once the move is made
                try:
                    tk_pay(conn, card_id)
                    message += " Оплата записана в «Получено на карту»."
                except orders.OrderError as err:
                    message += " Оплата НЕ записана: %s Внесите её в «Финансы → Получено на карту»." % err
            if moved and no_arrival:
                marked = True
                try:
                    if point_arrival.mark_none(conn, card_id, stamp, author()):
                        conn.commit()
                        message += " Шины не приезжали: начисление точке за выдачу снято."
                except orders.OrderError as err:                          # the move made it a fee of a closed period: the move stays
                    conn.rollback()
                    marked = False
                    message += " Отметка «шины не приезжали» не поставлена: %s" % err
                if marked and own_point() is not None:
                    point_log.record(conn, stamp, author(), own_point(), "move", card_id, "отмена: шины не приезжали")
            if moved:
                order_oth.moved_by_hand(conn, card, stamp, author())      # «На возврат» by hand: the task (2026-11-04)
            if moved:                                                     # «Товар на точке» by hand: «можно забирать» as «приехал» (2026-10-30)
                note = manager.arrived_by_move(conn, card, avito_deliver(conn, stamp), stamp, author())
                note = note or order_intercity.shipped_by_hand(conn, card, author(), stamp, avito_deliver(conn, stamp), people_tell(conn, stamp))
                message = (message + " " + note) if note else message
            if moved and own_point() is not None:                         # «История точки»: the point moved its order on the board
                point_log.record(conn, stamp, author(), own_point(), "move", card_id, "этап «%s»" % orders.get_stage(conn, stage_id)["name"])
            if moved and _ajax():                                         # the board draws the same window from the answer
                try:
                    send = board_offer(conn, card_id, stamp) if own_point() is None else None      # a point sees no messages
                except Exception:                                         # the card did move: no window, the task waits in the card
                    conn.rollback()
                    log.exception("the send window of card %s could not be prepared", card_id)
            elif moved:
                offer_send(conn, card_id, stamp)
        except orders.OrderError as err:
            message, ok = str(err), False
        if _ajax():
            return jsonify(ok=ok, message=message, send=send)
        flash(message, "message" if ok else "error")
        ost = request.form.get("ost")
        if own_point() is not None and ost in points.POINT_STAGES:                 # the cards of «Заказы» on a phone: back to the stage
            return redirect("/orders?ost=" + ost)
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/arrival-back", methods=["POST"])
    @login_required
    def order_arrival_back(card_id):
        """«Вернуть отметку» of «Шины физически не приезжали» (the review 2026-11-26): the fee of the order counts again; the money right."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if not has_right("money"):
            abort(403)
        try:
            undone = point_arrival.unmark_none(conn, card_id, local_iso(), author())
        except orders.OrderError as err:                                   # the fee would come back into a closed period (2026-12-04)
            conn.rollback()
            flash(str(err), "error")
            return redirect("/orders/%d" % card_id)
        if undone:
            conn.commit()
            flash("Отметка снята: начисление точке за выдачу по заказу снова в расчёте.")
        return redirect("/orders/%d" % card_id)

    def _back_ask(card: dict):
        """The question «a new client or the same?» kept by ask_back for this order while it still stands on «На ОТХ» (the office only)."""
        asked = session.get("oth_back") or {}
        return {"question": BACK_QUESTION} if asked.get("card") == card["id"] and card["stage"]["code"] == "oth" and own_point() is None else None

    def _arrived_untold(conn, card: dict):
        """The reason the client of an order on «Товар на точке» was not told «можно забирать» (order_arrived), for the line of the card; None."""
        from .. import order_arrived
        if card["stage"]["code"] != "at_point":
            return None
        if own_point() is not None:                                      # a point: only an order of its own Avito account is its to tell
            from .. import order_points
            if order_points.of_account(conn, card["id"]) is None:
                return None
        from .. import order_call
        if order_call.called(conn, card):                                # no Avito chat: the task «Позвонить…» instead (the owner 2026-11-12)
            return None
        now = local_iso()
        if order_arrived.told(conn, card, now):
            return None
        why = order_arrived.reason(conn, card, now)
        return {"why": why, "advice": order_arrived.advice(why), "send": order_arrived.can_send(why)}

    def _oth_ask(conn, card: dict):
        """The question «Шины остаются на точке» kept by ask_oth for this order, while it still stands on «Товар на точке»."""
        asked = session.get("oth_offer") or {}
        if asked.get("card") != card["id"] or card["stage"]["code"] != "at_point":
            return None
        stages = {s["id"]: s for s in orders.all_stages(conn)}
        target, oth = stages.get(asked.get("stage_id")), orders.role_stage(conn, "oth", card)
        if target is None or oth is None:
            return None
        return {"target": target, "oth": oth, "cancel_reason": asked.get("cancel_reason", ""), "question": OTH_QUESTION}

    def _oth_item_marks(conn, card: dict) -> dict:
        """Item → its «На возврат» by hand (order_oth.item_to_return), while the order is on «На ОТХ»."""
        if card["stage"]["code"] != "oth":
            return {}
        marks = order_oth.item_marks(conn)
        found = {i["id"]: order_oth.item_mark(marks, i["id"], card["entered_at"]) for i in card["items"]}
        return {k: v for k, v in found.items() if v}

    def _to_return_stage(conn, card: dict):
        """The stage of the button «На возврат» of the card: the office, on «На ОТХ», the return not agreed."""
        if card["stage"]["code"] != "oth" or own_point() is not None or not can_post("order_move") or order_oth.return_plan(conn, card["id"]):
            return None
        return orders.role_stage(conn, orders.RETURN_AGREE, card)

    @app.route("/orders/<int:card_id>/oth-agreed", methods=["POST"])
    @login_required
    def order_oth_agreed(card_id):
        """«Согласовано с поставщиком» for an order on «На возврат» or «На ОТХ» (the owner and the partner): the date of the return the operator
        entered (any day not in the past; not Monday, Wednesday or Friday: a hint, order_oth.OFF_DAY), the point sees it."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if card["stage"]["code"] == "oth":
            flash("Сначала переведите заказ на этап «%s»." % orders.stage_name(conn, orders.RETURN_AGREE), "error")
            return redirect("/orders/%d" % card_id)
        typed = {k[len("return_qty_"):]: v for k, v in request.form.items() if k.startswith("return_qty_") and k[len("return_qty_"):].isdigit()}
        seen_raw = str(request.form.get("return_seen") or "")
        try:
            seen = dict(tuple(int(x) for x in pair.split(":")) for pair in seen_raw.split(",") if pair) if seen_raw else None
        except ValueError:
            seen = None
        try:
            qty = None
            given = {int(k): str(v).strip() for k, v in typed.items() if str(v).strip() not in ("", "0")}
            if typed and given != {k: str(v) for k, v in order_oth.return_parts(conn, card).items()}:
                qty = typed                                                # the operator changed what goes back (the owner 2026-11-07)
            moment = local_now()
            day = order_oth.agree(conn, card, moment.date(), local_iso(), author(), request.form.get("return_date", ""), qty=qty,
                                  seen=seen if typed else None)            # the pieces the form showed: a second press or tab changes nothing
            flash("Возврат согласован: точка передаст шины поставщику %s.%s и подпишет акт МХ-3.%s%s"     # another day: a note, not a refusal
                  % (day[8:10], day[5:7], order_oth.off_day_note(day), order_oth.late_note(day, moment)), "ok")                            # (the owner 2026-11-12)
        except (order_oth.OthError, orders.OrderError) as err:
            flash(str(err), "error")
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/merge", methods=["GET"])
    @login_required
    def order_merge_page(card_id):
        """«Объединить заказы» (the owner 2026-10-30): the orders of the card's point to pick, the client and the stage of the new order."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        rows = conn.execute("SELECT id FROM order_card WHERE " + ("point_id = ?" if card["point_id"] else "point_id IS NULL") + " ORDER BY id DESC LIMIT 80",
                            (card["point_id"],) if card["point_id"] else ()).fetchall()
        found = [orders.get_card(conn, r[0]) for r in rows]
        if card_id not in {c["id"] for c in found}:
            found.insert(0, card)
        found = [c for c in found if not order_merge_store.into(conn, c["id"]) and not order_merge_store.is_target(conn, c["id"])]
        stages = [s for s in orders.list_stages(conn, card["stage"]["pipeline_id"]) if s["kind"] == "open" and s["code"] not in orders.RETURN_STAGES]
        return render_template("orders_merge.html", c=card, found=found, stages=stages, ref={c["id"]: order_merge_store._ref(c) for c in found},
                               label=manager.label)

    @app.route("/orders/<int:card_id>/merge", methods=["POST"])
    @login_required
    def order_merge(card_id):
        """The merge itself: one new order, the sources on «Отмена», nothing sent (order_merge.merge)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        picked = [i for i in request.form.getlist("orders") if str(i).isdigit()]
        stage_id = str(request.form.get("stage_id") or "")
        chosen = str(request.form.get("client_from") or "")
        try:
            if not stage_id.isdigit():
                raise orders.OrderError("Выберите этап нового заказа.")
            new = order_merge_store.merge(conn, picked, int(stage_id), local_iso(), author(),
                                          client_from=int(chosen) if chosen.isdigit() else None,
                                          client_name=str(request.form.get("client_name") or "")[:200],
                                          client_phone=str(request.form.get("client_phone") or "")[:40])
        except sqlite3.OperationalError:                                # the base is busy (BEGIN IMMEDIATE): nothing was done
            flash("База занята, ничего не объединено: попробуйте ещё раз через минуту.", "error")
            return redirect("/orders/%d/merge" % card_id)
        except orders.OrderError as err:
            flash(str(err), "error")
            return redirect("/orders/%d/merge" % card_id)
        flash("Заказы объединены в заказ №%d. Никому ничего не отправлено." % new, "ok")
        return redirect("/orders/%d" % new)

    @app.route("/orders/<int:card_id>/unmerge", methods=["POST"])
    @login_required
    def order_unmerge(card_id):
        """«Разъединить»: the sources come back as they were (order_merge.unmerge)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            back = order_merge_store.unmerge(conn, card_id, local_iso(), author())
            flash("Разъединено: заказы %s снова на своих этапах. Никому ничего не отправлено." % ", ".join("№%d" % i for i in back), "ok")
        except sqlite3.OperationalError:
            flash("База занята, ничего не разъединено: попробуйте ещё раз через минуту.", "error")
        except orders.OrderError as err:
            flash(str(err), "error")
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/chain", methods=["POST"])
    @login_required
    def order_chain_link(card_id):
        """«Связать с заказом» (the owner 2026-11-19, task #83): another order of the client typed by its number joins this order's chain."""
        conn = get_conn()
        card_or_404(conn, card_id)
        typed = str(request.form.get("other") or "")[:40]
        other = order_chain.find(conn, typed)
        try:
            if other is None:
                raise orders.OrderError("Заказа с номером «%s» нет: впишите номер МИМ или номер заказа в панели." % typed.strip())
            order_chain.link(conn, card_id, other, local_iso(), author())
            flash("Заказы связаны: в карточке видны номера других заказов клиента.", "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        return redirect("/orders/%d" % card_id)

    def take_rest_url(card_id) -> str:
        return ("/my-point/%d/take-rest" if own_point() is not None else "/orders/%d/take-rest") % card_id

    def take_rest_view(card_id):
        """«Клиент забрал остаток» (order_partial.take_rest, the owner 2026-12-24): GET «было → станет», POST applies. Both orders of the
        pair, the office and the point (its own order: check_access)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if request.method == "POST":
            try:
                plan = order_partial_store.take_rest(conn, card_id, local_iso(), author())
                flash("Клиент забрал остаток: %d шт в заказе №%d, заказ №%d закрыт без продажи." % (plan["will"]["first"], plan["first"], plan["rest"]), "ok")
                return redirect("/orders/%d" % plan["first"])
            except orders.OrderError as err:
                flash(str(err), "error")
                return redirect("/orders/%d" % card_id)
        return render_template("partial_take_rest.html", plan=order_partial_store.take_plan(conn, card_id, local_iso()[:10]),
                               back="/orders/%d" % card_id, action=take_rest_url(card_id))

    @app.route("/orders/<int:card_id>/take-rest", methods=["GET", "POST"])
    @login_required
    def order_take_rest(card_id):
        return take_rest_view(card_id)

    @app.route("/my-point/<int:card_id>/take-rest", methods=["GET", "POST"])
    @login_required
    def mypoint_take_rest(card_id):
        return take_rest_view(card_id)

    @app.route("/orders/partial-over")
    @login_required
    def order_partial_over():
        if own_point() is not None:
            abort(403)
        return render_template("partial_over.html", rows=order_partial_store.over_list(get_conn(), local_iso()[:10]))

    @app.route("/orders/<int:card_id>/partial-issue", methods=["GET", "POST"])
    @login_required
    def order_partial_issue(card_id):
        """«Частичная выдача» of the office (order_partial, №78, the owner 2026-12-03): the same window as the point's «Частично»."""
        from .. import order_partial
        import secrets
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if own_point() is not None:                                       # a point gives in part on «Рабочее место»
            abort(403)
        why = order_partial.why_not(conn, card)
        if why:
            flash(why, "error")
            return redirect("/orders/%d" % card_id)

        def window(card, form, error):
            return render_template("partial_issue.html", card=card, label=manager.label(card), lines=order_partial.held(card), form=form or {},
                                   error=error, token=secrets.token_hex(12), action="/orders/%d/partial-issue" % card["id"],
                                   name=form.get("name", "") if form else "",
                                   phone=form.get("phone", "") if form else "",
                                   p=None, back="/orders/%d" % card["id"], point=False)
        if request.method == "GET":
            return window(card, {}, "")
        form = request.form
        given = {line["item_id"]: form.get("qty_%d" % line["item_id"], "") for line in order_partial.held(card)}
        try:
            from .. import finance_recipients
            new = order_partial.issue(conn, card_id, given, local_iso(), author(), form.get("name", ""), form.get("phone", ""),
                                      rest_paid=form.get("rest_paid") == "yes",      # «Частичная оплата»: the rest confirmed (2026-12-14)
                                      names=finance_recipients.label_fn(conn, app.config["AUTHOR"]))
        except orders.OrderError as err:
            return window(orders.get_card(conn, card_id), form, str(err)), 400
        flash("Выдано частично: заказ на этапе «%s», остаток — заказ №%d на «%s»." % (
            orders.stage_name(conn, "done"), new, orders.stage_name(conn, "oth")), "ok")
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/chain-unlink", methods=["POST"])
    @login_required
    def order_chain_unlink(card_id):
        """«Отвязать» of the chain: this order leaves it, the others stay tied."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if order_chain.unlink(conn, card_id, local_iso(), author()):
            flash("Заказ отвязан от других заказов клиента.", "ok")
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/again", methods=["POST"])
    @login_required
    def order_again(card_id):
        """«Добавить заказ этому клиенту»: a new order of the same client, tied (order_chain.again)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            new, made = order_chain.again(conn, card_id, local_iso(), author(), **_chain_staff(app, conn))
        except orders.OrderError as err:
            flash(str(err), "error")
            return redirect("/orders/%d" % card_id)
        if made:
            flash("Создан новый заказ №%d этому же клиенту, он связан с заказом №%s. Добавьте шины." % (new, manager.label(orders.get_card(conn, card_id))), "ok")
        else:
            flash(TWIN_TEXT % new)
        return redirect("/orders/%d" % new)

    @app.route("/clients/<int:client_id>/new-order", methods=["POST"])
    @login_required
    def client_new_order(client_id):
        """«Добавить заказ» of a client's card (CRM): tied to the client's newest order (order_chain.for_client)."""
        conn = get_conn()
        try:
            new, made = order_chain.for_client(conn, client_id, local_iso(), author(), **_chain_staff(app, conn))
        except orders.OrderError as err:
            flash(str(err), "error")
            return redirect("/clients/%d" % client_id)
        if made:
            flash("Создан новый заказ №%d этому клиенту. Добавьте шины." % new, "ok")
        else:
            flash(TWIN_TEXT % new)
        return redirect("/orders/%d" % new)

    @app.route("/orders/<int:card_id>/arrived-message", methods=["POST"])
    @login_required
    def order_arrived_message(card_id):
        """«Клиенту не сообщили, что шины на точке» (order_arrived): the message «можно забирать» waits in «Сообщения по заказу» and the window
        opens; nothing is sent before «Отправить» there."""
        from .. import order_arrived
        conn = get_conn()
        card_or_404(conn, card_id)
        if not order_arrived.prepare(conn, card_id, local_iso(), author()):
            flash("Заказ уже не на «%s»." % orders.stage_name(conn, "at_point"), "error")
            return redirect("/orders/%d" % card_id)
        return redirect("/orders/%d?messages=1#messages" % card_id)

    @app.route("/orders/<int:card_id>/arrived-told", methods=["POST"])
    @login_required
    def order_arrived_told(card_id):
        """«Клиенту сообщили»: told another way (a call, the Avito app); the message is not sent and nobody is reminded any more."""
        from .. import order_arrived, order_points
        conn = get_conn()
        card_or_404(conn, card_id)
        if own_point() is not None and order_points.of_account(conn, card_id) is None:
            abort(403)                                                    # a point tells only the orders of its own Avito account
        if order_arrived.mark_told(conn, card_id, local_iso(), author()):
            flash("Отмечено: клиенту сообщили. Сообщение «можно забирать» не отправляется.", "ok")
        else:
            flash("Заказ уже не на «%s»." % orders.stage_name(conn, "at_point"), "error")
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/oth-unagree", methods=["POST"])
    @login_required
    def order_oth_unagree(card_id):
        """«Отменить согласование» of the return of «На ОТХ» (the owner and the partner), until the point signs the act МХ-3. The point is told
        (the owner 2026-10-30) by the way of its other order messages (order_notify.tell_point)."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        now = local_iso()
        if order_oth.unagree(conn, card, now, author()):
            if not message_texts.enabled(conn, message_texts.UNAGREED):              # ТЗ 108: switched off: nothing to the point
                told = "не отправлено — " + message_texts.OFF_RESULT
            else:
                told = order_notify.tell_point(conn, app.config.get("SECRET_BOX"), card, message_texts.text(conn, message_texts.UNAGREED, order_label=manager.label(card)), now,
                                               vk_http=app.config.get("VK_HTTP") or urllib_transport)
            flash("Согласование отменено: статус «%s», шины не в продаже, точка не видит дату. Точке: %s." % (order_oth.LABELS[order_oth.AGREE], told), "ok")
        else:
            flash("Отменять нечего: возврат не согласован или акт МХ-3 уже подписан.", "error")
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>/oth-buyer-check", methods=["POST"])
    @login_required
    def order_oth_buyer(card_id):
        """«Есть покупатель — проверить в MIM» of «Согласование возврата» (the owner 2026-12-08): MIM is read, the order goes back on sale
        only when the warehouse of OTH of its point has the tyres (oth_buyer.check)."""
        from .. import oth_buyer
        conn = get_conn()
        card_or_404(conn, card_id)
        client = None
        try:
            client = oth_buyer.open_client(conn, app.config.get("SECRET_BOX"), app.config.get("WEBMIM_HTTP") or urllib_transport)
        except (SecretKeyError, ValueError):
            client = None
        try:
            done, text = oth_buyer.check(conn, card_id, client, local_iso(), author())
        finally:
            if client is not None and hasattr(client, "close"):
                client.close()
        flash(text, "ok" if done else "error")
        return redirect("/orders/%d" % card_id)

    @app.route("/orders/<int:card_id>")
    @login_required
    def order_card_page(card_id):
        conn = get_conn()
        card = card_or_404(conn, card_id)
        point_id = own_point()
        if point_id is not None and card["id"] not in points.own_sales(conn, point_id):     # the owner 13.11: a point opens no card of an order,
            return redirect("/my-point?" + urlencode({"q": card.get("webmim_number") or card["id"]}))   # only «Рабочее место» (its own sale: the card)
        return card_page(conn, card)

    def _terms_margin(conn, card: dict):
        """«Доходность по условиям: X ₽ (17%)» of the card: «Видеть прибыль» or «Видеть бонус + ЕЖ» (never as a point), each part apart in the template."""
        from .. import calc_terms
        if not (sees("bonus") or sees("profit")):
            return None
        return calc_terms.for_card(conn, card)

    def card_page(conn, card: dict, typed=None, status: int = 200):
        """The page of an order. `typed`: what the window sent and could not be saved; the window shows it again, with the error."""
        card_id = card["id"]
        values = dict(card, **typed) if typed else card
        if own_point() is not None:                                      # the comment of an order made from a call named the account (2026-10-29)
            values = dict(values, comment=orders.without_account_names(conn, values.get("comment")))
        stored = orders._row(conn, card_id)
        shown = json.dumps({k: stored[k] for k in orders.EDITABLE}, ensure_ascii=False)     # what the window shows, to save only what is changed on it
        engine.refresh_tasks(conn, card_id, local_iso())
        part = request.args.get("tab") if request.args.get("tab") in ORDER_PARTS else ""
        events = orders.list_events(conn, card_id)
        newest = events[0]["id"] if events else None                     # the journal is read up to its newest record, a hidden one too
        def seen_events(events):
            if not sees("purchase"):                                     # «Закупка: было → стало» (orders.set_purchase): «Видеть закупку»
                events = [e for e in events if e["kind"] != "purchase"]
            if own_point() is not None:                                  # old records of «Письмо поставщику» (removed 2026-11-07): never the point's;
                events = [e for e in events if e["kind"] != "supplier_mail" and not point_no_webmim(e)]     # nor WebMIM (the owner 2026-10-30)
                events = [dict(e, author=POINT_SYSTEM) if POINT_NO_WEBMIM.search(str(e.get("author") or "")) else e for e in events]   # its author too
            return events
        events = seen_events(events)
        acting = from_panel()                                            # sent from another site: the page only
        if newest is not None and acting:                                # the user has seen the journal up to the newest record
            order_alerts.mark_seen(conn, session["user"], card_id, local_iso(), newest)
            conn.commit()
        if acting and own_point() is None and can("orders", "edit") and manager.take(conn, card_id, "открыл заказ", session["user"], local_iso()):     # «взяли в работу»
            events = seen_events(orders.list_events(conn, card_id))     # the same filters again (the purchase never leaks)
        tasks = [t for t in engine.list_tasks(conn, card_id, ("pending", "error", "running")) if t["kind"] != "message"]   # messages: their window
        offer = take_offer(card_id)
        messages = messages_view(conn, card_id, vk_sender(conn, quiet=True) is not None) if own_point() is None else []      # points: none
        open_messages = (bool(messages) and bool(offer or request.args.get("messages")) and any(m["task"]["status"] == "pending" for m in messages)
                         and (can_post("order_messages_send") or bool(request.args.get("messages"))))     # by itself: only for who may send
        mim_window = (bool(request.args.get("mim")) and own_point() is None and can_post("order_webmim_cabinet")    # «Сверка с кабинетом MIM»
                      and webmim_cabinet.enabled(conn))                  # right after the press: the window stays (the owner 2026-11-09)
        open_messages = open_messages and not mim_window                 # one window at a time: its own link opens the messages
        shared_from = order_chain.chat_order(conn, card_id)               # an added order shows the client's chat of its first order (#83 stage 2)
        linked = [dict(ch, shared_from=shared_from if shared_from != card_id else None) for ch in chats_store.chats_of_order(conn, shared_from)]
        links, bind, chat_ref, origin = linked, chat_bind_view(conn, card, linked), orders.chat_link(card["avito_chat"]), None
        money = orders.totals(card["items"])
        if own_point() is not None:                                      # the manager of a point (the owner 2026-10-22): an order not from the
            origin = orders.origin_labels(conn, own_point(), [card_id]).get(card_id)        # point's account is labelled; the chats of other
            account = point_account()                                    # accounts and the client's words in them are not shown
            links = [ch for ch in linked if ch["account_id"] == account]
            if len(links) < len(linked):
                events = [e for e in events if not orders.client_words(e)]
            if origin or len(links) < len(linked):                       # not the point's own order: what was written to the client is named only
                events = [engine.for_point(e) for e in events]
            events = [dict(e, text=orders.without_account_names(conn, e["text"])) for e in events]   # never an account's name (2026-10-29)
            events = [e for e in events if not order_autosend.for_office(e)]                       # «Автосообщение клиенту»: not the point's
            if chat_ref and not chat_ref[1] and chat_ref[0] not in {"/chats/%d" % ch["id"] for ch in links}:
                chat_ref = None                                          # «Открыть чат» of the field: a chat of another account
            if bind:
                bind = dict(bind, **{k: None for k in ("other", "offer") if bind[k] and chats_store.get_chat(conn, bind[k]["chat"])["account_id"] != account})
        # each chat names its Avito account and opens «Чаты» on that account (the partner 2026-11-12: «не видно, с какого аккаунта диалог»);
        # a point never sees an account's name (2026-10-29) and its page «Чаты» is its own account's anyway: the bare address
        names = {} if own_point() is not None else {a["id"]: a["name"] for a in connections.list_accounts(conn)}
        links = [dict(ch, account_name=names.get(ch["account_id"], ""), url=chat_url(ch)) for ch in links]
        if chat_ref and not chat_ref[1] and own_point() is None:        # «Открыть чат» of the field: the same address
            found = chats_store.get_chat(conn, int(chat_ref[0].rsplit("/", 1)[1]))
            chat_ref = (chat_url(found), False) if found else chat_ref
        sendable = [ch for ch in links if ch["account_id"] in {                                      # (a point: its own account's only)
            a["id"] for a in connections.list_accounts(conn) if a["chats_enabled"] and a["chats_send"]}]
        order_chat = order_chat_view(conn, links, sendable)
        return render_template(
            office_page("order_card.html"), messages=messages, open_messages=open_messages, mim_window=mim_window,
            **({"layout": card_layout(conn, session.get("user"))} if office_new() else {}),
            own_sale=own_point() is not None and card_id in points.own_sales(conn, own_point()),     # «Заказы» of the point: no «Возврат»
            delete_arrived=_delete_arrived(conn, card_id) if own_point() is None else "",          # the owner 2026-11-28: always warned
            return_unagreed=orders.unagreed_return(conn, card) if own_point() is None else None,   # «Оформить возврат»: only with a reason
            return_undo=oth_storage.why_not_undo_return(conn, card) is None if own_point() is None and card["stage"]["code"] == "return" else False,
            c=card, entity=point_entity(orders.card_view(card, conn), card) if own_point() else orders.card_view(card, conn), v=values, oth_plan=order_oth.return_plan(conn, card["id"]),
            oth_dates=order_oth.reserve_dates(conn).get(card_id), oth_item_marks=_oth_item_marks(conn, card), storage=_storage(conn, card),
            to_return_stage=_to_return_stage(conn, card), oth_next_day=order_oth.next_return_date(local_now()), oth_today=local_now().date().isoformat(),
            oth_return_parts=order_oth.return_parts(conn, card) if card["stage"]["code"] in order_oth.RETURNING else {},     # «сколько примет поставщик»
            oth_here=order_oth.pieces_here(conn, card) if card["stage"]["code"] in order_oth.RETURNING else {},
            oth_return_seen=",".join("%d:%d" % kv for kv in sorted(order_oth.pieces_here(conn, card).items())) if card["stage"]["code"] in order_oth.RETURNING else "",
            oth_taken={i: dict(t, back=oth_sale.can_untake(conn, card_id, i)) for i, t in oth_sale.taken(conn, card_id).items()},
            buy_auto={i["id"]: orders.auto_purchase(conn, i["id"]) for i in card["items"] if i.get("purchase_manual")} if sees("purchase") else {},
            oth_invoice=order_sheet.oth_invoice(conn, card) if own_point() is None else [],             # a point: no WebMIM (the owner 2026-10-30)
            oth_title=order_sheet.mim_title(conn, card) if card["stage"]["code"] == "oth" and own_point() is None else "",     # a purchase of WebMIM first (2026-11-06)
            oth_parts=order_sheet.mim_parts(conn, card) if card["stage"]["code"] == "oth" and own_point() is None else None,   # its title and row (2026-11-07)
            back_ask=_back_ask(card),
            arrived_untold=_arrived_untold(conn, card),
            chain=order_chain.others(conn, card_id),
            arrive_lines=order_arrive.lines(conn, card_id) if own_point() is None else [],     # «Получил частично» (2026-12-20)
            partial_btn=own_point() is None and can_post("order_partial_issue") and order_partial_store.why_not(conn, card) is None,   # №78
            take_rest=order_partial_store.pair(conn, card_id) and take_rest_url(card_id),        # «Клиент забрал остаток» (2026-12-24)
            merge_into=order_merge_store.into(conn, card_id), merge_ref=order_merge_store.is_ref(conn, card_id), merge_sources=order_merge_store.sources(conn, card_id),
            merge_why=order_merge_store.why_not_unmerge(conn, card_id) if order_merge_store.is_target(conn, card_id) else None,
            merge_items=order_merge_store.items_of(conn, card_id), merge_unordered=order_merge_store.unordered(conn, card),
            oth_at_point=oth_sale.all_from_oth(conn, card) and own_point() is None and can_post("order_oth_at_point"),
            arrival=dict(point_arrival.state(conn, card_id), money=has_right("money")),     # «Шины физически не приезжали?»
            oth_back=oth_sale.why_not(conn, card) is None and own_point() is None and can_post("order_oth_untake"), oth_offers=oth_sale.offers(conn, card) if own_point() is None and can_post("order_oth_take") else {}, oth_ask=_oth_ask(conn, card), was=shown, part=part, tags=no_account_tags(conn, orders.tag_list(typed["tags"]) if typed and "tags" in typed else card["tags"]), known_tags=no_account_tags(conn, _known_tags(conn)), days=int(orders._seconds_on_stage(card["entered_at"], local_now()) // 86400), stage_day=orders.stage_day(orders.stage_since(conn, card)), stage_at=card["entered_at"] if orders.stage_day(card["entered_at"]) == orders.stage_day(orders.stage_since(conn, card)) else "", stages=orders.list_stages(conn, card["stage"]["pipeline_id"]), points=points.list_points(conn),
            pipelines=orders.list_pipelines(conn) if own_point() is None else [],
            sale_channel=_sale_channel(conn, card_id) if own_point() is None and has_right("money") else None,   # «Канал» (2026-12-04): money
            stage_ids={s["code"]: s["id"] for s in orders.list_stages(conn, card["stage"]["pipeline_id"]) if s["code"]},
            events=_with_stubs(events, links), totals=money, return_amount=_return_amount(values, money, card["items"], typed), return_kinds=orders.RETURN_KINDS, sources=orders.SOURCES, deal_kinds=orders.DEAL_KINDS if own_point() is None else POINT_DEAL_KINDS, marks=orders.MARKS,
            tasks=tasks, chat_links=links, order_chat=order_chat, chat_bind=bind, origin=origin, chat_sends=order_autosend.office_sends(chats_store.pending_sends(conn, [ch["id"] for ch in links], local_iso()), own_point() is not None),
            chat_ref=chat_ref, responsible_options=_responsible_options(app, conn, card["responsible"]),
            want_seasons=order_wait.SEASON_NAMES, want_studs=order_wait.STUD_NAMES, want_text=order_wait.describe, match_url=match_url(card),
            client_texts=wait_form_texts(conn, card, sendable, {t["title"] for t in engine.list_tasks(conn, card_id, ("pending",))}),
            send_chats=sendable,
            form_titles=order_wait.FORM_TITLES, silent_title=order_wait.TITLE_SILENT, webmim=webmim_match.card_block(conn, card, with_hints=own_point() is None),
            webmim_cost=order_report.order_webmim(conn, card_id) if sees("purchase") else None,                # the purchase is money
            terms_margin=_terms_margin(conn, card),          # «Доходность по условиям» (calc_terms, 2026-11-30): the owner and the partner only
            webmim_create=webmim_create.button(conn, card, webmim_match.current_server(conn), local_iso()) if can_post("order_webmim_create") else None,
            supplier=supplier_view(conn, card) if can_post("order_webmim_create") and own_point() is None else None,
            supplier_number=order_supplier.number_of(conn, card_id),
            ad_position=deals.ad_position_chat(conn, card) if own_point() is None and can_post("order_ad_position") else None), status, {
            "Cache-Control": "no-store"}            # «Назад» reads the order again: the positions a press added are shown (хвост З6)

    def chat_url(chat):
        """The chat on the page «Чаты», opened on its own account (the list at the left is that account's), whatever account the person
        keeps there: an address from elsewhere, so the kept choice stays (page_prefs). A point's page is its account's: no `acc`."""
        return "/chats/%d" % chat["id"] + ("" if own_point() is not None else "?acc=%d" % chat["account_id"])

    def order_chat_view(conn, links, sendable):
        """The column «Чат Авито» of the order window (the owner 2026-11-09: see the dialog and write to the client from the order): the whole
        thread of the order's chat (the newest of its chats) and the reply field of the page «Чаты», with its values (routes_chats.chats_page).
        `links`: the chats the person may see here (a point: its own account's only, card_page); nothing without the right to see «Чаты»."""
        if not links or not can("chats"):
            return None
        chat = dict(links[0])
        chat["ref"] = deals.ref(chat["id"])
        chat["account_name"] = "" if own_point() is not None else next(                             # a point never sees an account's name
            (a["name"] for a in connections.list_accounts(conn) if a["id"] == chat["account_id"]), "")
        return {"chat": chat, "messages": chats_store.thread(conn, chat), "can_send": any(ch["id"] == chat["id"] for ch in sendable),
                "sig": chats_store.signature(conn, chat["id"]), "reply_token": secrets.token_hex(12), "image_token": secrets.token_hex(12),
                "draft": session.get("draft_%d" % chat["id"], "")}

    def wait_form_texts(conn, card, sendable, titles) -> dict:
        """{title: words} of the forms «Позиция появилась» / «Есть аналоги» / «поставьте цену» of the pending tasks `titles`: those the message by
        itself has, priced as order_wait.check prices them (by the order form, for the account of the chat the form sends to: cli._wait_price_of);
        the words of the lines when the unload cannot be read."""
        wanted = [t for t in order_wait.FORM_TITLES if t in titles]
        if not card["wants"] or not wanted:
            return {}
        try:
            _conn, settings, parsed, ref = context(app)
        except Exception:
            log.exception("the unload for the form of order %s", card["id"])
            return {t: order_wait.client_text(card) for t in wanted}
        day = local_now().date().isoformat()

        def price_of(offer, chat_row):
            account = order_offers.account_for(conn, chat_row=chat_row)
            return order_offers.item_args(conn, settings, parsed, ref, offer.goods_id, day, account)["sale_unit"]
        offers = list(parsed.offers.values())
        return {t: order_wait.form_text(conn, card, offers, price_of, sendable[0]["id"] if sendable else None,
                                        "analog" if t == order_wait.TITLE_ANALOG else "exact") for t in wanted}

    def back(card_id, part=""):
        return redirect("/orders/%d%s" % (card_id, "#" + part if part else ""))

    def supplier_view(conn, card):
        """«Заказ поставщику» (order_supplier.view) against the suppliers' last unload; an unload that cannot be read leaves the lines of
        the stock and the price warning, never the page broken."""
        try:
            _conn, _settings, parsed, _ref = context(app)
        except Exception:
            log.exception("the unload for «Сверка» of order %s", card["id"])
            parsed = None
        return order_supplier.view(conn, card, parsed, local_iso())

    @app.route("/orders/<int:card_id>/tochki/placed", methods=["POST"])
    @login_required
    def order_tochki_placed(card_id):
        """«Оформил вручную» of «Заказать в 4 Точки»: the number of the order of 4 Точки, then «Заказ оформлен» by the ordinary move."""
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            line, refused = order_supplier.mark_tochki(conn, card_id, request.form.get("number", ""), local_iso(), author())
            flash("Номер заказа 4 Точек записан." + (" " + line if line else ""), "ok")
            if refused:
                flash(refused, "error")
        except orders.OrderError as err:
            flash(str(err), "error")
        return back(card_id, "supplier")

    @app.route("/orders/<int:card_id>/delivery/tomorrow", methods=["POST"])
    @login_required
    def order_delivery_tomorrow(card_id):
        """«Перенести на завтра» of «Сверка» (WebMIM: an order for today goes to work before 16:00)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            day = order_supplier.tomorrow(conn, card_id, local_iso(), author())
            flash("Дата доставки перенесена на %s." % day, "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        return back(card_id, "supplier")

    def reconcile_saved_webmim(conn, card_id, changed) -> None:
        card = orders.get_card(conn, card_id)
        number = str(card["webmim_number"]).strip().lstrip("№").strip()
        transfer = card["transfer_number"]
        if (own_point() is not None or card["deal_kind"] != "webmim" or card["stage"]["kind"] != "open"
                or not number.isascii() or not number.isdigit() or not transfer
                or webmim_match.current_server(conn) != "prod" or card_id in webmim_match.made_elsewhere(conn, "prod")
                or card_id in oth_sale.borrowed_ids(conn, card_id)
                or (card["items"] and not {"webmim_number", "transfer_number"}.intersection(changed))):
            return

        def client_of():
            box = app.config.get("SECRET_BOX")
            return None if box is None else webmim_match.client_for(conn, box, app.config.get("WEBMIM_HTTP") or urllib_transport, "prod")

        stamp, who = local_iso(), author()
        try:
            order = webmim_match.read_number(conn, number, client_of, stamp)
            invoice = order.get("invoice")
            if invoice and invoice.casefold() != "".join(transfer.split()).casefold():
                raise orders.OrderError("Номер перемещения в карточке отличается от номера счёта WebMIM.")
            if not order["items"] or webmim_match.draft(order) or webmim_create.cancelled(order):
                raise orders.OrderError("В WebMIM нет позиций оформленного заказа.")
            if card["webmim_id"] and card["webmim_id"] != order["id"]:
                raise orders.OrderError("Номер WebMIM относится к другому заказу поставщика.")
            conn.execute("BEGIN IMMEDIATE")
            latest = orders.get_card(conn, card_id)
            if any(latest[k] != card[k] for k in ("webmim_id", "webmim_number", "transfer_number", "deal_kind", "stage_id")):
                raise orders.OrderError("Карточка изменилась. Обновите её и повторите сохранение.")
            webmim_match.remember_read_order(conn, order)
            if set(webmim_match._pairs(conn, [order]).get(order["id"], ())) - {card_id}:
                raise orders.OrderError("Этот заказ WebMIM связан с другой карточкой панели.")
            if latest["items"]:
                matched = webmim_match.card_block(conn, latest)
                if matched["foreign"]:
                    raise orders.OrderError("Заказ WebMIM не соответствует этой карточке.")
                conn.commit()
                if matched["differences"]:
                    flash("Позиции отличаются. Подробности в блоке «WebMIM».", "warning")
                else:
                    flash("Позиции и количество совпадают с WebMIM.", "ok")
                return
            _conn, settings, parsed, ref = context(app)
            account_id = window_account(conn, {}, card_id)
            lines = []
            for item in order["items"]:
                try:
                    offer = order_search.locate(conn, parsed, goods_id=item["goods_id"]).offer
                except order_search.NotLocated:
                    params = terms_store.get_params(conn)
                    args = dict(goods_id=item["goods_id"], name=item["name"], brand_key="", season="all",
                                diameter=0, territory="", sale_unit=None, terms={},
                                fee_pct=params["fee_pct"], promo_pct=params["promo_pct"])
                else:
                    args = order_offers.offer_args(conn, settings, parsed, ref, offer, stamp[:10], account_id)
                lines.append(dict(args, qty=item["qty"], supplier_price=item["price"], name=item["name"] or args["name"]))
            awaiting_prices = any(line["sale_unit"] is None for line in lines)
            if awaiting_prices and orders._needs_placed(latest["stage"], orders._placed_stage(conn, latest["stage"])):
                raise orders.OrderError("На этом этапе нельзя загрузить позиции без цены продажи.")
            for line in lines:
                orders.add_item(conn, card_id, now=stamp, author=who, commit=False, awaiting_sale_price=awaiting_prices, **line)
            from .. import order_webmim
            order_webmim.snapshot(conn, card_id, stamp, fresh=True)
            orders.add_event(conn, card_id, stamp, who, "webmim", "Позиции загружены из заказа WebMIM.")
            conn.commit()
            flash("Позиции загружены из WebMIM. Укажите цены продажи вручную." if awaiting_prices
                  else "Позиции и количество загружены из WebMIM. Проверьте цену продажи.", "ok")
        except orders.OrderError as err:
            conn.rollback()
            flash("Номера сохранены. Сверка с WebMIM: %s" % err, "warning")
        except Exception:
            conn.rollback()
            log.exception("WebMIM item import for order %s", card_id)
            flash("Номера сохранены. Не удалось загрузить позиции из WebMIM.", "warning")

    @app.route("/orders/<int:card_id>/save", methods=["POST"])
    @login_required
    def order_save(card_id, part=None):
        conn = get_conn()
        card = card_or_404(conn, card_id)
        changes = _touched(conn, {k: v for k, v in request.form.items() if k in orders.EDITABLE}, request.form.get("was"), orders._row(conn, card_id))
        ticked = request.form.get("codes_written_off_was")                # «Коды маркировки списаны» of the window: the date of the mark «Списание»
        if ticked in ("0", "1") and ticked != ("1" if request.form.get("codes_written_off") == "1" else "0"):    # only a tick changed on the page
            changes["codes_written_off_at"] = (card["codes_written_off_at"] or local_now().date().isoformat()) if ticked == "0" else ""
        number_before = card["webmim_number"]
        lacking_before = {t["id"] for t in engine.list_tasks(conn, card_id, ("error",)) if t["kind"] == "message"}
        vk_before = point_before(conn, card_id)
        if changes.get("responsible") == card["responsible"]:
            changes.pop("responsible")                                       # the form shows who answers now: sending that back names nobody new
        # the row of «Позиции» chosen or typed and not added by «+»: «Сохранить» adds it with the rest (the owner 2026-10-23, order №428).
        # A choice in the list fills the text too: a code without the text is what a browser restored after «Назад», not a choice
        typed_row = {"row_" + k: request.form.get(k, "").strip() for k in ("goods_id", "query", "qty", "sale_unit", "sale_auto")}
        typed_row = typed_row if typed_row["row_query"] else {}
        full_opts = own_point() is None and has_right("money") and request.form.get("prepay_opts") == "1"
        # the operator (2026-12-14): no way nor receiver to choose, «Частичная оплата» only — whole by default as for everyone; the way and
        # the receiver stored stay as they are (order_prepay.apply with them, as follow does)
        part_opts = own_point() is None and not full_opts and request.form.get("prepay_part_opts") == "1" and request.form.get("prepay_opts") != "1"
        prepay_whole = ((full_opts or part_opts) and request.form.get("prepay") == "1" and request.form.get("prepay_partial") != "1")
        prepay_was = (card["prepay"], card["prepay_amount"])              # a refusal of «Предоплата» below gives the old sum back (the review)
        prepay_later = False
        try:
            check_responsible(app, conn, changes.get("responsible"), card["responsible"])
            if prepay_whole:                                              # a whole prepayment (2026-12-14): its sum is the order's, by itself
                from .. import order_prepay
                total = order_prepay.order_sum(conn, card_id)
                if total < order_prepay.CENT and typed_row and not card["prepay"]:
                    # a new order's first position typed in the same press: the prepayment is ticked once the position is in (below)
                    prepay_later = True
                    changes.pop("prepay", None)
                    changes.pop("prepay_amount", None)
                elif total < order_prepay.CENT:
                    raise orders.OrderError(order_prepay.NO_SUM)
                else:
                    changes["prepay_amount"] = "%.2f" % total
            changed = orders.update_card(conn, card_id, changes, local_iso(), author())
        except orders.OrderError as err:
            flash(str(err), error_kind(conn, changes, err))
            if typed_row:
                flash("Позиция не добавлена: окно не сохранено.", "error")
            if "stage_id" in request.form or request.form.get("tab") != "money":
                return card_page(conn, card, dict(changes, **typed_row))  # the window comes back with what was typed: nothing saved, nothing moved
            return back(card_id, "money")
        def prepay_apply():
            from .. import finance_recipients, order_prepay
            main = app.config["AUTHOR"]
            pp_form, kept = request.form, set()
            if not full_opts:                                             # the operator never unticks; the way — his choice since 2026-12-15
                was = order_prepay.get(conn, card_id)
                how = request.form.get("prepay_how") == "1" and was["way"] != "balance"
                pp_form = {"prepay_way": request.form.get("prepay_way", "") if how else was["way"],
                           "prepay_receiver": request.form.get("prepay_receiver", "") if how else was["receiver"],
                           "prepay_partial": request.form.get("prepay_partial", "")}
                kept = {was["receiver"]} if was["receiver"] else set()
            # money without a receiver is not counted (the owner 2026-12-15): the way is obligatory when «Предоплата» is ticked anew in an open
            # order; an old ticked one without the way is never refused (its whole sum keeps following the order — the review of #296)
            open_order = not prepay_was[0] and orders._row(conn, card_id)["stage_id"] not in {
                s["id"] for s in orders.all_stages(conn) if (s.get("role") or s["code"]) in order_prepay.CLOSED_ROLES}
            try:
                said = order_prepay.apply(conn, card_id, pp_form, local_iso(), author(), local_now().date().isoformat(),
                                          {o["login"] for o in finance_recipients.choices(conn, main)} | kept, finance_recipients.label_fn(conn, main),
                                          require_way=open_order)
                if said:
                    flash(said, "ok")
            except (orders.OrderError, ValueError) as err:            # finance.FinanceError, b2b_money.MoneyError: a text for the person
                conn.rollback()
                if (prepay_whole and prepay_was[0] and float(prepay_was[1] or 0) > 0
                        and float(orders._row(conn, card_id)["prepay_amount"] or 0) != float(prepay_was[1] or 0)):
                    # the whole sum was written before the refusal: the old one comes back, so its receipt / payment still match it
                    orders.update_card(conn, card_id, {"prepay_amount": "%.2f" % float(prepay_was[1] or 0)}, local_iso(), author())
                flash("Поля заказа сохранены. Предоплата: %s" % err, "error")
        if not prepay_later and (full_opts or (part_opts and orders._row(conn, card_id)["prepay"])):   # «Предоплата»: how, who (2026-12-12); the operator: whole/partial
            prepay_apply()
        if own_point() is None and has_right("money") and "source_point" in request.form:   # «Откуда клиент» = a point (ТЗ 92): money
            try:
                point_payouts.set_source_point(conn, card_id, request.form.get("source_point", ""), request.form.get("source_point_was", ""),
                                               local_iso(), author())
            except point_payouts.PayoutError as err:
                flash(str(err), "error")
        if can("chats", "edit"):                                          # the chat of the order: unlink, move here, bind the offered or the typed one;
            # before the row: the row is priced by the account of the chats the order has after this press (order_offers.account_for)
            unlink, moved, offered = (_int(request.form.get(k)) for k in ("chat_unlink", "chat_move", "chat_bind"))
            if unlink is not None:
                if deals.unbind_chat(conn, card_id, unlink, local_iso(), author()):
                    flash("Чат %s отвязан от заказа." % deals.ref(unlink), "ok")
            elif moved is not None:
                bind_chat(conn, card_id, moved, "field", move=True, deliver=avito_deliver(conn, local_iso()))
            elif offered is not None:
                bind_chat(conn, card_id, offered, "field" if offered == deals.chat_of_field(conn, orders._row(conn, card_id)["avito_chat"]) else "phone",
                          deliver=avito_deliver(conn, local_iso()))
            elif "avito_chat" in changed:
                named = deals.chat_of_field(conn, orders._row(conn, card_id)["avito_chat"])
                if named is not None:
                    bind_chat(conn, card_id, named, "field", deliver=avito_deliver(conn, local_iso()))
        elif "avito_chat" in changed:                                     # no section «Чаты»: the free chat of the typed field is bound all the same
            named = deals.chat_of_field(conn, orders._row(conn, card_id)["avito_chat"])
            if named is not None and not chats_store.get_chat(conn, named)["unlinked"]:    # a chat the owner unlinked: «Чаты» only
                bind_chat(conn, card_id, named, "field", deliver=avito_deliver(conn, local_iso()))
        refused = None
        if typed_row:
            try:
                by_text = add_typed_item(conn, card_id, request.form)
                flash("Сохранено, позиция добавлена.", "ok")
                if by_text:
                    flash("Добавлено по тексту: %s." % by_text)
            except orders.OrderError as err:
                refused = err                                              # the fields stay saved; the window comes back with the row typed
                flash("Поля заказа сохранены. Позиция не добавлена: %s" % err, "error")
        elif part == "items":                                              # «+» with no row chosen: the fields are saved, the row is not there
            flash("Поля заказа сохранены. Позиция не выбрана: начните вводить модель и выберите шину из списка.", "error")
        else:
            flash("Сохранено.", "ok")
        if prepay_later and refused is None:                              # the first position is in: the whole prepayment now (2026-12-14)
            from .. import order_prepay
            total = order_prepay.order_sum(conn, card_id)
            if total < order_prepay.CENT:
                flash("Предоплата не отмечена: %s" % order_prepay.NO_SUM, "error")
            else:
                orders.update_card(conn, card_id, {"prepay": "1", "prepay_amount": "%.2f" % total}, local_iso(), author())
                prepay_apply()
        elif prepay_later:
            typed_row = dict(typed_row, prepay=1)                         # the window keeps the tick: nothing of it is saved without the position
        prepay_follow(conn, card_id)                                      # a whole prepayment follows the positions typed (2026-12-14)
        point_fixed(conn, card_id, vk_before)                             # the fields and the typed row saved: the point's VK messages
        row = orders._row(conn, card_id)
        typed_number = bool(row["webmim_number"]) and "webmim_number" in changed     # the transfer number from MIM's cabinet, at the end
        if row["webmim_number"] and (("webmim_number" in changed and not number_before) or "webmim_id" in changed):
            # placed in WebMIM (the number appeared, or the id for the API came): the purchase from there; a corrected number keeps the purchase
            _conn, _settings, parsed, _ref = context(app)
            prices, source = order_offers.webmim_purchase(conn, orders.get_card(conn, card_id), parsed, app.config)
            orders.refresh_purchase(conn, card_id, prices, source, local_iso(), author())
        if not typed_row and "stage_id" not in request.form and {"webmim_number", "transfer_number"}.intersection(request.form):
            reconcile_saved_webmim(conn, card_id, changed)
        if lacking_before:                                                # a lacking value typed (the transfer number): the window opens
            engine.refresh_tasks(conn, card_id, local_iso())
            if any(t["id"] in lacking_before for t in engine.list_tasks(conn, card_id, ("pending",))):
                offer_waiting(conn, card_id)                              # a move of this press below offers its own messages instead
        if refused is not None:                                           # the press meant the position and the move: no move without it
            if typed_number:
                cabinet_after_save(conn, card_id, number_before)
            if "stage_id" in request.form:
                flash("Заказ не перенесён: позиция не добавлена.", "error")
            return card_page(conn, card_or_404(conn, card_id), typed_row)
        new_want = typed_want(conn, card_id)                              # the line «Что нужно клиенту» typed in the card: saved with the window
        if new_want == "refused" and "stage_id" in request.form:
            return back(card_id, "wants")                                 # no move without the line the press meant
        if "stage_id" in request.form:                                    # a stage of the window: the fields are saved first, then the move
            asked = oth_offer(conn, card_or_404(conn, card_id), _int(request.form.get("stage_id")))
            if asked is not None:                                         # the fields are saved (the reason too); the move asks first
                if typed_number:
                    cabinet_after_save(conn, card_id, number_before)
                return ask_oth(card_id, asked)
            going_back = back_offer(conn, card_or_404(conn, card_id), _int(request.form.get("stage_id")))
            if going_back is not None:                                    # the fields are saved; a new client or the same asks first
                if typed_number:
                    cabinet_after_save(conn, card_id, number_before)
                return ask_back(card_id, going_back)
            asked_rest = rest_ask(conn, card_id, _int(request.form.get("stage_id")))
            if asked_rest is not None:                                    # the fields are saved; «Остаток получен?» asks first (2026-12-14)
                if typed_number:
                    cabinet_after_save(conn, card_id, number_before)
                return asked_rest
            asked_tk = tk_ask(conn, card_id, _int(request.form.get("stage_id")))
            if asked_tk is not None:                                      # the fields are saved; «Кто получил оплату?» asks first (2026-12-15)
                if typed_number:
                    cabinet_after_save(conn, card_id, number_before)
                return asked_tk
            try:
                stage_id = _int(request.form.get("stage_id"))
                if stage_id is None:
                    raise orders.OrderError("Этап выбран неверно.")
                stamp = local_iso()
                if orders.move_card(conn, card_id, stage_id, stamp, author(), rest_paid=request.form.get("rest_paid") == "yes"):
                    order_oth.moved_by_hand(conn, card, stamp, author())
                    note = manager.arrived_by_move(conn, card, avito_deliver(conn, stamp), stamp, author())     # as it was before the press
                    note = note or order_intercity.shipped_by_hand(conn, card, author(), stamp, avito_deliver(conn, stamp), people_tell(conn, stamp))
                    flash("Заказ перенесён." + (" " + note if note else ""))
                    offer_send(conn, card_id, stamp)
            except orders.OrderError as err:
                flash(str(err), "error")                                  # the fields stay saved; the refusal is a red record of the journal
        elif request.form.get("wait_on") == "1" and card["stage"]["code"] in WAIT_FROM:
            put_waiting(conn, card_id)                                    # «Лист ожидания» of the card: the same tick as in a new order
        if typed_number:                                                  # after the move: the messages its rules made can go with the number
            cabinet_after_save(conn, card_id, number_before)
        part = part or request.form.get("tab", "") or ("wants" if new_want or request.form.get("want_add") else "")
        return back(card_id, part if part in ORDER_PARTS else "")

    def unsaid(text: str) -> None:
        """Take back a banner of this request not shown yet (a later one says it better)."""
        session["_flashes"] = [f for f in session.get("_flashes", []) if f[1] != text]

    def typed_want(conn, card_id):
        """The new line of «Что нужно клиенту» is in the window's form (want_…, the owner 2026-11-26: a line typed and not added was lost):
        any size, brand, model or code typed adds it with «Сохранить» or «Добавить строку». Returns "added", "refused" (a red flash) or ""."""
        form = request.form
        if not any(form.get("want_" + k, "").strip() for k in ("width", "profile", "radius", "brand", "model", "code")):
            if form.get("want_add"):
                unsaid("Сохранено.")
                flash("Поля заказа сохранены. Строка не добавлена: укажите размер, бренд, модель или артикул.", "error")
            return ""
        if not can_post("order_want_add"):
            return ""
        data = {key: form.get("want_" + key, "") for key in ("brand", "model", "width", "profile", "radius", "season", "studded", "qty", "code")}
        data["any_brand"] = "1" if form.get("want_any_brand") else "0"
        data["any_size"] = "1" if form.get("want_any_size") else "0"
        try:
            order_wait.add_want(conn, card_id, data, local_iso(), author())
        except orders.OrderError as err:
            unsaid("Сохранено.")                                           # one banner: the fields are saved, the line is not
            flash("Поля заказа сохранены. Строка «Что нужно клиенту» не добавлена: %s" % err, "error")
            return "refused"
        return "added"

    def put_waiting(conn, card_id) -> None:
        """«Поставить в ожидание» ticked in the card (the owner 2026-11-26: the same block whatever the order came from, a chat among them):
        the fields are saved, the order goes to «Ожидает наличие» (what it lacks for it: a red flash, the order stays)."""
        try:
            stage, events = wait_stage(conn, orders._row(conn, card_id), len(order_wait.list_wants(conn, card_id)), orders.get_card(conn, card_id))
            stamp = local_iso()
            if orders.move_card(conn, card_id, stage["id"], stamp, author()):
                for kind, text in events:
                    orders.add_event(conn, card_id, stamp, author(), kind, text)
                conn.commit()
                flash("Заказ поставлен в лист ожидания: этап «%s»." % stage["name"])
        except orders.OrderError as err:
            flash(str(err), "error")

    def cabinet_after_save(conn, card_id, number_before) -> None:
        """A WebMIM number typed in the order window (the partner places orders by hand in MIM's cabinet, the owner 2026-11-09): its
        «Номер перемещения» from the cabinet right away (webmim_cabinet.after_save: one quick read), the messages «заказ оформлен» that
        waited for it go (order_placed.send_waiting, as the window «Подтверждение»). Never fails the save: the hourly reading is there."""
        if own_point() is not None or not webmim_cabinet.enabled(conn):
            return
        stamp = local_iso()

        def send(order_id):
            return order_placed.send_waiting(conn, order_id, stamp, author(), avito_deliver(conn, stamp), vk_sender(conn))

        def client_of():
            box = app.config.get("SECRET_BOX")
            return None if box is None else webmim_match.client_for(conn, box, app.config.get("WEBMIM_HTTP") or urllib_transport, "prod")
        try:
            result, lines = webmim_cabinet.after_save(conn, card_id, client_of, stamp, send, number_before)
        except Exception:                                                 # noqa: BLE001  the fields are saved; the hourly reading takes it
            conn.rollback()
            log.exception("the transfer number of MIM's cabinet after the save of order %s", card_id)
            return
        if result == "written":
            flash("Номер перемещения взят из кабинета MIM: %s." % orders._row(conn, card_id)["transfer_number"], "ok")
        for line in lines:
            flash(line, placed_kind(line))

    @app.route("/orders/<int:card_id>/autosave", methods=["POST"])
    @login_required
    def order_autosave(card_id):
        """One field of the window saved by itself (the owner 2026-11-02: the client's name, the phone, the point, the deal, the responsible; 2026-11-11: the date),
        checked and written in the journal as «Сохранить» does; the rights are «Сохранить»'s (a point has none). JSON: {ok, value} — the
        value as stored, for the window's `was` — or {ok: false, error}."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        key = request.form.get("field", "")
        if key not in AUTOSAVED or key not in request.form:
            return jsonify(ok=False, error="Это поле само не сохраняется: нажмите «Сохранить»."), 400
        changes = _touched(conn, {key: request.form[key]}, request.form.get("was"), orders._row(conn, card_id))
        if changes.get("responsible") == card["responsible"]:
            changes.pop("responsible")                                       # as «Сохранить»: who answers now is nobody new
        lacking_before = {t["id"] for t in engine.list_tasks(conn, card_id, ("error",)) if t["kind"] == "message"}
        vk_before = point_before(conn, card_id)
        try:
            check_responsible(app, conn, changes.get("responsible"), card["responsible"])
            changed = orders.update_card(conn, card_id, changes, local_iso(), author())
        except orders.OrderError as err:
            return jsonify(ok=False, error=str(err)), 400
        point_fixed(conn, card_id, vk_before)
        if changed and lacking_before:                                    # a lacking value typed (the phone): the waiting messages, as «Сохранить»
            engine.refresh_tasks(conn, card_id, local_iso())
            if any(t["id"] in lacking_before for t in engine.list_tasks(conn, card_id, ("pending",))):
                offer_waiting(conn, card_id)
        return jsonify(ok=True, value=orders._row(conn, card_id)[key])

    @app.route("/orders/webmim")
    @login_required
    def orders_webmim_page():
        """«Сверка с WebMIM»: the panel's orders without a pair, the WebMIM orders nobody is paired with, the suggestions. Reads the snapshot only."""
        conn = get_conn()
        return render_template("orders_webmim.html", r=webmim_match.reconcile(conn, local_now().date()))

    @app.route("/orders/<int:card_id>/webmim/link", methods=["POST"])
    @login_required
    def order_webmim_link(card_id):
        """«Это он»: a person confirms the WebMIM order of a suggestion; the number and the id go to the order (its journal says so)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            order = webmim_match.link(conn, card_id, request.form.get("order", ""), local_iso(), author())
            flash("Заказ сопоставлен с заказом WebMIM №%s." % (order["number"] or order["id"]), "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        except sqlite3.OperationalError:                                  # the base is busy longer than its wait: nothing was written
            flash("База занята, попробуйте ещё раз.", "error")
        if request.form.get("back") == "webmim":
            return redirect("/orders/webmim")
        return back(card_id, "webmim")

    def people_tell(conn, stamp: str):
        """The owner's and the partner's Telegram (order_notify.tell_people with the panel's keys) for order_intercity; never raises. Never to
        the person who moved it working as a point (common.own_logins)."""
        from .common import own_logins
        skip = own_logins(conn)

        def tell(logins, text):
            return order_notify.tell_people(conn, app.config.get("SECRET_BOX"), logins, text,
                                            tg_http=app.config.get("TG_HTTP") or order_notify.urllib_transport, now=stamp, skip_logins=skip)
        return tell

    def avito_deliver(conn, stamp: str):
        """deliver(chat row, text, token) for order_placed: chats.send_reply from the Avito account of the chat; None without the master key."""
        box = app.config.get("SECRET_BOX")
        if box is None:
            return None

        def deliver(chat_row, text, token):
            chat = chats_store.get_chat(conn, chat_row)
            client_id = connections.get_secret(conn, box, "avito", chat["account_id"], "client_id")
            client_secret = connections.get_secret(conn, box, "avito", chat["account_id"], "client_secret")
            if not client_id or not client_secret:
                raise chats_store.ChatError("У аккаунта не заданы ключи Авито.")
            client = AvitoClient(client_id, client_secret, http=app.config.get("AVITO_HTTP") or urllib_transport, allow_write=True)
            chats_store.send_reply(conn, client, chat_row, text, token, stamp, author())
        return deliver

    def point_before(conn, card_id) -> dict:
        """What the point's VK messages of the order are made from, before a change (vk_point_fix.snapshot); {} for a point's own save."""
        return {} if own_point() is not None else vk_point_fix.snapshot(conn, card_id, local_iso())

    def point_fixed(conn, card_id, before: dict) -> None:
        """The order saved (committed): the messages the panel sent to the point in VK are made right — the client, the positions, the dates…
        (vk_point_fix; the owner 2026-11-24/25). Only this order; nothing for a point's own save. Never fails the save."""
        if not before or own_point() is not None:
            return
        try:
            box, http = app.config.get("SECRET_BOX"), vk_point_fix.short_http(app.config.get("VK_HTTP") or urllib_transport)
            send, edit = vk_send.sender_for(conn, box, http=http), vk_send.editor_for(conn, box, http=http)
        except Exception:                                                 # noqa: BLE001  a key that cannot be read: nothing to VK
            log.exception("the key of the VK community could not be read")
            return
        vk_point_fix.order_changed(conn, card_id, before, local_iso(), author(), send, edit)

    def vk_sender(conn, quiet=False):
        """send(peer_id, text, random_id=) through the VK community; None without the master key or the key of the community.
        `quiet`: the page only asks whether VK can be written to (no record of a key that cannot be read on every view)."""
        try:
            return vk_send.sender_for(conn, app.config.get("SECRET_BOX"), http=app.config.get("VK_HTTP") or urllib_transport)
        except Exception:                                                 # a key that cannot be read: the message waits, the press goes on
            if not quiet:
                log.exception("the key of the VK community could not be read")
            return None

    @app.route("/orders/<int:card_id>/webmim/create", methods=["POST"])
    @login_required
    def order_webmim_create(card_id):
        """«Оформить в WebMIM» / «Досоздать в WebMIM»: a person's press makes the order in WebMIM (webmim_create; the test and the live server, the
        owner and the partner). The result is shown and is a record of the order's journal; the stage stays. After the first full success: order_placed.on_placed
        (the client's message)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        server = webmim_match.current_server(conn)
        try:
            client = None
            if server in webmim_create.CREATE_SERVERS and app.config.get("SECRET_BOX") is not None:
                client = webmim_match.client_for(conn, app.config["SECRET_BOX"], app.config.get("WEBMIM_HTTP") or urllib_transport, server)
            try:
                seen = request.form.get("seen", "")                      # the window «Подтверждение»: what it showed must still be the order
                result = webmim_create.place(conn, card_id, client, server, local_iso(), local_now().date(), author(), seen=seen)
            finally:
                if client is not None:
                    client.close()
            flash(result["text"], "ok" if result["ok"] else "error")
            if result.get("stage_error"):                                 # the order is made in WebMIM, its stage is not: a red line of its own
                flash(result["stage_error"], "error")
            if result["ok"]:                                              # the first full success only: a done order refuses a press
                stamp = local_iso()
                state = webmim_create.get_state(conn, card_id) or {"webmim_id": ""}
                order_sheet.enroll(conn, card_id, stamp)                  # placed in WebMIM: its rows go to the Google table (if on and the stage moved)
                conn.commit()
                for line in order_placed.on_placed(conn, card_id, state["webmim_id"], stamp, author(), avito_deliver(conn, stamp), vk_sender(conn)):
                    flash(line, placed_kind(line))
                offer_waiting(conn, card_id)                              # what is left to send opens «Сообщения по заказу»
                if webmim_cabinet.enabled(conn) and can_post("order_webmim_cabinet"):    # the window «Подтверждение» stays: «Сверка с кабинетом MIM»
                    return redirect("/orders/%d?mim=1#supplier" % card_id)
        except orders.OrderError as err:
            flash(str(err), "error")
        except SecretKeyError:
            flash("Секреты не читаются: проверьте мастер-ключ.", "error")
        except sqlite3.OperationalError:                                  # the base is busy longer than its wait (before or after WebMIM)
            flash("База занята: итог нажатия мог не сохраниться. Обновите страницу через минуту: если итог неизвестен, кнопка закрыта, "
                  "пока вы не проверите кабинет WebMIM (блок «WebMIM» заказа).", "error")
        return back(card_id, "webmim")

    @app.route("/orders/<int:card_id>/webmim/cabinet", methods=["POST"])
    @login_required
    def order_webmim_cabinet(card_id):
        """«Сверка с кабинетом MIM» of the window «Подтверждение» (webmim_cabinet.poll): asked every few seconds by the page, JSON. Reads the
        cabinet (the login, the list, the logout); the number found goes into an empty «Номер перемещения», and its one write sends the
        messages «заказ оформлен» that waited for it (order_placed.send_waiting, as on_placed). The sums: with the right «money» only."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if own_point() is not None:
            abort(403)
        stamp = local_iso()

        def send(order_id):
            return order_placed.send_waiting(conn, order_id, stamp, author(), avito_deliver(conn, stamp), vk_sender(conn))

        def client_of():                                                  # a new client a poll: its logout in poll (with)
            box = app.config.get("SECRET_BOX")
            return None if box is None else webmim_match.client_for(conn, box, app.config.get("WEBMIM_HTTP") or urllib_transport, "prod")
        try:
            result = webmim_cabinet.poll(conn, card_id, client_of, stamp, send)
        except SecretKeyError:
            result = {"state": "error", "final": True, "text": "секреты не читаются: проверьте мастер-ключ"}
        except sqlite3.OperationalError:
            conn.rollback()
            result = {"state": "wait", "final": False, "text": "база занята, проверю ещё раз"}
        except Exception:                                                 # noqa: BLE001  the window never breaks
            conn.rollback()
            log.exception("«Сверка с кабинетом MIM» of order %s", card_id)
            result = {"state": "error", "final": True, "text": "сбой панели, номер возьмёт почасовое чтение"}
        if not sees("purchase"):
            result = {k: v for k, v in result.items() if k not in ("sum", "purchase", "sum_differs")}
        return jsonify(result)

    @app.route("/orders/<int:card_id>/webmim/resolve", methods=["POST"])
    @login_required
    def order_webmim_resolve(card_id):
        """The way out of a shut button (webmim_create.held_back: a lost answer, a made order's id cleared): after a look at WebMIM's cabinet
        the owner or the partner says «заказ есть» (its id or number go to the card, «Досоздать» adds what lacks) or «заказа нет» (a new press
        is open). «Заказ есть» goes in two steps: the order typed is read from WebMIM (GETs only) and shown — its date, its positions, what
        «Досоздать» adds (kept in the session for the card) — and only the person's confirmation of that reading takes the mark off. A record
        of the journal; nothing is written to WebMIM."""
        conn = get_conn()
        card_or_404(conn, card_id)
        found, confirm, other = request.form.get("found") == "1", request.form.get("confirm", ""), request.form.get("other") == "1"
        manual = request.form.get("found") == "manual"          # «недосоздан», the rest added in the cabinet by hand (webmim_create.manual_done)
        session.pop("webmim_check", None)
        state = webmim_create.get_state(conn, card_id)
        server = state["server"] if state else webmim_match.current_server(conn)    # the cabinet of the press, not of today's choice
        client = None
        try:
            known = bool(state and state["webmim_id"])           # «Заказа нет» reads the order the button made first (webmim_create._gone)
            if (found or known) and server in webmim_create.CREATE_SERVERS and app.config.get("SECRET_BOX") is not None:
                try:
                    client = webmim_match.client_for(conn, app.config["SECRET_BOX"], app.config.get("WEBMIM_HTTP") or urllib_transport, server)
                except webmim_orders.OrdersError:
                    if not manual:
                        raise
            if manual:
                flash(webmim_create.manual_done(conn, card_id, client, local_iso(), author(), request.form.get("checked") == "1"), "ok")
            elif found and not confirm:
                seen = webmim_create.check(conn, card_id, client, local_iso(), webmim_id=request.form.get("webmim_id", ""),
                                           number=request.form.get("webmim_number", ""), other=other)
                session["webmim_check"] = dict(seen, card=card_id, other_ok=other)
                flash("Заказ WebMIM прочитан: сверьте дату и позиции в блоке «WebMIM» и подтвердите.", "ok")
            else:
                text = webmim_create.resolve(conn, card_id, found, local_iso(), author(), webmim_id=request.form.get("webmim_id", ""),
                                             number=request.form.get("webmim_number", ""), client=client, confirm=confirm, other=other)
                flash(text, "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        except SecretKeyError:
            flash("Секреты не читаются: проверьте мастер-ключ.", "error")
        except sqlite3.OperationalError:
            flash("База занята, попробуйте ещё раз.", "error")
        finally:
            if client is not None:
                client.close()
        return back(card_id, "webmim")

    @app.route("/orders/<int:card_id>/note", methods=["POST"])
    @login_required
    def order_note(card_id):
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            orders.add_note(conn, card_id, request.form.get("text", ""), local_iso(), author())
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id)

    def add_typed_item(conn, card_id, form) -> str:
        """The row of «Позиции» to the order, by «+» and by «Сохранить» alike: the position chosen in the list or the one the text names exactly,
        its pieces, the price typed (empty = the panel's). Returns the name found by the text, or ""; OrderError when it is not added."""
        code, text = form.get("goods_id", "").strip(), form.get("query", "").strip()
        if not text:                                     # a choice in the list fills the text too: a code alone is what a browser restored after «Назад»
            raise orders.OrderError("Позиция не выбрана: начните вводить модель и выберите шину из списка.")
        args, by_text, notes, warning = row_item(conn, code, text, form.get("sale_unit", ""), orders._row(conn, card_id)["deal_kind"] == "stock",
                                                 window_account(conn, {}, card_id), form.get("sale_auto", ""))
        stamp = local_iso()
        orders.add_item(conn, card_id, qty=form.get("qty", "1"), now=stamp, author=author(), commit=False, **args)
        order_search.write_notes(conn, card_id, notes, stamp, author())   # where it came from (the base of positions, a moved code)
        conn.commit()
        if warning:                                                       # added without a stock today: said on the page at once
            flash(warning, "error")
        return by_text

    def point_tyre(conn, card_id, form):
        """A tyre the point sells from its own stock, typed: the name, the quantity, the price (order_offers.point_item_args, «шина точки
        без кода»; no catalog, no supplier). Its own sale is «Из наличия точки»: a sale of its account still «через WebMIM» becomes one —
        unless the manager put the supplier's tyres in it (then it is his: refused)."""
        args = order_offers.point_item_args(conn, form.get("name", ""), form.get("sale_unit", ""))
        if orders._row(conn, card_id)["deal_kind"] != "stock" and any(i["goods_id"] != orders.POINT_GOODS and i["qty"] > 0
                                                                     for i in orders.get_card(conn, card_id)["items"]):
            raise orders.OrderError("В заказе есть шины поставщика: заказ ведёт менеджер, шину точки в него добавить нельзя.")   # the review
        try:
            if orders._row(conn, card_id)["deal_kind"] != "stock":
                orders.update_card(conn, card_id, {"deal_kind": "stock"}, local_iso(), author(), commit=False)
            orders.add_item(conn, card_id, qty=form.get("qty", "1"), now=local_iso(), author=author(), **args)
        except orders.OrderError:
            conn.rollback()                                                # the deal stays as it was when the tyre is refused
            raise

    @app.route("/orders/<int:card_id>/items/add", methods=["POST"])
    @login_required
    def order_item_add(card_id):
        conn = get_conn()
        card_or_404(conn, card_id)
        if own_point() is not None:                                        # a point's own sale: a tyre of its own, typed (the owner 2026-10-31)
            try:
                point_tyre(conn, card_id, request.form)
            except orders.OrderError as err:
                flash(str(err), "error")
            return back(card_id, "sale")
        if "was" in request.form:                                          # «+» of the card's window sends the whole window (the owner 2026-10-26:
            return order_save(card_id, part="items")                       # «Точка» was lost): its fields are saved as by «Сохранить», with the row
        vk_before = point_before(conn, card_id)
        try:
            by_text = add_typed_item(conn, card_id, request.form)
            if by_text:
                flash("Добавлено по тексту: %s." % by_text)
            prepay_follow(conn, card_id)
            point_fixed(conn, card_id, vk_before)
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "sale" if own_point() else "items")     # a point: its block «Продажа точки»

    @app.route("/orders/<int:card_id>/point-sale", methods=["POST"])
    @login_required
    def order_point_sale(card_id):
        """«Продажа точки» (the owner 2026-10-30): the point edits its own sale (check_access: common.POINT_SALE_PAGES) — the client's
        name and phone, the date and the comment; the positions and their prices by /items. Nothing else of the order is the point's."""
        conn = get_conn()
        card_or_404(conn, card_id)
        changes = {k: request.form.get(k, "") for k in POINT_SALE_FIELDS if k in request.form}
        if changes.get("comment") == orders.without_account_names(conn, orders._row(conn, card_id)["comment"]):
            changes.pop("comment")                                         # shown without an account's name: unchanged, never overwritten so
        try:
            orders.update_card(conn, card_id, changes, local_iso(), author(), link_client=False)   # the CRM client: the manager's (the review)
            flash("Сохранено.", "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        return back(card_id, "sale")

    @app.route("/orders/<int:card_id>/items/<int:item_id>/oth-take", methods=["POST"])
    @login_required
    def order_oth_take(card_id, item_id):
        """«Взять с ОТХ»: the supplier's position gives its pieces to the tyres of an order on «На ОТХ» at the order's point (oth_sale)."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if item_id not in {i["id"] for i in card["items"]}:
            abort(404)
        try:
            raw = str(request.form.get("from_item") or "").strip()      # «-N»: the manual row N of «Свой остаток (ОТХ)» (oth_stock.manual_rows)
            source = -(_int(raw[1:]) or 0) if raw.startswith("-") else (_int(raw) or 0)
            whole = oth_swap.take_target(conn, card_id, item_id, source) if source > 0 else None
            if whole is not None:                                          # all the tyres of A, B holds nothing else: A takes the client
                stamp = local_iso()
                oth_swap.take_client(conn, card_id, item_id, source, stamp, author())
                flash("Клиент взял все шины заказа №%d: заказ продолжается там, этот ушёл в «Отмену»." % whole, "ok")
                tell_at_point(conn, whole, orders.role_stage(conn, "at_point", orders.get_card(conn, whole)), stamp)
                return redirect("/orders/%d" % whole)
            vk_before = point_before(conn, card_id)
            pieces = oth_sale.take(conn, card_id, item_id, source, local_iso(), author())
            point_fixed(conn, card_id, vk_before)
            flash("Взято с ОТХ: %d шт. В WebMIM оформится только недостающее." % pieces)
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "items")

    @app.route("/orders/<int:card_id>/items/<int:item_id>/oth-untake", methods=["POST"])
    @login_required
    def order_oth_untake(card_id, item_id):
        """«Вернуть на ОТХ»: the position «с ОТХ» goes back to its old order."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if item_id not in {i["id"] for i in card["items"]}:
            abort(404)
        try:
            vk_before = point_before(conn, card_id)
            pieces = oth_sale.untake(conn, card_id, item_id, local_iso(), author())
            point_fixed(conn, card_id, vk_before)
            flash("Возвращено на ОТХ: %d шт. Если шины нужны у поставщика, добавьте позицию заново." % pieces)
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "items")

    @app.route("/orders/<int:card_id>/oth-at-point", methods=["POST"])
    @login_required
    def order_oth_at_point(card_id):
        """«Шины уже на точке — перевести на «Товар на точке»» (the owner 2026-10-30): every tyre is taken from «На ОТХ», so the order goes
        past «Заказ оформлен» and «Перемещение» (no WebMIM) by the ordinary move with the rules of the stage (the reservation of three days);
        the client hears the message of the arrival as after the point's «приехал», the point its own text (order_notify.tell_point)."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if not oth_sale.all_from_oth(conn, card):
            flash("Перевести сразу на «%s» можно, когда все шины заказа взяты с ОТХ и заказ ещё не оформлен." % orders.stage_name(conn, "at_point"), "error")
            return back(card_id)
        oth_to_point(conn, card_id)
        return back(card_id)

    def oth_to_point(conn, card_id) -> bool:
        """An order whose tyres all come from «На ОТХ» goes to «Товар на точке» past «Заказ оформлен» (no WebMIM): the client hears «можно
        забирать», the point its own text; the result is flashed. False: not moved."""
        stage = orders.role_stage(conn, "at_point", orders.get_card(conn, card_id))
        now = local_iso()
        try:
            # no date of delivery is put: the tyres are at the point, «Товар в наличии на точке» is shown instead (the owner 2026-10-30)
            if stage is None or not orders.move_card(conn, card_id, stage["id"], now, author()):
                flash("Заказ уже перевели: обновите страницу.", "error")
                return False
        except orders.OrderError as err:
            flash(str(err), "error")
            return False
        tell_at_point(conn, card_id, stage, now)
        return True

    def tell_at_point(conn, card_id, stage: dict, now: str) -> None:
        """The order has just gone to «Товар на точке» with tyres from «На ОТХ»: the client hears «можно забирать», the point its own text;
        the result is flashed (oth_to_point, a swap of the client: oth_swap)."""
        card = orders.get_card(conn, card_id)
        sent, note = manager.tell_client_arrived(conn, card_id, avito_deliver(conn, now), now, author())     # without a WebMIM number, the text without it: order_manager
        if not message_texts.enabled(conn, "oth_point"):                    # ТЗ 108: switched off: nothing to the point
            told = "не отправлено — " + message_texts.OFF_RESULT
        else:
            told = order_notify.tell_point(conn, app.config.get("SECRET_BOX"), card, oth_sale.point_text(conn, card, now), now,
                                           vk_http=app.config.get("VK_HTTP") or urllib_transport, remember=vk_point_fix.OTH_HOLD)
        flash("Заказ на «%s». %s Точке: %s." % (stage["name"], note, told), "ok" if sent else "error")

    def _storage(conn, card: dict):
        """The block of a record of storage, and of the order cancelled by the move to «На ОТХ» while it may still get the tyres back
        (oth_storage, the owner 2026-11-10); None for any other order and for a point."""
        if own_point() is not None:
            return None
        order = oth_storage.source_of(conn, card["id"])
        mark = oth_storage.record(conn, card["id"]) if order else None
        if order and (mark.get("state") != oth_storage.HELD or card["stage"]["code"] not in order_oth.RETURNING):
            return None                                                    # taken or given back: an order closed like any other
        if order is None:
            order = card["id"] if oth_storage.record_of(conn, card["id"]) is not None and card["stage"]["code"] == "cancel" else None
        if order is None or oth_storage.record_of(conn, order) is None:
            return None
        return {"order": order, "record": oth_storage.record_of(conn, order), "why": oth_storage.why_not_back(conn, order),
                "can": can_post("order_storage_back"),
                "refused": oth_storage.refused_client(conn, card) if card["id"] != order else None}     # who refused (the owner 2026-12-04)

    def storage_back(conn, card_id):
        """«Вернуть заказ клиенту»: the order cancelled by the move to «На ОТХ» leaves «Отмена» for «Товар на точке» with its numbers, its
        record is closed (orders.move_card → oth_storage.restore). From the card of the record or of the order."""
        order = oth_storage.source_of(conn, card_id) or card_id
        if own_point() is not None or oth_storage.record_of(conn, order) is None or (order != card_id and oth_storage.record_of(conn, order) != card_id):
            flash("Вернуть заказ клиенту нельзя: шины уже не в записи хранения этого заказа.", "error")
            return back(card_id)
        try:
            stage = orders.role_stage(conn, "at_point", orders.get_card(conn, order))
            stamp = local_iso()
            if orders.move_card(conn, order, stage["id"], stamp, author()):
                flash("Заказ №%d возвращён клиенту: снова на «%s», номер WebMIM без «О»." % (order, stage["name"]))
                offer_send(conn, order, stamp)                             # the messages of the stage, as any move of the card
            else:
                flash("Заказ уже перевели.")
        except (orders.OrderError, StopIteration) as err:
            flash(str(err) or "Нет этапа «%s»." % orders.stage_name(conn, "at_point"), "error")
            return back(card_id)
        return redirect("/orders/%d" % order)

    @app.route("/orders/<int:card_id>/storage-back", methods=["POST"])
    @login_required
    def order_storage_back(card_id):
        conn = get_conn()
        card_or_404(conn, card_id)
        return storage_back(conn, card_id)

    @app.route("/orders/<int:card_id>/oth-back", methods=["POST"])
    @login_required
    def order_oth_back(card_id):
        """The answer to «a new client or the same?» (back_offer): a new one — a new order of the point takes the tyres from OTH and goes to the
        point (oth_sale.to_new_client, oth_to_point); the same — the old order moves as before."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if back_offer(conn, card, (orders.role_stage(conn, "at_point", card) or {}).get("id")) is None:
            session.pop("oth_back", None)
            flash("Заказ уже не на «На ОТХ».", "error")
            return back(card_id)
        if request.form.get("answer") == "same" and oth_storage.is_record(conn, card_id):      # a record of storage: its order comes back
            session.pop("oth_back", None)
            return storage_back(conn, card_id)
        if request.form.get("answer") == "same":
            session.pop("oth_back", None)
            try:
                stage = orders.role_stage(conn, "at_point", card)
                stamp = local_iso()
                if orders.move_card(conn, card_id, stage["id"], stamp, author()):
                    order_oth.moved_by_hand(conn, card, stamp, author())
                    flash("Заказ перенесён: тот же клиент.")
                    offer_send(conn, card_id, stamp)                       # the messages of the stage, as any move of the card
                else:
                    flash("Заказ уже перевели.")
            except (orders.OrderError, StopIteration) as err:
                flash(str(err) or "Нет этапа «%s»." % orders.stage_name(conn, "at_point"), "error")
            return back(card_id)
        try:
            new = oth_sale.to_new_client(conn, card_id, request.form.get("client_name"), request.form.get("client_phone"), local_iso(), author())
        except orders.OrderError as err:
            flash(str(err), "error")
            return redirect("/orders/%d#oth-back" % card_id)
        session.pop("oth_back", None)
        if new == card_id:                                                 # every tyre went: the order itself has the new client (oth_swap)
            stage = next(s for s in orders.list_stages(conn) if s["code"] == "at_point")
            flash("Клиент сменён: заказ №%d продолжается с новым клиентом." % card_id, "ok")
            tell_at_point(conn, card_id, stage, local_iso())
            return redirect("/orders/%d" % card_id)
        left = orders.get_card(conn, card_id)
        if left["stage"]["code"] == "oth":                                 # a tyre of the point, pieces given back: the old order stays
            flash("Заказ №%d остался на «На ОТХ»: в нём остались шины, которые не переходят (шина точки или возвращённые поставщику)." % card_id, "error")
        if oth_sale.all_from_oth(conn, orders.get_card(conn, new)):
            oth_to_point(conn, new)
        else:
            flash("Новый заказ №%d не переведён на «%s»: не все его шины взяты с ОТХ." % (new, orders.stage_name(conn, "at_point")), "error")
        return redirect("/orders/%d" % new)

    @app.route("/orders/<int:card_id>/items/<int:item_id>/update", methods=["POST"])
    @login_required
    def order_item_update(card_id, item_id):
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if item_id not in {i["id"] for i in card["items"]}:
            abort(404)
        vk_before = point_before(conn, card_id)
        try:
            purchase = request.form.get("supplier_price", "").strip() if sees("purchase") and has_right("purchase_edit") else ""     # «Видеть закупку» + «Правка закупки»
            orders.update_item(conn, item_id, request.form.get("qty"), request.form.get("sale_unit"), local_iso(), author(), supplier_price=purchase or None,
                               more=request.form.get("more") == "1")      # «Купил дополнительно» (the owner 2026-12-24)
            prepay_follow(conn, card_id)
            point_fixed(conn, card_id, vk_before)
        except order_partial_store.MoreThanOrdered as ask:                   # «забрал остаток или купил ещё?»
            conn.rollback()
            keep = {k: request.form.get(k, "") for k in ("qty", "sale_unit", "supplier_price") if k in request.form}
            return render_template("partial_more.html", text=str(ask), form=keep, back="/orders/%d" % card_id,
                                   action="/orders/%d/items/%d/update" % (card_id, item_id), take=take_rest_url(card_id))
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "sale" if own_point() else "items")     # a point: its block «Продажа точки»

    def purchase_answer(card_id, ok: bool, text: str, item_id=None):
        """The answer of «Закупка» of a position: JSON for the page's script (X-Requested-With: fetch), else the card with the message."""
        if request.headers.get("X-Requested-With") == "fetch":
            got = {"ok": ok, "text": text}
            if ok and item_id is not None:
                row = get_conn().execute("SELECT supplier_price, qty, purchase_manual FROM order_item WHERE id = ?", (item_id,)).fetchone()
                got.update(price=float(row[0]), sum=round(float(row[0]) * int(row[1]), 2), hand=bool(row[2]))
            return got, (200 if ok else 400)
        flash(text, "ok" if ok else "error")
        return back(card_id, "items")

    @app.route("/orders/<int:card_id>/items/<int:item_id>/purchase", methods=["POST"])
    @login_required
    def order_item_purchase(card_id, item_id):
        """«Закупка за 1 шт» typed in the card (the owner 2026-12-12): saved as the field is left, marked «вручную»; the right «money» and
        the function «Правка закупки» of «Роли и права» (owner and partner by default)."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        may = has_right("money") and sees("purchase")                # the purchase is money: «Видеть закупку» too (2026-12-14)
        if item_id not in {i["id"] for i in card["items"]} or not may:
            abort(404 if may else 403)
        try:
            got = orders.set_purchase(conn, item_id, request.form.get("supplier_price", ""), local_iso(), author())
        except orders.OrderError as err:
            return purchase_answer(card_id, False, str(err))
        return purchase_answer(card_id, True, "Сохранено" if got["changed"] else "Без изменений", item_id)

    @app.route("/orders/<int:card_id>/items/<int:item_id>/purchase/reset", methods=["POST"])
    @login_required
    def order_item_purchase_reset(card_id, item_id):
        """«Вернуть автоматическую»: the purchase the hand one replaced, the mark «вручную» off (orders.reset_purchase)."""
        conn = get_conn()
        card = card_or_404(conn, card_id)
        may = has_right("money") and sees("purchase")                # the purchase is money: «Видеть закупку» too (2026-12-14)
        if item_id not in {i["id"] for i in card["items"]} or not may:
            abort(404 if may else 403)
        try:
            orders.reset_purchase(conn, item_id, local_iso(), author())
        except orders.OrderError as err:
            return purchase_answer(card_id, False, str(err))
        return purchase_answer(card_id, True, "Вернули автоматическую закупку.", item_id)

    @app.route("/orders/<int:card_id>/items/<int:item_id>/delete", methods=["POST"])
    @login_required
    def order_item_delete(card_id, item_id):
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if item_id not in {i["id"] for i in card["items"]}:
            abort(404)
        vk_before = point_before(conn, card_id)
        try:
            orders.remove_item(conn, item_id, local_iso(), author())
            prepay_follow(conn, card_id)
            point_fixed(conn, card_id, vk_before)
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "sale" if own_point() else "items")     # a point: its block «Продажа точки»

    def _want_fields(form) -> dict:
        data = {key: form.get(key, "") for key in ("brand", "model", "width", "profile", "radius", "season", "studded", "qty", "code")}
        data["any_brand"] = "1" if form.get("any_brand") else "0"            # a ticked box is sent, an unticked one is not: say it explicitly
        data["any_size"] = "1" if form.get("any_size") else "0"
        return data

    @app.route("/orders/<int:card_id>/wants/add", methods=["POST"])
    @login_required
    def order_want_add(card_id):
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            order_wait.add_want(conn, card_id, _want_fields(request.form), local_iso(), author())
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "wants")

    @app.route("/orders/<int:card_id>/wants/<int:want_id>/update", methods=["POST"])
    @login_required
    def order_want_update(card_id, want_id):
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if want_id not in {w["id"] for w in card["wants"]}:
            abort(404)
        try:
            order_wait.update_want(conn, want_id, _want_fields(request.form), local_iso(), author())
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "wants")

    @app.route("/orders/<int:card_id>/wants/<int:want_id>/delete", methods=["POST"])
    @login_required
    def order_want_delete(card_id, want_id):
        conn = get_conn()
        card = card_or_404(conn, card_id)
        if want_id not in {w["id"] for w in card["wants"]}:
            abort(404)
        try:
            order_wait.remove_want(conn, want_id, local_iso(), author())
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "wants")

    @app.route("/orders/<int:card_id>/sale", methods=["POST"])
    @login_required
    def order_sale(card_id):
        conn = get_conn()
        card_or_404(conn, card_id)
        day = local_now().date().isoformat()
        try:
            orders.record_sales(conn, card_id, day, local_iso(), author(), day)
            flash("Продажа записана в «Продажи».", "ok")
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id, "money")

    @app.route("/orders/<int:card_id>/sale/reverse", methods=["POST"])
    @login_required
    def order_sale_reverse(card_id):
        conn = get_conn()
        card_or_404(conn, card_id)
        try:
            count = orders.reverse_sales(conn, card_id, local_iso(), author())
        except orders.OrderError as err:
            flash(str(err), "error")
            return back(card_id, "money")
        flash("Продажа сторнирована." if count else "Записанной продажи нет.")
        return back(card_id, "money")

    @app.route("/orders/<int:card_id>/return-undo", methods=["POST"])
    @login_required
    def order_return_undo(card_id):
        """«Отменить возврат поставщику» of a record of storage put there by mistake (the owner 2026-11-28): back on «На ОТХ»."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if own_point() is not None:
            abort(403)
        try:
            oth_storage.undo_return(conn, card_id, local_iso(), author(), request.form.get("reason", ""))
        except orders.OrderError as err:
            flash(str(err), "error")
            return back(card_id)
        flash("Возврат поставщику отменён: запись снова на «На ОТХ», шины в остатке.")
        return back(card_id)

    @app.route("/orders/<int:card_id>/done-empty-note", methods=["POST"])
    @login_required
    def order_done_empty_note(card_id):
        """«Комментарий: почему так» of an order without positions that should be «Выполнено» (the owner 2026-11-28): the journal keeps it
        as a conflicting action; the order itself is not moved."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if own_point() is not None:                                       # the office's note: a point never writes it
            abort(403)
        try:
            orders.note_done_empty(conn, card_id, local_iso(), author(), request.form.get("comment", ""))
        except orders.OrderError as err:
            flash(str(err), "error")
            return back(card_id)
        flash("Комментарий записан в журнал заказа. Этап не изменён: добавьте позиции, чтобы перевести заказ в «Выполнено».")
        return back(card_id)

    @app.route("/orders/<int:card_id>/delete", methods=["POST"])
    @login_required
    def order_delete(card_id):
        conn = get_conn()
        card = card_or_404(conn, card_id)
        try:
            trash.delete_order(conn, card_id, local_iso(), author(),          # the tyres taken from «На ОТХ» are not lost with the order
                               only_if=lambda c, _card: oth_sale.why_not_delete(c, card_id), role=current_user().get("role") or "")
        except orders.OrderError as err:
            flash(str(err))
            return back(card_id)
        flash("%s удалён. Вернуть его можно в «Удалённых»." % trash.order_title(card))
        return redirect("/orders")

    @app.route("/deleted")
    @login_required
    def deleted_page():
        kind = request.args.get("k", "") if request.args.get("k", "") in trash.KINDS or request.args.get("k", "") == trash.ARRIVED_KIND else ""
        return render_template("deleted.html", rows=trash.list_deleted(get_conn(), kind or None), kind=kind, arrived_kind=trash.ARRIVED_KIND)

    @app.route("/deleted/<int:record_id>/restore", methods=["POST"])
    @login_required
    def deleted_restore(record_id):
        conn = get_conn()
        kind = request.form.get("k", "") if request.form.get("k", "") in trash.KINDS else ""
        record = next((r for r in trash.list_deleted(conn) if r["id"] == record_id), None)
        if record is None:
            flash("Такой удалённой записи нет или она уже восстановлена.")
            return redirect("/deleted" + ("?k=" + kind if kind else ""))
        try:
            if record["kind"] == "order":
                card_id = trash.restore_order(conn, record_id, local_iso(), author())
                flash("Заказ №%d восстановлен." % card_id)
                return redirect("/orders/%d" % card_id)
            chat_row = trash.restore_chat(conn, record_id, local_iso(), author())
            flash("Чат восстановлен. Новые сообщения подтянутся при следующем чтении Авито.")
            return redirect("/chats/%d" % chat_row)
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/deleted" + ("?k=" + kind if kind else ""))

    @app.route("/orders/settings")
    @login_required
    def orders_settings_page():
        conn = get_conn()
        orders.ensure_pipeline(conn, local_iso())
        counts = {r[0]: r[1] for r in conn.execute("SELECT stage_id, COUNT(*) FROM order_card GROUP BY stage_id")}
        pipelines = orders.list_pipelines(conn)
        funnel = _int(request.args.get("f"))
        funnel = funnel if funnel in {p["id"] for p in pipelines} else orders.DEFAULT_PIPELINE
        stages = orders.list_stages(conn, funnel)
        return render_template(
            "orders_settings.html", stages=stages, pipelines=pipelines, funnel=funnel, roles=orders.ROLES, no_role=orders.NO_ROLE,
            pipeline_roles=orders.PIPELINE_ROLES, counts=counts, removable=orders.REMOVABLE_SYSTEM, kinds=orders.KIND_NAMES, triggers=rules.TRIGGERS, actions=rules.ACTIONS,
            modes=rules.MODES, templates=[t for t in templates.list_templates(conn) if t["name"] not in message_texts.CODE_NAMES],   # the code's texts: not for rules
            points=points.list_points(conn),
            rules_by_stage={s["id"]: rules.list_rules(conn, s["id"]) for s in stages},
            commands_by_stage={s["id"]: rules.list_commands(conn, s["id"]) for s in stages}, stage_names={s["id"]: s["name"] for s in stages},
            template_names={t["id"]: t["name"] for t in templates.list_templates(conn)}, point_names={p["id"]: p["name"] for p in points.list_points(conn)},
            default_responsible=orders.default_responsible(conn), responsible_options=_responsible_options(app, conn, orders.default_responsible(conn)),
            duty=manager.duty_settings(conn), weekdays=manager.WEEKDAYS, today=local_now().date().isoformat(), return_task_days=order_oth.task_days(conn), return_task=order_oth.RETURN_TASK,
            reserve_words=_reserve_words(conn))

    def _reserve_words(conn):
        from .. import order_reserve
        kept = order_reserve.words(conn)
        return [{"key": key, "name": name, "value": kept[key]} for key, name in order_reserve.OUTCOMES.items()]

    def _settings_back(funnel=None):
        funnel = _int(funnel if funnel is not None else request.form.get("f"))
        return redirect("/orders/settings" + ("?f=%d#funnels" % funnel if funnel and funnel != orders.DEFAULT_PIPELINE else ""))

    @app.route("/orders/settings/responsible", methods=["POST"])
    @login_required
    def orders_default_responsible():
        conn = get_conn()
        try:
            check_responsible(app, conn, request.form.get("responsible", ""), orders.default_responsible(conn))
            orders.set_default_responsible(conn, request.form.get("responsible", ""))
            flash("Ответственный по умолчанию сохранён.", "ok")
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/duty", methods=["POST"])
    @login_required
    def orders_duty():
        """Who gets the clients the points hand over: a person per day of the week, a change for today, the working hours."""
        f, conn = request.form, get_conn()
        try:
            was = manager.duty_settings(conn)
            for d in range(7):
                check_responsible(app, conn, f.get("day%d" % d, ""), was["week"].get(d, ""))
            check_responsible(app, conn, f.get("today", ""), was["today"].get("login", ""))
            manager.set_duty(conn, {d: f.get("day%d" % d, "") for d in range(7)}, (_int(f.get("start")) or 0, _int(f.get("end")) or 0),
                             f.get("today", ""), local_now().date().isoformat())
            flash("Дежурные сохранены.")
        except (orders.OrderError, ValueError) as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/return-task", methods=["POST"])
    @login_required
    def orders_return_task():
        """«Срок задачи на возврат» (the owner 2026-11-04): working days of the task of a move to «На возврат» by hand."""
        try:
            days = order_oth.set_task_days(get_conn(), request.form.get("days"))
            flash("Срок задачи на возврат: %d раб. дн." % days)
        except order_oth.OthError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/reserve-words", methods=["POST"])
    @login_required
    def orders_reserve_words():
        """«Ответ клиента на напоминание о резерве» (the owner 2026-11-12): the three lists of words, through commas (order_reserve.words)."""
        from .. import order_reserve
        f = request.form
        order_reserve.set_words(get_conn(), f.get("took"), f.get("extend"), f.get("refuse"), local_iso(), author())
        flash("Слова ответа клиента сохранены.")
        return _settings_back()

    @app.route("/orders/settings/stage/add", methods=["POST"])
    @login_required
    def orders_stage_add():
        f = request.form
        try:
            orders.add_stage(get_conn(), f.get("name"), f.get("color"), f.get("kind"), f.get("hint"), f.get("limit_hours"),
                             _int(f.get("f")) or orders.DEFAULT_PIPELINE)
            flash("Этап добавлен.")
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/stage/<int:stage_id>/update", methods=["POST"])
    @login_required
    def orders_stage_update(stage_id):
        f = request.form
        try:
            orders.update_stage(get_conn(), stage_id, f.get("name"), f.get("color"), f.get("kind"), f.get("hint"), f.get("limit_hours"))
            if "board_shown" in f:                                         # the form of «Настроить воронку» has the box (an unticked one sends nothing)
                orders.set_on_board(get_conn(), stage_id, f.get("on_board") == "1")
            flash("Этап сохранён.")
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/stage/<int:stage_id>/shift", methods=["POST"])
    @login_required
    def orders_stage_shift(stage_id):
        try:
            orders.shift_stage(get_conn(), stage_id, -1 if request.form.get("dir") == "up" else 1)
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/pipeline/add", methods=["POST"])
    @login_required
    def orders_pipeline_add():
        """«Воронки и этапы» → «Создать воронку» (the owner 2026-12-01): every system role comes with it, named as in «Воронка 1» or as typed."""
        f = request.form
        try:
            pid = orders.create_pipeline(get_conn(), f.get("name"), local_iso(),
                                         {role: f.get("role_" + role, "") for role in orders.PIPELINE_ROLES})
            flash("Воронка создана: в ней все системные этапы (без правил и команд «Воронки 1» — их добавьте сами). Переименуйте, "
                  "перекрасьте, скройте лишние с доски, добавьте свои.", "ok")
            return _settings_back(pid)
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/pipeline/<int:pipeline_id>/rename", methods=["POST"])
    @login_required
    def orders_pipeline_rename(pipeline_id):
        try:
            orders.rename_pipeline(get_conn(), pipeline_id, request.form.get("name"))
            flash("Воронка переименована.")
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back(pipeline_id)

    @app.route("/orders/settings/pipeline/<int:pipeline_id>/delete", methods=["POST"])
    @login_required
    def orders_pipeline_delete(pipeline_id):
        try:
            orders.delete_pipeline(get_conn(), pipeline_id)
            flash("Воронка удалена.")
        except orders.OrderError as err:
            flash(str(err))
            return _settings_back(pipeline_id)
        return _settings_back(orders.DEFAULT_PIPELINE)

    @app.route("/orders/<int:card_id>/pipeline", methods=["POST"])
    @login_required
    def order_pipeline_move(card_id):
        """«Перенести в воронку» of the card (the office): the stage of the same role there, or its first stage for an own stage."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if own_point() is not None:
            abort(403)
        try:
            stage = orders.move_to_pipeline(conn, card_id, _int(request.form.get("f")), local_iso(), author())
            flash("Заказ перенесён в другую воронку: этап «%s»." % stage["name"], "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        return back(card_id)

    def _sale_channel(conn, card_id):
        """«Канал продажи» of the card: the channel the order counts in and the channels to choose (order_channel)."""
        got = order_channel.of_orders(conn, [card_id]).get(card_id) or {"label": "", "manual": False, "id": None}
        choices = order_channel.choices(conn)
        if got["manual"] and got["id"] not in {c["id"] for c in choices}:        # hidden since chosen: kept as it is, never reset unseen
            choices.append({"id": got["id"], "label": got["label"] + " (скрыт)", "kind": ""})
        return dict(got, choices=choices, none=order_channel.NONE)

    @app.route("/orders/<int:card_id>/channel", methods=["POST"])
    @login_required
    def order_channel_set(card_id):
        """«Канал продажи» chosen by hand (the office; 0 — «определяется сам»). From the card, or from «Требует решения» of «Отчёта за
        период» (`back`: a page of «Финансы» or of the order)."""
        conn = get_conn()
        card_or_404(conn, card_id)
        if own_point() is not None:
            abort(403)
        try:
            if order_channel.set_channel(conn, card_id, request.form.get("channel", ""), local_iso(), author()):
                flash("Заказ №%d: канал «%s»." % (card_id, order_channel.label_of(conn, card_id) or order_channel.NONE), "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        target = safe_path(request.form.get("back", ""))
        return redirect(target) if target.startswith(("/finance", "/orders")) else back(card_id)

    @app.route("/orders/settings/stage/<int:stage_id>/delete", methods=["POST"])
    @login_required
    def orders_stage_delete(stage_id):
        try:
            orders.delete_stage(get_conn(), stage_id)
            flash("Этап удалён.")
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    def _task_or_404(conn, card_id, task_id):
        card_or_404(conn, card_id)
        try:
            task = engine.get_task(conn, task_id)
        except orders.OrderError:
            abort(404)
        if task["order_id"] != card_id:
            abort(404)
        return task

    @app.route("/orders/<int:card_id>/task/<int:task_id>/run", methods=["POST"])
    @login_required
    def order_task_run(card_id, task_id):
        conn = get_conn()
        task = _task_or_404(conn, card_id, task_id)
        try:
            if request.form.get("answered"):                       # «Клиент ответил» of «Клиент молчит»: by phone or in another chat
                order_wait.client_answered(conn, task_id, local_iso(), author())
                flash("Готово: клиент ответил, задача закрыта.", "ok")
                return back(card_id)
            if request.form.get("refused"):                        # «Клиент отказался» of «Клиент молчит» after the words sent by hand
                order_wait.client_refused(conn, task_id, local_iso(), author())
                flash("Готово: клиент отказался, шины за заказом сняты.", "ok")
                return back(card_id)
            if task["kind"] == "message":                           # «Отправлено вручную»: also while it lacks a value
                engine.sent_by_hand(conn, task_id, local_iso(), author())
                flash("Готово.", "ok")
                return back(card_id)
            status = engine.run_task(conn, task_id, local_iso(), author())
            flash("Готово." if status == "done" else "Не выполнено: %s" % engine.get_task(conn, task_id)["result"], "ok" if status == "done" else "error")
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id)

    @app.route("/orders/<int:card_id>/task/<int:task_id>/skip", methods=["POST"])
    @login_required
    def order_task_skip(card_id, task_id):
        conn = get_conn()
        _task_or_404(conn, card_id, task_id)
        try:
            engine.skip_task(conn, task_id, local_iso(), author())
        except orders.OrderError as err:
            flash(str(err))
        return back(card_id)

    def send_message(conn, card_id, task_id, now: str) -> dict:
        """One message of the window «Сообщения по заказу»: to the client in Avito or to the point in VK, by its audience. Never raises."""
        try:
            task = engine.get_task(conn, task_id)
        except orders.OrderError:
            task = None
        if task is None or task["order_id"] != card_id or task["kind"] != "message":
            return {"task": task_id, "ok": False, "message": "Такого сообщения в заказе нет: обновите страницу."}
        if task["status"] == "done":                                      # «Отправить оба» after one went, a second window: never twice
            return {"task": task_id, "ok": True, "sent": False, "message": "«%s» уже отправлено: второй раз не уходит." % task["title"]}
        whom = engine.audience(conn, task)
        if str(request.form.get("whom_%d" % task_id) or "") != whom:      # the template's audience changed under the window: never to another
            return {"task": task_id, "ok": False, "message": "«%s» не отправлено: адресат сообщения изменился (шаблон поправили). Обновите "
                                                             "страницу." % task["title"]}
        text = chats_store.CONTROL.sub("", str(request.form.get("text_%d" % task_id) or "").replace("\r", "")).strip()
        limit = chats_store.MAX_REPLY if whom == "client" else vk_send.VK_LIMIT
        try:
            if not text or len(text) > limit:
                raise orders.OrderError("«%s» не отправлено: текст сообщения от 1 до %d знаков." % (task["title"], limit))
            if whom == "client":
                deliver = avito_deliver(conn, now)
                if deliver is None:
                    raise orders.OrderError("Ключи Авито не читаются (мастер-ключ): сообщение ждёт.")
                sent_to = engine.send_task(conn, task_id, text, deliver, now, author(), _int(request.form.get("chat_%d" % task_id)))
                message = "Клиенту отправлено «%s» в чат %s." % (task["title"], deals.ref(sent_to))
            elif whom == "manager":
                name = engine.send_point_task(conn, task_id, text, vk_sender(conn), now, author(), _int(request.form.get("point_%d" % task_id)))
                message = "Точке «%s» отправлено «%s» в ВК." % (name, task["title"])
            else:
                raise orders.OrderError("Шаблона этого сообщения больше нет: отправьте текст сами и отметьте «Отправлено вручную».")
            return {"task": task_id, "ok": True, "sent": True, "message": message}
        except (orders.OrderError, chats_store.ChatError, vk_send.VkError) as err:      # ChatSendUnknown too: its text says not to send again
            return {"task": task_id, "ok": False, "message": "«%s»: %s" % (task["title"], err)}
        except SecretKeyError:
            return {"task": task_id, "ok": False, "message": "«%s»: секреты не читаются, проверьте мастер-ключ. Сообщение ждёт." % task["title"]}
        except Exception:
            conn.rollback()
            log.exception("the message task %s could not be sent", task_id)
            return {"task": task_id, "ok": False, "message": "«%s»: сбой панели при отправке. Проверьте чат клиента или ВК точки, прежде чем "
                                                             "отправлять ещё раз." % task["title"]}

    def _not_yet(conn, card_id, task_id) -> dict:
        """A message «Отправить все» did not start: nothing of it was sent or marked; the next press sends it."""
        try:
            task = engine.get_task(conn, task_id)
        except orders.OrderError:
            task = None
        title = task["title"] if task is not None and task["order_id"] == card_id else "Сообщение"
        return {"task": task_id, "ok": False, "sent": False, "message": "«%s» ещё не отправлено: прошлые отправки шли долго, и панель остановилась, "
                "чтобы нажатие не оборвалось. Нажмите «Отправить все» ещё раз." % title}

    @app.route("/orders/<int:card_id>/messages/send", methods=["POST"])
    @login_required
    def order_messages_send(card_id):
        """The buttons of the window «Сообщения по заказу»: one message («Отправить клиенту в Авито», «Отправить точке в ВК») or every ready one
        («Отправить оба»). Each goes by itself and once (order_engine takes the task first); the text and the result are in the journal."""
        conn = get_conn()
        card_or_404(conn, card_id)
        pressed = str(request.form.get("task") or "")
        chosen = request.form.getlist("ready") if pressed == "ready" else [pressed]
        ids = list(dict.fromkeys(i for i in (_int(x) for x in chosen) if i is not None))
        budget, started, results = float(app.config.get("SEND_ALL_SECONDS", SEND_ALL_SECONDS)), time.monotonic(), []
        for task_id in ids:
            if results and time.monotonic() - started > budget:          # a slow Avito: the rest wait untouched for the next press
                results.append(_not_yet(conn, card_id, task_id))
                continue
            results.append(send_message(conn, card_id, task_id, local_iso()))
        if not results:
            results = [{"task": None, "ok": False, "message": "Нечего отправлять: обновите страницу."}]
        if _ajax():
            return jsonify(ok=all(r["ok"] for r in results), results=results)
        for r in results:
            flash(r["message"], "ok" if r["ok"] else "error")
        return redirect(messages_link(card_id) if not all(r["ok"] for r in results) else "/orders/%d" % card_id)

    @app.route("/orders/templates")
    @login_required
    def orders_templates_page():
        """«Настройка → Шаблоны сообщений» (the owner 2026-11-02): every text the system sends by itself (message_texts), then the owner's
        own templates of the rules."""
        conn = get_conn()
        known = {(t["name"], t["audience"]) for t in message_texts.TEXTS}
        return render_template("orders_templates.html", texts=message_texts.listing(conn), wait_auto=order_wait.auto_on(conn),
                               wait_auto_switch=current_user()["role"] == "owner",
                               templates=[t for t in templates.list_templates(conn) if (t["name"], t["audience"]) not in known],
                               audiences=templates.AUDIENCES, variables=templates.VARIABLES)

    @app.route("/orders/templates/text", methods=["POST"])
    @login_required
    def orders_text_save():
        f = request.form
        try:
            warnings = message_texts.save(get_conn(), f.get("key"), f.get("body"), author(), now_iso())
            flash("Шаблон «%s» сохранён." % message_texts.entry(f.get("key"))["name"], "ok")
            for warning in warnings:
                flash(warning, "info")
        except orders.OrderError as err:
            flash(str(err), "error")
        return redirect("/orders/templates#t-%s" % re.sub(r"[^\w-]", "", str(f.get("key") or ""))[:80])

    @app.route("/orders/templates/text/switch", methods=["POST"])
    @login_required
    def orders_text_switch():
        """«Отправлять / Выключено» of a text that goes by itself (ТЗ 108): saved at once by the page's script (X-Requested-With: fetch → JSON,
        only this text), without it by the form's «Применить». Off: the text goes to nobody (message_texts.enabled)."""
        f = request.form
        key, on = f.get("key"), f.get("on") == "1"
        try:
            name = message_texts.entry(key)["name"]
            message_texts.switch(get_conn(), key, on, author(), now_iso())
        except orders.OrderError as err:
            if _ajax():
                return jsonify(ok=False, error=str(err)), 400
            flash(str(err), "error")
            return redirect("/orders/templates")
        if _ajax():
            return jsonify(ok=True, key=message_texts.entry(key)["key"], on=on)
        flash(("Сообщение «%s» снова отправляется." if on else "Сообщение «%s» выключено: никому не отправляется.") % name, "ok")
        return redirect("/orders/templates#t-%s" % re.sub(r"[^\w-]", "", str(key or ""))[:80])

    @app.route("/orders/templates/text/preview", methods=["POST"])
    @login_required
    def orders_text_preview():
        """«Предпросмотр» of a text that goes by itself on an example order (the owner 2026-12-01): nothing is saved, nothing is sent."""
        conn, f = get_conn(), request.form
        try:
            number = str(f.get("order") or "").strip().lstrip("№#")
            if number and not (number.isascii() and number.isdigit() and len(number) <= 9):
                raise orders.OrderError("Номер заказа панели — только цифры.")
            card = message_texts.example_order(conn, int(number) if number else None)
            return jsonify(ok=True, **message_texts.preview(conn, f.get("key"), f.get("body"), card, now_iso()))
        except orders.OrderError as err:
            conn.rollback()
            return jsonify(ok=False, error=str(err))

    @app.route("/orders/templates/text/reset", methods=["POST"])
    @login_required
    def orders_text_reset():
        key = request.form.get("key")
        try:
            done = message_texts.reset(get_conn(), key, author(), now_iso())
            flash(("Шаблону «%s» возвращён исходный текст." if done else "У шаблона «%s» и так исходный текст.") % message_texts.entry(key)["name"], "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        return redirect("/orders/templates#t-%s" % re.sub(r"[^\w-]", "", str(key or ""))[:80])

    @app.route("/orders/templates/wait-auto", methods=["POST"])
    @login_required
    def orders_wait_autosend():
        """«Автоотправка предложений из листа ожидания» (the owner 2026-11-27): messages to clients, the owner's own switch."""
        if current_user()["role"] != "owner":
            abort(403)
        on = request.form.get("on") == "1"
        changed = order_wait.set_auto(get_conn(), on, now_iso(), author())
        flash(("Автоотправка предложений из листа ожидания %s." % ("включена" if on else "выключена")) if changed else "Настройка не менялась.", "ok")
        return redirect("/orders/templates#wait-auto")

    @app.route("/orders/templates/save", methods=["POST"])
    @login_required
    def orders_template_save():
        conn, f = get_conn(), request.form
        try:
            template_id = _int(f.get("id"))
            was = templates.get_template(conn, template_id) if template_id is not None else None
            if message_texts.taken(f.get("name")) and (was is None or (was["name"], was["audience"]) != (str(f.get("name") or "").strip(), f.get("audience"))):
                raise orders.OrderError("Имя «%s» занято текстом, который система отправляет сама: правьте его выше, в «Сообщения, которые "
                                        "уходят сами», или назовите шаблон иначе." % str(f.get("name")).strip())
            if template_id is None:
                template_id = templates.add_template(conn, f.get("name"), f.get("audience"), f.get("body"))
            else:
                templates.update_template(conn, template_id, f.get("name"), f.get("audience"), f.get("body"))
            saved = templates.get_template(conn, template_id)
            if was is None or (was["name"], was["audience"], was["body"]) != (saved["name"], saved["audience"], saved["body"]):
                message_texts.audit(conn, author(), now_iso(), {"name": saved["name"], "from": was["body"] if was else "", "to": saved["body"],
                                                                "added": was is None, "was_name": was["name"] if was and was["name"] != saved["name"] else "",
                                                                "audience": templates.AUDIENCES.get(saved["audience"], "") if was and was["audience"] != saved["audience"] else ""})
            flash("Шаблон сохранён.")
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/orders/templates")

    @app.route("/orders/templates/samples", methods=["POST"])
    @login_required
    def orders_template_samples():
        flash("Добавлено шаблонов: %d." % templates.add_samples(get_conn()), "ok")
        return redirect("/orders/templates")

    @app.route("/orders/templates/<int:template_id>/delete", methods=["POST"])
    @login_required
    def orders_template_delete(template_id):
        conn = get_conn()
        try:
            was = templates.get_template(conn, template_id)
            templates.delete_template(conn, template_id)
            message_texts.audit(conn, author(), now_iso(), {"name": was["name"], "from": was["body"], "to": "", "deleted": True})
            flash("Шаблон удалён.")
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/orders/templates")

    @app.route("/orders/settings/rule/add", methods=["POST"])
    @login_required
    def orders_rule_add():
        f = request.form
        try:
            rules.add_rule(get_conn(), _int(f.get("stage_id")), f.get("trigger"), f.get("hours"), f.get("action"), _int(f.get("template_id")),
                           f.get("arg_stage") if f.get("action") == "move" else f.get("arg"), f.get("mode"), _int(f.get("point_id")))
            flash("Правило добавлено.")
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/rule/<int:rule_id>/toggle", methods=["POST"])
    @login_required
    def orders_rule_toggle(rule_id):
        conn = get_conn()
        try:
            rules.set_enabled(conn, rule_id, not rules.get_rule(conn, rule_id)["enabled"])
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/rule/<int:rule_id>/delete", methods=["POST"])
    @login_required
    def orders_rule_delete(rule_id):
        try:
            rules.delete_rule(get_conn(), rule_id)
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/command/add", methods=["POST"])
    @login_required
    def orders_command_add():
        f = request.form
        try:
            rules.add_command(get_conn(), _int(f.get("stage_id")), f.get("word"), _int(f.get("to_stage_id")))
            flash("Команда добавлена.")
        except orders.OrderError as err:
            flash(str(err))
        return _settings_back()

    @app.route("/orders/settings/command/<int:command_id>/delete", methods=["POST"])
    @login_required
    def orders_command_delete(command_id):
        rules.delete_command(get_conn(), command_id)
        return _settings_back()

    @app.route("/orders/inbox")
    @login_required
    def orders_inbox_page():
        conn = get_conn()
        from .. import vk_callback
        vk_callback.safe_sweep(conn, now())                           # what a restart of the panel cut off shows here
        from . import settings_hub
        return render_template("orders_inbox.html", messages=manager.list_inbox(conn), answers=manager.list_bot_answers(conn),
                               may_answers=settings_hub.opens("/orders/inbox/answers"))

    @app.route("/orders/inbox/answers")
    @login_required
    def orders_bot_answers_page():
        """«Автоответы бота точкам» (the structure step 1, 2026-12-24): moved from «Вопросы точек и бота» to ⚙ «Продажи и клиенты»;
        the forms post to the same addresses with the same rights (common: «setup»)."""
        return render_template("orders_bot_answers.html", answers=manager.list_bot_answers(get_conn()))

    from .routes_vk import channel as inbox_channel                  # the bot's channel: VK to the points, Avito to the clients

    def _to_point(conn, item, text, bot: bool = False) -> str:
        """The answer goes to the manager in VK; what happened, for the flash. `bot`: the text the panel made (a confirmation), signed «(бот) »
        (the owner 2026-10-24); the owner's own answer is not."""
        if not (str(item["sender"]).isascii() and str(item["sender"]).isdigit()):          # a line of the panel itself: nobody to write to
            return ""
        point = points.panel_point_of(conn, item["sender"])
        if point is not None:                                                             # the owner 2026-10-23: never in VK, on «Рабочее место»
            if text:
                points.add_note(conn, point["id"], "answer", text, local_iso(), asked=item["text"])
            return "Точка «%s» работает в панели: ответ показан на её «Рабочем месте», в ВК не отправлен." % item["point"]
        send = inbox_channel(app, conn, local_iso())[0]
        if send is None:
            return "В ВК не ушло: ключ сообщества не сохранён (Подключения → ВК). Отправьте менеджеру вручную."
        try:
            send(item["sender"], manager.signed(text) if bot else text)
        except Exception as err:
            return "В ВК не ушло: %s Отправьте менеджеру вручную." % err
        return "Отправлено в ВК точке «%s»." % item["point"]

    @app.route("/orders/inbox/<int:message_id>/answer", methods=["POST"])
    @login_required
    def orders_inbox_answer(message_id):
        conn = get_conn()
        try:
            item = manager.get_message(conn, message_id)
            engine._no_marks(request.form.get("text"))                  # refused before the answer is written: the person still has the question
            manager.answer(conn, message_id, request.form.get("text"), local_iso())
            flash(("Ответ записан. " + _to_point(conn, item, str(request.form.get("text")).strip())).strip())
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/orders/inbox")

    @app.route("/orders/inbox/<int:message_id>/dismiss", methods=["POST"])
    @login_required
    def orders_inbox_dismiss(message_id):
        """«Закрыть без ответа»: the line is closed, nothing goes to the point or the client (manager.dismiss)."""
        try:
            manager.dismiss(get_conn(), message_id, local_iso(), author())
            flash("Закрыто без ответа. Точке ничего не отправлено.")
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/orders/inbox")

    @app.route("/orders/inbox/<int:message_id>/confirm", methods=["POST"])
    @login_required
    def orders_inbox_confirm(message_id):
        conn = get_conn()
        try:
            item = manager.get_message(conn, message_id)
            send, deliver, notify = inbox_channel(app, conn, local_iso())
            reply = manager.confirm(conn, message_id, request.form.get("order_no"), local_iso(), author(), deliver, notify)
            closed = conn.execute("SELECT status FROM manager_message WHERE id = ?", (message_id,)).fetchone()
            if closed and closed[0] == "ignored":                          # «Закрыть без ответа» came meanwhile: nothing goes to the point
                flash(("Подтверждено. %s Сообщение тем временем закрыли без ответа: точке ничего не отправлено." % reply).strip())
            else:
                flash(("Подтверждено. %s %s" % (reply, _to_point(conn, item, reply, bot=True))).strip())
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/orders/inbox")

    @app.route("/orders/inbox/answers/add", methods=["POST"])
    @login_required
    def orders_bot_answer_add():
        try:
            manager.add_bot_answer(get_conn(), request.form.get("keywords"), request.form.get("answer"))
            flash("Автоответ добавлен (выключен: включите его, когда проверите текст).")
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/orders/inbox/answers")

    @app.route("/orders/inbox/answers/<int:answer_id>/toggle", methods=["POST"])
    @login_required
    def orders_bot_answer_toggle(answer_id):
        conn = get_conn()
        current = next((a for a in manager.list_bot_answers(conn) if a["id"] == answer_id), None)
        if current is None:
            abort(404)
        manager.set_bot_answer_enabled(conn, answer_id, not current["enabled"])
        return redirect("/orders/inbox/answers")

    @app.route("/orders/inbox/answers/<int:answer_id>/delete", methods=["POST"])
    @login_required
    def orders_bot_answer_delete(answer_id):
        manager.delete_bot_answer(get_conn(), answer_id)
        return redirect("/orders/inbox/answers")
