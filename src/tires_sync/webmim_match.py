"""The orders of WebMIM next to the orders of the panel: a snapshot of the supplier's orders (GET only, nothing is sent back) and their pairs.
An order of the panel is paired by its «Номер/ID заказа WebMIM»; without them the panel only suggests (the same phone, the same positions, a near
date) and a person confirms with «Это он» (link). Nothing is written to an order of the panel without that button."""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from . import connections, orders, webmim_orders
from .secretbox import SecretKeyError

DAYS = 60                   # how far back the snapshot reads (by the date WebMIM created the order)
PER_PAGE = 50
MAX_PAGES = 40              # 2000 orders a run at most
MAX_ITEMS = 100             # positions of so many orders a run at most; the rest the next hour
PAUSE = 0.3                 # seconds between two requests to WebMIM
HINT_DAYS = 7               # a suggested WebMIM order was made within so many days of the panel's order
HINT_MIN = 40               # the lowest score shown
HINTS = 3
SKIPPED = (200, 400, 404, 410, 422)      # the positions of this order only are refused (gone, not parsed): asked again once the order changes
FIELDS = ("server", "id", "number", "status_code", "status_text", "create_date", "external_number", "customer_name", "customer_phone_norm",
          "sum", "items", "fingerprint", "seen_at", "items_at")


def current_server(conn) -> str:
    """test / prod: the server chosen in «Подключения → WebMIM → Заказы в WebMIM»."""
    server = connections.get_config(conn, "webmim_orders", connections.supplier_owner(1)).get("server")
    return server if server in webmim_orders.SERVERS else webmim_orders.DEFAULT_SERVER


def client_for(conn, box, http, server: Optional[str] = None) -> Optional[webmim_orders.OrdersClient]:
    """The orders API client of the first supplier, as the access check makes it; None when the API user is not set up.
    A saved «apikey» of the earlier versions reads as «login». `server`: the one the caller has checked (else the chosen one)."""
    owner = connections.supplier_owner(1)
    config = connections.get_config(conn, "webmim_orders", owner)
    server = server if server in webmim_orders.SERVERS else current_server(conn)
    login = str(config.get("login") or "")
    password = connections.get_secret(conn, box, "webmim_orders", owner, "password") or ""
    if not login or not password:
        return None
    return webmim_orders.OrdersClient(webmim_orders.SERVERS[server], login, password, http=http)


# ---- the snapshot --------------------------------------------------------------------------------------------------------------------

def parse_date(text) -> str:
    """«25.03.22 13:41:17» (WebMIM) → «2022-03-25T13:41:17»; '' when it is not that."""
    for pattern in ("%d.%m.%y %H:%M:%S", "%d.%m.%y %H:%M", "%d.%m.%y", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(text or "").strip(), pattern).isoformat(timespec="seconds")
        except ValueError:
            continue
    return ""


def phone_tail(phone) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    return digits[-10:] if len(digits) >= 10 else ""


def digits(text) -> str:
    return re.sub(r"\D", "", str(text or ""))


def own_number(text) -> str:
    """The digits of the WebMIM number an order of the panel holds; '' for «123О» — the number of an order cancelled by the move to «На ОТХ»
    (oth_storage, the owner 2026-11-10): the order of WebMIM №123 is the one of the record or the order holding the tyres, never of both."""
    return "" if refused(text) else digits(text)


def refused(text) -> bool:
    from .oth_storage import refused_number
    return refused_number(text)


def _text(value, limit: int) -> str:
    return "" if value is None else str(value).strip()[:limit]


def _order(row) -> Optional[dict]:
    """The fields kept of one order of GET /api/v2/orders; None for a row without a usable id."""
    if not isinstance(row, dict):
        return None
    order_id = _text(row.get("id"), 30)
    if not order_id.isascii() or not order_id.isdigit() or len(order_id) > 20:      # the limit of webmim_orders.OrdersClient.items
        return None
    out = {"id": order_id, "number": _text(row.get("number"), 30), "status_code": _text(row.get("statusCode"), 10),
           "status_text": _text(row.get("statusDescription"), 80), "create_date": parse_date(row.get("createDate")),
           "external_number": _text(row.get("externalNumber"), 40), "customer_name": _text(row.get("customerName"), 160),
           "customer_phone_norm": phone_tail(row.get("customerPhone"))}
    out["fingerprint"] = json.dumps([out[k] for k in sorted(out)], ensure_ascii=False)
    return out


def _number(value) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _items(rows: list) -> Tuple[List[dict], Optional[float]]:
    """(positions {goods_id, name, qty, price, sum}, their sum) of GET /api/v2/orders/{id}/items."""
    out, total, priced = [], 0.0, False
    for row in rows:
        goods = _text(row.get("goodsId"), 30)
        if not goods:
            continue
        qty, price, line = _number(row.get("quantity")), _number(row.get("price")), _number(row.get("sum"))
        if line is None and qty is not None and price is not None:
            line = qty * price
        out.append({"goods_id": goods, "name": _text(row.get("goodsName"), 200), "qty": qty, "price": price, "sum": line})
        total += line or 0.0
        priced = priced or line is not None
    return out, (round(total, 2) if priced or not out else None)


def _newest(rows) -> str:
    return max((parse_date(r.get("createDate")) for r in rows if isinstance(r, dict)), default="")


def _every_page(client, sleep: Callable[[float], None], counts: dict):
    """Every page of GET /api/v2/orders up to its count of pages (at most MAX_PAGES); the window by the date is applied by the caller, row by row:
    the order of the rows is not described and on the live server is not by the creation date (2026-10-28: a stop at the first old order read
    2 pages of many). Above MAX_PAGES the newest pages are read: the newest date of the first page against the last tells which end that is.
    Without the count of pages: forward until a short page. A PAUSE before every request after the first; an empty page ends the reading."""
    first, pages = client.orders_page(1, PER_PAGE)
    counts["pages_total"] = pages
    yield first
    if not pages:
        page, rows = 1, first
        while len(rows) >= PER_PAGE and page < MAX_PAGES:
            page += 1
            sleep(PAUSE)
            rows, _ = client.orders_page(page, PER_PAGE)
            yield rows
        return
    if not first:
        return
    order = list(range(2, min(pages, MAX_PAGES) + 1))
    if pages > MAX_PAGES:
        sleep(PAUSE)
        last, _ = client.orders_page(pages, PER_PAGE)
        yield last
        if _newest(last) > _newest(first):                       # the newest at the end: backwards from the page before the last
            order = list(range(pages - 1, pages - MAX_PAGES + 1, -1))
        else:
            order = list(range(2, MAX_PAGES))
    for page in order:
        sleep(PAUSE)
        rows, _ = client.orders_page(page, PER_PAGE)
        yield rows
        if not rows:
            return


def sync(conn, client, server: str, now: str, today: date, days: int = DAYS, sleep: Callable[[float], None] = time.sleep,
         raws: Optional[Dict[str, dict]] = None) -> dict:
    """Read the WebMIM orders of the last `days` days into webmim_order (GET only). New and changed orders get their positions read again.
    `raws`: filled with the rows of the window as WebMIM gave them, every field (webmim_invoice looks for the invoice's number there).
    What was read before a failure is kept; the failure (OrdersError, OSError) goes on to the caller. A reading is repeated once after a
    blip by the client itself (reliability.WEBMIM); nothing more is retried here."""
    if server not in webmim_orders.SERVERS:
        raise ValueError("unknown server")
    cutoff = (today - timedelta(days=days)).isoformat()
    conn.commit()                                              # no write of an earlier step is held while WebMIM answers
    known = dict(conn.execute("SELECT id, fingerprint FROM webmim_order WHERE server = ?", (server,)).fetchall())
    counts = {"pages": 0, "pages_total": 0, "orders": 0, "new": 0, "changed": 0, "items": 0, "undated": 0}
    try:
        for rows in _every_page(client, sleep, counts):
            counts["pages"] += 1
            for raw in rows:
                order = _order(raw)
                if order is None or (order["create_date"] and order["create_date"] < cutoff):
                    continue
                counts["orders"] += 1
                if raws is not None:
                    raws[order["id"]] = raw
                counts["undated"] += 0 if order["create_date"] else 1
                before = known.get(order["id"])
                if before is None:
                    counts["new"] += 1
                    conn.execute("INSERT OR IGNORE INTO webmim_order (server, id, number, status_code, status_text, create_date, external_number, customer_name, "
                                 "customer_phone_norm, fingerprint, seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                 (server, order["id"], order["number"], order["status_code"], order["status_text"], order["create_date"],
                                  order["external_number"], order["customer_name"], order["customer_phone_norm"], order["fingerprint"], now))
                elif before != order["fingerprint"]:
                    counts["changed"] += 1
                    conn.execute("UPDATE webmim_order SET number = ?, status_code = ?, status_text = ?, create_date = ?, external_number = ?, "
                                 "customer_name = ?, customer_phone_norm = ?, fingerprint = ?, seen_at = ?, items_at = '' WHERE server = ? AND id = ?",
                                 (order["number"], order["status_code"], order["status_text"], order["create_date"], order["external_number"],
                                  order["customer_name"], order["customer_phone_norm"], order["fingerprint"], now, server, order["id"]))
                else:
                    conn.execute("UPDATE webmim_order SET seen_at = ? WHERE server = ? AND id = ?", (now, server, order["id"]))
                known[order["id"]] = order["fingerprint"]          # a page shifted by a new order repeats it: only touched
            conn.commit()
        wanted = [r[0] for r in conn.execute("SELECT id FROM webmim_order WHERE server = ? AND items_at = '' AND create_date >= ? "
                                             "ORDER BY create_date DESC, id DESC LIMIT ?", (server, cutoff, MAX_ITEMS))]
        for order_id in wanted:
            sleep(PAUSE)
            try:
                positions, total = _items(client.items(order_id))
            except webmim_orders.OrdersError as err:
                if err.status not in SKIPPED:
                    raise                                      # no right, no login, too many requests, the server's own failure: the run ends
                conn.execute("UPDATE webmim_order SET items_at = ? WHERE server = ? AND id = ?", (now, server, order_id))
                conn.commit()                                  # this order only (gone, refused): asked again once it changes
                continue
            conn.execute("UPDATE webmim_order SET items = ?, sum = ?, items_at = ? WHERE server = ? AND id = ?",
                         (json.dumps(positions, ensure_ascii=False), total, now, server, order_id))
            conn.commit()
            counts["items"] += 1
    finally:
        conn.commit()
    return counts


# ---- the pairs -----------------------------------------------------------------------------------------------------------------------

def _row(row) -> dict:
    out = dict(zip(FIELDS, row))
    out["items"] = json.loads(out["items"]) if out["items"] else None
    return out


def snapshot(conn, server: str) -> List[dict]:
    return [_row(r) for r in conn.execute("SELECT %s FROM webmim_order WHERE server = ? ORDER BY create_date DESC, id DESC" % ", ".join(FIELDS),
                                          (server,))]


def read_number(conn, number: str, client_of, now: str) -> dict:
    """Read one production order for manual import. Reuse its snapshot when the positions are available."""
    from . import webmim_create, webmim_invoice

    sql = "SELECT %s FROM webmim_order WHERE server = 'prod' AND number = ?" % ", ".join(FIELDS)
    cached = [_row(row) for row in conn.execute(sql, (number,))]
    if len(cached) > 1:
        raise orders.OrderError("В WebMIM найдено несколько заказов с этим номером.")
    if cached and cached[0]["items"] is not None:
        return cached[0]
    if _refused_before(conn):
        raise orders.OrderError("WebMIM отклонил вход. Проверьте учётку заказов в «Подключениях».")
    try:
        client = client_of()
        if client is None:
            raise orders.OrderError("Доступ к заказам WebMIM не настроен.")
        with client:
            if cached:
                raw = client.order(cached[0]["id"], quick=True)
            else:
                matches = {}
                rows, pages = client.orders_page(1, PER_PAGE)
                if pages > 1:
                    last, _ = client.orders_page(pages, PER_PAGE)
                    rows += last
                for row in rows:
                    candidate = _order(row)
                    if candidate and candidate["number"] == number:
                        matches[candidate["id"]] = row
                if not matches:
                    raise orders.OrderError("Заказ пока не найден. После обновления снимка WebMIM нажмите «Сохранить» ещё раз.")
                if len(matches) != 1:
                    raise orders.OrderError("В WebMIM найдено несколько заказов с этим номером.")
                raw = next(iter(matches.values()))
            order = _order(raw)
            if not order or order["number"] != number or draft(order) or webmim_create.cancelled(order):
                raise orders.OrderError("WebMIM не подтвердил номер оформленного заказа.")
            order["invoice"] = webmim_invoice.look(raw)["number"]
            raw_items = client.items(order["id"])
            order["items"], order["sum"] = _items(raw_items)
            if len(order["items"]) != len(raw_items):
                raise orders.OrderError("В WebMIM есть позиция без кода товара.")
    except (OSError, SecretKeyError, webmim_orders.OrdersError) as err:
        if isinstance(err, webmim_orders.OrdersError) and str(err).startswith(REFUSED):
            connections.record_check(conn, "webmim_orders", connections.supplier_owner(1), False, REFUSED, now)
        raise orders.OrderError("Не удалось прочитать заказ из WebMIM. Проверьте подключение и повторите сохранение.") from err
    order.update(server="prod", seen_at=now, items_at=now)
    return order


def remember_read_order(conn, order: dict) -> None:
    """Keep a targeted read in the same snapshot used for comparisons."""
    values = dict(order, items=json.dumps(order["items"], ensure_ascii=False))
    conn.execute(
        "INSERT INTO webmim_order (%s) VALUES (%s) ON CONFLICT(server, id) DO UPDATE SET %s "
        "WHERE excluded.items_at > webmim_order.items_at" %
        (", ".join(FIELDS), ", ".join("?" for _ in FIELDS),
         ", ".join("%s = excluded.%s" % (key, key) for key in FIELDS[2:])),
        tuple(values[key] for key in FIELDS),
    )


def seen_at(conn, server: str) -> str:
    row = conn.execute("SELECT MAX(seen_at) FROM webmim_order WHERE server = ?", (server,)).fetchone()
    return row[0] or ""


def _index(snap: List[dict]) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    return {o["id"]: o for o in snap}, {o["number"]: o for o in snap if o["number"]}


def paired(card: dict, by_id: Dict[str, dict], by_number: Dict[str, dict]) -> Optional[dict]:
    """The WebMIM order of the card's «ID заказа WebMIM» (first) or «Номер заказа WebMIM»."""
    order_id, number = digits(card.get("webmim_id")), own_number(card.get("webmim_number"))
    return (by_id.get(order_id) if order_id else None) or (by_number.get(number) if number else None)


def foreign(card: dict, goods_ids, order: Optional[dict]) -> bool:
    """The WebMIM order found by the card's typed number is another customer's (the lead 2026-11-12): a WebMIM number is unique within one
    customer only, the API user of the panel sees its own customer's orders, and an order placed by hand in the cabinet under another customer
    may carry the number of one of them. Foreign: found by the number (not by the card's id), its positions read and not one goodsId in common
    with the card's positions (`goods_ids`), and created before the card (the card's own order is never placed before the card exists; the
    moment the number was typed tells nothing: every order is older than its number in the panel). One shared position: a pair, as before."""
    if order is None or (digits(card.get("webmim_id")) and digits(card.get("webmim_id")) == order["id"]):
        return False
    if order.get("items") is None or not goods_ids:
        return False                                           # nothing to compare: the pair stands
    made, there = str(card.get("created_at") or "")[:19], str(order.get("create_date") or "")[:19]
    if not made or not there or there >= made:
        return False
    return not ({str(g) for g in goods_ids} & {str(i["goods_id"]) for i in order["items"]})


def foreign_cards(conn, snap: List[dict]) -> set:
    """The panel's orders whose typed WebMIM number finds a foreign order of the snapshot (foreign): no pair, nothing of that order is
    written into them (status, sum, transfer number, positions, messages). The one place every pairing by the number asks."""
    by_id, by_number = _index(snap)
    found = {}
    for card in _cards(conn, "WHERE webmim_number != ''"):
        order = paired(card, by_id, by_number)
        if order is not None and order.get("items") is not None:
            found[card["id"]] = (card, order)
    if not found:
        return set()
    goods: Dict[int, set] = {}
    for card_id, goods_id in conn.execute("SELECT order_id, goods_id FROM order_item WHERE order_id IN (%s)" % ",".join("?" * len(found)),
                                          tuple(found)):
        goods.setdefault(card_id, set()).add(str(goods_id))
    return {card_id for card_id, (card, order) in found.items() if foreign(card, goods.get(card_id, set()), order)}


def made_elsewhere(conn, server: str) -> set:
    """The panel's orders made by «Оформить в WebMIM» on another server than `server` and still holding that order's id: their number is of the
    other server's (a test order is never a live one), so they are not paired, suggested or reconciled here."""
    return {r[0] for r in conn.execute("SELECT w.order_id FROM webmim_create w JOIN order_card c ON c.id = w.order_id "
                                       "WHERE w.server != ? AND w.webmim_id != '' AND c.webmim_id = w.webmim_id", (server,))}


def _cards(conn, where: str = "", args: tuple = ()) -> List[dict]:
    names = ("id", "client_name", "client_phone", "point_id", "deal_kind", "webmim_id", "webmim_number", "created_at", "stage_id")
    return [dict(zip(names, r)) for r in conn.execute("SELECT %s FROM order_card %s ORDER BY id DESC" % (", ".join(names), where), args)]


def taken(conn, snap: List[dict]) -> Dict[str, int]:
    """WebMIM order id → the panel's order it is paired with (the newest of several: see shared)."""
    return {order_id: cards[0] for order_id, cards in _pairs(conn, snap).items()}


def shared(conn, snap: List[dict]) -> Dict[str, List[int]]:
    """WebMIM orders paired with more than one order of the panel (a number typed twice, two people at once)."""
    return {order_id: cards for order_id, cards in _pairs(conn, snap).items() if len(cards) > 1}


def _pairs(conn, snap: List[dict]) -> Dict[str, List[int]]:
    by_id, by_number = _index(snap)
    out: Dict[str, List[int]] = {}
    elsewhere = made_elsewhere(conn, snap[0]["server"]) if snap else set()
    from . import oth_sale
    elsewhere |= oth_sale.borrowed_ids(conn)                     # the number of tyres taken from OTH: the WebMIM order is the first order's
    elsewhere |= foreign_cards(conn, snap)                       # another customer's order of the same number: not this card's
    for card in _cards(conn, "WHERE webmim_id != '' OR webmim_number != ''"):
        if card["id"] in elsewhere:
            continue
        order = paired(card, by_id, by_number)
        if order is not None:
            out.setdefault(order["id"], []).append(card["id"])
    from .order_arrive import families                           # «Получил частично»: the parts of one order keep its number
    return {k: families(conn, v) for k, v in out.items()}


def _goods(conn, card_ids) -> Dict[int, List[dict]]:
    out: Dict[int, List[dict]] = {}
    for order_id, goods_id, name, qty in conn.execute("SELECT order_id, goods_id, name, qty FROM order_item ORDER BY id"):
        if order_id in card_ids:
            out.setdefault(order_id, []).append({"goods_id": str(goods_id), "name": name, "qty": qty})
    return out


def _day(text) -> Optional[date]:
    try:
        return date.fromisoformat(str(text or "")[:10])
    except ValueError:
        return None


def score(card: dict, items: List[dict], order: dict) -> Tuple[int, List[str]]:
    """(0..100, why) of a WebMIM order for a panel's order without a pair; 0: not suggested (the date is far, nothing in common)."""
    made, there = _day(card.get("created_at")), _day(order.get("create_date"))
    if made is None or there is None or abs((there - made).days) > HINT_DAYS:
        return 0, []
    points, why = 0, []
    if digits(order.get("external_number")) and digits(order["external_number"]) == str(card["id"]) \
            and re.fullmatch(r"\D{0,3}\d+", order["external_number"].strip()):
        points += 70        # «Собственный номер» typed by hand (the button sends none since 2026-11-06); another system's may be the same: not sure alone
        why.append("внешний номер в WebMIM — №%d панели" % card["id"])
    phone, theirs_phone = phone_tail(card.get("client_phone")), order.get("customer_phone_norm") or ""
    if phone and phone == theirs_phone:
        points += 50
        why.append("тот же телефон")
    elif phone and theirs_phone:
        points -= 10
        why.append("телефон другой")
    mine = {i["goods_id"] for i in items if i["goods_id"]}
    theirs = {i["goods_id"] for i in order.get("items") or []}
    common = mine & theirs
    if common:
        points += round(40 * len(common) / len(mine))
        why.append("общие позиции: %d из %d" % (len(common), len(mine)))
    if points <= 0:
        return 0, []
    delta = abs((there - made).days)
    points += round(10 * (1 - delta / HINT_DAYS))
    why.append("в тот же день" if delta == 0 else "разница %d дн." % delta)
    return (min(points, 99), why) if points >= HINT_MIN else (0, [])


def hints(card: dict, items: List[dict], snap: List[dict], busy) -> List[dict]:
    found = []
    for order in snap:
        if order["id"] in busy:
            continue
        points, why = score(card, items, order)
        if points:
            found.append({"order": order, "score": points, "why": why})
    found.sort(key=lambda h: (-h["score"], h["order"]["create_date"]))
    return found[:HINTS]


def differences(items: List[dict], order: dict) -> List[dict]:
    """Positions that differ: in the panel only, in WebMIM only, another quantity. [] when WebMIM's positions are not read yet."""
    if order.get("items") is None:
        return []
    mine: Dict[str, dict] = {}
    for item in items:
        row = mine.setdefault(item["goods_id"], {"name": item["name"], "qty": 0})
        row["qty"] += int(item["qty"] or 0)
    theirs: Dict[str, dict] = {}
    for item in order["items"]:
        row = theirs.setdefault(item["goods_id"], {"name": item["name"], "qty": 0})
        row["qty"] += int(item["qty"] or 0)
    out = []
    for goods in sorted(set(mine) | set(theirs)):
        panel, there = mine.get(goods), theirs.get(goods)
        if panel is None or there is None or panel["qty"] != there["qty"]:
            out.append({"goods_id": goods, "name": (panel or there)["name"], "panel_qty": panel["qty"] if panel else 0,
                        "webmim_qty": there["qty"] if there else 0})
    return out


def purchase_check(items: List[dict], order: dict) -> Dict[str, dict]:
    """goodsId → {ours: the purchase of one in the panel's order, differs}: the price of WebMIM is the one the order was placed at.
    Only shown (the owner decides whether the panel takes it); the money right only."""
    ours: Dict[str, float] = {}
    for item in items:
        ours.setdefault(str(item["goods_id"]), float(item.get("supplier_price") or 0))
    out = {}
    for row in order.get("items") or []:
        if ours.get(row["goods_id"]):                          # 0: no purchase in the panel yet, nothing to compare
            mine = ours[row["goods_id"]]
            out[row["goods_id"]] = {"ours": mine, "differs": row["price"] is not None and abs(mine - row["price"]) >= 0.5}
    return out


def card_block(conn, card: dict, with_hints: bool = True) -> dict:
    """The block «WebMIM» of the order's page: the paired order and its differences, or the suggestions."""
    server = current_server(conn)
    snap = snapshot(conn, server)
    by_id, by_number = _index(snap)
    test_order = card.get("id") in made_elsewhere(conn, server)
    from . import oth_sale
    borrowed = card.get("id") is not None and card["id"] in oth_sale.borrowed_ids(conn, card["id"])     # the number of its tyres, no order of its own
    order = None if test_order or borrowed else paired(card, by_id, by_number)
    ordered = oth_sale.supplier_items(conn, card) if card.get("id") is not None else card.get("items") or []     # «с ОТХ»: not WebMIM's
    items = [{"goods_id": str(i["goods_id"]), "name": i["name"], "qty": i["qty"]} for i in ordered]
    alien = None
    if order is not None and (card["id"] in foreign_cards(conn, snap) if card.get("id") is not None
                              else foreign(card, {i["goods_id"] for i in items}, order)):
        alien, order = order, None                                     # the number of another customer's order: no pair, grey
    out = {"server": webmim_orders.SERVER_NAMES[server], "seen_at": seen_at(conn, server), "stale": stale(conn, server), "order": order,
           "differences": [], "hints": [], "purchase": {},
           "test": server != "prod", "test_order": test_order, "borrowed": borrowed, "foreign": alien,
           "not_found": bool(order is None and alien is None and not test_order and not borrowed
                             and ((card.get("webmim_number") and not refused(card.get("webmim_number"))) or card.get("webmim_id")))}
    if out["not_found"]:
        out["made"] = made_here(conn, card, server)
    if order is not None:
        from . import order_arrive
        first = order_arrive.root_of(conn, card["id"]) if card.get("id") is not None else None
        others = [i for i in (([first] + sorted(order_arrive.below(conn, first))) if first else []) if i != card["id"]]
        for rows in _goods(conn, set(others)).values():                # «Получил частично»: the order of WebMIM is of all its parts
            items = items + rows
        out["differences"] = differences(items, order)
        out["purchase"] = purchase_check(ordered, order)
    elif with_hints and server == "prod" and not out["not_found"] and alien is None and not test_order and not borrowed and card.get("deal_kind") != "stock":
        out["hints"] = hints(card, items, snap, taken(conn, snap))
    return out


def stale(conn, server: str) -> str:
    """Why the snapshot of WebMIM's orders stands still, for the card and «Сверка с WebMIM»: the login or the password of the API user was
    refused and the hourly reading does not knock again (run, _refused_before) — then every new order reads as «нет в снимке». '' when not."""
    if not _refused_before(conn):
        return ""
    at = seen_at(conn, server)
    try:
        since = " с " + datetime.fromisoformat(moscow(at)).strftime("%d.%m %H:%M") if at else ""
    except ValueError:
        since = ""
    return ("Снимок заказов WebMIM не обновляется%s: логин или пароль API-пользователя не приняты. Обновите пароль или нажмите проверку в "
            "«Подключения → WebMIM → Заказы в WebMIM»: до этого новые заказы WebMIM в сверке не видны." % since)


def made_here(conn, card: dict, server: str) -> Optional[dict]:
    """The card's WebMIM order made by the button «Оформить в WebMIM» on this server (webmim_create), not in the snapshot yet: {"at" (Moscow
    time of the press), "state", "empty" (the button's last result says no position went in)}; None: the number came otherwise."""
    if card.get("id") is None or not card.get("webmim_id"):
        return None
    row = conn.execute("SELECT first_at, state, result FROM webmim_create WHERE order_id = ? AND server = ? AND webmim_id = ?",
                       (card["id"], server, str(card["webmim_id"]))).fetchone()
    if row is None:
        return None
    return {"at": row[0], "state": row[1], "empty": row[1] != "done" and "пока пустой" in (row[2] or "")}


def draft(order: dict) -> bool:
    """A WebMIM order «не оформлен»: a basket nobody placed, it wants no pair (the page hides it behind «показать черновики»)."""
    return " ".join(str(order.get("status_text") or "").lower().split()) == "не оформлен"


def reconcile(conn, today: date, days: int = DAYS) -> dict:
    """The page «Сверка с WebMIM»: the panel's orders of the window without a pair (with suggestions), with a number not in the snapshot,
    the WebMIM orders of the window nobody is paired with, those paired twice. Cancelled orders and deals from a point's stock want no pair."""
    server = current_server(conn)
    snap = snapshot(conn, server)
    by_id, by_number = _index(snap)
    busy = taken(conn, snap)
    start = (today - timedelta(days=days)).isoformat()
    cards = [c for c in _cards(conn, "WHERE created_at >= ?", (start,))]
    goods = _goods(conn, {c["id"] for c in cards})
    stages = {s["id"]: s for s in orders.all_stages(conn)}
    unpaired, not_found = [], []
    from . import oth_sale
    elsewhere = made_elsewhere(conn, server) | oth_sale.borrowed_ids(conn)     # neither a pair of their own to look for
    alien = foreign_cards(conn, snap)
    for card in cards:
        if card["id"] in elsewhere:
            continue
        stage = stages.get(card["stage_id"]) or {"name": "", "code": "", "kind": ""}
        card["stage"] = stage["name"]
        if card["webmim_number"] or card["webmim_id"]:
            if (paired(card, by_id, by_number) is None or card["id"] in alien) and (card["webmim_id"] or not refused(card["webmim_number"])):
                not_found.append(card)                     # not «123О» (cancelled by the move to «На ОТХ»): its order of WebMIM is the record's
            continue
        if card["deal_kind"] == "stock" or stage["code"] == "cancel" or stage.get("kind") == "lost":
            continue
        from . import order_merge, oth_sale
        if order_merge.is_target(conn, card["id"]) and not oth_sale.supplier_items(conn, orders.get_card(conn, card["id"])):
            continue                                       # a merge of placed orders: its tyres are under their sources' numbers (order_merge)
        card["hints"] = hints(card, goods.get(card["id"], []), snap, busy) if server == "prod" else []
        unpaired.append(card)
    alone = [o for o in snap if o["id"] not in busy and o["create_date"] >= start]
    return {"server": webmim_orders.SERVER_NAMES[server], "seen_at": seen_at(conn, server), "stale": stale(conn, server), "days": days, "paired": len(busy),
            "unpaired": unpaired, "not_found": not_found, "lonely": [o for o in alone if not draft(o)], "drafts": [o for o in alone if draft(o)],
            "shared": [{"order": by_id[k], "cards": v} for k, v in shared(conn, snap).items()], "total": len(snap), "test": server != "prod"}


def link(conn, card_id: int, order_id: str, now: str, author: str) -> dict:
    """«Это он»: the panel's order gets the number and the id of the WebMIM order (the journal of the order says so). The purchase is not
    taken again (the unload of today is not the price of an old order). Raises OrderError: the order has a WebMIM number already, the WebMIM
    order is not in the snapshot or is paired with another order, the snapshot is of the test server (its orders are not ours).
    The checks and the write are one IMMEDIATE transaction: two people cannot pair one WebMIM order with two orders."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        card = orders._row(conn, card_id)
        if card["webmim_number"] or card["webmim_id"]:
            raise orders.OrderError("У заказа уже есть номер WebMIM: поправьте его в карточке.")
        server = current_server(conn)
        if server != "prod":
            raise orders.OrderError("Снимок с тестового сервера WebMIM: его заказы не наши, сопоставлять не с чем.")
        snap = snapshot(conn, server)
        order = _index(snap)[0].get(digits(order_id) or "-")
        if order is None:
            raise orders.OrderError("Этого заказа WebMIM нет в снимке: обновите снимок.")
        other = taken(conn, snap).get(order["id"])
        if other is not None:
            raise orders.OrderError("Заказ WebMIM №%s уже сопоставлен с заказом №%d." % (order["number"] or order["id"], other))
        orders.update_card(conn, card_id, {"webmim_number": order["number"], "webmim_id": order["id"]}, now, author, commit=False)
        orders.add_event(conn, card_id, now, author, "field", "Сопоставлен с заказом WebMIM №%s (подтверждено вручную)" % (order["number"] or order["id"]))
        from . import order_webmim                                     # the pieces now are this order's: added later is a second part (07.11)
        order_webmim.fresh_snapshot(conn, card_id, now, fresh=False)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return order


MOSCOW = timedelta(hours=3)


def moscow(now: str) -> str:
    """The run's UTC clock (cli._now) as the order journal's: Moscow time, as every other record of it (panel local_iso, cli.moscow_now)."""
    return (datetime.fromisoformat(now) + MOSCOW).isoformat(timespec="seconds")


def run(conn, box, http, now: str, today: date, days: int = DAYS, sleep: Callable[[float], None] = time.sleep,
        send: Optional[Callable[[int], list]] = None) -> Tuple[str, str]:
    """One reading of the snapshot for the command and the hourly tick: (read / off / failed, a line for the journal). A failure of the login or the
    network ends the reading (what was read stays); only the client repeats a reading once after a blip (reliability.WEBMIM), the login
    goes once; the line never carries a login, a password or a key. Then, the same session, «№ Счета» of MIM's cabinet for the open
    orders without one (webmim_cabinet.safe_hourly); `send(order)`: the messages that waited for it (order_placed.send_waiting)."""
    if box is None:
        return "failed", "снимок WebMIM не прочитан: нет ключа шифрования"
    server = current_server(conn)
    try:
        client = client_for(conn, box, http)
    except webmim_orders.OrdersError as err:
        return "failed", "снимок WebMIM не прочитан: %s" % err
    except SecretKeyError:
        return "failed", "снимок WebMIM не прочитан: секреты не читаются, проверьте мастер-ключ"
    if client is None:
        return "off", "снимок WebMIM не читается: API-пользователь заказов не задан"
    if _refused_before(conn):
        return "failed", "снимок WebMIM не читается: логин или пароль API-пользователя не приняты, вход не повторяется до нового пароля или проверки в «Подключениях»"
    try:
        raws: Dict[str, dict] = {}
        with client:
            counts = sync(conn, client, server, now, today, days, sleep, raws)
            from . import webmim_invoice                       # the number of the invoice: never fails the snapshot (safe_hourly)
            invoice = webmim_invoice.safe_hourly(conn, client, server, raws, moscow(now), sleep)    # its records are the order journal's
            from . import webmim_cabinet                       # «№ Счета» of the cabinet: the same session, never fails the snapshot
            invoice += webmim_cabinet.safe_hourly(conn, client, server, moscow(now), send)
    except webmim_orders.OrdersError as err:
        if str(err).startswith(REFUSED):                       # shown in «Подключения»; the hourly tick does not knock again with the same password
            connections.record_check(conn, "webmim_orders", connections.supplier_owner(1), False, "снимок заказов: %s" % err, now)
        return "failed", "снимок WebMIM (%s) прерван: %s" % (server, err)
    except OSError as err:
        return "failed", "снимок WebMIM (%s) прерван: сервер недоступен (%s)" % (server, type(err).__name__)
    pages = "%d из %d" % (counts["pages"], counts["pages_total"]) if counts["pages_total"] else "%d (сколько всего, WebMIM не сказал)" % counts["pages"]
    line = "снимок WebMIM (%s, %d дн.): страниц %s, заказов %d, новых %d, изменилось %d, позиции прочитаны у %d" % (
        server, days, pages, counts["orders"], counts["new"], counts["changed"], counts["items"])
    line += invoice
    if counts["pages_total"] > MAX_PAGES:
        line += "; прочитаны не все страницы (предел %d), самые новые" % MAX_PAGES
    elif counts["pages"] < counts["pages_total"]:
        line += "; чтение остановила пустая страница"
    if counts["orders"] and counts["undated"] == counts["orders"]:
        return "failed", line + "; ни у одного заказа не разобрана дата создания: формат WebMIM другой, сверка не работает"
    return "read", line


REFUSED = "Логин или пароль не приняты"                     # webmim_orders.OrdersClient.token: the server said the pair is wrong


def _refused_before(conn) -> bool:
    """The last check (by a person or by this reading) found the login or the password wrong, and the password was not saved since."""
    owner = connections.supplier_owner(1)
    check = connections.get_check(conn, "webmim_orders", owner)
    if not check or not str(check["status"]).startswith("error: ") or REFUSED not in str(check["status"]):
        return False
    row = conn.execute("SELECT updated FROM secret WHERE kind = 'webmim_orders' AND owner_id = ? AND name = 'password'", (owner,)).fetchone()
    return not row or str(row[0]) <= str(check["at"])
