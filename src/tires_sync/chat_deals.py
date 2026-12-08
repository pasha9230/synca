"""Binding Avito chats to deals: a deal is made by the manager (the button in «Чаты»; the automatic one on a first message is off since 2026-10-15), a phone named in the chat joins chats of one client.

The phone is never in Avito's data: it is read from what the client wrote. Closed deals are never reused; a chat the owner unlinked is left alone.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple

from . import chat_name, chats as chats_store, clients, connections, order_points as points_store, order_wait, orders, store
from .orders import OrderError

log = logging.getLogger("tires_sync.chats")
PHONE = re.compile(r"(?<!\d)(?<!\d[.,-])(?<!\d\s)(?:(\+?[78])[\s\-()]*)?\(?(9\d{2}|812)\)?([\s\-]*)(\d{3})([\s\-]*)(\d{2})([\s\-]*)(\d{2})(?!\d)")
NOT_A_PHONE_BEFORE = re.compile(r"(заказ\w*|артикул\w*|код\w*|№|номер заказа|цена|сумма)\W*$", re.I)
SYSTEM_AUTHOR = "чаты Авито"


def extract_phone(text, own=()) -> Optional[str]:
    """A Russian mobile (9xx) or St Petersburg (812) number in free text as +7XXXXXXXXXX, or None.

    A bare run of ten digits is not taken (an order number or an article looks the same); neither is a number that follows
    «заказ», «артикул», «цена» and the like, nor one of `own` (the shop's own numbers that a client quotes)."""
    text = str(text or "")
    for found in PHONE.finditer(text):
        prefix, area, sep1, middle, sep2, tens, sep3, ones = found.groups()
        if not (prefix or sep1 or sep2 or sep3):
            continue
        if NOT_A_PHONE_BEFORE.search(text[max(0, found.start() - 20):found.start()]):
            continue
        phone = "+7" + area + middle + tens + ones
        if _tail(phone) in own:
            continue
        return phone
    return None


def own_phones(conn) -> set:
    """The tails of the points' phones: the numbers a client quotes from our own ads must never become the client's."""
    return {t for t in (_tail(r[0]) for r in conn.execute("SELECT manager_phone FROM point")) if t}


def _tail(phone) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    return digits[-10:] if len(digits) >= 10 else ""


def ref(chat_row) -> str:
    return "Ч-%d" % chat_row


def _incoming_texts(conn, chat_row) -> List[str]:
    return [r[0] for r in conn.execute("SELECT text FROM avito_message WHERE chat_row = ? AND direction = 'in' AND kind = 'text' ORDER BY ts DESC, id DESC", (chat_row,))]


def name_in_chat(conn, chat_row) -> str:
    """The name the client wrote in the chat (their words only, chat_name), or ""."""
    rows = conn.execute("SELECT direction, text FROM avito_message WHERE chat_row = ? AND kind = 'text' ORDER BY ts, id", (chat_row,)).fetchall()
    return chat_name.name_from_messages([(r[0], r[1]) for r in rows])


def client_name_for(conn, chat: dict) -> str:
    """The name for a new order of the chat: what the client wrote, else the profile name."""
    return (name_in_chat(conn, chat["id"]) or chat["peer_name"] or "")[:120]


def fill_name_from_chat(conn, chat: dict, card: dict, now: str) -> bool:
    """The name the client wrote goes into the open order when its «Имя клиента» is empty or still the profile name (never a name a
    manager typed); one journal line «Имя из чата: …». True when it was written."""
    profile = " ".join((chat["peer_name"] or "").split())[:120]
    if card["stage"]["kind"] != "open":
        return False
    current = card["client_name"] or ""
    if current not in ("", profile):
        last = conn.execute("SELECT text FROM order_event WHERE order_id = ? AND text LIKE 'Имя из чата: %' ORDER BY id DESC LIMIT 1", (card["id"],)).fetchone()
        if not last or last[0] != "Имя из чата: %s" % current:               # a name we wrote may be corrected by the client's later words; a manager's never
            return False
    stated = name_in_chat(conn, chat["id"])
    if not stated or stated == card["client_name"]:
        return False
    orders.update_card(conn, card["id"], {"client_name": stated}, now, SYSTEM_AUTHOR, commit=False)
    orders.add_event(conn, card["id"], now, SYSTEM_AUTHOR, "chat", "Имя из чата: %s" % stated)
    conn.commit()
    return True


def _open_deals_with(conn, phone: str, skip: Optional[int] = None) -> List[int]:
    tail = _tail(phone)
    if not tail:
        return []
    out = []
    for card_id, stored in conn.execute("SELECT c.id, c.client_phone FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.kind = 'open' AND c.client_phone != '' ORDER BY c.id"):
        if card_id != skip and _tail(stored) == tail:
            out.append(card_id)
    return out


def _attach(conn, chat: dict, card_id: int, now: str, author: str) -> None:
    conn.execute("UPDATE avito_chat SET order_id = ?, unlinked = 0 WHERE id = ?", (card_id, chat["id"]))
    card = orders.get_card(conn, card_id)
    if not card["avito_chat"]:
        orders.update_card(conn, card_id, {"avito_chat": ref(chat["id"])}, now, author, commit=False)
    orders.add_event(conn, card_id, now, author, "chat", "Привязан чат %s: %s" % (ref(chat["id"]), chat["item_title"] or chat["peer_name"] or "без объявления"))
    bound = not card["point_id"] and _bind_point(conn, card_id, chat, now)
    conn.execute("SAVEPOINT client_link")                                 # the client of the Avito peer (or of the order); saved with the binding
    try:
        clients.attach_chat(conn, chat["id"], card_id, now, author)
        conn.execute("RELEASE client_link")
    except sqlite3.Error:                                                 # a client that cannot be found never breaks the deal; half of it is undone
        conn.execute("ROLLBACK TO client_link")
        conn.execute("RELEASE client_link")
        logging.getLogger("tires_sync.orders").exception("the client of chat %s could not be found", chat["id"])
    conn.commit()
    if bound:
        fire_point_rules(conn, card_id, now)


CLEARED_BY_HAND = "%s: (пусто)" % orders.LABELS["point_id"]             # the record update_card writes when a person takes the point off


def claim_point(conn, card_id, point_id, now: str, author: str, text: str, auto: bool = False) -> bool:
    """The order of no point becomes the point's: one UPDATE with the condition (as «Взять»), so a point set meanwhile is never changed;
    the record only when it was written. `auto` (the binding by a chat): only an open order whose point no person took off. Not saved.
    The point's usual delivery time is not copied into the order (the owner 2026-11-02: no time in the card; WebMIM gets the point's)."""
    extra = (" AND stage_id IN (SELECT id FROM order_stage WHERE kind = 'open') AND NOT EXISTS (SELECT 1 FROM order_event e WHERE "
             "e.order_id = order_card.id AND e.kind = 'field' AND e.text = ? AND e.author != ?)") if auto else ""
    args = (point_id, now, card_id, point_id) + ((CLEARED_BY_HAND, SYSTEM_AUTHOR) if auto else ())
    if conn.execute("UPDATE order_card SET point_id = ?, updated_at = ? WHERE id = ? AND point_id IS NULL AND EXISTS (SELECT 1 FROM point WHERE id = ?)"
                    + extra, args).rowcount != 1:
        return False
    orders.add_event(conn, card_id, now, author, "field", text)
    return True


def fire_point_rules(conn, card_id, now: str) -> None:
    """The point was just bound by itself and saved: the rules of the stage set up for that point, which the order did not have when it entered
    the stage (the general ones ran then and are not run again). A task once per stay in the stage (order_task UNIQUE): a second binding makes
    nothing more. A message is only prepared, as always."""
    try:                                                                  # the binding is saved: nothing here may undo or break it
        point = orders.get_card(conn, card_id)["point_id"]
    except Exception:
        conn.rollback()
        logging.getLogger("tires_sync.orders").exception("the rules of the point were not run for card %s", card_id)
        return
    if point is not None:
        orders._fire_rules(conn, card_id, now, (), of_point=point)


def _bind_point(conn, card_id: int, chat: dict, now: str) -> bool:
    """The client wrote to the Avito account of one point (the owner 2026-10-22): the order of no point is of that point."""
    point = points_store.point_by_account(conn, chat["account_id"])
    return point is not None and claim_point(conn, card_id, point["id"], now, SYSTEM_AUTHOR,
                                             "Привязан к точке «%s» по аккаунту Авито (чат %s)" % (point["name"], ref(chat["id"])), auto=True)


def _account_tag(conn, account_id) -> str:
    """The deal says which Avito account the client wrote to (one pipeline for all accounts; the board filters by this tag)."""
    row = conn.execute("SELECT name FROM account WHERE id = ?", (account_id,)).fetchone()
    return " ".join(str(row[0]).split())[:orders.MAX_TAG] if row else ""


PACK = re.compile(r"-x(\d+)$")
DEFAULT_QTY = 4                                                           # the minimum order: tires are sold by four


def ad_goods(conn, account_id, item_id):
    """(supplier code of the position, pack) behind the Avito ad of a chat, or None when we do not know the ad. The ad's Id is ours:
    `<code>` for a single tire, `<code>-x4` for the set of four, `<code>_<stamp>` for an ad of a mirrored feed."""
    text = str(item_id or "").strip()
    if not text.isdigit():
        return None
    row = conn.execute("SELECT ad_id FROM avito_ad WHERE account_id = ? AND avito_id = ?", (account_id, int(text))).fetchone()
    if not row or not row[0]:
        return None
    from . import mirror_feed
    inherited = mirror_feed.code_for_id(conn, account_id, str(row[0]))      # a lot that took the Id of the oldest ad of its tire
    ad_id = inherited or str(row[0]).split("_")[0]
    pack = PACK.search(ad_id)
    return (PACK.sub("", ad_id), int(pack.group(1)) if pack else 1) if ad_id else None


class NoLookup(Exception):
    """The ad cannot be asked of Avito: the master key or the account's keys are missing."""


PRESS_GAP = 60                                                             # seconds a press of «Подставить позицию» holds the order
RETRY_HINT = "повторю по кнопке «Подставить позицию из объявления» в заказе"


def _lookup_failure(err: BaseException) -> str:
    """What the journal says of a lookup that failed (never Avito's raw answer: the journal may be read by a point)."""
    from .avito import AvitoError, RateLimited
    if isinstance(err, NoLookup):
        return "у аккаунта нет ключей Авито"
    if isinstance(err, RateLimited):
        return "Авито просит подождать (429)"
    if isinstance(err, AvitoError):
        return "Авито ответил ошибкой %s" % err.status
    return "Авито не ответил (%s)" % type(err).__name__


def _add_position(conn, chat: dict, card_id: int, provider, now: str, author: str, ad_lookup=None, hint: bool = False) -> bool:
    """The position of the ad the client wrote about, priced as the panel prices it today. Any trouble is only noted: the deal stands.
    An ad the list of our ads does not know yet (it is read a few times a day) is asked of Avito by `ad_lookup(chat)` once. True: added.
    `hint`: the note of an unknown ad names the button that repeats it (only the office has it)."""
    traced = ad_goods(conn, chat["account_id"], chat["item_id"])
    if provider is None:
        return False
    if traced is None:
        if not chat["item_id"]:
            return False
        why = ""
        if ad_lookup is not None and str(chat["item_id"]).strip().isdigit():
            conn.commit()                                                 # the deal is kept whatever the lookup does
            try:
                ad_lookup(chat)
                traced = ad_goods(conn, chat["account_id"], chat["item_id"])
                why = "" if traced else " (Авито не называет его нашим)"
            except Exception as err:                                      # noqa: BLE001 — a miss of Avito never stops the deal
                conn.rollback()                                           # only what the lookup itself began
                log.warning("the ad %s of chat %s was not looked up: %s", chat["item_id"], chat["id"], type(err).__name__)
                why = " (%s)" % _lookup_failure(err)
        if traced is None:
            orders.add_event(conn, card_id, now, author, "chat", "Позиция не определена: объявление Авито №%s не найдено среди наших объявлений%s%s" % (
                chat["item_id"], why, "; " + RETRY_HINT if hint else ""))
            conn.commit()
            return False
    goods_id, pack = traced
    added = False
    try:
        args = provider(goods_id, pack)
        if not args:
            raise OrderError("позиции %s нет в выгрузке" % goods_id)
        args = dict(args)
        records = args.pop("notes", None) or ()                          # where the position came from (order_search.notes): after it is added
        if ad_lookup is not None and conn.execute("SELECT 1 FROM order_item WHERE order_id = ? LIMIT 1", (card_id,)).fetchone():
            return False                                                  # added by another press while Avito was asked: never a second one
        orders.add_item(conn, card_id, qty=DEFAULT_QTY, now=now, author=author, **args)
        for kind, text, level in records:
            orders.add_event(conn, card_id, now, author, kind, text, level)
        added = True
    except OrderError as err:
        orders.add_event(conn, card_id, now, author, "chat", "Позиция не добавлена: %s" % err)
    conn.commit()
    return added


def ad_position_chat(conn, card: dict) -> Optional[dict]:
    """The chat whose ad «Подставить позицию из объявления» takes, or None (no button): an open order without positions, with a chat of an ad.
    The chat of the field «Чат Авито» first, else the newest."""
    if card["items"] or card["stage"]["kind"] != "open":
        return None
    linked = [ch for ch in chats_store.chats_of_order(conn, card["id"]) if str(ch["item_id"] or "").strip().isdigit()]
    named = chat_of_field(conn, card["avito_chat"]) if card.get("avito_chat") else None
    return next((ch for ch in linked if ch["id"] == named), linked[0] if linked else None)


def add_ad_position(conn, card_id: int, provider, ad_lookup, now: str, author: str) -> str:
    """«Подставить позицию из объявления»: the position of the ad of the order's chat, the ad asked of Avito when the list does not know it.
    Never a second position: an order with positions is refused. Returns what to tell the person; raises OrderError when there is nothing to do."""
    card = orders.get_card(conn, card_id)
    chat = ad_position_chat(conn, card)
    if chat is None:
        raise OrderError("Позицию из объявления подставить нельзя: в заказе уже есть позиции, он закрыт или у его чата нет объявления.")
    began = datetime.fromisoformat(now)
    if not store.claim_state(conn, "ad_position:%d" % card_id, now, (began - timedelta(seconds=PRESS_GAP)).isoformat(timespec="seconds")):
        raise OrderError("Позиция из объявления уже подставляется: обновите страницу через минуту.")    # two presses at once: one position
    added = False
    try:
        added = _add_position(conn, chat, card_id, provider, now, author, ad_lookup, hint=True)
    finally:
        if not added:                                                     # a press that added nothing may be repeated at once
            conn.rollback()
            store.set_state(conn, "ad_position:%d" % card_id, "")
    if added:
        return "Позиция из объявления №%s добавлена." % chat["item_id"]
    if orders.list_items(conn, card_id):
        raise OrderError("Позиция уже в заказе: её добавили, пока спрашивали Авито.")
    raise OrderError("Позиция не добавлена: причина в журнале заказа.")


# ---- what «Создать заказ» fills in (the owner 2026-10-26): the point, the responsible, the delivery date ---------------------------------

WORD = re.compile(r"[0-9a-zа-яё]+")
NOT_A_KEY = {"ул", "улица", "пр", "т", "проспект", "пер", "переулок", "ш", "шоссе", "наб", "набережная", "б", "бульвар", "пл", "площадь",
             "линия", "д", "дом", "к", "корп", "корпус", "стр", "строение", "лит", "литер", "литера", "оф", "офис", "пом", "помещение", "этаж",
             "тц", "трк", "тк", "центр", "торговый", "комплекс", "пункт", "выдачи", "шиномонтаж", "склад", "точка", "санкт", "петербург", "спб",
             "питер", "маршала", "генерала", "адмирала", "академика", "профессора", "героя", "космонавта", "капитана", "лейтенанта"}
REGION = {"обл", "область", "ло", "р", "н", "рн", "район", "г", "гор", "город", "гп", "пгт", "край", "россия", "рф"}   # a part of the address no client names a point by
CHANGED_MIND = {"лучше", "удобнее", "точнее", "нет", "теперь", "таки", "передумал", "передумала", "передумали"}
NEGATION_GAP = {"в", "во", "на", "у", "к", "с", "со"}
REFUSED_AFTER = {"не", "нет", "далеко", "неудобно", "неудобна", "неудобный", "отпадает"}     # «Руставели не подходит», «Юнона далеко»
CLAUSE = {"а", "но", "или", "и"}                                                          # «на Руставели, а не на Юноне»: the «не» is of the next one
LIVES = {"живу", "живем", "живет", "живут", "проживаю", "прописан", "прописана", "работаю"}   # the client's home or work, not a pick-up
PICK_UP = {"на", "в", "во", "с", "со", "у", "к", "до", "около", "возле", "рядом", "заберу", "забрать", "заберем", "заберет", "приеду",
           "приедем", "подъеду", "подъедем"}


def _words(text) -> List[str]:
    return WORD.findall(str(text or "").lower().replace("ё", "е"))


def _forms(word: str) -> set:
    """The Russian forms a client writes a name or a street in: «Юнона» → «на Юноне», «с Юноны»; «Голландская» → «на Голландской»;
    a word ending in another vowel (Руставели, Янино) is said as it is."""
    for end, endings in (("ая", ("ая", "ой", "ую")), ("яя", ("яя", "ей", "юю")), ("ий", ("ий", "ого", "ому", "ом", "им")),
                         ("ый", ("ый", "ого", "ому", "ом", "ым")), ("а", ("а", "ы", "и", "е", "у", "ой", "ою")), ("я", ("я", "и", "е", "ю", "ей", "ею")),
                         ("ь", ("ь", "и", "ю", "ью", "я", "ем", "е"))):
        if word.endswith(end):
            return {word[:-len(end)] + e for e in endings}
    if word[-1] in "оеиуюыэ":
        return {word}
    return {word + e for e in ("", "а", "у", "е", "ом", "ым", "ы")}


def _keys(point: dict) -> List[Tuple[tuple, bool]]:
    """The words that name a point, each with «it is the point's name»: its name and each part of its address with a street or a place in
    it (not the city, the region, the house). A key is the words of one part, all of them to be found."""
    parts = [(str(point.get("name") or ""), True)] + [(part, False) for part in str(point.get("address") or "").split(",")]
    keys = {}
    for part, is_name in parts:
        words = _words(part)
        if any(w in REGION for w in words):
            continue
        key = tuple(w for w in words if len(w) >= 4 and not w.isdigit() and w not in NOT_A_KEY)
        if key:
            keys[key] = keys.get(key, False) or is_name
    return list(keys.items())


def _refused(words: List[str], at: int) -> bool:
    """The point at `at` is named but not chosen: «не на Юноне», «Руставели не подходит», «Юнона далеко», «я живу на Руставели», «я на Шоссейной живу»,
    «я из Янино», «я с Кудрово», «сам из Янино»."""
    before = words[max(0, at - 2):at]
    if before[-1:] == ["не"] or (len(before) == 2 and before[0] == "не" and before[1] in NEGATION_GAP):
        return True
    after = []
    for w in words[at + 1:at + 3]:
        if w in CLAUSE:
            break
        after.append(w)
    if (REFUSED_AFTER | LIVES) & set(after):
        return True
    near = words[max(0, at - 3):at]
    return bool(LIVES & set(near)) or any(a in ("я", "мы", "сам", "сама", "сами") and b in ("из", "с", "со") for a, b in zip(near, near[1:]))


def _mentions(words: List[str], keys: dict) -> List[Tuple[int, int, bool]]:
    """(position, point id, named but not chosen) of every point named in the words of one message. A street or a place of the address
    counts only after «на», «в», «заберу» or a street word («Маршала Казакова»): «Казакова Мария» is a client, «европейской резины» a tyre."""
    found = []
    for key, (point_id, is_name) in keys.items():
        places = [[i for i, w in enumerate(words) if w in _forms(k)] for k in key]
        if not all(places):
            continue
        for at in places[0]:
            if not is_name and not (at and (words[at - 1] in PICK_UP or words[at - 1] in NOT_A_KEY)):
                continue
            found.append((at, point_id, _refused(words, at)))
    return sorted(found)


def named_point(texts: List[str], points: List[dict]) -> Optional[Tuple[dict, str]]:
    """The point the client named last in their own messages (`texts`: the newest first), with that message; None when they named none
    or the last message that names a point is not clear (two points with no «лучше», «точнее», «передумал» between them, or only a point
    named and not chosen: «не на …», «… не подходит», «живу на …»).
    A word two points share (a town of both) names neither. Pure: the owner 2026-10-26."""
    by_key, names = {}, set()
    for point in points:
        for key, is_name in _keys(point):
            by_key.setdefault(key, set()).add(point["id"])
            if is_name:
                names.add(key)
    keys = {key: (ids.pop(), key in names) for key, ids in by_key.items() if len(ids) == 1}
    by_id = {p["id"]: p for p in points}
    for text in texts:
        words = _words(text)
        found = _mentions(words, keys)
        if not found:
            continue
        said = [(at, pid) for at, pid, negated in found if not negated]
        if not said:
            return None
        last = said[-1][1]
        other = [i for i, (_, pid) in enumerate(said) if pid != last]
        if other:
            j = other[-1]
            if not CHANGED_MIND & set(words[said[j][0] + 1:said[j + 1][0]]):
                return None
        return by_id[last], text
    return None


def point_responsible(conn, point_id) -> str:
    """The manager of the point in the panel (role «point»): the first active one made; empty when the point has none."""
    if point_id is None:
        return ""
    row = conn.execute("SELECT u.login FROM panel_user u JOIN panel_user_role r ON r.login = u.login WHERE r.role = 'point' AND r.active = 1 "
                       "AND r.point_id = ? ORDER BY u.rowid LIMIT 1", (point_id,)).fetchone()
    return row[0] if row else ""


def order_responsible(conn, account_id, point_id) -> str:
    """Who answers for a new order of a chat or a call: the manager of its point (the point of the account, or of the manager who made it),
    else the account's responsible (the owner 2026-10-30: «менеджеру точки принадлежит аккаунт Авито этой точки»); '' when neither."""
    return point_responsible(conn, point_id) or connections.account_responsible(conn, account_id)


FILL_AUDIT = "orders_fill_responsible"


def fill_responsible(conn, now: str, author: str, apply: bool = False) -> dict:
    """The one-time fill of the orders without a stored «Ответственный» (the owner 2026-11-03: every order has one), by the rules of a new
    order: of the client catalog — shop_cart.responsible; made by a person who may answer for orders (order_alerts.people_kinds) — that
    person, who is shown as its responsible now (orders.get_card; review 4: a living order never changes hands silently); made by the robot
    from a chat or a call of an Avito account — as order_responsible (the point's manager of the account's point, else «Ответственный за
    заказы этого аккаунта»), else the usual responsible of the robot's orders. No journal record «Ответственный: …»: that
    one means a person chose it (order_points.office_taken). Without `apply` nothing is written. Returns {"by": {rule: count}, "left": [ids],
    "set": {id: login}}; one audit record of every order set."""
    from . import order_alerts, shop_cart
    kinds = order_alerts.people_kinds(conn)
    usual, shop = orders.default_responsible(conn), None
    found, rules, left = {}, {}, []
    for card_id, source, made_by in conn.execute("SELECT id, source, created_by FROM order_card WHERE responsible = '' ORDER BY id").fetchall():
        account = conn.execute("SELECT account_id FROM (SELECT account_id, 0 AS k, id FROM avito_chat WHERE order_id = ? UNION ALL "
                               "SELECT account_id, 1, id FROM avito_call WHERE order_id = ?) ORDER BY k, id LIMIT 1", (card_id, card_id)).fetchone()
        maker = "" if orders.ACTING_MARK in (made_by or "") else made_by or ""
        who, rule = "", ""
        if source == "shop":
            shop = shop_cart.responsible(conn) if shop is None else shop
            who, rule = shop, "каталог клиента"
        elif maker in kinds:
            who, rule = maker, "кто создал"
        elif account is not None:
            of_account = points_store.point_by_account(conn, account[0])
            who, rule = order_responsible(conn, account[0], (of_account or {}).get("id")), "аккаунт Авито"
            if not who and usual:
                who, rule = usual, "ответственный по умолчанию"
        if who not in kinds:
            who, rule = (maker, "кто создал") if maker in kinds else ("", "")
        if not who:
            left.append(card_id)
            continue
        found[card_id] = who
        rules[card_id] = rule
    if apply and found:
        for card_id, who in list(found.items()):
            if conn.execute("UPDATE order_card SET responsible = ? WHERE id = ? AND responsible = ''", (who, card_id)).rowcount != 1:
                del found[card_id]                                         # set by a person meanwhile: theirs stays
    by = {}
    for card_id in found:
        by[rules[card_id]] = by.get(rules[card_id], 0) + 1
    if apply and found:
        store.write_audit(conn, now, author, FILL_AUDIT, {"set": {str(k): v for k, v in found.items()}, "by": by, "left": left})
    return {"by": by, "left": left, "set": found}


def next_day(now: str) -> str:
    """The delivery date of a new order: the day after the day it is made (the panel's local date in `now`)."""
    return (date.fromisoformat(now[:10]) + timedelta(days=1)).isoformat()


def create_deal(conn, chat_row, now: str, author: str = SYSTEM_AUTHOR, position_provider=None, delivery: bool = True, own_point=None,
                ad_lookup=None) -> int:
    """A new deal for a chat. A chat that already has one gets no second: the deal it has is returned. `delivery`: the delivery date is
    tomorrow (the button «Создать заказ»; not an order that waits for the goods). The point: a point's account gives its own (one pick-up place,
    the owner 2026-10-26), another account the point the client named, else `own_point` (the point of the manager who pressed it).
    The client's phone with an open order of that point or of no point (orders.open_order_conflict): no new deal, the chat joins that order;
    an open order of another point is left alone and the chat gets its own deal (the owner 2026-10-27)."""
    chat = chats_store.get_chat(conn, chat_row)
    if chat is None:
        raise OrderError("Такого чата нет.")
    claim = conn.execute("UPDATE avito_chat SET order_id = -1 WHERE id = ? AND order_id IS NULL", (chat_row,))
    conn.commit()
    if claim.rowcount != 1:                                                 # linked already, or another run is creating the deal this moment
        current = chats_store.get_chat(conn, chat_row)["order_id"]
        if current and current > 0:
            return current
        raise OrderError("Заказ для этого чата уже создаётся.")
    try:
        own = own_phones(conn)
        phone = next((p for p in (extract_phone(t, own) for t in _incoming_texts(conn, chat_row)) if p), "")
        ad = "Объявление: %s %s" % (chat["item_title"], chat["item_url"]) if chat["item_title"] else ""   # for the journal only
        comment = ""                     # empty by default, no link to the ad (the owner 08.11, the prototype of the audit): the ad is in the chat
        earlier = earlier_deals(conn, chat)
        stated = name_in_chat(conn, chat_row)
        name = (stated or chat["peer_name"] or "")[:120]                                               # the name the client wrote, else the profile name
        tags = ",".join(t for t in (_account_tag(conn, chat["account_id"]), "повторный" if earlier else "") if t)
        of_account = points_store.point_by_account(conn, chat["account_id"])
        named = None if of_account else named_point(_incoming_texts(conn, chat_row), points_store.list_points(conn))   # a point's account keeps its point, bound by _attach
        if named and own_point and named[0]["id"] != own_point:            # the manager of a point makes the order of the own point, never another's
            named = None
        fields = {"client_name": name, "client_phone": phone, "avito_chat": ref(chat_row), "source": "avito", "comment": comment.strip(), "tags": tags,
                  "responsible": (order_responsible(conn, chat["account_id"], (of_account or {}).get("id") or own_point)
                                  or orders.default_responsible(conn)),
                  "delivery_date": next_day(now) if delivery else ""}
        if named:
            fields["point_id"] = named[0]["id"]
        try:
            card_id = orders.create_card(conn, fields, now, author, require_contact=False,
                                         scope_point=(of_account or {}).get("id") or own_point)
        except orders.OpenOrderExists as busy:                              # the owner 2026-10-27: one open order per phone and point; the chat
            _attach(conn, chat, busy.order_id, now, author)                 # of the same client joins it, its positions untouched
            fill_name_from_chat(conn, chat, orders.get_card(conn, busy.order_id), now)
            orders.add_event(conn, busy.order_id, now, author, "chat", "Новый заказ по чату %s не создан: тот же телефон клиента, чат привязан сюда%s" % (
                ref(chat_row), " (%s)" % ad.strip() if ad else ""))
            conn.commit()
            return busy.order_id
        if named:
            orders.add_event(conn, card_id, now, author, "field", "Точка из сообщения клиента: «%s» («%s»)" % (
                named[0]["name"], " ".join(named[1].split())[:80]))
        _attach(conn, chat, card_id, now, author)
        if stated and stated != chat["peer_name"]:
            orders.add_event(conn, card_id, now, author, "chat", "Имя из чата: %s" % name)
        if earlier:
            orders.add_event(conn, card_id, now, author, "chat", "Ранее писал: заказы %s" % ", ".join("№%d" % i for i in earlier))
            conn.commit()
        _add_position(conn, chat, card_id, position_provider, now, author, ad_lookup, hint=ad_lookup is not None and own_point is None)
    except BaseException:
        conn.rollback()
        conn.execute("UPDATE avito_chat SET order_id = NULL WHERE id = ? AND order_id = -1", (chat_row,))        # give the claim back
        conn.commit()
        raise
    return card_id


def earlier_deals(conn, chat: dict) -> List[int]:
    """The other deals of the same Avito user (any of our accounts): the client wrote before, about another ad."""
    if not chat.get("peer_id"):
        return []
    rows = conn.execute("SELECT DISTINCT order_id FROM avito_chat WHERE peer_id = ? AND id != ? AND order_id > 0 ORDER BY order_id", (chat["peer_id"], chat["id"])).fetchall()
    return [r[0] for r in rows]


def link_chat(conn, chat_row, order_id, now: str, author: str) -> None:
    chat = chats_store.get_chat(conn, chat_row)
    if chat is None:
        raise OrderError("Такого чата нет.")
    orders.get_card(conn, order_id)                                           # raises when there is no such deal
    old = chat["order_id"] if chat["order_id"] and chat["order_id"] > 0 else None
    if old and old != order_id:
        orders.add_event(conn, old, now, author, "chat", "Чат %s перенесён в заказ №%d" % (ref(chat_row), order_id))
    _attach(conn, chat, order_id, now, author)


def unlink_chat(conn, chat_row, now: str, author: str) -> None:
    chat = chats_store.get_chat(conn, chat_row)
    if chat is None:
        raise OrderError("Такого чата нет.")
    conn.execute("UPDATE avito_chat SET order_id = NULL, unlinked = 1 WHERE id = ?", (chat_row,))
    card = None
    if chat["order_id"] and chat["order_id"] > 0:
        try:
            card = orders.get_card(conn, chat["order_id"])
        except OrderError:
            card = None
    if card is not None:
        if card["avito_chat"] == ref(chat_row):
            orders.update_card(conn, card["id"], {"avito_chat": ""}, now, author, commit=False)
        orders.add_event(conn, card["id"], now, author, "chat", "Отвязан чат %s" % ref(chat_row))
    conn.commit()


# ---- the field «Чат Авито» of an order made by hand (the owner 2026-10-21) --------------------------------------------------------

AVITO_CHAT_PAGE = re.compile(r"^https://(?:www\.|m\.)?avito\.ru/[^\s?#]*/channel/([A-Za-z0-9_~.:-]{1,120})/?(?:[?#]\S*)?$")


def chat_of_field(conn, text) -> Optional[int]:
    """The chat the field «Чат Авито» names: our number «Ч-2346» or Avito's page of the chat (…/messenger/channel/<chat id>); None when it
    names no chat of the panel."""
    text = str(text or "").strip()
    found = orders.CHAT_REF.match(text)
    if found:
        row = conn.execute("SELECT id FROM avito_chat WHERE id = ?", (int(found.group(1)),)).fetchone()
        return row[0] if row else None
    found = AVITO_CHAT_PAGE.match(text)
    rows = conn.execute("SELECT id FROM avito_chat WHERE chat_id = ?", (found.group(1),)).fetchall() if found else []
    return rows[0][0] if len(rows) == 1 else None


def phone_chats(conn, card: dict) -> List[int]:
    """The free chats of the client with the order's phone (the client card joins them), newest first: offered, never bound by themselves.
    A chat the owner unlinked is left alone."""
    phone = clients.normalize(card.get("client_phone"))
    if not phone:
        return []
    return [r[0] for r in conn.execute(
        "SELECT c.id FROM client_phone p JOIN client_chat l ON l.client_id = p.client_id JOIN avito_chat c ON c.id = l.chat_row "
        "WHERE p.phone = ? AND (c.order_id IS NULL OR c.order_id = 0) AND c.unlinked = 0 ORDER BY c.last_at DESC, c.id DESC", (phone,))]


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, action, json.dumps(detail, ensure_ascii=False)))


def bind_chat(conn, card_id: int, chat_row: int, how: str, now: str, author: str, move: bool = False) -> dict:
    """Bind a chat to an order by a person: {"state": "linked" | "same" | "other" | "busy" | "missing", "chat": row, "order": the other order}.
    A chat of another order moves only with `move` (a press of «Перепривязать сюда»); a free chat is taken by one UPDATE, so a chat bound
    elsewhere meanwhile is never moved silently. how: field / phone (what named the chat) for the audit."""
    chat = chats_store.get_chat(conn, chat_row)
    if chat is None:
        return {"state": "missing", "chat": chat_row}
    orders.get_card(conn, card_id)
    current = chat["order_id"]
    if current == card_id:
        return {"state": "same", "chat": chat_row}
    if current == -1:
        return {"state": "busy", "chat": chat_row}
    if current and current > 0 and not move:
        return {"state": "other", "chat": chat_row, "order": current}
    conn.execute("SAVEPOINT chat_bind")                                  # a failed take undoes only its own rows, never the caller's
    if current and current > 0:
        orders.add_event(conn, current, now, author, "chat", "Чат %s перенесён в заказ №%d" % (ref(chat_row), card_id))
        old = orders.get_card(conn, current)
        if chat_of_field(conn, old["avito_chat"]) == chat_row:           # the old order no longer names the chat (it would call it back)
            orders.update_card(conn, current, {"avito_chat": ""}, now, author, commit=False)
        detail = {"order": card_id, "chat": chat_row, "how": "moved", "from": current}
        taken = conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ? AND order_id = ?", (card_id, chat_row, current)).rowcount
    else:
        detail = {"order": card_id, "chat": chat_row, "how": how}
        taken = conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ? AND (order_id IS NULL OR order_id = 0)", (card_id, chat_row)).rowcount
    if not taken:                                                         # bound elsewhere between the read and now: say so, move nothing
        conn.execute("ROLLBACK TO chat_bind")
        conn.execute("RELEASE chat_bind")
        again = chats_store.get_chat(conn, chat_row)
        owner = again["order_id"] if again else None
        return {"state": "other", "chat": chat_row, "order": owner} if owner and owner > 0 else {"state": "busy", "chat": chat_row}
    try:                                                                  # the take, its audit and its journal record are saved together
        _audit(conn, now, author, "order_chat_link", detail)
        _attach(conn, chat, card_id, now, author)                         # the event, the field, the client; its commit closes the savepoint
    except Exception:
        conn.execute("ROLLBACK TO chat_bind")
        conn.execute("RELEASE chat_bind")
        raise
    return {"state": "linked", "chat": chat_row}


FIELD_BIND_DAYS = 3               # bind_named_chats: the orders made in these days whose «Чат Авито» names a chat not read yet when saved


def bind_named_chats(conn, now: str) -> int:
    """Every minute with the chats (the owner 2026-12-08, orders №725 and №701): an open order made in the last FIELD_BIND_DAYS days with no
    chat bound, whose field «Чат Авито» names a free chat of the panel (the link was saved before the chat was read, or while the chat was
    another order's), gets that chat the way a person binds it (bind_chat, «Чат … привязан по полю «Чат Авито»»). Only when one order names
    it; a chat the owner unlinked (unlinked) or of another order is never taken. Returns how many were bound."""
    since = (datetime.fromisoformat(now[:19]) - timedelta(days=FIELD_BIND_DAYS)).isoformat(timespec="seconds")
    named = {}
    for order_id, field in conn.execute(
            "SELECT c.id, c.avito_chat FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.kind = 'open' AND c.avito_chat != '' "
            "AND c.created_at >= ? AND NOT EXISTS (SELECT 1 FROM avito_chat x WHERE x.order_id = c.id) ORDER BY c.id", (since,)).fetchall():
        chat_row = chat_of_field(conn, field)
        if chat_row is not None:
            named.setdefault(chat_row, []).append(order_id)
    bound = 0
    for chat_row, ids in sorted(named.items()):
        chat = chats_store.get_chat(conn, chat_row)
        if len(ids) != 1 or chat is None or chat["unlinked"] or chat["order_id"]:
            continue
        if conn.execute("SELECT 1 FROM order_card WHERE (avito_chat = ? OR avito_chat LIKE ?) AND id != ? LIMIT 1",
                        (ref(chat_row), "%/channel/" + str(chat["chat_id"]) + "%", ids[0])).fetchone():
            continue                                                      # another order names it by our number: a person decides
        try:
            if bind_chat(conn, ids[0], chat_row, "field", now, SYSTEM_AUTHOR)["state"] == "linked":
                orders.add_event(conn, ids[0], now, SYSTEM_AUTHOR, "chat", "Чат %s привязан по полю «Чат Авито»" % ref(chat_row))
                conn.commit()
                bound += 1
        except Exception:                                                 # noqa: BLE001 - one order: logged, the others go on
            conn.rollback()
            logging.getLogger("tires_sync.orders").exception("chat %s of the field of order %s could not be bound", chat_row, ids[0])
    return bound


def unbind_chat(conn, card_id: int, chat_row: int, now: str, author: str) -> bool:
    """Unlink a chat of this order (a chat of another order is not touched). True when unlinked."""
    chat = chats_store.get_chat(conn, chat_row)
    if chat is None or chat["order_id"] != card_id:
        return False
    _audit(conn, now, author, "order_chat_unlink", {"order": card_id, "chat": chat_row})
    field = orders.get_card(conn, card_id)["avito_chat"]
    if field != ref(chat_row) and chat_of_field(conn, field) == chat_row:   # an Avito link of the chat: it would offer the chat back at once
        orders.update_card(conn, card_id, {"avito_chat": ""}, now, author, commit=False)
    unlink_chat(conn, chat_row, now, author)                              # commits
    return True


def merge_chats(conn, from_order, into_order, now: str, author: str) -> int:
    """All chats of one deal move to another (for the duplicate mark). The first deal itself stays for the owner to close."""
    source, target = orders.get_card(conn, from_order), orders.get_card(conn, into_order)
    if source["id"] == target["id"]:
        raise OrderError("Выберите другой заказ.")
    moved = [{"id": r[0], "account_id": r[1]} for r in conn.execute("SELECT id, account_id FROM avito_chat WHERE order_id = ? ORDER BY id", (from_order,))]
    rows = [c["id"] for c in moved]
    conn.execute("UPDATE avito_chat SET order_id = ? WHERE order_id = ?", (into_order, from_order))
    if rows and not target["avito_chat"]:
        orders.update_card(conn, into_order, {"avito_chat": ref(rows[0])}, now, author, commit=False)
    bound = False
    for chat in moved if not target["point_id"] else ():                 # by the same rules; the first chat of a point's account decides
        if _bind_point(conn, into_order, chat, now):
            bound = True
            break
    if source["avito_chat"]:
        orders.update_card(conn, from_order, {"avito_chat": ""}, now, author, commit=False)
    orders.add_event(conn, from_order, now, author, "chat", "Чаты (%d) перенесены в заказ №%d" % (len(rows), into_order))
    orders.add_event(conn, into_order, now, author, "chat", "Получены чаты (%d) из заказа №%d" % (len(rows), from_order))
    conn.commit()
    if bound:
        fire_point_rules(conn, into_order, now)
    return len(rows)


def _note_written_again(conn, card_id: int, last_in: str, now: str) -> None:
    text = "Клиент написал после закрытия заказа (%s)" % last_in[:16].replace("T", " ")
    before = "Клиент написал после закрытия сделки (%s)" % last_in[:16].replace("T", " ")          # the same note, written before the word changed
    if not conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND text IN (?, ?)", (card_id, text, before)).fetchone():
        orders.add_event(conn, card_id, now, SYSTEM_AUTHOR, "chat", text)
        conn.commit()


def repair_claims(conn, now: str) -> int:
    """A deal claim (order_id = -1) that a killed process left. One seen in two runs in a row is repaired: the deal made for the chat is
    attached, otherwise the chat is freed. (A claim made right now by the panel is gone in a moment, so it is never seen twice.)"""
    import json
    stuck = [r[0] for r in conn.execute("SELECT id FROM avito_chat WHERE order_id = -1")]
    seen = set(json.loads(store.get_state(conn, "chats_stale_claims") or "[]"))
    fixed = 0
    for chat_row in stuck:
        if chat_row not in seen:
            continue
        card = conn.execute("SELECT id FROM order_card WHERE avito_chat = ? ORDER BY id DESC LIMIT 1", (ref(chat_row),)).fetchone()
        conn.execute("UPDATE avito_chat SET order_id = ? WHERE id = ? AND order_id = -1", (card[0] if card else None, chat_row))
        fixed += 1
    store.set_state(conn, "chats_stale_claims", json.dumps([c for c in stuck if c not in seen]))
    conn.commit()
    return fixed


def process_all(conn, now: str, position_provider=None, auto_create: bool = False) -> dict:
    """For every chat that is not unlinked: keep the phone and the «written again» note of its deal up to date. A deal is made for a chat only by the
    manager (the button in «Чаты»); `auto_create` (off, owner's decision 2026-10-15) would make one for every fresh first message.

    With `auto_create`: a chat that was already there when its account was first read (the past) gets a deal only when its client writes again.
    A chat whose deal is closed gets no new deal: the dialog goes on in it and a note says the client wrote again."""
    stats = {"created": 0, "linked": 0, "phones": 0, "names": 0}
    repair_claims(conn, now)
    own = own_phones(conn)
    for chat in chats_store.list_chats(conn):
        if chat["unlinked"] or chat["order_id"] == -1:                       # unlinked by the owner, or a deal is being made right now
            continue
        try:
            texts = _incoming_texts(conn, chat["id"])
            phone = next((p for p in (extract_phone(t, own) for t in texts) if p), "")
            last_in = conn.execute("SELECT MAX(at) FROM avito_message WHERE chat_row = ? AND direction = 'in' AND kind = 'text'", (chat["id"],)).fetchone()[0] or ""
            baseline = store.get_state(conn, "chats_baseline_%d" % chat["account_id"]) or ""
            fresh = bool(last_in) and (not baseline or last_in >= baseline)
            if chat["order_id"]:
                try:
                    card = orders.get_card(conn, chat["order_id"])
                except OrderError:
                    conn.execute("UPDATE avito_chat SET order_id = NULL WHERE id = ?", (chat["id"],))
                    conn.commit()
                    continue
                if card["stage"]["kind"] != "open" and last_in and last_in > card["entered_at"]:
                    # the client wrote again about the same ad after the deal was closed: no new deal, the dialog goes on in this one
                    _note_written_again(conn, card["id"], last_in, now)
                busy = (orders.open_order_conflict(conn, phone, card["point_id"], besides=card["id"])
                        if phone and not card["client_phone"] and card["stage"]["kind"] == "open" else None)
                if busy is not None:                                          # one open order per phone and point: the phone is not written
                    _note_phone_of_open_order(conn, card["id"], phone, busy, now)
                elif phone and not card["client_phone"]:
                    orders.update_card(conn, card["id"], {"client_phone": phone}, now, SYSTEM_AUTHOR)
                    stats["phones"] += 1
                if fill_name_from_chat(conn, chat, orders.get_card(conn, card["id"]), now):
                    stats["names"] += 1
                continue
            if not texts or not fresh:
                continue                                                      # only our own words, or an old chat nobody wrote to since
            if not auto_create:
                continue
            last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM order_card").fetchone()[0]
            made = create_deal(conn, chat["id"], now, position_provider=position_provider)   # a deal for every chat; one of the phone of an open order joins it
            stats["created" if made > last else "linked"] += 1
        except Exception:                                                    # one bad chat must not stop the others
            conn.rollback()
            log.exception("binding of chat %s failed", chat["id"])
    return stats


def _note_phone_of_open_order(conn, card_id: int, phone: str, busy: dict, now: str) -> None:
    """The client wrote a phone that has another open order (of the same point or of no point): a yellow record once, the phone stays out.
    The other order is named only when it is of the same point or of none: the journal may be read by a point later."""
    point = conn.execute("SELECT point_id FROM order_card WHERE id = ?", (card_id,)).fetchone()[0]
    which = "№%d" % busy["id"] if not busy["point_id"] or busy["point_id"] == point else "другой точки"
    text = "Клиент написал в чате телефон %s, но по нему уже есть открытый заказ %s: телефон не записан, проверьте, не тот же ли это клиент." % (
        clients.display(phone) or phone, which)
    if not conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND text = ?", (card_id, text)).fetchone():
        orders.add_event(conn, card_id, now, SYSTEM_AUTHOR, "chat", text, level="yellow")
        conn.commit()


SAME_LINE = ("brand", "model", "code", "width", "profile", "radius", "season", "studded", "qty")


def wait_from_chat(conn, chat_row, fields: dict, offers, now: str, author: str, own_point=None) -> int:
    """«Клиент ждёт эту шину»: the deal of the chat (made when there is none), a line «Что нужно клиенту» and the stage «Ожидает наличие».
    The form and the deal are checked first, so a bad one makes nothing; the same line pressed again is not added twice. Returns (id of the deal, a line was added,
    the deal was moved to the stage). A deal that is already further on (placed, moving, at the point) is never taken back."""
    chat = chats_store.get_chat(conn, chat_row)
    if chat is None:
        raise OrderError("Такого чата нет.")
    line = order_wait.resolve_line(offers, fields)
    clean = order_wait._clean(line)                                            # raises for a bad form before anything is made
    if chat["order_id"] and chat["order_id"] > 0:
        card_id = chat["order_id"]
        card = orders.get_card(conn, card_id)
        if card["stage"]["kind"] != "open":
            raise OrderError("Заказ по этому чату закрыт (этап «%s»): откройте его заново или создайте новый." % card["stage"]["name"])
        if card["stage"]["code"] not in ("new", "talk", "wait"):
            raise OrderError("Заказ уже в работе (этап «%s»): кнопка не возвращает его назад. Добавьте строку во вкладке «Что нужно» или создайте новый заказ." % card["stage"]["name"])
        if card["sale_ids"]:
            raise OrderError("По заказу записана продажа: сначала сторнируйте её.")
        if not (card["client_name"] or card["client_phone"]):
            raise OrderError("В заказе нет ни имени, ни телефона клиента: заполните их в карточке.")
    else:
        if not chat["peer_name"]:
            raise OrderError("У чата нет имени клиента: создайте заказ вручную и укажите клиента.")
        card_id = create_deal(conn, chat_row, now, author, delivery=False, own_point=own_point)
        card = orders.get_card(conn, card_id)                             # the client's open order the chat joined (same phone) is checked as above
        if card["stage"]["code"] not in ("new", "talk", "wait"):
            raise OrderError("Чат привязан к открытому заказу клиента №%d, он уже в работе (этап «%s»): кнопка не возвращает его назад. "
                             "Добавьте строку во вкладке «Что нужно»." % (card_id, card["stage"]["name"]))
        if card["sale_ids"]:
            raise OrderError("По заказу записана продажа: сначала сторнируйте её.")
    same = [w for w in order_wait.list_wants(conn, card_id)
            if all(w[k] == clean[k] for k in SAME_LINE) and w["any_brand"] == bool(clean["any_brand"]) and w["any_size"] == bool(clean["any_size"])]
    if not same:
        order_wait.add_want(conn, card_id, line, now, author)
    stage = conn.execute("SELECT id FROM order_stage WHERE code = 'wait'").fetchone()
    if stage is None:
        raise OrderError("В воронке нет этапа «Ожидает наличие».")
    moved = orders.move_card(conn, card_id, stage[0], now, author)
    return card_id, not same, moved
