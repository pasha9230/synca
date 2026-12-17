"""«Доставки»: the runs of a driver (the owner 2026-12-17, the mockup 5 «Водитель», step 1; plans/2026-12-17-mockups/driver.html).

The office (section «Заказы», «менять») puts the orders to carry on a driver's day: «Нужно отвезти» are the orders «Заказ оформлен» /
«Едет на точку» that go to a point (ours or a B2B partner's «Пункт выдачи») or to a B2B client's address (shop_order way «delivery»); an
order to another city goes by the transport company, never here. The order of the stops is the office's (↑ ↓), no route is built.

The driver (the built-in role «driver», his own panel /driver, a phone) sees only his own rows: the stops of the day in their order (a
point, or a client's address), what to carry (the positions and the pieces, never a price of the supplier), the phone and the address;
- «Забрал у поставщика» → the order «Едет на точку» (from «Заказ оформлен»), the same move as the office's;
- «Доставил» → a point: «На точке» (the point's «Приехал»: the client hears «можно забирать», the point's payout by its rule); a client's
  address: «Выполнено» (the point's «Выдал»: the sale by its rule). The moves are routes_mypoint.act — no rule of the money of its own;
- «Частично / не принял» → only a mark with his words and an alert to the office (no move, no money: the office decides);
- «Получил деньги N ₽» (a B2B client's order only) → a row of «Получено на карту» (finance.add_receipt) of the driver for the order, as
  the office writes one: the client's debt of the order is less (b2b_money counts the receipts of its orders), the driver owes Касса
  until the administrator marks «Сдал в кассу» («Финансы → Деньги», money_cash: a person's card is his debt); a closed period refuses.
  More than the orders of the stop are owed is refused. «Не отдали» — a mark and an alert, no money.
The alerts of the office (the bell, «Доставки»): a run not delivered by the end of its day, «Частично / не принял», «Не отдали деньги» —
until the office presses «Разобрался» (or takes the order off the run). Nothing of the driver's pay: not decided (the owner 2026-12-17)."""
from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional

from . import orders, store, users

STATUSES = {"planned": "Ждёт", "picked": "Забрал", "delivered": "Доставлено", "partial": "Частично / не принял"}
OPEN = ("planned", "picked")                       # on the run, not delivered yet
CARRY_ROLES = ("placed", "moving")                 # «Заказ оформлен», «Едет на точку»: what goes on a run
WAYS = {"cash": "наличные", "card": "перевод на карту водителя"}
NOTE_MAX = 300
RECEIPT_MARK = "Водитель"                          # the comment of the driver's rows of «Получено на карту»
CENT = 0.005
_TOKEN = re.compile(r"^[0-9a-f]{24}$")


class DeliveryError(ValueError):
    """A refused action; the text is for the person."""


def _note(text) -> str:
    return " ".join(str(text or "").split())[:NOTE_MAX]


def _ru(day: str) -> str:
    try:
        return date.fromisoformat(day).strftime("%d.%m")
    except ValueError:
        return day


def _day(value) -> str:
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise DeliveryError("День: выберите дату.") from None


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    store.write_audit(conn, now, author, action, detail)


def claim(conn, token: str, now: str) -> bool:
    """A press of the driver once: the form's token (a double tap, a resent form — nothing twice). False: taken already or no token."""
    token = str(token or "").strip()
    if not _TOKEN.match(token):
        return False
    return conn.execute("INSERT OR IGNORE INTO delivery_press (token, at) VALUES (?, ?)", (token, now)).rowcount == 1


# ---- the drivers -------------------------------------------------------------------------------------------------------------------

def drivers(conn, with_off: bool = False) -> List[dict]:
    """The people of the role «Водитель»: [{login, name, active}] (not deleted; `with_off`: the switched off too)."""
    gone = {r[0] for r in conn.execute("SELECT login FROM panel_user_role WHERE COALESCE(deleted_at, '') != ''")}
    out = [{"login": u["login"], "name": u["display_name"] or u["login"], "active": u["active"]}
           for u in users.list_users(conn) if u["role"] == "driver" and u["login"] not in gone and (with_off or u["active"])]
    return sorted(out, key=lambda d: d["name"].lower())


def is_driver(conn, login: str) -> bool:
    return any(d["login"] == users.normalize(login) for d in drivers(conn))


def _names(conn) -> Dict[str, str]:
    return {d["login"]: d["name"] for d in drivers(conn, with_off=True)}


# ---- where an order goes ---------------------------------------------------------------------------------------------------------

def _targets(conn, ids: List[int]) -> Dict[int, dict]:
    """Order → {"key", "kind" («point» / «b2b_point» / «client»), "title", "address", "phone", "contact", "map", "hours", "login"}: the
    B2B client's address of its catalog order («Доставка»), else the point of the order; an order with neither is not here."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    b2b_points = {r[0]: r[1] for r in conn.execute("SELECT point_id, login FROM b2b_point")}
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn) if u["role"] == "client"}
    legal = {r[0]: r[1] for r in conn.execute("SELECT login, legal_name FROM b2b_client WHERE legal_name != ''")}
    out = {}
    for cid, point_id, phone, client, pname, address, mphone, mname, map_url, hours, login, way, place in conn.execute(
            "SELECT c.id, c.point_id, c.client_phone, c.client_name, p.name, p.address, p.manager_phone, p.manager_name, p.map_url, p.hours, "
            "s.login, s.way, s.place FROM order_card c LEFT JOIN point p ON p.id = c.point_id LEFT JOIN shop_order s ON s.order_id = c.id "
            "WHERE c.id IN (%s)" % marks, ids):
        if login and way == "delivery":           # a B2B client's address first: its order names a point too (the stages need one)
            out[cid] = {"key": "c:%s:%s" % (login, " ".join(str(place or "").split()).lower()), "kind": "client",
                        "title": legal.get(login) or names.get(login) or client or login, "point": "", "address": place or "",
                        "phone": phone or "", "contact": client or "", "map": "", "hours": "", "login": login}
        elif point_id and pname is not None:
            partner = b2b_points.get(point_id)
            out[cid] = {"key": "p%d" % point_id, "kind": "b2b_point" if partner else "point",
                        "title": legal.get(partner) or names.get(partner) or pname if partner else pname, "point": pname,
                        "address": address or "", "phone": mphone or "", "contact": mname or "", "map": map_url or "", "hours": hours or "",
                        "login": partner or ""}
    return out


KIND_WORDS = {"point": "точка", "b2b_point": "B2B · пункт выдачи", "client": "B2B · адрес клиента"}


def _moscow_today() -> str:
    from datetime import datetime, timedelta
    return (datetime.utcnow() + timedelta(hours=3)).date().isoformat()


def _busy(conn, today: str) -> set:
    """The orders on a run of today or later not delivered yet (any driver). A run of a past day not delivered is «late» (an alert) and
    the order is back in «Нужно отвезти»: a new run takes it off the old one (assign)."""
    return {r[0] for r in conn.execute("SELECT order_id FROM delivery WHERE removed_at = '' AND day >= ? AND status IN (%s)"
                                       % ",".join("?" * len(OPEN)), (today,) + OPEN)}


def candidates(conn, today: str = "") -> List[dict]:
    """«Нужно отвезти»: the orders on «Заказ оформлен» / «Едет на точку» going to a point or to a B2B client's address, not on a run, not
    to another city — the oldest first: [{id, label, stage, title, kind_word, address, pieces, items}]."""
    from . import order_intercity
    rows = conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE COALESCE(s.role, '') IN (%s) "
                        "ORDER BY c.created_at, c.id" % ",".join("?" * len(CARRY_ROLES)), CARRY_ROLES).fetchall()
    busy = _busy(conn, today or _moscow_today())
    ids = [r[0] for r in rows if r[0] not in busy]
    where = _targets(conn, ids)
    out = []
    for cid in ids:
        if cid not in where:
            continue
        card = orders.get_card(conn, cid)
        if order_intercity.on(card):
            continue
        items = _items(conn, [cid]).get(cid, [])
        t = where[cid]
        out.append({"id": cid, "label": _label(card), "stage": card["stage"]["name"], "title": t["title"], "kind_word": KIND_WORDS[t["kind"]],
                    "address": t["address"], "pieces": sum(i["qty"] for i in items), "items": items})
    return out


def _label(card: dict) -> str:
    return str(card.get("webmim_number") or card["id"])


def _items(conn, ids: List[int]) -> Dict[int, List[dict]]:
    """Order → its positions as the driver sees them: the name and the pieces only (never a price)."""
    out: Dict[int, List[dict]] = {}
    if not ids:
        return out
    for order_id, name, qty in conn.execute("SELECT order_id, name, qty FROM order_item WHERE order_id IN (%s) ORDER BY order_id, id"
                                            % ",".join("?" * len(ids)), ids):
        out.setdefault(order_id, []).append({"name": name, "qty": int(qty or 0)})
    return out


# ---- the office: put on a run, the order, take off -------------------------------------------------------------------------------------

def assign(conn, order_ids, driver: str, day, now: str, author: str, today: str) -> List[int]:
    """«В рейс водителю»: the chosen orders of «Нужно отвезти» go to the end of the driver's day, in the order chosen. A day before today,
    an unknown or switched off driver, an order not to carry (moved, on a run already) are refused. Not committed."""
    driver = users.normalize(driver)
    day = _day(day)
    if day < today:
        raise DeliveryError("Рейс можно поставить на сегодня или на будущий день.")
    if not is_driver(conn, driver):
        raise DeliveryError("Водитель: выберите из списка.")
    wanted = list(dict.fromkeys(int(i) for i in order_ids if str(i).strip().isdigit()))
    if not wanted:
        raise DeliveryError("Отметьте заказы галочками.")
    fit = {c["id"]: c for c in candidates(conn, today)}
    lost = [i for i in wanted if i not in fit]
    if lost:
        raise DeliveryError("Заказ №%s уже не ждёт доставки (сменил этап или уже в рейсе): обновите страницу." % ", №".join(str(i) for i in lost))
    last = conn.execute("SELECT COALESCE(MAX(position), 0) FROM delivery WHERE driver = ? AND day = ? AND removed_at = ''", (driver, day)).fetchone()[0]
    name = _names(conn).get(driver, driver)
    made = []
    stale = conn.execute("SELECT id, order_id, day FROM delivery WHERE removed_at = '' AND day < ? AND status IN (%s) AND order_id IN (%s)"
                         % (",".join("?" * len(OPEN)), ",".join("?" * len(wanted))), (today,) + OPEN + tuple(wanted)).fetchall()
    for old, old_order, old_day in stale:                              # a run of a past day not delivered: the new run replaces it
        conn.execute("UPDATE delivery SET removed_at = ?, removed_by = ? WHERE id = ?", (now, author, old))
        orders.add_event(conn, old_order, now, author, "field", "Доставка: убран из рейса %s (новый рейс)" % _ru(old_day))
    for n, order_id in enumerate(wanted, start=1):
        made.append(conn.execute("INSERT INTO delivery (day, driver, order_id, position, status, created_at, created_by) VALUES (?,?,?,?,?,?,?)",
                                 (day, driver, order_id, last + n, "planned", now, author)).lastrowid)
        orders.add_event(conn, order_id, now, author, "field", "Доставка: в рейс водителю %s на %s" % (name, _ru(day)))
    _audit(conn, now, author, "delivery_assign", {"driver": driver, "day": day, "orders": wanted})
    return made


def row(conn, delivery_id) -> Optional[dict]:
    try:
        delivery_id = int(delivery_id)
    except (TypeError, ValueError):
        return None
    got = conn.execute("SELECT %s FROM delivery WHERE id = ?" % ", ".join(FIELDS), (delivery_id,)).fetchone()
    return dict(zip(FIELDS, got)) if got else None


FIELDS = ("id", "day", "driver", "order_id", "position", "status", "note", "money_note", "picked_at", "done_at", "seen_at", "seen_by",
          "created_at", "created_by", "removed_at")


def remove(conn, delivery_id, now: str, author: str) -> dict:
    """«Убрать из рейса»: a row not delivered leaves the run (the order is «Нужно отвезти» again; its stage stays as the driver left it).
    A delivered row stays: it is what happened."""
    r = row(conn, delivery_id)
    if r is None or r["removed_at"]:
        raise DeliveryError("Такой доставки нет: обновите страницу.")
    if r["status"] == "delivered":
        raise DeliveryError("Доставленный заказ из рейса не убирается.")
    conn.execute("UPDATE delivery SET removed_at = ?, removed_by = ? WHERE id = ?", (now, author, r["id"]))
    orders.add_event(conn, r["order_id"], now, author, "field", "Доставка: убран из рейса водителя %s на %s" % (
        _names(conn).get(r["driver"], r["driver"]), _ru(r["day"])))
    _audit(conn, now, author, "delivery_remove", {"id": r["id"], "order": r["order_id"], "driver": r["driver"], "day": r["day"]})
    return r


def shift(conn, delivery_id, direction: int) -> bool:
    """↑ / ↓: the row trades places with its neighbour on the driver's day. False: nothing to trade with."""
    r = row(conn, delivery_id)
    if r is None or r["removed_at"]:
        raise DeliveryError("Такой доставки нет: обновите страницу.")
    op, order = ("<", "DESC") if direction < 0 else (">", "ASC")
    other = conn.execute("SELECT id, position FROM delivery WHERE driver = ? AND day = ? AND removed_at = '' AND (position %s ? OR "
                         "(position = ? AND id %s ?)) ORDER BY position %s, id %s LIMIT 1" % (op, op, order, order),
                         (r["driver"], r["day"], r["position"], r["position"], r["id"])).fetchone()
    if other is None:
        return False
    conn.execute("UPDATE delivery SET position = ? WHERE id = ?", (other[1], r["id"]))
    conn.execute("UPDATE delivery SET position = ? WHERE id = ?", (r["position"], other[0]))
    if other[1] == r["position"]:                                   # equal places (an old pair): make them apart
        conn.execute("UPDATE delivery SET position = position + ? WHERE id = ?", (1 if direction < 0 else -1, other[0]))
    return True


def seen(conn, delivery_id, now: str, author: str) -> dict:
    """«Разобрался»: the alert of the row leaves the bell and «Доставки»."""
    r = row(conn, delivery_id)
    if r is None:
        raise DeliveryError("Такой доставки нет: обновите страницу.")
    conn.execute("UPDATE delivery SET seen_at = ?, seen_by = ? WHERE id = ?", (now, author, r["id"]))
    _audit(conn, now, author, "delivery_seen", {"id": r["id"], "order": r["order_id"]})
    return r


# ---- a driver's day ---------------------------------------------------------------------------------------------------------------

def _rows(conn, driver: str, day: str) -> List[dict]:
    return [dict(zip(FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM delivery WHERE driver = ? AND day = ? AND removed_at = '' ORDER BY position, id" % ", ".join(FIELDS), (driver, day))]


def stops(conn, driver: str, day: str) -> List[dict]:
    """The driver's day as stops in the office's order: [{n, key, first (the id of its first row: the address of the stop), kind,
    kind_word, title, address, phone, contact, map, hours, rows: [{id, order_id, label, stage, status, status_word, note, money_note,
    items, pieces}], pieces, done (every row delivered), money: {"due", "orders"} of its B2B client orders}]."""
    found = _rows(conn, users.normalize(driver), day)
    ids = [r["order_id"] for r in found]
    where = _targets(conn, ids)
    items = _items(conn, ids)
    out: Dict[str, dict] = {}
    for r in found:
        try:
            card = orders.get_card(conn, r["order_id"])
        except Exception:                                               # an order deleted since: shown by its number, nothing to press
            card = {"id": r["order_id"], "webmim_number": "", "stage": {"name": "удалён", "code": ""}, "deleted": True}
        t = where.get(r["order_id"]) or {"key": "x%d" % r["id"], "kind": "client", "title": "Заказ №%d" % r["order_id"], "point": "",
                                         "address": "", "phone": "", "contact": "", "map": "", "hours": "", "login": ""}
        stop = out.get(t["key"])
        if stop is None:
            stop = out[t["key"]] = dict(t, kind_word=KIND_WORDS[t["kind"]], first=r["id"], rows=[], pieces=0)
        its = items.get(r["order_id"], [])
        stop["rows"].append(dict(r, label=_label(card), stage=card["stage"]["name"], stage_code=card["stage"].get("code", ""),
                                 status_word=STATUSES.get(r["status"], r["status"]), items=its, pieces=sum(i["qty"] for i in its),
                                 deleted=bool(card.get("deleted"))))
        stop["pieces"] += sum(i["qty"] for i in its)
    result = []
    for n, stop in enumerate(out.values(), start=1):
        stop["n"] = n
        stop["done"] = all(r["status"] == "delivered" for r in stop["rows"])
        stop["open"] = any(r["status"] in OPEN for r in stop["rows"])
        stop["money"] = stop_money(conn, stop)
        result.append(stop)
    return result


def stop_of(conn, driver: str, delivery_id) -> Optional[dict]:
    """The stop a row of the driver is in (his own only); None: not his or no such row."""
    r = row(conn, delivery_id)
    if r is None or r["removed_at"] or r["driver"] != users.normalize(driver):
        return None
    return next((s for s in stops(conn, r["driver"], r["day"]) if any(x["id"] == r["id"] for x in s["rows"])), None)


def stop_money(conn, stop: dict) -> dict:
    """What the B2B client owes for the orders of the stop (b2b_money: the sum of each order less what is paid): {"due", "orders":
    [{id, label, due}]}; a point's orders — none (the point's client pays at the point)."""
    from . import b2b_money
    out = {"due": 0.0, "orders": []}
    for r in stop["rows"]:
        if r.get("deleted"):
            continue
        pay = b2b_money.order_pay(conn, r["order_id"]) if stop["kind"] == "client" else None
        if pay is None or pay["state"] == "cancelled" or pay["due"] < CENT:
            continue
        if any(o["id"] == pay["id"] for o in out["orders"]):           # merged orders: one debt
            continue
        out["orders"].append({"id": pay["id"], "label": r["label"], "due": pay["due"]})
        out["due"] = round(out["due"] + pay["due"], 2)
    return out


def summary(conn, driver: str, day: str) -> dict:
    """The head of «Сегодня»: stops, done, pieces, to collect (the B2B debts of the open stops)."""
    found = stops(conn, driver, day)
    return {"stops": len(found), "done": sum(s["done"] for s in found), "pieces": sum(s["pieces"] for s in found),
            "collect": round(sum(s["money"]["due"] for s in found), 2),
            "to_pick": sum(1 for s in found for r in s["rows"] if r["status"] == "planned")}


# ---- the driver's marks -----------------------------------------------------------------------------------------------------------

def mark_picked(conn, driver: str, delivery_ids, now: str, author: str) -> List[int]:
    """«Забрал у поставщика»: the rows still «Ждёт» of the driver become «Забрал»; the order on «Заказ оформлен» moves to «Едет на точку»
    (orders.move_card, the office's own move). A refused move leaves the row «Ждёт» and says why. Committed per row (move_card commits)."""
    driver = users.normalize(driver)
    moved, why = [], []
    for delivery_id in delivery_ids:
        r = row(conn, delivery_id)
        if r is None or r["driver"] != driver or r["removed_at"] or r["status"] != "planned":
            continue
        try:
            card = orders.get_card(conn, r["order_id"])
        except Exception:                                               # the order was deleted since
            continue
        if card["stage"].get("code") not in CARRY_ROLES:
            why.append("№%s: заказ на этапе «%s» — забирать нечего, спросите офис" % (_label(card), card["stage"].get("name", "")))
            continue
        if card["stage"].get("code") == "placed":
            target = orders.role_stage(conn, "moving", card)
            try:
                orders.move_card(conn, r["order_id"], target["id"], now, author)
            except orders.OrderError as err:
                why.append("№%s: %s" % (_label(card), err))
                continue
        conn.execute("UPDATE delivery SET status = 'picked', picked_at = ? WHERE id = ?", (now, r["id"]))
        orders.add_event(conn, r["order_id"], now, author, "field", "Доставка: водитель забрал у поставщика")
        conn.commit()
        moved.append(r["order_id"])
    if why:
        raise DeliveryError("Не отмечено: " + "; ".join(why))
    return moved


def mark_delivered(conn, delivery_id, now: str, author: str) -> None:
    """The row is delivered (the caller moved the order first by the point's own action). Not committed."""
    conn.execute("UPDATE delivery SET status = 'delivered', done_at = ? WHERE id = ?", (now, int(delivery_id)))


def mark_partial(conn, driver: str, stop: dict, note, now: str, author: str) -> int:
    """«Частично / не принял»: only a mark with the driver's words and an alert to the office; the stage and the money stay. Not committed."""
    note = _note(note)
    if not note:
        raise DeliveryError("Напишите, что не так: что осталось в машине и почему.")
    n = 0
    for r in stop["rows"]:
        if r["status"] not in OPEN or r.get("deleted"):
            continue
        conn.execute("UPDATE delivery SET status = 'partial', note = ?, done_at = ?, seen_at = '', seen_by = '' WHERE id = ?", (note, now, r["id"]))
        orders.add_event(conn, r["order_id"], now, author, "field", "Доставка: частично / не принял — %s" % note, level="yellow")
        n += 1
    if not n:
        raise DeliveryError("На этой остановке нечего отмечать: всё уже отмечено.")
    return n


def take_money(conn, driver: str, stop: dict, amount, way: str, comment, today: str, now: str, author: str, main_login: str) -> List[tuple]:
    """«Получил деньги N ₽» of a B2B client's stop: the sum goes to its orders the oldest first, each up to what it owes; each part is a row
    of «Получено на карту» of the driver for that order (finance.add_receipt: the closed period refuses, the order's card follows). More
    than is owed is refused. [(order id, sum)]. Not committed."""
    from . import finance, finance_recipients
    from .amounts import parse_amount
    if way not in WAYS:
        raise DeliveryError("Как получили: наличные или перевод на карту.")
    try:
        value = round(parse_amount(str(amount or "").strip()), 2)
    except ValueError:
        raise DeliveryError("Сумма: нужно число.") from None
    if value < CENT:
        raise DeliveryError("Сумма: больше нуля.")
    due = stop["money"]
    if not due["orders"]:
        raise DeliveryError("По этой остановке клиент ничего не должен.")
    if value > due["due"] + CENT:
        raise DeliveryError("Больше, чем должен клиент по этим заказам (%s ₽): впишите сумму не больше долга." % _rub(due["due"]))
    names = finance_recipients.label_fn(conn, main_login)
    note = _note(comment)
    left, parts = value, []
    for o in sorted(due["orders"], key=lambda x: x["id"]):
        if left < CENT:
            break
        part = round(min(left, o["due"]), 2)
        text = "%s: %s%s" % (RECEIPT_MARK, WAYS[way], (" · " + note) if note else "")
        try:
            got = finance.add_receipt(conn, today, driver, "%.2f" % part, str(o["id"]), text[:200], now, author, {driver}, names, add_paid=False)
        except finance.FinanceError as err:
            raise DeliveryError(str(err)) from None
        conn.execute("INSERT INTO delivery_money (delivery_id, order_id, receipt_id, amount, way, at, author) VALUES (?,?,?,?,?,?,?)",
                     (stop["first"], o["id"], got["id"], part, way, now, author))
        parts.append((o["id"], part))
        left = round(left - part, 2)
    _audit(conn, now, author, "delivery_money", {"driver": driver, "stop": stop["first"], "parts": parts, "way": way})
    return parts


def money_refused(conn, stop: dict, note, now: str, author: str) -> None:
    """«Не отдали»: a mark with the driver's words and an alert to the office; no money. Not committed."""
    note = _note(note) or "клиент не отдал деньги"
    owing = {o["id"] for o in stop["money"]["orders"]}
    if not owing:
        raise DeliveryError("По этой остановке клиент ничего не должен: отмечать нечего.")
    for r in stop["rows"]:
        if r.get("deleted") or (r["order_id"] not in owing and r["status"] == "delivered"):
            continue
        conn.execute("UPDATE delivery SET money_note = ?, seen_at = '', seen_by = '' WHERE id = ?", (note, r["id"]))
        orders.add_event(conn, r["order_id"], now, author, "field", "Доставка: деньги не отдали — %s" % note, level="yellow")


def _rub(value: float) -> str:
    return "{:,.0f}".format(round(value)).replace(",", " ") if abs(value - round(value)) < CENT else "{:,.2f}".format(value).replace(",", " ")


def collected(conn, driver: str = "", day: str = "") -> List[dict]:
    """The money the drivers took (their rows of «Получено на карту» made here, not deleted): [{driver, day, order_id, amount, way}]."""
    where, args = ["r.deleted_at = ''"], []
    if driver:
        where.append("d.driver = ?")
        args.append(users.normalize(driver))
    if day:
        where.append("r.day = ?")
        args.append(day)
    rows = conn.execute("SELECT d.driver, r.day, m.order_id, r.amount, m.way FROM delivery_money m JOIN delivery d ON d.id = m.delivery_id "
                        "JOIN finance_card_receipt r ON r.id = m.receipt_id WHERE %s ORDER BY r.day, m.id" % " AND ".join(where), args)
    return [{"driver": r[0], "day": r[1], "order_id": r[2], "amount": round(float(r[3]), 2), "way": r[4]} for r in rows]


def hands(conn, driver: str, main_login: str) -> dict:
    """«Мои деньги»: the driver's debt to Касса as «Финансы → Деньги» counts it (money_cash.debtors): {"owed", "ops"}."""
    from . import money_cash
    login = users.normalize(driver)
    key = money_cash.roles(conn, main_login).get(login, {}).get("key", login)      # merged in «Получатели денег»: the group counts
    found = next((d for d in money_cash.debtors(conn, main_login=main_login) if d["key"] in (key, login)), None)
    if found is None:
        return {"owed": 0.0, "ops": []}
    return {"owed": found["owed"], "ops": list(reversed(found["ops"]))[:60]}


# ---- the office's view ------------------------------------------------------------------------------------------------------------

def runs(conn, day: str) -> List[dict]:
    """«Доставки» of a day: one run per driver who has rows: [{driver, name, stops, rows (flat, in order), pieces, done, collect, got}]."""
    names = _names(conn)
    out = []
    for (driver,) in conn.execute("SELECT DISTINCT driver FROM delivery WHERE day = ? AND removed_at = '' ORDER BY driver", (day,)).fetchall():
        found = stops(conn, driver, day)
        flat = [dict(r, stop=s["n"], title=s["title"], kind_word=s["kind_word"], address=s["address"]) for s in found for r in s["rows"]]
        got = round(sum(m["amount"] for m in collected(conn, driver, day)), 2)
        out.append({"driver": driver, "name": names.get(driver, driver), "stops": found, "rows": flat, "pieces": sum(s["pieces"] for s in found),
                    "done": sum(s["done"] for s in found), "collect": round(sum(s["money"]["due"] for s in found), 2), "got": got})
    return sorted(out, key=lambda r: r["name"].lower())


ALERT_TITLES = {"late": "Доставка не выполнена в свой день", "partial": "Водитель: частично / не принял", "money": "Водитель: клиент не отдал деньги"}


def alerts(conn, today: str) -> List[dict]:
    """The alerts of the office, the oldest first: a row of a past day still not delivered («late»), «Частично / не принял» («partial»),
    «Не отдали» («money») — each until «Разобрался» (seen_at) or the row taken off the run. [{id, kind, title, text, order_id, day, at}]."""
    names = _names(conn)
    out = []
    for r in conn.execute("SELECT %s FROM delivery WHERE removed_at = '' AND seen_at = '' AND ((status IN ('planned', 'picked') AND day < ?) "
                          "OR status = 'partial' OR money_note != '') AND order_id IN (SELECT id FROM order_card) ORDER BY day, position, id"
                          % ", ".join(FIELDS), (today,)):       # a deleted order: no alert
        r = dict(zip(FIELDS, r))
        who = names.get(r["driver"], r["driver"])
        if r["status"] == "partial":
            kind, text = "partial", "%s, %s: %s" % (who, _ru(r["day"]), r["note"])
        elif r["money_note"]:
            kind, text = "money", "%s, %s: %s" % (who, _ru(r["day"]), r["money_note"])
        else:
            kind, text = "late", "%s, рейс %s: заказ не доставлен (%s)" % (who, _ru(r["day"]), STATUSES[r["status"]].lower())
        out.append({"id": r["id"], "kind": kind, "title": ALERT_TITLES[kind], "text": text, "order_id": r["order_id"], "day": r["day"],
                    "at": r["done_at"] or r["picked_at"] or r["created_at"]})
    return out


BELL_ROLES = ("owner", "partner", "chats")


def office_rows(conn, login: str, today: str) -> List[dict]:
    """The rows of the bell of the owner, the partner and the operators: the alerts above (computed; the id stays, notify.js rings once)."""
    from . import order_notify
    role = "owner" if login in order_notify.owner_logins(conn) else users.get_role(conn, login)["role"]
    if role not in BELL_ROLES:
        return []
    return [{"id": "delivery-%d-%s" % (a["id"], a["kind"]), "order_id": a["order_id"], "at": a["at"], "author": "", "kind": "delivery",
             "level": "yellow", "more": 0, "href": "/deliveries?day=%s" % a["day"], "title": a["title"], "text": a["text"]} for a in alerts(conn, today)]
