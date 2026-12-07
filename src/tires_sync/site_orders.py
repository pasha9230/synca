"""The orders of the site (API v1, stage 2, the owner 2026-12-07): POST /orders makes an order of the panel as the clients' catalog does
(shop_cart.place: the positions with the site's price of site_catalog, the supplier's price and terms for the unit economy, no fee of
Avito), on the first stage of «Воронка 1» («Новый заказ»), «Откуда» «Сайт», the channel «Сайт» of «Раздел прибыли» when it is there.
Nothing goes to WebMIM by itself (the owner: no automatic placing); an order marked `test` is never an order of the panel at all — it lives
in site_test_order only (negative ids), so it never reaches the supplier, the money nor the analytics.

The site sees an order as TsOrder: its stage by code, the status for the buyer (Принят → Заказ оформлен → На точке/Отправлен → Выполнен,
Отменён; «Едет на точку» is shown as «Заказ оформлен», the owner 2026-12-05), with the moment of each status (statusAt, history: the moment
the order entered the stage). sync() compares what the site would see with what it saw (site_order_sync.hash): a change is version + 1,
the next rev of the orders and a webhook order.updated (order.cancelled when it became cancelled). It runs every minute (chats-sync) and
before every read of the site."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Dict, Iterable, List, Optional

from . import connections, orders, shop_cart, site_api, site_catalog, store
from .site_api import ApiError

REV_KEY = "site_orders_rev"
MAX_LINES, MAX_QTY = 50, 100
ID_MAX = 80
CHANGES_MAX = 500
# the stage's code (role) → TsOrder.status (the site's SiteOrderStatus); a stage of no role: «in_work»
STATUS = {"from_point": "accepted", "new": "accepted", "talk": "accepted", "wait": "accepted", "placed": "placed", "moving": "placed",
          "at_point": "ready", "shipped": "shipped", "done": "done", "cancel": "cancelled", "oth": "cancelled", "return_agree": "cancelled",
          "return_given": "cancelled", "return": "cancelled"}
PLACED = ("placed", "moving", "at_point", "shipped", "done")
CANCEL_REASON = ("отменил клиент", "сам, на сайте")
FINAL = ("done", "cancelled")


def _rev(conn) -> int:
    raw = store.get_state(conn, REV_KEY)
    return int(raw) if raw and raw.isdigit() else 0


def _next_rev(conn) -> int:
    new = _rev(conn) + 1
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (REV_KEY, str(new)))
    return new


def _iso(moscow: str) -> str:
    return (moscow or "")[:19] + "+03:00" if moscow else ""


# ---- the request --------------------------------------------------------------------------------------------------------------------

def _str(data: dict, name: str, limit: int, need: bool = False) -> str:
    value = data.get(name)
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(400, "invalid", "%s: строка" % name)
    value = " ".join(value.split())
    if need and not value:
        raise ApiError(400, "invalid", "нужно поле %s" % name)
    if len(value) > limit:
        raise ApiError(400, "invalid", "%s: не длиннее %d знаков" % (name, limit))
    return value


def parse_lines(data) -> List[dict]:
    if not isinstance(data, dict):
        raise ApiError(400, "invalid", "нужен JSON-объект")
    lines = data.get("lines")
    if not isinstance(lines, list) or not lines or len(lines) > MAX_LINES:
        raise ApiError(400, "invalid", "lines: от 1 до %d строк" % MAX_LINES)
    out: Dict[str, int] = {}
    for line in lines:
        if not isinstance(line, dict) or not isinstance(line.get("goodsId"), str) or not line["goodsId"].strip() or len(line["goodsId"]) > ID_MAX:
            raise ApiError(400, "invalid", "lines: goodsId — строка")
        qty = line.get("qty")
        if not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= MAX_QTY:
            raise ApiError(400, "invalid", "lines: qty от 1 до %d" % MAX_QTY)
        gid = line["goodsId"].strip()
        out[gid] = out.get(gid, 0) + qty
        if out[gid] > MAX_QTY:
            raise ApiError(400, "invalid", "lines: qty от 1 до %d" % MAX_QTY)
    return [{"goodsId": g, "qty": q} for g, q in out.items()]


def parse_order(data) -> dict:
    lines = parse_lines(data)
    site_order_id = _str(data, "siteOrderId", ID_MAX, need=True)
    total = data.get("expectedTotal")
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        raise ApiError(400, "invalid", "expectedTotal: целое число ₽")
    client = data.get("client")
    if not isinstance(client, dict):
        raise ApiError(400, "invalid", "client: объект с phone")
    phone = connections.normalize_phone(client.get("phone")) if isinstance(client.get("phone"), str) else ""
    if not phone:
        raise ApiError(400, "invalid", "client.phone: российский номер")
    way = data.get("way", "point")
    if way not in ("point", "delivery"):
        raise ApiError(400, "invalid", "way: point или delivery")
    point_id = data.get("pointId")
    if way == "point" and (not isinstance(point_id, int) or isinstance(point_id, bool)):
        raise ApiError(400, "invalid", "pointId: id точки самовывоза")
    delivery = None
    if way == "delivery":
        raw = data.get("delivery")
        if not isinstance(raw, dict):
            raise ApiError(400, "invalid", "delivery: адрес доставки")
        try:
            delivery = shop_cart.clean_delivery({"city": raw.get("city"), "street": raw.get("street"), "house": raw.get("house"),
                                                 "recipient": raw.get("recipient"), "recipient_phone": raw.get("recipientPhone"),
                                                 "driver_note": raw.get("driverNote")})
        except shop_cart.CartError as err:
            raise ApiError(400, "invalid", str(err)) from None
    test = data.get("test", False)
    mounting = data.get("withMounting", False)
    if not isinstance(test, bool) or not isinstance(mounting, bool):
        raise ApiError(400, "invalid", "test, withMounting: true или false")
    return {"site_order_id": site_order_id, "lines": lines, "expected": total, "phone": phone, "way": way,
            "point_id": point_id if way == "point" else None, "delivery": delivery, "test": test, "mounting": mounting,
            "name": _str(client, "name", 120), "email": _str(client, "email", 200), "car": _str(client, "car", 200),
            "wish_date": _str(data, "wishDate", 10), "wish_time": _str(data, "wishTime", 40), "comment": _str(data, "comment", 1000),
            "booking": _str(data, "bookingId", ID_MAX)}


# ---- the price and the stock now ----------------------------------------------------------------------------------------------------

def quote(conn, lines: List[dict]) -> dict:
    """The site's price and the stock of each line now (site_catalog): {"lines", "total", "offers", "found"} — `found`: goodsId → (tire, inner)."""
    out, found, offers = [], {}, []
    for line in lines:
        got = site_catalog.inner_of(conn, line["goodsId"])
        tire = got[0] if got else None
        if got:
            found[line["goodsId"]] = got
            offers.append(tire["offer"])
        top = tire["offer"]["totalQty"] if tire else 0
        out.append({"goodsId": line["goodsId"], "qty": line["qty"], "price": tire["offer"]["price"] if tire else 0,
                    "available": bool(tire) and line["qty"] <= top, "maxQty": top})
    return {"lines": out, "total": sum(l["price"] * l["qty"] for l in out), "offers": offers, "found": found}


def _check(conn, parsed: dict) -> dict:
    priced = quote(conn, parsed["lines"])
    bad = next((l for l in priced["lines"] if not l["available"]), None)
    if bad is not None:
        raise ApiError(409, "out_of_stock", "нет в наличии столько: %s (есть %d)" % (bad["goodsId"], bad["maxQty"]), {"offers": priced["offers"]})
    if priced["total"] != parsed["expected"]:
        raise ApiError(409, "price_changed", "сумма сейчас %d ₽" % priced["total"], {"offers": priced["offers"]})
    return priced


def _point(conn, point_id) -> Optional[dict]:
    if point_id is None:
        return None
    from . import oth_stock
    row = conn.execute("SELECT id, name FROM point WHERE id = ?", (point_id,)).fetchone()
    if row is None or row[0] in oth_stock._test_points(conn):
        raise ApiError(400, "invalid", "pointId: нет такой точки")
    return {"id": row[0], "name": row[1]}


# ---- making the order ---------------------------------------------------------------------------------------------------------------

def order_id_of(conn, site_order_id: str) -> Optional[int]:
    row = conn.execute("SELECT order_id FROM site_order WHERE site_order_id = ?", (site_order_id,)).fetchone()
    if row:
        return row[0]
    row = conn.execute("SELECT id FROM site_test_order WHERE site_order_id = ?", (site_order_id,)).fetchone()
    return -row[0] if row else None


def _responsible(conn) -> str:
    chosen = site_api.manager(conn)
    if chosen and chosen in {m["login"] for m in site_api.managers(conn)}:
        return chosen
    return shop_cart.responsible(conn)


def _comment(parsed: dict, point: Optional[dict]) -> str:
    parts = ["Заказ с сайта %s" % parsed["site_order_id"]]
    if point:
        parts.append("Самовывоз: %s" % point["name"])
    else:
        parts.append("Доставка: %s. %s" % (shop_cart.delivery_address(parsed["delivery"]), shop_cart.delivery_note(parsed["delivery"])))
    if parsed["mounting"]:
        parts.append("С шиномонтажом")
    wish = " ".join(p for p in (parsed["wish_date"], parsed["wish_time"]) if p)
    if wish:
        parts.append("Пожелание клиента: %s" % wish)
    if parsed["comment"]:
        parts.append("Комментарий клиента: %s" % parsed["comment"])
    return ". ".join(parts)[:orders.MAX_COMMENT]


def _site_fields(parsed: dict) -> dict:
    return {"comment": parsed["comment"], "withMounting": parsed["mounting"], "way": parsed["way"], "email": parsed["email"], "car": parsed["car"],
            "wishDate": parsed["wish_date"], "wishTime": parsed["wish_time"], "bookingId": parsed["booking"],
            "deliveryAddress": shop_cart.delivery_address(parsed["delivery"]) if parsed["delivery"] else ""}


def create(conn, parsed: dict, now: str) -> tuple:
    """(status, body) of POST /orders: 201 {order, replayed False}; the same siteOrderId again — 200 {order, replayed True};
    ApiError 409 out_of_stock / price_changed, 400 invalid."""
    found = order_id_of(conn, parsed["site_order_id"])
    if found is not None:
        return 200, {"order": view(conn, found, now), "replayed": True}
    point = _point(conn, parsed["point_id"])
    priced = _check(conn, parsed)
    if parsed["test"]:
        return 201, {"order": _create_test(conn, parsed, priced, point, now), "replayed": False}
    from . import economics, terms as terms_store
    channel = conn.execute("SELECT id FROM split_channel WHERE kind = 'site' AND hidden = 0 ORDER BY id LIMIT 1").fetchone()
    fields = {"client_name": parsed["name"] or "Покупатель сайта", "client_phone": parsed["phone"], "point_id": str(point["id"]) if point else "",
              "source": "site", "responsible": _responsible(conn), "comment": _comment(parsed, point)}
    rules = terms_store.list_terms(conn)
    try:
        card_id = orders.create_card(conn, fields, now, "site", require_contact=False, commit=False, stage=orders._first_stage(conn), many_open=True)
        conn.execute("INSERT INTO site_order (order_id, site_order_id, linked_at) VALUES (?, ?, ?)", (card_id, parsed["site_order_id"], now))
        for line in priced["lines"]:
            tire, inner = priced["found"][line["goodsId"]]
            season = inner["season"] if inner["season"] in ("winter", "summer", "all") else "all"
            orders.add_item(conn, card_id, goods_id=line["goodsId"], code=inner["code"], name=inner["name"], brand_key=inner["brand_key"],
                            season=season, diameter=inner["diameter"], territory=inner["territory"], qty=line["qty"], sale_unit=line["price"],
                            supplier_price=inner["base_price"], terms=economics.pick_terms(rules, inner["brand_key"], season, inner["diameter"], now[:10]),
                            fee_pct=0, promo_pct=0, now=now, author="site", commit=False)
        if channel:
            conn.execute("UPDATE order_card SET sale_channel = ? WHERE id = ?", (channel[0], card_id))
        conn.execute("INSERT INTO site_order_sync (order_id, site, updated_at) VALUES (?, ?, ?)",
                     (card_id, json.dumps(_site_fields(parsed), ensure_ascii=False), now))
    except sqlite3.IntegrityError:                                           # the same siteOrderId a moment before: that order
        conn.rollback()
        found = order_id_of(conn, parsed["site_order_id"])
        if found is None:
            raise
        return 200, {"order": view(conn, found, now), "replayed": True}
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    _after(conn, card_id, parsed, priced["total"], now)
    sync(conn, now, [card_id], emit=False)
    return 201, {"order": view(conn, card_id, now), "replayed": False}


def _after(conn, card_id: int, parsed: dict, total: int, now: str) -> None:
    """The rules of the stage, a row of the bell of the people of the site's requests, the journal. Never takes the order back."""
    import logging
    log = logging.getLogger(__name__)
    try:
        orders._fire_rules(conn, card_id, now, ())
    except Exception:
        conn.rollback()
        log.exception("the rules of the site's order %s failed", card_id)
    try:
        from . import clients, critical
        critical.note(conn, site_api.recipients(conn), "Заказ с сайта №%d: %s — %s ₽. Откройте заказ и оформите у поставщика." % (
            card_id, clients.display(parsed["phone"]), "{:,}".format(total).replace(",", " ")), now)
    except Exception:
        conn.rollback()
        log.exception("the bell of the site's order %s failed", card_id)
    store.write_audit(conn, now, "site", "site_order", {"order": card_id, "site_order_id": parsed["site_order_id"], "total": total})


def _create_test(conn, parsed: dict, priced: dict, point: Optional[dict], now: str) -> dict:
    """A test order: the checks of a real one, then a row of site_test_order only (id < 0): no card, no supplier, no money."""
    lines = [{"goodsId": l["goodsId"], "article": priced["found"][l["goodsId"]][1]["code"], "name": priced["found"][l["goodsId"]][1]["name"],
              "qty": l["qty"], "price": l["price"], "from": "supplier"} for l in priced["lines"]]
    data = {"siteOrderId": parsed["site_order_id"], "stage": {"code": "new", "name": "Тестовый заказ"}, "status": "accepted",
            "statusAt": _iso(now), "history": [{"status": "accepted", "at": _iso(now)}], "lines": lines, "total": priced["total"],
            "client": {"name": parsed["name"], "phone": parsed["phone"]}, "way": parsed["way"], "pointId": point["id"] if point else None,
            "deliveryDate": "", "deliveryTime": "", "reserveUntil": "", "comment": parsed["comment"], "withMounting": parsed["mounting"],
            "supplierPlaced": False, "cancellable": True, "notices": [], "test": True, "createdAt": _iso(now), "updatedAt": _iso(now)}
    if parsed["delivery"]:
        data["deliveryAddress"] = shop_cart.delivery_address(parsed["delivery"])
    cur = conn.execute("INSERT INTO site_test_order (site_order_id, data, version, rev, created_at) VALUES (?, ?, 1, ?, ?)",
                       (parsed["site_order_id"], json.dumps(data, ensure_ascii=False), _next_rev(conn), now))
    conn.commit()
    store.write_audit(conn, now, "site", "site_order_test", {"test": cur.lastrowid, "site_order_id": parsed["site_order_id"], "total": priced["total"]})
    return _test_view(conn, -cur.lastrowid)


def _test_view(conn, order_id: int) -> Optional[dict]:
    row = conn.execute("SELECT id, data, version FROM site_test_order WHERE id = ?", (-order_id,)).fetchone()
    if row is None:
        return None
    data = json.loads(row[1])
    return dict(data, id=-row[0], version=row[2])


# ---- what the site sees -------------------------------------------------------------------------------------------------------------

def _state(conn, card: dict) -> dict:
    """The TsOrder of a card without version/updatedAt/history (what the hash compares)."""
    code = card["stage"].get("code") or ""
    row = conn.execute("SELECT s.site_order_id, y.site FROM site_order s LEFT JOIN site_order_sync y ON y.order_id = s.order_id "
                       "WHERE s.order_id = ?", (card["id"],)).fetchone()
    site = json.loads(row[1] or "{}") if row and row[1] else {}
    lines = [{"lineId": i["id"], "goodsId": i["goods_id"], "article": i.get("code") or "", "name": i["name"], "qty": int(i["qty"]),
              "price": int(round(float(i["sale_unit"]))), "from": "point" if orders._from_oth(conn, i["id"]) else "supplier"}
             for i in card["items"]]
    numbered = any(str(card.get(k) or "").strip() for k in ("webmim_id", "webmim_number", "transfer_number"))
    state = {"id": card["id"], "siteOrderId": row[0] if row else "", "stage": {"code": code or "custom", "name": card["stage"]["name"]},
             "status": STATUS.get(code, "in_work"), "lines": lines, "total": sum(l["qty"] * l["price"] for l in lines),
             "client": {"id": card["client"]["id"], "name": card["client_name"], "phone": card["client_phone"]} if card.get("client")
             else {"name": card["client_name"], "phone": card["client_phone"]},
             "way": site.get("way") or ("point" if card["point_id"] else "delivery"), "pointId": card["point_id"],
             "deliveryDate": card["delivery_date"] or "", "deliveryTime": card["delivery_time"] or "",
             "reserveUntil": (card["reserve_until"] or "")[:10] if code == "at_point" else "", "comment": site.get("comment", ""),
             "withMounting": bool(site.get("withMounting")), "supplierPlaced": numbered or code in PLACED,
             "cancellable": shop_cart.cancellable(conn, card), "notices": site_api.notices_of(conn, card["id"]),
             "createdAt": _iso(card["created_at"])}
    for key in ("deliveryAddress", "bookingId"):
        if site.get(key):
            state[key] = site[key]
    if site.get("email"):
        state["client"]["email"] = site["email"]
    if state["status"] == "cancelled" and card.get("cancel_reason"):
        state["cancelReason"] = card["cancel_reason"]
    return state


def _hash(state: dict) -> str:
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def sync(conn, now: str, order_ids: Optional[Iterable[int]] = None, emit: bool = True) -> int:
    """What the site would see now against what it saw: a change is version + 1, the next rev, a new status in the history (its moment:
    the card's entering its stage) and, with `emit`, a webhook. `order_ids` None: every order of the site not closed, or closed within 14
    days. Returns how many changed."""
    if order_ids is None:
        rows = conn.execute("SELECT order_id FROM site_order_sync WHERE status NOT IN ('done', 'cancelled') OR updated_at >= date(?, '-14 days')",
                            (now[:10],)).fetchall()
        order_ids = [r[0] for r in rows]
    changed = 0
    for order_id in order_ids:
        if order_id is None or order_id <= 0:
            continue
        try:
            card = orders.get_card(conn, order_id)
        except orders.OrderError:
            continue                                             # deleted in the panel: the site keeps what it saw
        row = conn.execute("SELECT version, hash, status, history FROM site_order_sync WHERE order_id = ?", (order_id,)).fetchone()
        if row is None:
            continue
        state = _state(conn, card)
        digest = _hash(state)
        if digest == row[1]:
            continue
        history = json.loads(row[3] or "[]")
        if state["status"] != row[2]:
            history.append({"status": state["status"], "at": _iso(card["entered_at"] if history else card["created_at"])})
        version = row[0] + 1
        conn.execute("UPDATE site_order_sync SET version = ?, rev = ?, hash = ?, status = ?, history = ?, updated_at = ? WHERE order_id = ?",
                     (version, _next_rev(conn), digest, state["status"], json.dumps(history, ensure_ascii=False), now, order_id))
        conn.commit()
        changed += 1
        if emit:
            from . import site_hooks
            kind = "order.cancelled" if state["status"] == "cancelled" and row[2] != "cancelled" else "order.updated"
            site_hooks.enqueue(conn, kind, view(conn, order_id, now, fresh=False), now)
    return changed


def view(conn, order_id: int, now: str, fresh: bool = True) -> Optional[dict]:
    """The TsOrder (None: none such for the site). `fresh`: sync it first (the version of what is returned is the current one)."""
    if order_id < 0:
        return _test_view(conn, order_id)
    if fresh:
        sync(conn, now, [order_id])
    row = conn.execute("SELECT version, history, updated_at FROM site_order_sync WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        return None
    try:
        card = orders.get_card(conn, order_id)
    except orders.OrderError:
        return None
    state = _state(conn, card)
    history = json.loads(row[1] or "[]")
    state.update(version=row[0], history=history, statusAt=history[-1]["at"] if history else state["createdAt"], updatedAt=_iso(row[2]))
    return state


def changes(conn, since: int, now: str, limit: int = CHANGES_MAX) -> dict:
    """The orders changed after the rev `since` (the real and the test ones), oldest change first; `rev`: the last one returned."""
    sync(conn, now)
    found = [(r[1], r[0]) for r in conn.execute("SELECT order_id, rev FROM site_order_sync WHERE rev > ?", (since,))]
    found += [(r[1], -r[0]) for r in conn.execute("SELECT id, rev FROM site_test_order WHERE rev > ?", (since,))]
    found.sort()
    found = found[:limit]
    out = [o for o in (view(conn, oid, now, fresh=False) for _r, oid in found) if o is not None]
    return {"orders": out, "rev": found[-1][0] if found else max(since, _rev(conn))}


# ---- the client's cancel ------------------------------------------------------------------------------------------------------------

def cancel(conn, order_id: int, reason: str, now: str) -> dict:
    """«Отменить» on the site: only before the order is placed with the supplier (shop_cart.cancellable), else ApiError 409 in_work and
    a row of the bell to the people of the site's requests. Cancelled already: the order as it is."""
    if order_id < 0:
        return _cancel_test(conn, order_id, now)
    if conn.execute("SELECT 1 FROM site_order WHERE order_id = ?", (order_id,)).fetchone() is None:
        raise ApiError(404, "not_found", "нет заказа")
    try:
        conn.execute("UPDATE order_card SET updated_at = updated_at WHERE id = ?", (order_id,))     # a write first: the lock is ours
        card = orders.get_card(conn, order_id)
        if (card["stage"].get("code") or "") == "cancel":
            conn.rollback()
            return {"order": view(conn, order_id, now)}
        if not shop_cart.cancellable(conn, card):
            conn.rollback()
            from . import critical
            critical.note(conn, site_api.recipients(conn), "Клиент с сайта просит отменить заказ №%d, но он уже в работе у поставщика: "
                          "свяжитесь с клиентом." % order_id, now)
            raise ApiError(409, "in_work", "заказ уже оформлен у поставщика: отмена через менеджера")
        stage = orders.role_stage(conn, "cancel", card) or conn.execute("SELECT id FROM order_stage WHERE code = 'cancel'").fetchone()
        stage_id = stage["id"] if isinstance(stage, dict) else (stage[0] if stage else None)
        if stage_id is None:
            raise ApiError(503, "busy", "нет этапа «Отмена»")
        text = " ".join(str(reason or "").split())[:200]
        why = orders.cancel_reason_of(CANCEL_REASON[0], CANCEL_REASON[1] + (": " + text if text else ""))
        orders.move_card(conn, order_id, stage_id, now, "site", changes={"cancel_reason": why})
    except orders.OrderError:
        conn.rollback()
        raise ApiError(409, "in_work", "отменить не получилось: заказ уже изменился, свяжитесь с менеджером") from None
    except ApiError:
        raise
    except Exception:
        conn.rollback()
        raise
    store.write_audit(conn, now, "site", "site_order_cancel", {"order": order_id, "reason": text})
    sync(conn, now, [order_id], emit=False)                         # the site has its answer: no webhook of its own cancel
    return {"order": view(conn, order_id, now, fresh=False)}


def _cancel_test(conn, order_id: int, now: str) -> dict:
    found = _test_view(conn, order_id)
    if found is None:
        raise ApiError(404, "not_found", "нет заказа")
    if found["status"] != "cancelled":
        data = {k: v for k, v in found.items() if k not in ("id", "version")}
        data.update(stage={"code": "cancel", "name": "Отмена"}, status="cancelled", statusAt=_iso(now), cancellable=False,
                    cancelReason="отменил клиент", updatedAt=_iso(now), history=found["history"] + [{"status": "cancelled", "at": _iso(now)}])
        conn.execute("UPDATE site_test_order SET data = ?, version = version + 1, rev = ? WHERE id = ?",
                     (json.dumps(data, ensure_ascii=False), _next_rev(conn), -order_id))
        conn.commit()
    return {"order": _test_view(conn, order_id)}
